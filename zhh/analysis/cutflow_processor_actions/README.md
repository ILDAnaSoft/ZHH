# Documentation of CutflowProcessorActions

The cutflow tool is used for statistical analysis on large-scale, ROOT-based analysis. However, on it's own, it only manages data IO (i.e. input of feature data in ROOT TTrees), event categorization and weighting. Anything beyond that must be implemented as CutflowProcessorAction. These are classes implementing desired functionalities such as plotting, MVA analysis etc.

For a documentation about the configuration of `cutflow`, see `config/README.md`.

## Base classes

Any action must implement at least `CutflowProcessorAction`. If you want to implement a custom action, make sure to import it. Only available subclasses of `CutflowProcessorAction` (or any action inheriting from it) can be used in cutflow.

### CutflowProcessorAction

Each action must implement a `run()` method that does the actual job, a `complete()` method that returns whether or not the action has completed it's job (e.g. by checking whether an output file exists, a dataset exists in each DataStore etc.), and, optionally, a `reset()` method that cleans up the work by `run()`.

Default parameters:
- (bool) `transforms_data`: whether or not the action creates any files or writes data using the CutflowProcessor. If False, the action will always execute. Useful for printing debug information. If True, will only execute if a previous action is going to be executed or the `complete()` of this action did not return True. Defaults to True.
- (bool) `interruptible`: whether or not an action can be interrupted (e.g. by KeyboardInterrupt, CTRL+C). If False, `action.reset()` will be called upon interrupt. Useful to abort file IO with HDF5 files to avoid data corruption (requires the action to implement `reset()` in a resonable way). Defaults to True.

### FileBasedProcessorAction

If an action is supposed to create a file output, the `FileBasedProcessorAction` can be used. It requires implementing an `output()` method that should return either one `LocalTarget` or a list of `LocalTargets`, similar to a law task.

## Abstract classes

By inheriting from these abstract classes and implementing them, it is possible to provide added functionality.

### MVAThresholdFinderInterface

Allows an MVA optimizer to dynamically supply a threshold value so that a cut on the optimal value can be defined without the cut value being known. Use the syntax `<mva_name>.threshold` in a cut to accomplish this. For example, with a MVA `default_mva`, the optimal value can be referenced in a greater-equal-cut as `default_mva.threshold`.

Must implement: `findThreshold()`

Deriving classes:
- [SklearnMulticlassTraining](#sklearnmulticlasstraining)
- [SklearnMulticlassHyperparamTraining](#sklearnmulticlasshyperparamtraining)

### CutGroupProviderInterface

Allows an action (e.g. an MVA optimizer) to dynamically add a cut group to the CutflowProcessor.

Must implement: `fetchCutGroup()->list[ValueCut]`

Deriving classes:
- [OptimizeMVANDimensional](#optimizemvandimensional)

## Implementations

The following list gives an overview of the `CutflowProcessorActions` packaged together with cutflow. Arguments an action does not accept raise an error when the steering file is parsed (see `CutflowProcessorAction.checkArguments()`).

### ApplyCuts

Evaluates the cuts of a cut group on all events of all sources and stores, for each cut, the mask of the passing events. The masks do not depend on other cut groups; which cut groups are combined is chosen by the actions using them (`steps`, `base_steps`).

Required arguments:

- (int) `step`: index of the cut group; `0` is the preselection
- (str) `cuts`: name of the cut group in the `cuts` section of the steering file

Optional arguments:

- (int) `split`: data split the cuts are meant for, e.g. `1` for cuts on MVA outputs, which are only calculated for the test data. Every selection including this cut group is restricted to that split and uses its weights; in a cutflow table/plots, so are all cut groups following it. A different split given for this or a following cut group raises an error. Defaults to `null` (all events).
- (str) `cache`: pickle file to cache the masks of the preselection (`step=0`) in

### CreateCutflowPlots

Creates, for each cut, the distribution of the cut quantity before the cut and the event counts per category. Takes the same arguments `steps`, `base_steps` and `split` as [CreateCutflowTable](#createcutflowtable). The options `hist_kwargs`, `plot_options_call`, `signal_categories`, `bins` and `annotate_cut` are passed on to `CutflowProcessor.cutflowPlots()`.

### CreateCutflowTable

Creates tables of the absolute event counts, efficiencies and passing fractions per event category after each cut and writes the counts to a CSV file.

Required arguments:

- (str) `file`: output PDF file; the other outputs are named after it

Optional arguments:

- (list[int]) `steps`: the cut groups to show, in this order, e.g. `[0, 2]` for the preselection followed by cut group 2. Defaults to `[0]`.
- (list[int]) `base_steps`: cut groups applied before the shown ones without being shown. The column `expected` holds the events passing `base_steps`. Defaults to `[]` (all events). Example: `steps: [1]`, `base_steps: [0]` for a table of the MVA cuts starting with the events after the preselection.
- (int | null | list) `split`: requested data split of the shown cut groups, either one value for all of them or a list with one entry per shown cut group. Usually not needed: the cut groups before the first one with a `split` (see [ApplyCuts](#applycuts)) use all events, that one and all following ones its split. For example, `steps: [0, 1]` with the MVA cuts applied with `split: 1` shows the preselection on all events followed by the MVA cuts on the test data. A conflicting split raises an error. The event weights are chosen accordingly: `weight` for all events and `weights_split` (see [SplitDatasets](#splitdatasets)) for one split, so that the counts always correspond to the full luminosity. Defaults to `null`.
- (bool) `show_cross_sections`: add a column with the cross section in fb. Defaults to True.
- (bool) `categories_left`: event categories on the left and cuts on top; if False, the table is transposed. Defaults to True.

### OptimizeMVANDimensional

TODO

### ParticleTransformerInference

Evaluates an exported ParT event classifier (`zhh.nn.ParTEventClassifier`; a directory with `model.json`, `preprocess.json` and `weights.pt`, e.g. written by `scripts/export_model.py` of the ETag_ParT study) for the events passing all cut groups in `steps`, and writes the summed probability of the `signal_labels` classes to the column `output_name`. The input columns (`<Group>_<Feature>`, shape (N, P)) must already be in the DataStore. Events are only scored if every object group of the model has at least one object (e.g. a lepton pair was found); other rows get `invalid_output_value`. Preprocessing is identical to the training. torch is only imported when the action runs; `zhh.nn` itself does not import it.

Required arguments:

- (str) `model_dir`: exported model directory
- (str) `output_name`: name of the output column

Optional arguments:

- (list[int]) `steps`: the events passing all these cut groups are scored. Defaults to `[0]` (after the preselection).
- (list[str]) `signal_labels`: classes counted as signal. Defaults to the last label of the model.
- (bool) `class_outputs`: also write the probability of each class as `<output_name>#<label>`. Defaults to False.
- (str) `device`: `auto` (cuda if available), `cpu` or `cuda`. Defaults to `auto`.
- (int) `batch_size`: events per forward pass. Defaults to 4096.
- (int) `n_threads`: torch CPU threads. Defaults to the torch default.
- (float) `invalid_output_value`: value of rows that are not scored. Defaults to NaN.

    - type: ParticleTransformerInference
      model_dir: /data/dust/user/bliewert/ETag_ParT/export/ParT_llhh_llqqh_456jets
      output_name: ParT_456_llhh
      signal_labels: [ is_e2e2hh ]

### PlotMVAFeatures

Creates plots of all the input distributions for MVA training. Uses the data written out by [WriteMVAData](#writemvadata).

Required arguments:

- (str) `mva`: name of the MVA registered in cutflow
- (str) `file`: name of the output PDF file

Optional arguments:
- (Literal['train', 'test']) `plot_which`: which dataset should be plotted. Defaults to 'train'.
- (dict) `plot_kwargs`: base options to control the plotting by plot_weighted_hist(). other plotting optins are merged into a copy of this. Defaults to an empty dict.

### PlotMVAFeatures

TODO

### PlotObservable

Plots the distribution of one observable per event category (stacked, or the nine largest backgrounds individually with `plotTop9`).

Required arguments:

- (str) `observable`: column to plot
- (str) `file`: output PDF file

Optional arguments:

- (list[int]) `steps`: plots the events passing all these cut groups, e.g. `[0]` for the events after the preselection. Defaults to `[]` (no cuts).
- (int) `split`: only use events of this data split; the weights are chosen accordingly (see [CreateCutflowTable](#createcutflowtable))
- (bool) `plotTop9`: plot the 9 largest background categories separately. Defaults to False.
- (list[str]) `signal_categories`: categories drawn as signal. Defaults to the `signal_categories` of the steering file.
- (dict) `plot_kwargs`: options passed on to the plotting function

### PrintSplitWeights

TODO

### AttachMatrixElementsLL

Attaches the ZHH vs ZZH log-likelihood ratio of a kinematic scoring model of `zhh.kin_reco` (lepton channel) as column `output_name` to the DataStore of each source (and, with `write_components`, the log-likelihoods of both hypotheses). The signal and background hypotheses are `ZHHHypothesisLL` and `ZZHHypothesisLL`; Physsim matrix elements are only evaluated if the model uses them (`Model_MEM_v1`). Events failing `selectEvents()` (no paired leptons, non-finite momenta or flavor tags) get `invalid_output_value`.

The DataStore needs the columns of `KinematicDataChunk.storeKeys()` (4C-fit lepton and jet momenta, jet flavor tags, lepton types) and those the model requires; the corresponding features are listed (commented) in the MEM section of `config/mmHHbbbb.yaml`.

Required arguments:

- (str) `output_name`: name of the column to write

Optional arguments:

- (str) `model_name`: class name of the model, any descendant of `zhh.kin_reco.FAKinematicScoringModel` (`Model_MEM_v1`, ...). Defaults to `Model_MEM_v1`.
- (dict) `model_kwargs`: keyword arguments of the model constructor, e.g. `{ A: 0.5 }`.
- (str) `model_file`: file written by `model.save_model()`; required for models with learned parameters (descendants of `FAKinematicParamModel`), which are not fitted by the action. Environment variables are expanded.
- (list[int]) `steps`: only score the events passing all these cut groups (`[0]` = after the preselection); only their rows are loaded. Defaults to `[]` (all events with valid inputs).
- (bool) `write_components`: also write the log-likelihoods of the two hypotheses as `<output_name>_zhh` and `<output_name>_zzh` (`<output_name>` = zhh - zzh). Defaults to true.
- (int) `block_size`: events scored at once; the progress bar advances per block. Defaults to 50000.
- (bool) `progress`: show the progress bar. Defaults to true.
- (bool) `overwrite`: overwrite existing output columns in the HDF5 files without asking. Defaults to true.
- (int) `z_lepton_pdg`: PDG ID of the leptons from the Z decay. Defaults to 13.
- (int) `propagator_type`, (float) `higgs_width`: Higgs propagator of the Physsim matrix elements. Defaults to 0 (disabled) and 10 GeV.
- (int) `chunk_size`: events per call of the Physsim code. Defaults to 100000.
- (float) `invalid_output_value`: value of events that are not scored. Defaults to NaN.

    - type: AttachMatrixElementsLL
      output_name: DsigZHH_ZZH
      model_name: Model_MEM_v1
      model_kwargs: { A: 0.5 }

### SklearnMulticlassTraining

TODO

### SklearnMulticlassHyperparamTraining

Similar to `SklearnMulticlassTraining`, but uses a Bayesian optimized hyperparameter search implemented in [Optuna](https://github.com/optuna/optuna) to find optimal hyperparameters. 

Required arguments:

- (str) `mva`: name of the MVA registered in cutflow
- (list[dict]) `hyperparam_bounds`: list of dicts with keys `name`, `type` $\in$ [`int`, `float`], `lower` and `upper` to setup a grid of hyperparameters
- (str) `clf_prop`: key at which the classifier is saved in the output pickle file

Optional arguments:
- (str|None) `trial_name`: Defines the name of the directory in which all trials should be saved as `trial-<trial_name>`. If None, this defaults to the value of `mva`. Defaults to None. 
- (int) `ntrials`: Number of sets of hyperparameters to try. Defaults to 500.
- (int|None) `nprocesses`: Number of processes/CPU cores to use. If None, will use 80%. Defaults to None.

This action will store one pickle file for each set of hyperparameters in the trial directory, along one journal file which includes summary information. The journal `.log` file can be inspected using the [Optuna dashboard](https://optuna.github.io/optuna-dashboard/). The best classifier will be saved at the location given in the MVA definition of cutflow.

### SklearnMulticlassInference

Runs inference for a MVA registered with `cutflow` for a selection of events. Requires the MVA to have been trained before (see, e.g., [SklearnMulticlassTraining](#sklearnmulticlasstraining)). Writes out one total signal classifier variable at column `mva_spec['output_label']` (from a sum of individual classes) as well as all individual class outputs.

Individual class outputs are written to `{mva_spec['output_label']}#{category}` for each category registered in `mva_spec['classes']`.

Data for events which do not match the selection will be set to zero.

Required arguments:

- (str) `mva`: name of the MVA registered in cutflow
- (int) `split`: defines the split of events to run inference for. e.g. 0 for training dataset, 1 for testing. See SplitDatasets for more info

Optional arguments:

- (list[int]) `steps`: runs the inference for the events passing all these cut groups. Defaults to `[0]` (after the preselection).
- (str) `clf_prop`: key at which the classifier is saved in the output pickle file. Defaults to 'clf'
- (bool) `overwrite`: whether or not to overwrite already potentially existing output columns. Defaults to True.

### SplitDatasets

Splits the dataset in n smaller subsets, e.g. for train/testing. The splitting is done accross all steps, i.e. regardless of cut group.

The action creates two new columns:

1. `uint8` column `split`; for n entries in fractions:
    - value 0 is assigned to a fraction of events specified at position 0 in fractions
    - value `1[..]n-1` to fractions given at position `1[..]n-1`
    - value n is assigned to the remaining events [fraction (1 - sum(all previous values))]

2. `float` column `weights_split`: re-calculated event weights
    - scaled from the column `weight` while making sure that across all events in a split, the total sum is the same as before the split
    - for example, for `fractions=[0.5]`, the dataset will be split in two equally large subsets, with values in `weights_split` being twice as large as in `weight`
    - actions selecting a data split (argument `split`) use these weights automatically

Required arguments:

- (list[float]) `fractions`: fractions of the first n splits; the last split holds the remaining events

### WriteMVAData

TODO

### WriteROOTSnapshot

Writes out column-wise data from all data sources to ROOT TTrees in `file.` The columns to write must be explicitly stated in `include_custom_columns` or, input/MVA outputs columns may be added automatically by setting `include_input_columns` / `include_mva_outputs`. An additional column `source` is always written. It stores an uint8 specifying the index of the `DataSource` (as registered in steer['sources']) an event belongs to.   

Required arguments:

- (str) `file`: name of the output ROOT file. file will be re-created if the action is executed again.

Optional arguments:
- (str) `tree`: name of the output TTree. Defaults to `cutflow`.
- (list[str]) `include_custom_columns`: list of columns to write out. Defaults to [].
- (bool) `include_input_columns`: if True, all registered inputs from the steering file's `interpret` section will be stored. Defaults to `False`.
- (bool) `include_mva_outputs`: if True, all MVA output distributions will be stored. Defaults to `False`.
- (int) `CHUNK_SIZE`: Data is written in batches of `CHUNK_SIZE` rows for each of the `n` selected columns at a time (i.e. `n x CHUNK_SIZE` per batch). Defaults to 65536.