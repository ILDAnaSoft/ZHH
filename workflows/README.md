# ZHH workflows

The event generation, simulation, reconstruction and analysis jobs are run with [hep_workflows](https://github.com/nVentis/hep-workflows), which is built on [law](https://github.com/riga/law). Its README documents the tasks, the `AnalysisConfiguration`s that define them, the index and chunk files and how to run, monitor and reset tasks. This directory only contains the configurations and tasks of the ZHH analysis.

## Usage

```shell
source workflows/setup.sh   # after setting up the repository, see the main README
cd workflows
law index --verbose          # the first time, and whenever tasks are added
law run AnalysisFinal --tag=550-llhh-fast-perf --poll-interval=120sec
```

The configurations are registered by `zhh/workflows/plugin.py` whenever `hep_workflows` is imported (with `REPO_ROOT` set). Run law inside `screen`/`tmux`, so that jobs keep being resubmitted when the terminal closes.

## Configurations

Tags are named `<sqrt(s)>-<samples>-<variant>`.

### 550 GeV production samples (`analysis/configs/conf_550_fast_*.py`)

`define_configs_550_fast` in `conf_550_fast_base.py` defines one tag per sample group and variant.

| Samples | Input |
|---|---|
| `llhh`, `qqhh`, `vvhh` | HH signal of `mc-2020/generated/550-Test/hh` (e1e1/e2e2/e3e3, qqhh + qqqqh, n1n1 + n23n23) |
| `4f` | all 4f samples of `mc-2025/generated/550-TDR_ws/4f/Nov2025` |
| `4fsl`, `4flh` | semileptonic resp. fully leptonic and hadronic processes of the `4f` tag (its simulation is reused) |
| `6q`, `2l4q` | 6f samples with six quarks resp. two leptons and four quarks |
| `2f`, `2l` | all 2f resp. 2f leptonic samples |
| `tthz` | 8f samples |

| Variant | Simulation / reconstruction |
|---|---|
| `fast-perf` | SGV with perfect calorimeter treatment (`PERF`) |
| `fast-perf-v2` | as `fast-perf`, reconstruction with `scripts/prod_reco_run_v2.xml` |
| `fast-perfsmbc` | as `fast-perf`, SGV with BeamCal and primary vertex smearing |
| `fast-pfl` | SGV with parametrized particle flow (`PFL`) |

### Additional samples generated with Whizard (`zhh/workflows`)

- `550-4f-suppl-fast-perf`, `550-6f-suppl-fast-perf` (`e550_suppl.py`): more events for the 4f/6f backgrounds which limit the MC statistics of the HH→bbbb analyses, generated with the process definitions, settings and Whizard versions of the production. See the module docstring.
- `550-vvhh-kl<κλ>-fast-perf` (`e550_hh_sm_ac.py`): ννHH with κλ = −5, −2, 0, 0.5, 1, 1.5, 4, 7 (`SM_ac_CKM`, eL.pR and eR.pL, 10×100k events each), for the κλ dependence of the cross section and kinematics.

The sindarin templates are in `resources/whizard_template`.

### Other (`analysis/configurations.py`)

- `550-llbb-fast-perf`, `550-bbbb-fast-perf`, `500-zh-tau-fast-perf`, `500-zh10-tau-fast-perf`: small Whizard samples (examples of Whizard before SGV)
- `550-m125-fast-perf`: e+e- → f f S with a 125 GeV scalar (private production, J. Tian)
- `550-n1n1hhnores-fast-perf`: ν_e ν_e HH without resonance history
- `250-ftag-fast-perf`: 250 GeV Z Z → 4q samples to compare flavour tagging (`scripts/dev_flavortag_compare.xml`)

## ZHH tasks (`analysis/`)

- `AnalysisCombine`: converts the TTree branches a cutflow steering file needs from the AnalysisFinal ROOT files to HDF5, one HTCondor job per chunk of files. Run it from the cutflow directory: `law run AnalysisCombine --steer $REPO_ROOT/config/mmHHbbbb.yaml`.
