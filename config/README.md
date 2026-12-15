# ZHH Config Files

## Steering files for cutflow

The files `llHHbbbb.yaml`, `vvHHbbbb.yaml` and `qqHHbbbb.yaml` are steering files for the cutflow tool. After sourcing the `zhhvenv` environment, they can be used via `python $REPO_ROOT/zhh/cli/cutflow.py <PATH_TO_STEERING_FILE>`

The HDF5 file of each source (`<hypothesis>.<source>.h5` in the working directory) links the features converted from the ROOT files (items under `<path>/items` of the source). Options for creating it:

- default: the ROOT files are listed (and, for a new file, their rows counted), and features that are not converted yet are converted locally (or beforehand on HTCondor with the `AnalysisCombine` workflow).
- `--discover-datasets`: builds or completes the file from the items that are already converted, without reading any ROOT file (seconds instead of minutes per source). The rows per item chunk and the input ROOT files of every chunk are compared between the first and the last feature, and all features must have the same number of chunks. Useful for new working directories of the same sources, e.g. another beam polarization.
- `--skip-integrity-check`: uses an existing HDF5 file as it is.

## Structure

### Sources

TODO

### Features

`features.interpret` lists the branches converted from the ROOT files. See  `config/mmHHbbbb.yaml` for an example.

### Cutflow-table

TODO

### Actions

See `zhh/analysis/cutflow_processor_actions/README.md` for a list of available actions and their documentation.

### MVAs

TODO


## preselection_cuts_cd.json
a single point of truth, they are
Values read by the PreSelection processor. 

# Removed

## custom_statistics.json

**custom_statistics can now instead be set per configuration in workflows/configurations.py**

This file can be used to fine-tune the statistics which may be used for job submissions. This is usefull

A list of lists of following structure:

```json
[x:number, [
    "process1", "process2", ...
], y:str]
```

where `y` defines the reference (either `total` or `expected`) and `x` gives a multiplier.

