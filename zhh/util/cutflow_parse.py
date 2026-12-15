import yaml, json, os, os.path as osp, logging, sys
import h5py
import numpy as np
from tqdm.auto import tqdm
from collections.abc import Callable
from copy import deepcopy
from glob import glob
from hep_workflows.utils.preselection_analysis import set_polarization
from ..analysis.Cuts import EqualCut, GreaterThanEqualCut, LessThanEqualCut, WithinBoundsCut, ValueCut
from ..analysis.DataSource import DataSource
from ..processes.event_category_registry import FinalStateDefinition
from .replace_properties import replace_properties
from .replace_references import replace_references
from ..data.ROOT2HDF5Converter import ROOT2HDF5Converter, GroupedConversionPlan
from ..task.ConcurrentFuturesRunner import ProcessRunner
from ..analysis import CutflowProcessor, CutflowProcessorAction, CreateCutflowPlotsAction, ReadonlyWriteAttempt
from typing import TypedDict, NotRequired, cast, TYPE_CHECKING, NotRequired, Any
from multiprocessing import cpu_count
from copy import deepcopy
from math import ceil
    
class CategoryDefinitionDictType(TypedDict):
    name:str
    id:int
    final_state:NotRequired[Callable]
    latex_label:NotRequired[str]

class CutflowSourceSpecificationEventCategorizationType(TypedDict):
    default:str|None
    order:list[str]|None
    items:list[str]

class CutflowSourceSpecificationType(TypedDict):
    name:str
    path:str
    root_files:str
    event_categorization:CutflowSourceSpecificationEventCategorizationType
    disabled:NotRequired[bool]
    reset:NotRequired[bool]

class CutflowFeatureInterpretation(TypedDict):
    name: NotRequired[str]
    tree: NotRequired[str]
    branch: NotRequired[str]
    dtype: NotRequired[str]
    auto_increment: NotRequired[bool]
    columns: NotRequired[int]
    names: NotRequired[str]
    clamp_min: NotRequired[float|int]
    clamp_max: NotRequired[float|int]
    nan_to: NotRequired[float|int]

class CutflowFeatureDefinitionType(TypedDict):
    interpret:list[CutflowFeatureInterpretation]

class CutflowSteeringFileType(TypedDict):
    hypothesis:str
    signal_categories:list[str]
    beam_polarization:tuple[float, float]
    luminosity:float
    sqrt_s:float|int
    
    reset:NotRequired[bool]

    sources:list[CutflowSourceSpecificationType]
    features:CutflowFeatureDefinitionType
    
    processes:NotRequired[dict[str, int]|str]
    event_categories:NotRequired[list[CategoryDefinitionDictType]]

    ild_status:NotRequired[str]
    analysis_name:NotRequired[str]
    plot_options:NotRequired[dict[str, dict[str, dict]]]


def cutflow_parse_processes(processes:dict[str, int]|str):
    """Loads physics processes and their IDs

    The input may be one of the following:
    1. a dictionary of process_name -> process_id (the actual value of
        process_id is not important, but it must be unique; used for repro-
        ducible output of tables and plots)
    2. or a path/name of a JSON file containing the information (preferred
        for usage with FinalStateRecorder)
        
    Args:
        processes (dict[str, int]|str): 
    """

    from zhh.processes.process_registry import GlobalProcessRegistry, ProcessDefinition

    if isinstance(processes, str):
        with open(processes, 'rt') as jf:
            proc:dict = json.load(jf)
    else:
        proc = processes

    GlobalProcessRegistry.clear()

    for name, id in proc.items():
        GlobalProcessRegistry.add(ProcessDefinition(name, id))

def cutflow_parse_final_states_and_categories(category_definitions_dict:list['CategoryDefinitionDictType']):
    """Loads event categories and their definitions as FinalStateDefinition
    and registers them in the global event category registry.

    Args:
        category_definitions_dict (list[CategoryDefinitionDictType]): _description_
    """

    from zhh.processes.event_category_registry import GlobalEventCategoryRegistry, EventCategoryDefinition
    from zhh.processes.ProcessCategories import ProcessCategories
    
    GlobalEventCategoryRegistry.clear()
    # lambdas created by eval resolve free names via globals, not the locals dict
    eval_globals = { **globals(), 'ProcessCategories': ProcessCategories }

    for item in category_definitions_dict:
        if 'final_state' in item and isinstance(item['final_state'], str):
            item['final_state'] = eval(item['final_state'], eval_globals)
            
        definition = EventCategoryDefinition(**item)

        GlobalEventCategoryRegistry.add(definition)

def cutflow_parse_steering_file(loc:str):
    """Loads a YAML steering file, replaces references within them
    and replaces references with the EventCategories object.
    Also adds the value of
    steer['hypothesis'] to the environment.

    Args:
        loc (str): _description_

    Returns:
        _type_: _description_
    """

    import zhh.processes.EventCategories as EventCategories

    with open(osp.expandvars(loc)) as f:
        f_str = f.read()
        parsed = yaml.safe_load(f_str)

    # export hypothesis and analysis_name to the environment; values in the
    # steering file take precedence over already existing environment variables
    if 'hypothesis' in parsed:
        os.environ['hypothesis'] = parsed['hypothesis']

    os.environ['analysis_name'] = parsed.get('analysis_name', os.environ.get('analysis_name', 'ZHH'))

    # replace $hypothesis and $analysis_name textually
    for key in ['hypothesis', 'analysis_name']:
        f_str = f_str.replace(f'${{{key}}}', os.environ[key]).replace(f'${key}', os.environ[key])

    parsed = yaml.safe_load(f_str)
    
    # replace file references; relative paths not found in the cwd are
    # resolved relative to the steering file
    parsed = cast('CutflowSteeringFileType', replace_references(
        parsed, base_dir=osp.dirname(osp.abspath(osp.expandvars(loc)))))

    # register processes under GlobalProcessRegistry
    if 'processes' in parsed:
        processes = parsed['processes']
        assert (isinstance(processes, str) or isinstance(processes, dict)), 'Received invalid type for processes: Expects either a file name or a dictionary'

        cutflow_parse_processes(processes)
    else:
        # use ZHH defaults
        from zhh import PROCESS_CATEGORIES
        import zhh.processes as processes
        processes.ProcessCategories = PROCESS_CATEGORIES()
    
    # register event categories under GlobalEventCategoryRegistry
    if 'event_categories' in parsed:
        cutflow_parse_final_states_and_categories(parsed['event_categories'])
    
    # replace references to EventCategories (ints)
    # TODO later: make this step obsolete
    return replace_properties(parsed, {
        'EventCategories': EventCategories
    })

def cutflow_process_steering(steer:CutflowSteeringFileType, integrity_check:bool=True,
                             check_requires_exact_path_match:bool=False,
                             readonly:bool=False, use_vds:bool=True, discover:bool=False):
    """Processes a parsed dictionary (a CutflowSteeringFileType-like) and handles
    feature interpretations. Returns two dictionaries: First a dict<name, DataSource>
    and second, a dict holding <name, [cat_register_fn, cat_default, cat_order]>.
    
    Args:
        steer (CutflowSteeringFileType): _description_
        integrity_check (bool): if True and an existing HDF5 file exists, will
                                check that the list of used ROOT files matches 
        check_requires_exact_path_match (bool): if True and existing HDF5 files
                                                are found, require that the ROOT
                                                files used to produce them are
                                                the same ones as used for the
                                                current run. set this to False
                                                you have moved the files
        readonly (bool): if True, will open HDF5 files in readonly mode, which will
                         fail if features should be be converted from ROOT.
                         Defaults to False (append mode)
        use_vds (bool): if True, and no HDF5 file exists for a source in steer,
                        will link to converted data using virtual datasets. if False,
                        will copy the data. the latter may allow faster access speeds
                        for large datasets at the cost of storage consumption and added
                        time for copying. defaults to True.  
        discover (bool): if True, the HDF5 file of each source is built from (or completed with)
                         the items already converted to HDF5 under <path>/items, without reading
                         any ROOT file (see cutflow_discover_features). Takes precedence over
                         integrity_check. Defaults to False.

    Raises:
        Exception: _description_

    Returns:
        _type_: _description_
    """

    from zhh import find_event_category_definition, EventCategories

    source_map:dict[str, DataSource] = {}
    final_state_configs:dict[str, tuple[Callable, int|None, list|None]] = {}
    reset_sources:list[str] = []

    n_sources = len(steer['sources'])
    
    # process beam polarization; adjust if not ILC-like
    beam_pol = steer['beam_polarization']
    assert(-1 <= beam_pol[0] <= 1 and -1 <= beam_pol[1] <= 1)

    set_polarization(beam_pol)
    
    def instantiate_source(name, source_spec)->DataSource:
        items_path = osp.expandvars(source_spec['path'])
        ds_path = source_spec['ds_path'] if 'ds_path' in source_spec else f'{os.getcwd()}/{steer["hypothesis"]}.{name}.h5'
        ds_path = osp.expandvars(ds_path)
        
        if discover and 'interpret' in steer['features']:
            print(f'  Discovering converted items in <{items_path}> for <{ds_path}>')
            cutflow_discover_features(steer['features']['interpret'], items_path=items_path, ds_path=ds_path,
                                      readonly=readonly)
        elif integrity_check and 'interpret' in steer['features']:
            print(f'  Reading file from <{ds_path}> and items from <{items_path}>')
            cutflow_provision_features(steer['features']['interpret'],
                                              source_spec['root_files'],
                                              items_path=items_path,
                                              ds_path=ds_path,
                                              integrity_check=integrity_check,
                                              check_requires_exact_path_match=check_requires_exact_path_match,
                                              use_vds=use_vds, readonly=readonly)
            
        source = DataSource(ds_path, name, readonly=readonly)

        # make sure beam polarization fits
        with h5py.File(ds_path, 'r' if readonly else 'a') as hf:
            if 'beam_polarization' in hf.attrs:
                beam_pol_read:tuple[float, float]|None = hf.attrs.get('beam_polarization', None)

                if beam_pol_read is not None:
                    if beam_pol[0] != beam_pol_read[0] or beam_pol[1] != beam_pol_read[1]:
                        # calculating the NPZ file will force source.initialize() to be called -> correct reweighting will be done automatically
                        confirm = input(f'The requested beam pol {beam_pol} does not match the saved {beam_pol_read}: Do you want to automatically reweight the events? y/n (n)').lower()

                        assert(confirm == 'y')
                        if osp.isfile(source._npz_file):
                            os.remove(source._npz_file)
            else:
                if readonly:
                    raise ReadonlyWriteAttempt(f'Cannot append beam_polarization to HDF5 dataset at {ds_path}')
                
                hf.attrs['beam_polarization'] = 0 if beam_pol is None else beam_pol

        # Register event category definitions
        event_categorization = source_spec['event_categorization']
        cat_default:int|None = event_categorization['default']
        cat_order:list|None = event_categorization['order']
        cat_items:list[str] = event_categorization['items']

        items:list[tuple[str, Callable, int|None]] = []

        for item in cat_items:
            found = False

            if item in EventCategories.map:
                found = True
                
                handler = find_event_category_definition(item)
                id = EventCategories.map[item]
                items.append((item, handler, id))

            #for entry in steer['event_categories']:
            #    if entry['name'] == item:
            #        found = True
            #        items.append((item, entry['handler'], entry['id']))
            #        break

            if not found:
                raise Exception(f'Could not resolve event category <{item}>')

        def cat_register_fn(ac:DataSource):
            for item in items:
                ac.registerEventCategory(*item)
        
        final_state_configs[name] = (cat_register_fn, cat_default, cat_order)

        return source

    for i, source_spec in enumerate(steer['sources']):
        disabled = source_spec.get('disabled', False) == True
        name = source_spec['name']

        print(f'Processing source {i+1}/{n_sources} <{name}>')

        if not disabled:
            source_map[name] = instantiate_source(name, source_spec)
            
            if source_spec.get('reset', False) == True or steer.get('reset', False) == True:
                reset_sources.append(name)
        else:
            print(f'Skipped source <{name}> (disabled)')

    return source_map, final_state_configs, reset_sources

def cutflow_provision_features(interpretations:list[CutflowFeatureInterpretation],
                                      root_files_glob:str|list[str], items_path:str, ds_path:str,
                                      integrity_check:bool=True,
                                      base_tree:str='FinalStates',
                                      check_requires_exact_path_match:bool=False,
                                      use_vds:bool=True,
                                      readonly:bool=False,
                                      return_feature_conversions:bool=False):
    """_summary_

    Args:
        interpretations (list[CutflowFeatureInterpretation]): List of features to provision. see CutflowFeatureInterpretation
        root_files_glob (list[str]|str): argument(s) to glob() to find input ROOT files
        items_path (str): location at which converted ROOT TTree data will be stored
                          in a sub-directory '{path}/items/{tree_name}.{branch_name}/*.h5'
        ds_path (str, optional): location at which the main HDF5 file should be created.
        integrity_check (bool, optional): whether or not to check whether all requested features and HDF5
            data files exist and they match to the list of actual ROOT files. Must be True the first time
            cutflow is executed. If False, many checks are skipped for maximum speed.  Defaults to True.
        base_tree (str, optional): TTree to use for estimating length. Defaults to 'FinalStates'.
        check_requires_exact_path_match (bool, optional): if True, requires that the HDF5 files found at
            root_files_glob match exactly to those the main HDF5 was created with (if it exists).
            If False, only the basename must match. Useful when using symbolic links. Defaults to True. 
        readonly (bool, optional): If True, will attempt to only do read operations and skip all
            write operations or only do them in-memory (if possible)
        return_feature_conversions (bool, optional): If True, returns information to aggregate all feature
            conversions, but does not initiate any on its own. Used for central conversion of feature data.
            Defaults to False.

    Raises:
        Exception: _description_
        Exception: _description_

    Returns:
        _type_: _description_
    """

    from zhh import tree_n_rows

    ds_meta_file = f'{osp.splitext(ds_path)[0]}.meta.json'

    if integrity_check:
        globs = [root_files_glob] if isinstance(root_files_glob, str) else root_files_glob
        root_files = []

        for glb in globs:
            root_files.extend(glob(osp.expandvars(glb)))
        
        root_files = sorted(root_files)

        if not len(root_files):
            raise Exception(f'No ROOT files found for search masks <{" ".join(globs)}>')
    else:
        root_files = []

    nrows = 0
    nrows_found = []
    ds_keys = []

    # make sure files exist and nrows is set
    # read from existing files (if exist)
    if not osp.isfile(ds_path) or not osp.isfile(ds_meta_file):
        os.makedirs(osp.dirname(ds_path), exist_ok=True)

    with h5py.File(ds_path, 'r' if readonly else 'a') as hf:
        nrows = hf.attrs.get('nrows', 0)
    
    if not osp.isfile(ds_meta_file) or nrows == 0:
        if not integrity_check:
            # check if there are already converted HDF5 items
            # if so, infer size from there instead from ROOT sources
            
            raise Exception('integrity_check must be True as the dataset has not been created yet.')

        nrows_found = tree_n_rows(root_files, base_tree, use_uproot=True, aggregate=False)
        
        with h5py.File(ds_path, 'r' if readonly else 'a') as hf:
            nrows = np.sum(nrows_found)

            if not readonly:
                hf.attrs['nrows'] = np.sum(nrows_found)

    with h5py.File(ds_path, 'r') as hf:
        if 'nrows' in hf.attrs:
            nrows = int(hf.attrs.get('nrows', 0))
            if nrows == 0:
                raise Exception(f'File <{ds_path}> is corrupted as it does not contain any size information.'+
                                ' Please delete the file and run cutflow_provision_features again')
        
        ds_keys = list(hf.keys())
    
    # for all VDS, remove any dangling references in HDF5 file at ds_path
    # they are automatically regerenated below
    with h5py.File(ds_path, 'r' if readonly else 'a') as hf:
        vds_keys = []
        
        for key in ds_keys:            
            try:
                cast(h5py.Dataset, hf[key]).virtual_sources()
                vds_keys.append(key)
            except RuntimeError as e:
                pass
            
        for key in vds_keys:
            for source in cast(h5py.Dataset, hf[key]).virtual_sources():            
                if not os.path.exists(source.file_name):
                    print(f'Property <{key}> will be removed (dangling reference)')
                    
                    if readonly:
                        raise ReadonlyWriteAttempt(f'Property {key} cannot be removed in readonly mode')

                    ds_keys.remove(key)
                    del hf[key]
                    break
            
    if integrity_check:
        # only schedule feature conversion if integrity_check=True

        if osp.isfile(ds_meta_file):
            with open(ds_meta_file, 'rt') as jf:
                meta_content = json.load(jf)
                expected = [osp.basename(f) for f in meta_content['files']]
                sizes = meta_content['sizes']
            
            bnames = [osp.basename(f) for f in root_files]

            if len(expected) != len(root_files) or not all([expected[i] == bnames[i] for i in range(len(expected))]):
                print('Samples expected, but not found: ', set(expected) - set(bnames))
                print('Samples found, but not expected: ', set(bnames) - set(expected))

                raise Exception('List of input files is different! Please regenerate the cache')
            
            # meta files written by cutflow_discover_features only know the rows per item chunk
            total = np.sum(sizes) if sizes is not None else np.sum(meta_content.get('chunk_sizes', []))
            if nrows != total:
                print(f'Encountered {nrows} rows in ROOT files, but {total} in HDF5 files. Please regenerate the cache.')
    
        # create converted HDF5 files inside items_path/items
        bname = f'{items_path}/items'
        os.makedirs(osp.dirname(bname), exist_ok=True)

        to_sync = []

        def per_interpretation(feature:CutflowFeatureInterpretation, feature_names:list[str])->tuple[tuple|None, list[str]]:
            assert('name' in feature)
            name = feature['name']
            
            if name in feature_names:
                raise Exception(f'Invalid feature definition: Feature {name} appears at least twice')

            feature_names.append(name)

            if 'auto_increment' in feature and feature['auto_increment']:
                # (re)create if missing or if its length does not match nrows (stale, e.g. after the input files changed)
                stale = False
                if name in ds_keys:
                    with h5py.File(ds_path, 'r') as hf:
                        stale = hf[name].shape[0] != nrows

                if stale or not name in ds_keys:
                    if readonly:
                        raise ReadonlyWriteAttempt(f'Cannot add auto_increment column {name} to readonly dataset {ds_path}')

                    with h5py.File(ds_path, 'a') as hf:
                        if stale:
                            print(f'Property <{name}> has a length different from nrows={nrows} and will be regenerated')
                            del hf[name]

                        hf[name] = np.arange(nrows, dtype=feature['dtype'] if 'dtype' in feature else 'uint32')
                
            elif 'tree' in feature:
                tree = feature['tree']
                branch = feature.get('branch', name)
                columns:int|list[str]|None = feature.get('columns', None)
                name = name.replace('/', '.')

                if columns is not None:
                    if isinstance(columns, int):
                        for col in range(columns):
                            if f'{name}.dim{col}' not in ds_keys:
                                return ((name, tree, branch, feature.get('dtype', None), feature.get('nan_to', None),
                                        feature.get('clamp_min', None), feature.get('clamp_max', None)), feature_names)
                    elif isinstance(columns, list) and isinstance(columns[0], str):
                        for col in columns:
                            if f'{name}.{col}' not in ds_keys:
                                #print(f'{name}.{col}', f'{name}.{col}' not in ds_keys)
                                return ((name, tree, branch, feature.get('dtype', None), feature.get('nan_to', None),
                                        feature.get('clamp_min', None), feature.get('clamp_max', None)), feature_names)
                    else:
                        raise Exception(f'Property {name} not defined')
                    
                elif name not in ds_keys and f'{name}.dim0' not in ds_keys:
                    return ((name, tree, branch, feature.get('dtype', None), feature.get('nan_to', None),
                            feature.get('clamp_min', None), feature.get('clamp_max', None)), feature_names)
            else:
                print(feature)
                raise Exception('Cannot interpret entry')
            
            return (None, feature_names)

        found = []
        feature_names:list[str] = []
        
        #print(interpretations)

        for feature in interpretations:
            if 'names' not in feature:
                assert('name' in feature)
                
                res, feature_names = per_interpretation(feature, feature_names)
                if res is not None:
                    to_sync.append(res)
                else:
                    found.append(feature['name'])
            else:
                if not len(feature['names']):
                    raise Exception('When using the names property, at least one item must be given')
                
                for name in feature['names']:
                    entry = deepcopy(feature)
                    del entry['names']
                    entry['name'] = name

                    res, feature_names = per_interpretation(entry, feature_names)
                    if res is not None:
                        to_sync.append(res)
                    else:
                        found.append(name)
        
        converters:list[ROOT2HDF5Converter] = []
        conv_items = []

        if readonly and len(to_sync):
            raise ReadonlyWriteAttempt('Cannot request feature conversion in readonly mode')
        
        if return_feature_conversions:
            return (root_files, bname, ds_path, to_sync)

        for item in to_sync:
            name, tree, branch, dtype, nan_to, clamp_min, clamp_max = item

            converters.append(ROOT2HDF5Converter(root_files, ds_path, tree, branch,
                                    osp.expandvars(f'{bname}/{tree}.{branch.replace("/", ".")}/item'), name, dtype, clamp=(clamp_min, clamp_max),
                                    nan_to=nan_to))
            conv_items.append(f'{tree}.{branch} -> {name} ({dtype})')

        if len(conv_items):
            print('Scheduling conversion of items:')
            for item in conv_items:
                print(f' {item}')

            cores = ceil(cpu_count() * .8)

            # all items are converted in a single pass over the ROOT files: each file is
            # opened, and the metadata of each of its TTrees parsed, only once
            plan = GroupedConversionPlan(converters, check_existing=True,
                                         check_requires_exact_path_match=check_requires_exact_path_match,
                                         use_vds=use_vds)

            # the conversion tasks are short, so poll for finished ones more often than the default
            runner = ProcessRunner(cores=cores, polling_freq=20)
            runner.queueTasks(plan.conversion_tasks)
            runner.run()

            # after successful conversion, create the VDS'es
            print('Creating virtual datasets (VDSes)' if use_vds else 'Combining datasets by copying')

            for i, task in enumerate(pbar := tqdm(plan.finalization_tasks)):
                pbar.set_description(conv_items[i])
                task.run(conversion=plan.getConversionResults(i))

    # meta file exists = everything successful
    if not osp.isfile(ds_meta_file):
        if not integrity_check:
            raise Exception('integrity_check must be True to create the dataset meta file.')

        with open(ds_meta_file, 'wt', encoding='utf-8') as jf:
            json.dump({
                'files': root_files,
                'sizes': nrows_found
            }, jf, ensure_ascii=False, indent=4)

def cutflow_expand_interpretations(interpretations:list[CutflowFeatureInterpretation])->list[dict]:
    """Expands entries with 'names' into one entry per name (branch = name), as cutflow_provision_features does"""
    
    entries = []

    for feature in interpretations:
        if 'names' in feature:
            if not len(feature['names']):
                raise Exception('When using the names property, at least one item must be given')

            for name in feature['names']:
                entry = deepcopy(feature)
                del entry['names']
                entry['name'] = name
                entries.append(entry)
        else:
            assert('name' in feature)
            entries.append(dict(feature))

    return entries

def cutflow_discover_features(interpretations:list[CutflowFeatureInterpretation], items_path:str, ds_path:str,
                              readonly:bool=False, validate:str='first_last')->int:
    """Builds (or completes) the HDF5 file of a source at ds_path from items that have already been converted to HDF5
    (by cutflow_provision_features or the AnalysisCombine workflow) under {items_path}/items/<tree>.<branch>/
    item.<chunk>.h5, without reading any ROOT file: the number of rows is taken from the items, and every missing
    feature is linked as a virtual dataset. Faster than the integrity check, e.g. for new working directories (other
    beam polarizations, steering variants) of sources whose items exist.

    Validation: all features must have the same number of item chunks, numbered 0..N-1. With validate='first_last'
    (default), the rows per chunk and the input ROOT files of every chunk are compared between the first and the last
    feature (with a tree) of interpretations; 'all' compares every feature (slower: one file access per chunk and
    feature), 'none' only checks the chunk counts. The rows of an existing ds_path (attribute nrows) must match.

    Writes {ds_path without .h5}.meta.json with the input ROOT files of the items (in item order) and the rows per
    chunk; the rows per ROOT file are not known (sizes: null), so DataSource.whichFiles() is not available.

    Args:
        interpretations (list[CutflowFeatureInterpretation]): features of the steering file
        items_path (str): directory containing items/
        ds_path (str): HDF5 file of the source
        readonly (bool, optional): raise instead of writing to ds_path. Defaults to False.
        validate (str, optional): 'first_last', 'all' or 'none'. Defaults to 'first_last'.

    Returns:
        int: number of rows
    """

    from ..data.ROOT2HDF5Converter import createVDS

    assert validate in ['first_last', 'all', 'none'], f'Unknown validate mode <{validate}>'

    ds_meta_file = f'{osp.splitext(ds_path)[0]}.meta.json'
    entries = cutflow_expand_interpretations(interpretations)
    tree_entries = [ e for e in entries if 'tree' in e ]

    if not len(tree_entries):
        raise Exception('No features with a tree to discover')

    def item_dir(entry:dict)->str:
        return f'{items_path}/items/{entry["tree"]}.{entry.get("branch", entry["name"]).replace("/", ".")}'

    def item_files(entry:dict)->list[str]:
        files = glob(f'{item_dir(entry)}/item.*.h5')
        indices = sorted(int(osp.basename(f).split('.')[-2]) for f in files)

        if not len(indices):
            raise Exception(f'Feature <{entry["name"]}>: no converted items in <{item_dir(entry)}>. Convert them first '
                            '(cutflow without --discover-datasets or the AnalysisCombine workflow)')
        if indices != list(range(len(indices))):
            raise Exception(f'Feature <{entry["name"]}>: item chunks in <{item_dir(entry)}> are not numbered 0..N-1')

        return [ f'{item_dir(entry)}/item.{i}.h5' for i in indices ]

    def chunk_info(files:list[str])->tuple[list[int], list[list[str]]]:
        sizes, inputs = [], []
        for f in files:
            with h5py.File(f, 'r') as hf:
                sizes.append(int(cast(h5py.Dataset, hf['shape'])[0]))
                inputs.append([ str(x) for x in hf.attrs['input_files'] ])
        return sizes, inputs

    files_by_name = { e['name']: item_files(e) for e in tree_entries }
    n_chunks = { name: len(files) for name, files in files_by_name.items() }

    if len(set(n_chunks.values())) != 1:
        raise Exception(f'Different numbers of item chunks in <{items_path}/items>: {n_chunks}')

    reference = tree_entries[0]['name']
    ref_sizes, ref_inputs = chunk_info(files_by_name[reference])

    to_validate = { 'first_last': [ tree_entries[-1]['name'] ], 'all': [ e['name'] for e in tree_entries[1:] ], 'none': [] }[validate]
    
    for name in to_validate:
        sizes, inputs = chunk_info(files_by_name[name])
        if sizes != ref_sizes or inputs != ref_inputs:
            bad = [ i for i in range(len(sizes)) if sizes[i] != ref_sizes[i] or inputs[i] != ref_inputs[i] ]
            raise Exception(f'Items of <{name}> and <{reference}> differ in chunks {bad[:10]} (rows or input files)')

    nrows = int(np.sum(ref_sizes))

    # existing file: rows must match; remove dangling virtual datasets
    ds_keys:list[str] = []
    if osp.isfile(ds_path):
        with h5py.File(ds_path, 'r' if readonly else 'a') as hf:
            nrows_found = int(hf.attrs.get('nrows', 0))

            if nrows_found not in [0, nrows]:
                raise Exception(f'<{ds_path}> has {nrows_found} rows, but the items in <{items_path}/items> have {nrows}')

            for key in list(hf.keys()):
                dset = cast(h5py.Dataset, hf[key])
                if dset.is_virtual and any(not osp.exists(vs.file_name) for vs in dset.virtual_sources()):
                    if readonly:
                        raise ReadonlyWriteAttempt(f'Property {key} has a dangling reference and cannot be removed in readonly mode')
                    print(f'Property <{key}> will be removed (dangling reference)')
                    del hf[key]

            ds_keys = list(hf.keys())
    else:
        os.makedirs(osp.dirname(osp.abspath(ds_path)), exist_ok=True)

    def expected_keys(entry:dict)->list[str]:
        name = entry['name'].replace('/', '.')
        columns = entry.get('columns', None)

        if isinstance(columns, int):
            return [ f'{name}.dim{i}' for i in range(columns) ]
        elif isinstance(columns, list):
            return [ f'{name}.{c}' for c in columns ]
        return [ name ]

    missing = [ e for e in tree_entries if any(k not in ds_keys for k in expected_keys(e)) ]
    increments = [ e for e in entries if e.get('auto_increment', False) ]

    if readonly and (len(missing) or not osp.isfile(ds_path)):
        raise ReadonlyWriteAttempt(f'Cannot link {len(missing)} discovered features to readonly dataset {ds_path}')

    if not readonly:
        with h5py.File(ds_path, 'a') as hf:
            hf.attrs['nrows'] = nrows

            for entry in increments:
                name = entry['name']
                if name in hf and hf[name].shape[0] != nrows:
                    del hf[name]
                if name not in hf:
                    hf[name] = np.arange(nrows, dtype=entry.get('dtype', 'uint32'))

        for entry in (pbar := tqdm(missing, disable=not len(missing))):
            pbar.set_description(f'Linking {entry["name"]}')
            columns = entry.get('columns', None)
            createVDS(files_by_name[entry['name']], ds_path, entry['name'].replace('/', '.'),
                      ncols=columns if isinstance(columns, int) else None, dtype=entry.get('dtype', None), sizes=ref_sizes)

        print(f'  {nrows} rows in {len(ref_sizes)} item chunks; linked {len(missing)} of {len(tree_entries)} features')

        if not osp.isfile(ds_meta_file):
            with open(ds_meta_file, 'wt', encoding='utf-8') as jf:
                json.dump({
                    'files': [ f for chunk in ref_inputs for f in chunk ],
                    'sizes': None,
                    'chunk_sizes': ref_sizes,
                    'chunk_files': [ len(chunk) for chunk in ref_inputs ],
                    'discovered_from': f'{items_path}/items'
                }, jf, ensure_ascii=False, indent=4)

    return nrows

def cutflow_initialize_sources(sources:list[DataSource], final_state_configs,
                       lumi_inv_ab:float, reset_sources:list[str]=[]):
    
    n_sources = len(sources)

    for i, source in enumerate(sources):
        src_name = source.getName()
        print(f'Initializing source {i+1}/{n_sources} <{src_name}>')

        cat_fn, cat_default, cat_order = final_state_configs[src_name]

        cat_fn(source)
        source.initialize(lumi_inv_ab, cat_default, cat_order, reset=src_name in reset_sources)

def cutflow_parse_cut(x:dict)->ValueCut:
    operator:str = x['operator'].lower()

    y = deepcopy(x)
    del y['operator']
    
    match operator:
        case 'eq':
            return EqualCut(**y)
        
        case 'gte':
            if not 'lower' in y and 'value' in y:
                y['lower'] = y['value']
                del y['value']
            
            return GreaterThanEqualCut(**y)
        
        case 'lte':
            if not 'upper' in y and 'value' in y:
                y['upper'] = y['value']
                del y['value']
            
            return LessThanEqualCut(**y)
        
        case 'within_bounds':
            return WithinBoundsCut(**y)
        
        case _:
            raise Exception(f'Unknown operator {operator}')

def cutflow_parse_cuts(x:list[dict], mvas:dict={}, to_resolve:list[str]=['lower', 'upper', 'value'])->list[ValueCut]:
    
    """Parses a list of steering file cut entries. Will resolve the keys to_resolve
    using the dict mvas. e.g. in a dict { 'value': 'default_mva.threshold' , ...}
    it will look for an entry default_mva in mvas and then get the property threshold.
    If a key should be resolved, different parts should be separated by dots.

    Args:
        x (list[dict]): _description_
        mvas (dict, optional): _description_. Defaults to {}.

    Returns:
        list[ValueCut]: _description_
    """
    result = []

    from zhh import find_property

    for item in x:
        item = deepcopy(item)

        if 'disabled' in item:
            if not item['disabled']:
                del item['disabled']
            else:
                continue
        
        for prop in to_resolve:
            #print(prop, item)
            if prop in item:
                if isinstance(item[prop], str):
                    props = item[prop].split('.')
                                        
                    if not props[0] in mvas:
                        raise KeyError(f'Could not find MVA with name <{props[0]}> in registered MVAs ({mvas.keys()}) provided to cutflow_parse_cuts')
                
                    value = mvas[props[0]]
                    props.pop(0)

                    item[prop] = find_property(value, props)
                    #print(item[prop], prop)

        result.append(cutflow_parse_cut(item))
    
    return result

def cutflow_parse_steer_cutflow_table(steer:dict, **kwargs):
    cutflow_table_items:list[tuple[str, str]] = []
    cutflow_table_is_signal:list[str] = []

    for item in steer['cutflow_table']['items']:
        cutflow_table_items.append((item['label'], item['category']))

        if item.get('is_signal', False):
            cutflow_table_is_signal.append(item['category'])
    
    return (cutflow_table_items, { 'signal_categories': cutflow_table_is_signal, **kwargs })

def cutflow_register_mvas(steer:dict, cp:CutflowProcessor)->list[str]:
    registered_mvas = []

    if 'mvas' in steer:
        for mva_spec in steer['mvas']:
            if not mva_spec['name'] in cp._mvas:
                registered_mvas += [mva_spec['name']]
                cp.registerMVA(**mva_spec)

    return registered_mvas

def cutflow_parse_actions(steer:dict, cp:CutflowProcessor, any_source_reset:bool=False):
    action_map = {}

    def per_subclass(cls):
        for subcls in cls.__subclasses__():
            if hasattr(subcls, '__subclasses__') and len(subcls.__subclasses__()):
                per_subclass(subcls)
            else:
                action_map[subcls.__name__] = subcls

    per_subclass(CutflowProcessorAction)
    
    actions = []

    for action in steer['actions']:
        if 'disabled' in action and action['disabled']:
            print(f'Skipping action <{action["type"]}>')
            continue
        
        try:
            kwargs = deepcopy(action)
            del kwargs['type']
            kwargs['cp'] = cp
            kwargs['steer'] = steer

            if 'disabled' in kwargs:
                del kwargs['disabled']

            reset = 'reset_action' in kwargs and kwargs['reset_action'] == True
            if 'reset_action' in kwargs:
                del kwargs['reset_action']
            
            action_class = action_map[action['type'] + 'Action']
            action_class.checkArguments(kwargs)

            action_instance = action_class(**kwargs)
            if reset:
                print(f'Resetting action <{action["type"]}> requested. Executing...')
                if action_instance.complete():
                    action_instance.reset()
                else:
                    print('Already reset.')

            actions.append(action_instance)
        except Exception as e:
            print(e)
            raise Exception(f'Could not instantiate action of type <{action["type"]}>')

    # if any source was reset, also delete the preselection pickle file
    # to correctly trigger the re-classification
    if any_source_reset:
        from zhh.analysis.cutflow_processor_actions.ApplyCutsAction import ApplyCutsAction

        for action in actions:
            if isinstance(action, ApplyCutsAction):
                action.reset()

    return actions

def cutflow_execute_actions(actions:list[CutflowProcessorAction], check_only:bool=False,
                            force_rerun:bool=False, log_level=logging.INFO):
    todo:list[CutflowProcessorAction] = []
    todo_idx:list[int] = []

    # first data transforming action to run
    first_to_run = -1

    for i, action in enumerate(actions):
        # clean outputs (if force_rerun)
        if action.complete() and action.transforms_data and force_rerun:
            actions[i].reset()
            
        elif not action.complete() or (action.transforms_data and -1 < first_to_run < i):
            if action.transforms_data and first_to_run == -1:
                first_to_run = i

            todo_idx.append(i)                
    
    logger = logging.getLogger('CutflowProcessorAction')
    #logger.addHandler(logging.StreamHandler(stream=sys.stdout))
    logger.setLevel(log_level)

    for i in todo_idx:
        logger.info(f'+ Scheduling action <{actions[i].__class__.__name__}>')

        todo.append(actions[i])

    if force_rerun or not check_only:
        for i, action in enumerate(todo):
            logger.info(f'. Running action {i+1}/{len(todo)} <{actions[i].__class__.__name__}>')
            try:
                action.run()
            except KeyboardInterrupt as interrupt:
                print('Interrupt received. Stopping...')
                if not action.interruptible:
                    print(f'Action {action.__class__.__name__} cannot be safely interrupted. Cleaning outputs')
                    action.reset()
                
                raise interrupt

            if action.complete():
                logger.info(f'+ Finished action {i+1}/{len(todo)} <{actions[i].__class__.__name__}>')
            else:
                logger.error(f'! Could not finalize action {i+1}/{len(todo)} <{actions[i].__class__.__name__}>')

    return todo
