"""Supplementary 550 GeV 4f/6f background samples to reduce the MC-statistics uncertainty of the HH -> bbbb
analyses (llHH, vvHH, qqHH).

Two targets define the number of events of each sample, i.e. of each (process, helicity):
- weight per test event: sigma * L * f_pol / N / TEST_SPLIT_FRACTION < target_weight, in each of the
  POLARIZATION_SCHEMES (f_pol: fraction of the helicity combination)
- number of events for the MVA training: N > min_events. Used for the 4b backgrounds (llyyyy, eeyyyy, vvyyyy, yyyyyy),
  whose weights are small, but of which only a few hundred events remain in the training

N includes the existing production (n_existing), to which the new events are added: they use the same process
definitions and settings, see the headers of the templates. SAMPLES contains all (process, helicity) with at least one
test event with an MVA score > 0.7 in any channel and a test weight above the target (survey of 2026-11-25), except for
those which are too expensive, not needed or without template, see NOT_COVERED.

The target weights were revised with the ee and mumu results of 2026-11-25 (cutflow_{ee,mumu}HHbbbb_e{LpR,RpL}): for a given
total number of events, the MC-statistics uncertainty of the background is smallest if the weight of each sample goes as
1/sqrt(selection efficiency). Samples passing the MVA cuts often (eexyyx, llxyyx) thus get a smaller, those passing rarely
(sze_sl0 LL/RR) a larger weight than 0.1. zz_l0 and sze_l0 (llll) are not needed: all of their selected events have < 20
PFOs, npfos >= 20 keeps all HHbbbb and 98% of the llHH events passing the MVA cuts.

Two tags, 550-4f-suppl-fast-perf and 550-6f-suppl-fast-perf, each with its own steering file:

    law run WhizardEventGeneration --tag=550-6f-suppl-fast-perf

requires (and runs) WhizardIntegration, once per process and helicity. The 4f processes are integrated (about 30 min each).
The 6f integrations are imported from the existing production (PRODUCTION_GRIDS, 29 directories E550.P6f_<process>.<eX>.<pY>
with the *.vg2/*.phs files, packed by scripts/pack_6f_grids.sh): WhizardIntegration only builds the process library and checks
that Whizard accepts the grids unchanged. The new 6f events thus have the same integration and cross-section as the existing
ones. Integrating them instead (remove import_grids) takes up to a day of CPU time each, e.g. for 60 h (20 x 3 h):

    law run WhizardIntegration --tag=550-6f-suppl-fast-perf --runtime-multiplier=20

    python -m zhh.workflows.e550_suppl    # print the generation plan

Placeholders of the templates beyond those of hep_workflows: $PROCESS_NUM_ID, used as LCIO run number. It is the ID of the
existing production + RUN_ID_OFFSET, such that (run, event), the key of the cutflow's hash split, differs from the
existing events; the event numbers continue over the iterations (event_index_offset). The seeds of the event generation are
set by hep_workflows (unique per process, helicity and iteration; the samples generated so far keep theirs, see
SEED_OFFSETS_FILE). Whizard runs with the version of the existing production (WHIZARD_SETUP).

Important environment variables:
- E550_SUPPL_REGENERATE if defined and 1, will redo the 4f and 6f supplemental MC production
    defaults to 0 (re-use files from $ILC_PROD_PATH)

    
"""

from collections.abc import Callable
from dataclasses import dataclass
from math import ceil
from os import environ
from glob import glob
import json, os.path as osp

from hep_workflows import AnalysisConfiguration, configurations
from hep_workflows.framework import EVENT_SIM_ENUM, RECO_ANA_RUNMODES
from hep_workflows.utils.types import WhizardOption, SGVOptions

from workflows.analysis.configs.conf_550_fast_base import marlin_task_kwargs

# for generating the events, REGENERATE was set to True
# however after generation, all Whizard samples were placed via dirac-dms-add-file at
# 4f: /ilc/prod/ilc/mc-2025/generated/550-TDR_ws/4f/supplemental
# 6f: /ilc/prod/ilc/mc-2025/generated/550-TDR_ws/6f/supplemental
# with REGENERATE set to False
# that's the default; may be overwritten with env variable E550_SUPPL_REGENERATE
REGENERATE = environ.get('E550_SUPPL_REGENERATE', '0') == '1'

TEMPLATE_DIR = '$REPO_ROOT/workflows/resources/whizard_template'
SINDARIN_FILES = {
    '4f': 'whizard.base550_4f.sin',
    '6f': 'whizard.base550_6f.sin'
}

# offsets of the event generation seeds of the samples generated before hep_workflows derived them from the integration
# name (migration of 2026-11-27): keeps their seeds when the steering files are written again, and those of further
# iterations distinct from them (hep_workflows WhizardSteeringFileConstructor.generation_seed_offsets)
SEED_OFFSETS_FILE = osp.join(osp.dirname(osp.abspath(__file__)), 'e550_suppl_seed_offsets.json')
with open(SEED_OFFSETS_FILE) as f:
    SEED_OFFSETS:dict[str, int] = json.load(f)

# fraction of events in the test split of the cutflow (SplitDatasets fractions: [0.5])
TEST_SPLIT_FRACTION = 0.5
LUMINOSITY_INV_FB = 2000.

# (e- polarisation, e+ polarisation)
POLARIZATION_SCHEMES = {
    'eLpR': (-0.8, +0.3),
    'eRpL': (+0.8, -0.3),
}

# llyyyy takes about 1 s per event (single core), jobs should stay below the default runtime of 3 h
EVENTS_PER_ITERATION = {
    '4f': 100_000,
    '6f': 5_000
}

RUN_ID_OFFSET = 10_000_000

# output indices which are not generated, {(process_name, helicity): {OUTPUT_INDEX: reason}}. The sample keeps its number of
# files (n_iterations): its indices continue after the last one instead, i.e. with new seeds (see
# SupplementSample.output_index_ranges). The seeds of the 4f production are clock-based, and Whizard reduces seeds mod 2^15,
# so one of ours can coincide with one of them and reproduce the production's events (about 3 such pairs expected among all
# 4f files). Found by the duplicate check of 2026-11-30 (/data/dust/user/bliewert/zhh/duplicate_check, check_hard.py),
# which every new file has to pass. Removing an entry generates the excluded file again
EXCLUDED_OUTPUT_INDICES:dict[tuple[str, str], dict[int, str]] = {
    ('zz_sl0', 'LR'): {12: 'seed 24584 reproduces production I501014.8 (.a8): events 0-19400 identical, the hard process of '
                           '40,401 of the 100,000 events (2026-11-30)'},
}

# naming of the output files as in the existing production (E550-TDR_ws.P6f_eexyyx.Gwhizard-3_1_5.eL.pL.I410022.0.slcio;
# the 4f files carry a description after OUTPUT_INDEX, e.g. .ZZ.semileptonic.eL_pR.a0, which is left out). The I<ID>
# (= LCIO run number and ProcessID) is that of the production + RUN_ID_OFFSET, so the names differ from the existing ones
OUTPUT_NAME = 'E{COM_ENERGY}-TDR_ws.P{SAMPLE_NAME}.Gwhizard-{WHIZARD_VERSION_TAG}.{POLARIZATION_KEY}.I{PROCESS_NUM_ID}.{OUTPUT_INDEX}'

POL_KEYS = {
    'LR': 'eL.pR',
    'RL': 'eR.pL',
    'LL': 'eL.pL',
    'RR': 'eR.pR'
}

# Whizard processes in hep_workflows can run in a clean environment using the whizard_setup propery
KEY4HEP_SETUP = 'source /cvmfs/sw.hsf.org/key4hep/setup.sh -r {}'
WHIZARD_SETUP = {
    '4f': KEY4HEP_SETUP.format('2024-10-03'), # includes Whizard 3.1.4, was used for 4f
    '6f': KEY4HEP_SETUP.format('2026-04-08')  # includes Whizard 3.1.5, was used for 6f
}

# integration of the existing production to use instead of integrating (WhizardOption.import_grids); not available for 4f
PRODUCTION_GRIDS = {
    '6f': '/data/dust/user/bliewert/whizard/6f_files/E550.{PROCESS_NAME}.{POLARIZATION_KEY}'
}

SGV_OPTIONS = {
    'analysis_steering.CALO_TREATMENT': 'PERF',
    'analysis_steering.FULL_TRUTHLINK': True,
}

# verbatim from the sindarins of the existing production. The Whizard process name becomes the LCIO processName, by which
# FinalStateRecorder finds the process ID (for 6f, only the names with P6f_ map to the inclusive processes)
PROCESS_DEFINITIONS = {
    'zz_h0': '''process zz_h0    =   e1,E1 => (up_type_q,up_type_q,up_type_q,up_type_q) +
                              (down_type_q,down_type_q,down_type_q,down_type_q) +
                              (uq,uq,not_dq,not_dq) +
                              ( cq,cq,not_sq,not_sq)     { $omega_flags =  "-model:constant_width" }''',
    'zz_sl0': '''process zz_sl0 =     e1,E1 => (taus,taus,down_type_q,down_type_q) +
                              (mus,mus,down_type_q,down_type_q) +
                              (up_type_q,up_type_q,taus,taus) +
                              (up_type_q,up_type_q,mus,mus)  { $omega_flags =  "-model:constant_width" }''',
    'zznu_sl0': '''process zznu_sl0 =     e1,E1 => (not_nu_e,not_nu_e,up_type_q,up_type_q) +
                              (not_nu_e,not_nu_e,down_type_q,down_type_q) { $omega_flags =  "-model:constant_width" }''',
    'sze_sl0': '''process sze_sl0 =    e1,E1 => (electrons,electrons,down_type_q,down_type_q) +
                              (up_type_q,up_type_q,electrons,electrons)   { $omega_flags =  "-model:constant_width" }''',
    'sznu_sl0': '''process sznu_sl0 =   e1,E1 => (nu_es,nu_es,up_type_q,up_type_q) +
                              (nu_es,nu_es,down_type_q,down_type_q)  { $omega_flags =  "-model:constant_width" }''',
    'P6f_eexyyx': '''process P6f_eexyyx = e1, E1 => e1, E1, x, Y, y, X           { $omega_flags =  "-model:constant_width" }''',
    'P6f_eeyyyy': '''process P6f_eeyyyy = e1, E1 => e1, E1, y, Y, y, Y           { $omega_flags =  "-model:constant_width" }''',
    'P6f_llxyyx': '''process P6f_llxyyx = e1, E1 => e2+e3, E2+E3, x, Y, y, X     { $omega_flags =  "-model:constant_width" }''',
    'P6f_llyyyy': '''process P6f_llyyyy = e1, E1 => e2+e3, E2+E3, y, Y, y, Y     { $omega_flags =  "-model:constant_width" }''',
    'P6f_vvyyyy': '''process P6f_vvyyyy = e1, E1 => n, N, y, Y, y, Y             { $omega_flags =  "-model:constant_width" }''',
    'P6f_yycyyc': '''process P6f_yycyyc = e1, E1 => y, Y, c, Y, y, C     { $omega_flags =  "-model:constant_width" }''',
    'P6f_yycyyu': '''process P6f_yycyyu = e1, E1 => y, Y, c, Y, y, U     { $omega_flags =  "-model:constant_width" }''',
    'P6f_yyuyyc': '''process P6f_yyuyyc = e1, E1 => y, Y, u, Y, y, C     { $omega_flags =  "-model:constant_width" }''',
    'P6f_yyuyyu': '''process P6f_yyuyyu = e1, E1 => y, Y, u, Y, y, U     { $omega_flags =  "-model:constant_width" }''',
    'P6f_yyveyx': '''process P6f_yyveyx = e1, E1 => y, Y, n1, E1, y, X           { $omega_flags =  "-model:constant_width" }''',
    'P6f_yyvlyx': '''process P6f_yyvlyx = e1, E1 => y, Y, n2+n3, E2+E3, y, X     { $omega_flags =  "-model:constant_width" }''',
    'P6f_yyxyev': '''process P6f_yyxyev = e1, E1 => y, Y, x, Y, e1, N1           { $omega_flags =  "-model:constant_width" }''',
    'P6f_yyxylv': '''process P6f_yyxylv = e1, E1 => y, Y, x, Y, e2+e3, N2+N3     { $omega_flags =  "-model:constant_width" }''',
    'P6f_yyyyyy': '''process P6f_yyyyyy = e1, E1 => y, Y, y, Y, y, Y     { $omega_flags =  "-model:constant_width" }''',
}

# not generated: (sample, reason)
NOT_COVERED = [
    ('ww_sl0 LR', '+155M events'), ('sw_sl0 LR', '+142M events'),
    ('sze_l0, zz_l0', 'not needed: removed by npfos >= 20 in the preselection'),
    ('ttz/tth LR', '8f, no template'),
]


def helicity_fraction(helicity:str, pol_em:float, pol_ep:float)->float:
    """Fraction of the luminosity in the helicity combination LR, RL, LL or RR (e- first) for the given beam
    polarisations"""
    e_m = {'L': (1 - pol_em)/2, 'R': (1 + pol_em)/2}
    e_p = {'L': (1 - pol_ep)/2, 'R': (1 + pol_ep)/2}

    return e_m[helicity[0]] * e_p[helicity[1]]


@dataclass(frozen=True)
class SupplementSample:
    n_fermions: str         # 4f or 6f, selects the Whizard template
    process_name: str       # Whizard process name = LCIO processName
    helicity: str           # LR, RL, LL or RR
    production_id: int      # process ID of the existing production
    cross_section_fb: float # of the existing production
    n_existing: int         # events in the existing production
    channel: str            # channel (mm, ee, vv, qq) in which n_train was counted
    n_train: int            # events of the existing production in the training half after the preselection of channel
    target_weight: float = 0.1
    min_events: int = 0

    @property
    def pol_key(self)->str:
        return POL_KEYS[self.helicity]

    @property
    def sample_name(self)->str:
        """Process part of the file names, as in the existing production: 6f_yycyyc for P6f_yycyyc, 4f_zz_sl for zz_sl0
        (the 4f process names end with 0, the file names not)"""
        if self.process_name.startswith('P6f_'):
            return self.process_name[1:]

        assert self.process_name.endswith('0'), f'4f process name <{self.process_name}> does not end with 0'
        return f'{self.n_fermions}_{self.process_name[:-1]}'

    @property
    def events_per_iteration(self)->int:
        return EVENTS_PER_ITERATION[self.n_fermions]

    def test_weight(self, n_events:int)->float:
        """Largest weight per test event in any of the polarisation schemes"""
        return max(self.cross_section_fb * LUMINOSITY_INV_FB * helicity_fraction(self.helicity, *pol) / n_events / TEST_SPLIT_FRACTION
                   for pol in POLARIZATION_SCHEMES.values())

    @property
    def n_required(self)->int:
        return max(ceil(self.test_weight(1) / self.target_weight), self.min_events)

    @property
    def n_iterations(self)->int:
        return ceil(max(0, self.n_required - self.n_existing) / self.events_per_iteration)

    @property
    def n_new(self)->int:
        return self.n_iterations * self.events_per_iteration

    @property
    def excluded_output_indices(self)->dict[int, str]:
        return EXCLUDED_OUTPUT_INDICES.get((self.process_name, self.helicity), {})

    @property
    def output_index_ranges(self)->list[tuple[int, int]]:
        """(first OUTPUT_INDEX, number of indices) of the contiguous ranges of the n_iterations indices generated: the first
        n_iterations indices which are not excluded (EXCLUDED_OUTPUT_INDICES)"""
        ranges:list[tuple[int, int]] = []
        index = n = 0
        while n < self.n_iterations:
            if index not in self.excluded_output_indices:
                if ranges and sum(ranges[-1]) == index:
                    ranges[-1] = (ranges[-1][0], ranges[-1][1] + 1)
                else:
                    ranges.append((index, 1))
                n += 1
            index += 1

        return ranges


SAMPLES:list[SupplementSample] = [
    SupplementSample('4f', 'zz_h0', 'LR', 501002, 601.2836, 3_100_775, 'qq', 25100),
    SupplementSample('4f', 'zz_h0', 'RL', 501004, 239.4378, 1_200_300, 'qq', 8156),
    SupplementSample('4f', 'zz_sl0', 'LR', 501014, 285.8479, 1_500_225, 'mm', 17066, target_weight=0.05),
    SupplementSample('4f', 'zz_sl0', 'RL', 501016, 150.7089, 800_120, 'mm', 6338, target_weight=0.05),
    SupplementSample('4f', 'zznu_sl0', 'LR', 501018, 251.2477, 1_300_195, 'vv', 3834),
    SupplementSample('4f', 'zznu_sl0', 'RL', 501020, 103.7464, 600_090, 'vv', 1307),
    SupplementSample('4f', 'sze_sl0', 'LL', 501041, 1856.463, 1_900_266, 'ee', 2444, target_weight=0.25),
    SupplementSample('4f', 'sze_sl0', 'LR', 501042, 2047.276, 10_201_428, 'ee', 26235),
    SupplementSample('4f', 'sze_sl0', 'RR', 501043, 1855.973, 1_900_266, 'ee', 2446, target_weight=0.25),
    SupplementSample('4f', 'sze_sl0', 'RL', 501044, 1797.044, 9_001_260, 'ee', 12794),
    SupplementSample('4f', 'sznu_sl0', 'LR', 501050, 1094.394, 5_500_770, 'vv', 5828),
    SupplementSample('4f', 'sznu_sl0', 'RL', 501052, 51.90467, 300_042, 'vv', 690),
    SupplementSample('6f', 'P6f_eexyyx', 'LL', 410022, 4.469119, 22_338, 'ee', 2177, target_weight=0.03),
    SupplementSample('6f', 'P6f_eexyyx', 'LR', 410023, 14.33344, 71_659, 'ee', 10744, target_weight=0.03),
    SupplementSample('6f', 'P6f_eexyyx', 'RL', 410024, 1.826887, 19_992, 'ee', 1212, target_weight=0.03),
    SupplementSample('6f', 'P6f_eexyyx', 'RR', 410025, 4.447361, 22_229, 'ee', 2132, target_weight=0.03),
    SupplementSample('6f', 'P6f_eeyyyy', 'LR', 410031, 0.1098721, 19_992, 'ee', 6474, min_events=520_000),
    SupplementSample('6f', 'P6f_eeyyyy', 'RL', 410032, 0.03767751, 19_992, 'ee', 5930, min_events=520_000),
    SupplementSample('6f', 'P6f_llxyyx', 'LR', 410010, 7.109891, 35_541, 'mm', 6128, target_weight=0.03),
    SupplementSample('6f', 'P6f_llyyyy', 'LR', 410018, 0.2021974, 19_992, 'mm', 3327, min_events=520_000),
    SupplementSample('6f', 'P6f_llyyyy', 'RL', 410019, 0.06647858, 19_992, 'mm', 3068, min_events=520_000),
    SupplementSample('6f', 'P6f_vvyyyy', 'LR', 410020, 1.00222, 19_992, 'vv', 3797, min_events=520_000),
    SupplementSample('6f', 'P6f_vvyyyy', 'RL', 410021, 0.1023693, 19_992, 'vv', 3702, min_events=520_000),
    SupplementSample('6f', 'P6f_yycyyc', 'LR', 410206, 139.5719, 694_772, 'qq', 14999),
    SupplementSample('6f', 'P6f_yycyyc', 'RL', 410207, 54.01998, 281_385, 'qq', 5941),
    SupplementSample('6f', 'P6f_yycyyu', 'LR', 410208, 142.1649, 835_008, 'qq', 8193),
    SupplementSample('6f', 'P6f_yycyyu', 'RL', 410209, 52.39052, 362_152, 'qq', 3228),
    SupplementSample('6f', 'P6f_yyuyyc', 'LR', 410210, 141.0705, 846_687, 'qq', 8613),
    SupplementSample('6f', 'P6f_yyuyyc', 'RL', 410211, 52.92137, 264_687, 'qq', 1775),
    SupplementSample('6f', 'P6f_yyuyyu', 'LR', 410212, 143.8737, 312_359, 'qq', 1098),
    SupplementSample('6f', 'P6f_yyuyyu', 'RL', 410213, 53.88908, 193_768, 'qq', 695),
    SupplementSample('6f', 'P6f_yyveyx', 'LR', 410039, 99.04645, 417_581, 'ee', 161),
    SupplementSample('6f', 'P6f_yyveyx', 'RL', 410040, 36.7082, 159_984, 'ee', 63),
    SupplementSample('6f', 'P6f_yyvlyx', 'LR', 410004, 196.4627, 583_576, 'vv', 82657),
    SupplementSample('6f', 'P6f_yyvlyx', 'RL', 410005, 73.77868, 368_997, 'vv', 47729),
    SupplementSample('6f', 'P6f_yyxyev', 'LR', 410035, 99.37132, 402_123, 'ee', 173),
    SupplementSample('6f', 'P6f_yyxyev', 'RL', 410036, 36.91077, 184_594, 'ee', 75),
    SupplementSample('6f', 'P6f_yyxylv', 'LR', 410002, 195.9689, 564_935, 'vv', 79014),
    SupplementSample('6f', 'P6f_yyxylv', 'RL', 410003, 73.47847, 367_512, 'vv', 46339),
    SupplementSample('6f', 'P6f_yyyyyy', 'LR', 410204, 0.2696, 20_000, 'qq', 1595, min_events=520_000),
    SupplementSample('6f', 'P6f_yyyyyy', 'RL', 410205, 0.07308714, 20_000, 'qq', 2099, min_events=520_000),
]


def whizard_options(n_fermions:str)->list[WhizardOption]:
    """One WhizardOption per sample and contiguous range of its output indices (one range unless some are excluded, see
    EXCLUDED_OUTPUT_INDICES): the runs, thus the branches of WhizardEventGeneration, stay ordered by sample and OUTPUT_INDEX"""
    return [{
        'process_name': sample.process_name,
        'process_definition': PROCESS_DEFINITIONS[sample.process_name],
        'sindarin_file': SINDARIN_FILES[n_fermions],
        'iters_per_polarization': {sample.pol_key: n_indices},
        'first_output_index': first_index,
        'nevents': sample.events_per_iteration,
        'kwargs': {'PROCESS_NUM_ID': RUN_ID_OFFSET + sample.production_id, 'SAMPLE_NAME': sample.sample_name},
        'output_name': OUTPUT_NAME,
        **({'import_grids': PRODUCTION_GRIDS[n_fermions]} if n_fermions in PRODUCTION_GRIDS else {}),
    } for sample in SAMPLES if sample.n_fermions == n_fermions and sample.n_iterations > 0
      for first_index, n_indices in sample.output_index_ranges]

def generator_files(n_fermions:str):
    """ Path to generator files after validation and having moved them to DESY-SRM. Used if REGENERATE=False
    """
    
    if n_fermions in ['4f', '6f']:
        return list(sorted(glob(osp.expandvars(f'$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/{"4f" if n_fermions == "4f" else "f6"}/supplemental/*.slcio'))))
    else:
        raise Exception(f'n_fermions={n_fermions} not supported')

def _sgv_inputs(self, fast_sim_task) -> tuple[list[str], list[SGVOptions]]:
    from hep_workflows.tasks_sim import FastSimSGV
    assert isinstance(fast_sim_task, FastSimSGV)

    source = self.generator_files
    input_files = source(fast_sim_task) if isinstance(source, Callable) else source
    assert input_files, (f'no generator files found for {self.tag}')
    
    input_options:list[SGVOptions] = [{
        'global_steering.MAXEV': 999999,
        'global_generation_steering.CMS_ENE': 550,
        'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
        'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
        **SGV_OPTIONS
    }] * len(input_files)

    return input_files, input_options


class _E550SupplBaseConfig(AnalysisConfiguration):
    """Same simulation, reconstruction and analysis settings as Config_550_base of the fast-perf production
    (workflows/analysis/configs/conf_550_fast_base.py, conf_550_fast_perf.py)"""

    n_fermions:str # either 4f or 6f
    sqrt_s = 550
    whizard_template_dir = TEMPLATE_DIR

    simulation = EVENT_SIM_ENUM.FAST_SGV
    high_level_reco = RECO_ANA_RUNMODES.MARLIN
    analysis = RECO_ANA_RUNMODES.MARLIN

    sgv_steering_file_src = '$SGV_DIR/tests/sgv.steer'
    sgv_inputs = _sgv_inputs

    globals = {}
    constants = {
        'CMSEnergy': 550,
        'errorflowconfusion': 'False',
        'ZHH_REPO_ROOT': environ['REPO_ROOT'],
        'ILDConfigDir': environ['ILD_CONFIG_DIR']
    }

    task_kwargs = {
        'RecoAnaBaseJob': marlin_task_kwargs(),
        'WhizardSteeringFileConstructor': {'generation_seed_offsets': SEED_OFFSETS},
    }

    # find generator files on DESY-SRM/pnfs if REGENERATE is False, else use produced Whizard files 
    @property
    def generator_files(self):
        return generator_files(self.n_fermions) if not REGENERATE else super().generator_files

class E550Suppl4fFastPerfConfig(_E550SupplBaseConfig):
    tag = '550-4f-suppl-fast-perf'
    n_fermions = '4f'

    task_kwargs = {
        **_E550SupplBaseConfig.task_kwargs,
        'WhizardEnvironment': {'whizard_setup': WHIZARD_SETUP['4f']},
    }

    # disables WhizardEventGeneration if REGENERATE is None
    whizard_options = whizard_options('4f') if REGENERATE else None
    

# memory of the 6f event generation (5000 events per job, single-process Whizard; peaks of the batch jobs of 2026-11-26):
# eeyyyy/llyyyy 2.6-3.5 GB, eexyyx 9.5 GB, llxyyx 11.9 GB, yyveyx 14.3 GB, vvyyyy 19.4 GB (from the start of the
# simulation on, with or without ?resonance_history); the 4-quark processes 6.7 GB for ~40 min, then constant
# (yycyyc 33.4 GB, 119 jobs, independent of the events written; yycyyu up to 31.7 GB). 2026-11-27 (exact RSS,
# ResidentSetSize_RAW): yyyyyy 13.8 GB and 1.4-2.0 h (5 test jobs at 48 GB, despite the largest process library: 229 MB,
# yycyyc 182 MB), yyvlyx up to 17.8 GB. HTCondor at DESY holds jobs above 1.2 x the request.
# runtime (5000 events): yycyyc 21 min start-up + 33 evt/min = 2.9 h, yyveyx 1.1 h, eexyyx 1.4 h median, more than 3 h
# on slow nodes, eeyyyy/llyyyy/llxyyx 0.6-1.2 h; the nodes differ by up to a factor 2. Default at DESY: 3 h.
# 2026-11-28, 500 yycyyc jobs at once (40 GB): 4.1-5.7 h (mean 5.0 h) for the 253 that finished within 6 h, the others
# were held at 6 h with 75-90 % of the events written, i.e. up to ~8 h -> 12 h for the 4-quark processes.
# 2026-11-29: at 12 h all of them complete except yyuyyu eR.pL (161 of 214 jobs held at 12 h with 50-100 %, mean 81 %, of
# the events written, i.e. 13-20 h) -> 24 h for yyuyyu (the resources are per process, not per polarization).
# law requests one memory and runtime for all jobs of a workflow: the maximum of those of the processes of its branches
# (MEMORY_6F_MB / RUNTIME_6F_H, or the larger values of HIGH_MEMORY_6F). The high-memory processes are thus submitted as
# separate workflows restricted to their branches (see branch_ranges), e.g.
#
#     law run WhizardEventGeneration --tag=550-6f-suppl-fast-perf --branches 1012:3907
#
# an unrestricted workflow requests the maximum of all
MEMORY_6F_MB = 20480
RUNTIME_6F_H = 4.
# process: (memory in MB, runtime in h)
HIGH_MEMORY_6F = {
    **{process: (40960, 12.) for process in ('P6f_yycyyc', 'P6f_yycyyu', 'P6f_yyuyyc')},
    'P6f_yyuyyu': (40960, 24.),
}


def _selected_branches(task)->set[int]:
    """Branches selected by --branches of a workflow (law MultiRangeParameter: values or (start, end) ranges)"""
    selected = set()
    for r in getattr(task, 'branches', ()) or ():
        r = tuple(r) if isinstance(r, (tuple, list)) else (r,)
        selected |= {r[0]} if len(r) == 1 else set(range(r[0], r[1]))

    return selected


def _event_generation_kwargs_6f(task)->dict:
    from hep_workflows.tasks_generator import generation_basenames
    names = generation_basenames(task.manifest())
    processes = {names[b].split('.')[1] for b in (_selected_branches(task) or range(len(names)))}
    resources = [HIGH_MEMORY_6F.get(process, (MEMORY_6F_MB, RUNTIME_6F_H)) for process in processes]

    return {'request_memory_mb': max(m for m, _ in resources), 'request_runtime_h': max(t for _, t in resources)}


def branch_ranges(manifest:dict)->dict[str, tuple[int, int]]:
    """{process: (first branch, last branch + 1)} of WhizardEventGeneration, for --branches"""
    from hep_workflows.tasks_generator import generation_basenames
    ranges:dict[str, tuple[int, int]] = {}
    for branch, name in enumerate(generation_basenames(manifest)):
        process = name.split('.')[1]
        ranges[process] = (ranges.get(process, (branch, branch))[0], branch + 1)

    return ranges


class E550Suppl6fFastPerfConfig(_E550SupplBaseConfig):
    tag = '550-6f-suppl-fast-perf'
    n_fermions = '6f'

    # memory and runtime of the event generation: see MEMORY_6F_MB. The integration (import of the production grids, process
    # library) stays below 5 GB
    task_kwargs = {
        **_E550SupplBaseConfig.task_kwargs,
        'WhizardEnvironment': {'whizard_setup': WHIZARD_SETUP['6f']},
        'WhizardBaseTask': {'request_memory_mb': 5000},
        'WhizardEventGeneration': _event_generation_kwargs_6f,
    }

    # disables WhizardEventGeneration if REGENERATE is None
    whizard_options = whizard_options('6f') if REGENERATE else None

# when run as a script, the module is also imported as zhh.workflows.e550_suppl by the hep_workflows plugin
# (zhh/workflows/plugin.py), which already registers the tags
if __name__ != '__main__':
    configurations.add(E550Suppl4fFastPerfConfig())
    configurations.add(E550Suppl6fFastPerfConfig())


def plan()->str:
    lines = []
    for cfg in ('4f', '6f'):
        rows = [s for s in SAMPLES if s.n_fermions == cfg]
        lines += [f'550-{cfg}-suppl-fast-perf ({EVENTS_PER_ITERATION[cfg]} events per job)',
                  f'{"process":12s} {"pol":6s} {"existing":>11s} {"w_test":>7s} {"target":>6s} {"new":>11s} {"jobs":>5s} {"w_after":>7s} {"train now":>13s} {"after":>9s}']
        for s in rows:
            n_after = s.n_existing + s.n_new
            lines.append(f'{s.process_name:12s} {s.pol_key:6s} {s.n_existing:11,d} {s.test_weight(s.n_existing):7.3f} {s.target_weight:6.2f} {s.n_new:11,d} '
                         f'{s.n_iterations:5d} {s.test_weight(n_after):7.3f} {s.channel:>3s} {s.n_train:9,d} {round(s.n_train*n_after/s.n_existing):9,d}')
        lines += [f'{"total":12s} {"":6s} {"":11s} {"":7s} {"":6s} {sum(s.n_new for s in rows):11,d} {sum(s.n_iterations for s in rows):5d}', '']
    lines += ['not covered: ' + '; '.join(f'{name} ({reason})' for name, reason in NOT_COVERED)]
    lines += [f'excluded output index {s.process_name} {s.pol_key} {index} (generated instead: '
              f'{", ".join(f"{a}-{a + n - 1}" for a, n in s.output_index_ranges)}): {reason}'
              for s in SAMPLES for index, reason in s.excluded_output_indices.items()]

    return '\n'.join(lines)


if __name__ == '__main__':
    print(plan())
