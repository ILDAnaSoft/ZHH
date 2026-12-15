from zhh import cutflow_parse_steering_file, cutflow_process_steering, cutflow_initialize_sources, cutflow_parse_cuts, CutflowProcessor, \
    cutflow_parse_actions, cutflow_execute_actions, cutflow_register_mvas, CutflowProcessorAction
import argparse, yaml, logging
from tqdm.auto import tqdm
from tqdm.auto import tqdm
from os import environ

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('steer', type=str, default=None, help='Path to a YAML steering file, e.g. $REPO_ROOT/config/llHHbbbb.yaml')
    parser.add_argument('--skip-integrity-check', action='store_true', help='Controls whether the check of matching ROOT and HDF5 files should be skipped. Defaults to False.')
    parser.add_argument('--discover-datasets', action='store_true', help='Builds or completes the HDF5 file of each source from the items already converted to HDF5 (<path>/items of the source), without reading ROOT files: rows from the items, missing features linked as virtual datasets; the first and the last feature are validated (rows and input files per chunk). Takes precedence over the integrity check.')
    parser.add_argument('--log-level', type=str, default='DEBUG', help='Must be any of CRITICAL, FATAL/CRITICAL, ERROR, WARNING, WARN/WARNING, INFO, DEBUG or NOTSET. Defaults to DEBUG.')
    parser.add_argument('--reset', action='store_true', help='Controls whether or not to reset the final state definitions and weightings of each source')
    parser.add_argument('--readonly', action='store_true', help='If set, will only attempt to only use read operation when interacting with HDF5 files. Will fail if features from ROOT TTrees should be used which have not yet been converted. For debug use only.')

    args = parser.parse_args()
    log_level = getattr(logging, args.log_level)
    
    # process the steering file -> sources and final state info
    print('----------------------- Processing steering file -----------------------------')
    steer = cutflow_parse_steering_file(args.steer)
    sources_map, final_state_configs, reset_sources = cutflow_process_steering(steer, integrity_check=not args.skip_integrity_check,
                                                                               readonly=args.readonly, discover=args.discover_datasets)
    
    if args.reset:
        reset_sources = list(sources_map.keys())

    print('----------------------- Initializing data -----------------------------')
    sources = list(sources_map.values())
    cutflow_initialize_sources(sources, final_state_configs, lumi_inv_ab=steer['luminosity'], reset_sources=reset_sources)
    
    print('----------------------- Initializing CutflowProcessor -----------------------------')
    preselection = cutflow_parse_cuts(steer['cuts']['preselection'])
    cp = CutflowProcessor(sources,
            hypothesis=steer['hypothesis'],
            signal_categories=steer['signal_categories'],
            cuts=preselection,
            sqrt_s=steer['sqrt_s'],
            beam_polarization=steer['beam_polarization'],
            analysis_name=steer.get('analysis_name', 'ZHH'),
            ild_status=steer.get('ild_status', 'preliminary'),
            plot_options=steer.get('plot_options', None))

    print('----------------------- Registering MVAs -----------------------------')
    registered_mvas = cutflow_register_mvas(steer, cp)
    print(f'Registered {len(registered_mvas)} MVAs:', ', '.join(registered_mvas))

    print('----------------------- Preparing actions -----------------------------')
    actions:list[CutflowProcessorAction] = cutflow_parse_actions(steer, cp, any_source_reset=any(
        [ source.getName() in reset_sources for source in sources ]))

    if args.reset: # delete outputs if reset requested
        for action in (pbar := tqdm(actions)):
            pbar.set_description(f'Resetting action {action.__class__.__name__}')

            try:
                action.reset()
            except Exception as e:
                print(f'Encountered exception when trying to reset action <{action.__class__.__name__}>')
    
    print('Prepared actions:')
    to_execute = cutflow_execute_actions(actions, check_only=True)
    for i, action in enumerate(to_execute):
        print(f'Action {i+1}/{len(to_execute)}:', action)
        
    print('----------------------- Executing actions -----------------------------')
    cutflow_execute_actions(actions, log_level=log_level)
