from hep_workflows import AnalysisConfiguration, configurations 
from hep_workflows.framework import EVENT_SIM_ENUM, RECO_ANA_RUNMODES
from hep_workflows.utils import ProcessIndex

from typing import TYPE_CHECKING
from os import environ, path as osp
import numpy as np
from zhh.util.glob_exp import glob_exp  # not from zhh: hep_workflows loads these configs while zhh may be partially imported

if TYPE_CHECKING:
    from hep_workflows import RawIndex, AbstractIndex

def marlin_task_kwargs(reco_steering_file:str='$REPO_ROOT/scripts/prod_reco_run.xml',
                       analysis_steering_file:str='$REPO_ROOT/scripts/prod_analysis_run.xml'):
    
    def marlin_task_kwargs_factory(task):
        """Used to set task parameters by overwriting properties of the
        RecoAnaBaseJob task class. All Reco* and Analysis* tasks inherit
        from this.

        Args:
            task (_type_): _description_

        Returns:
            _type_: _description_
        """

        is_reco = task.__class__.__name__.lower().startswith('reco')

        return {
            # 'debug_n_files_to_process': 0,
            # 'n_events_max': 0, # process all events
            'check_output_root_ttrees': None if is_reco else  [
                ('zhh_AIDA.root', 'EventObservablesLL'),
                ('zhh_AIDA.root', 'EventObservablesVV'),
                ('zhh_AIDA.root', 'FinalStates'),
                ('zhh_AIDA.root', 'KinFitLL_ZHH'),
                ('zhh_AIDA.root', 'KinFitLL_ZZH'),
                ('zhh_AIDA.root', 'KinFitVV_ZHH'),
                ('zhh_AIDA.root', 'KinFitVV_ZZH'),
            ],
            'check_output_files_exist': ['zhh_reco_FinalStateMeta.json'] if is_reco else [],
            'check_output_lcio_files': ['zhh_reco.slcio'] if is_reco else None,
            'output_file': 'zhh_reco.slcio' if is_reco else 'zhh_AIDA.root',

            'steering_file': osp.expandvars(reco_steering_file) if is_reco else osp.expandvars(analysis_steering_file)
        }
    
    return marlin_task_kwargs_factory

def define_configs_550_fast(suffix:str, sgv_options:dict,
                            sgv_executable_cfg:str='$SGV_DIR/tests/usesgvlcio.exe',
                            sgv_steering_file_src_cfg:str='$SGV_DIR/tests/sgv.steer',
                            reco_steering_file:str='$REPO_ROOT/scripts/prod_reco_run.xml',
                            analysis_steering_file:str='$REPO_ROOT/scripts/prod_analysis_run.xml'):

    class Config_550_base(AnalysisConfiguration):
        sqrt_s = 550

        simulation = EVENT_SIM_ENUM.FAST_SGV
        high_level_reco = RECO_ANA_RUNMODES.MARLIN
        analysis = RECO_ANA_RUNMODES.MARLIN

        globals = {  }
        constants = {
            'CMSEnergy': 550,
            'errorflowconfusion': 'False',
            'ZHH_REPO_ROOT': environ['REPO_ROOT'],
            'ILDConfigDir': environ['ILD_CONFIG_DIR']
        }

        sgv_executable = sgv_executable_cfg
        sgv_steering_file_src = sgv_steering_file_src_cfg

        task_kwargs = {
            'RecoAnaBaseJob': marlin_task_kwargs(reco_steering_file, analysis_steering_file) # used to overwrite properties/defaults of all Marlin tasks
        }
    
    class Config_550_llhh(Config_550_base):
        tag = f'550-llhh-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            input_files:list[str] = sum(map(glob_exp, [
                '$ILC_PROD_PATH/mc-2020/generated/550-Test/hh/*Pe1e1*.slcio',
                '$ILC_PROD_PATH/mc-2020/generated/550-Test/hh/*Pe2e2*.slcio',
                '$ILC_PROD_PATH/mc-2020/generated/550-Test/hh/*Pe3e3*.slcio'
            ]), [])
            input_files.sort()
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options

    class Config_550_qqhh(Config_550_base):
        tag = f'550-qqhh-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            input_files:list[str] = sum(map(glob_exp, [
                '$ILC_PROD_PATH/mc-2020/generated/550-Test/hh/*Pqqhh*.slcio',
                '$ILC_PROD_PATH/mc-2020/generated/550-Test/hh/*Pqqqqh*.slcio'
            ]), [])
            input_files.sort()
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options

    class Config_550_vvhh(Config_550_base):
        tag = f'550-vvhh-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            input_files:list[str] = sum(map(glob_exp, [
                '$ILC_PROD_PATH/mc-2020/generated/550-Test/hh/*Pn1n1*.slcio',
                '$ILC_PROD_PATH/mc-2020/generated/550-Test/hh/*Pn23n23*.slcio',
            ]), [])
            input_files.sort()
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options

    class Config_550_6q(Config_550_base):
        tag = f'550-6q-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            process_mask_6q = [
                'P6f_xxxxxx',
                'P6f_xxxyyx',
                'P6f_yycyyc',
                'P6f_yycyyu',
                'P6f_yyuyyc',
                'P6f_yyuyyu',
                'P6f_yyyyyy']
            
            input_files:list[str] = []
            for process_mask in process_mask_6q:
                input_files += glob_exp(f'$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/6f/*{process_mask}*.slcio')
            
            # filter out invalid files
            input_files = list(filter(lambda x: 'E550-TDR_ws.P6f_yyuyyu.Gwhizard-3_1_5.eL.pR.I410212.2.slcio' not in x, input_files))
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options

    class Config_550_4fsl(Config_550_base):
        tag = f'550-4fsl-{suffix}'
        
        custom_statistics = [
            (1., 'zz_sl0')
        ]
        
        def raw_index_requires(self, raw_index_task: 'AbstractIndex'):
            # use the output of 550-4f-{suffix} as input
            
            from hep_workflows.tasks_sim import FastSimSGV
            from hep_workflows.tasks_index import RawIndex
            
            fast_sim_dep = FastSimSGV.req(raw_index_task, tag=f'550-4f-{suffix}')
            raw_index_dep = RawIndex.req(raw_index_task, tag=f'550-4f-{suffix}') 
                        
            return [fast_sim_dep, raw_index_dep]
        
        def slcio_files(self, raw_index_task: 'AbstractIndex'):        
            raw_index_4f = raw_index_task.input()[1]        
            samples_4f = ProcessIndex.read_samples(raw_index_4f[1].path)
            
            semileptonic_processes = list(filter(lambda p: '_sl0' in p, np.unique(samples_4f['process']).tolist()))

            input_files = []
            for proc in semileptonic_processes:
                input_files += samples_4f['location'][samples_4f['process'] == proc].tolist()
                
            input_files.sort()

            return input_files

    class Config_550_4f(Config_550_base):
        tag = f'550-4f-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            input_files = glob_exp('$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/*.slcio')
            input_files = list(filter(lambda path: 'pilot.slcio' not in path and '.0.slcio' not in path, input_files))

            # files which are valid LCIO files, but cannot be processed by SGV
            invalid_files = list(map(osp.expandvars, [
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.192.singleZee.leptonic.eL_pR.a160.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.195.singleZee.leptonic.eL_pR.a160.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.121.singleZee.leptonic.eL_pR.a107.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.227.singleZee.leptonic.eL_pR.a213.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pR.I501055.6.singleZee.leptonic.eR_pR.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.125.singleZee.leptonic.eL_pR.a107.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.46.singleZee.leptonic.eL_pR.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.148.singleZee.leptonic.eL_pR.a107.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.351.singleZee.leptonic.eL_pR.a319.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.214.singleZee.leptonic.eL_pR.a213.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.184.singleZee.leptonic.eR_pL.a168.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pR.I501055.16.singleZee.leptonic.eR_pR.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.216.singleZee.leptonic.eL_pR.a213.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.273.singleZee.leptonic.eR_pL.a267.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.182.singleZee.leptonic.eL_pR.a160.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.328.singleZee.leptonic.eL_pR.a319.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.171.singleZee.leptonic.eL_pR.a160.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.351.singleZee.leptonic.eR_pL.a333.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.358.singleZee.leptonic.eL_pR.a319.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.306.singleZee.leptonic.eL_pR.a266.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pR.I501055.46.singleZee.leptonic.eR_pR.a36.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.217.singleZee.leptonic.eR_pL.a201.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.53.singleZee.leptonic.eL_pR.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.226.singleZee.leptonic.eL_pR.a213.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pL.I501053.59.singleZee.leptonic.eL_pL.a36.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.264.singleZee.leptonic.eL_pR.a213.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.154.singleZee.leptonic.eL_pR.a107.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.228.singleZee.leptonic.eR_pL.a201.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.163.singleZee.leptonic.eL_pR.a160.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.110.singleZee.leptonic.eL_pR.a107.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.338.singleZee.leptonic.eL_pR.a319.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pL.I501053.50.singleZee.leptonic.eL_pL.a36.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.278.singleZee.leptonic.eR_pL.a267.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.254.singleZee.leptonic.eR_pL.a234.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.217.singleZee.leptonic.eL_pR.a213.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.326.singleZee.leptonic.eL_pR.a319.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.28.singleZee.leptonic.eR_pL.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.223.singleZee.leptonic.eR_pL.a201.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.133.singleZee.leptonic.eL_pR.a107.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.310.singleZee.leptonic.eR_pL.a300.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.294.singleZee.leptonic.eR_pL.a267.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.96.singleZee.leptonic.eR_pL.a68.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.211.singleZee.leptonic.eR_pL.a201.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eR.pL.I501056.17.singleZee.leptonic.eR_pL.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_l.Gwhizard-3_1_4.eL.pR.I501054.280.singleZee.leptonic.eL_pR.a266.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_szeorsw_l.Gwhizard-3_1_4.eL.pR.I501066.0.singleZsingleWMix.leptonic.eL_pR.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_szeorsw_l.Gwhizard-3_1_4.eL.pR.I501066.17.singleZsingleWMix.leptonic.eL_pR.a9.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_szeorsw_l.Gwhizard-3_1_4.eL.pR.I501066.51.singleZsingleWMix.leptonic.eL_pR.a45.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_szeorsw_l.Gwhizard-3_1_4.eL.pR.I501066.20.singleZsingleWMix.leptonic.eL_pR.a18.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_szeorsw_l.Gwhizard-3_1_4.eR.pL.I501068.1.singleZsingleWMix.leptonic.eR_pL.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sw_l.Gwhizard-3_1_4.eL.pR.I501058.9.singleW.leptonic.eL_pR.a0.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sw_l.Gwhizard-3_1_4.eL.pR.I501058.72.singleW.leptonic.eL_pR.a65.slcio',
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/4f/Nov2025/E550-TDR_ws.P4f_sze_sl.Gwhizard-3_1_4.eL.pR.I501042.83.singleZee.semileptonic.eL_pR.a52.slcio']))

            input_files = list(set(input_files) - set(invalid_files))
            input_files.sort()
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options

    class Config_550_tthz(Config_550_base):
        tag = f'550-tthz-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            input_files = glob_exp('$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/8f/*.slcio')
            input_files.sort()
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options

    class Config_550_2f(Config_550_base):
        tag = f'550-2f-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            input_files = glob_exp('$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/2f/*.slcio')

            # filter out invalid files
            invalid_files = list(map(osp.expandvars, [
                '$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/2f/E550-TDR_ws.P2f_z_eeth_a.Gwhizard-3_1_4.eL.pR.I501006.1827.slcio']))

            input_files = list(set(input_files) - set(invalid_files))
            input_files.sort()
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options

    class Config_550_2l(Config_550_base):
        tag = f'550-2l-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            input_files = glob_exp('$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/2f/*P2f_z_l*.slcio')
            input_files.sort()
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options

    class Config_550_4flh(Config_550_base):
        """Configuration for all 4f fully leptonic and fully hadronic samples
        """

        tag = f'550-4flh-{suffix}'
        
        def raw_index_requires(self, raw_index_task: 'AbstractIndex'):
            # use the output of 550-4f-{suffix} as input
            
            from hep_workflows.tasks_sim import FastSimSGV
            from hep_workflows.tasks_index import RawIndex
            
            fast_sim_dep = FastSimSGV.req(raw_index_task, tag=f'550-4f-{suffix}')
            raw_index_dep = RawIndex.req(raw_index_task, tag=f'550-4f-{suffix}') 
                        
            return [fast_sim_dep, raw_index_dep]
        
        def slcio_files(self, raw_index_task: 'AbstractIndex'):
            raw_index_4f = raw_index_task.input()[1]
            samples_4f = ProcessIndex.read_samples(raw_index_4f[1].path)
            
            semileptonic_processes = list(filter(lambda p: '_h' in p or '_l' in p, np.unique(samples_4f['process']).tolist()))

            input_files = []
            for proc in semileptonic_processes:
                input_files += samples_4f['location'][samples_4f['process'] == proc].tolist()
                
            input_files.sort()

            return input_files

    class Config_550_2l4q(Config_550_base):
        tag = f'550-2l4q-{suffix}'
        
        def sgv_inputs(self, fast_sim_task):
            process_mask_2l4q = [
                '6f_xxvlyx',
                '6f_yyxyev',
                '6f_llxxxx',
                '6f_llxyyx',
                '6f_eexxxx',
                '6f_yyveyx',
                '6f_vvxxxx',
                '6f_xxxylv',
                '6f_yyvlyx',
                '6f_eeyyyy',
                '6f_vvyyyy',
                '6f_xxxyev',
                '6f_yyxylv',
                '6f_xxveyx',
                '6f_eexyyx',
                '6f_vvxyyx',
                '6f_llyyyy']
            
            input_files:list[str] = []
            for process_mask in process_mask_2l4q:
                input_files += glob_exp(f'$ILC_PROD_PATH/mc-2025/generated/550-TDR_ws/6f/*{process_mask}*.slcio')
            
            input_options = [{
                'global_steering.MAXEV': 999999,
                'global_generation_steering.CMS_ENE': 550,
                'external_read_generation_steering.GENERATOR_INPUT_TYPE': 'LCIO',
                'external_read_generation_steering.INPUT_FILENAMES': 'input.slcio',
                **sgv_options
            }] * len(input_files)
            
            return input_files, input_options
    
    configurations.add(Config_550_llhh())
    configurations.add(Config_550_vvhh())
    configurations.add(Config_550_qqhh())
    configurations.add(Config_550_6q())
    configurations.add(Config_550_4fsl())
    configurations.add(Config_550_4f())
    configurations.add(Config_550_tthz())
    configurations.add(Config_550_2f())
    configurations.add(Config_550_2l())
    configurations.add(Config_550_4flh())
    configurations.add(Config_550_2l4q())