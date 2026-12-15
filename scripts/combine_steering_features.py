#!/usr/bin/env python3
"""Merges the features/interpret and sources sections of several cutflow steering files
into one steering file without cuts, MVAs or actions. The result is meant for the feature
conversion with the AnalysisCombine law task (workflows/analysis/AnalysisCombine.py), so that
the items needed by all channels are converted in one HTCondor workflow:

    python scripts/combine_steering_features.py -o combined.yaml config/eeHHbbbb.yaml config/mmHHbbbb.yaml
    law run AnalysisCombine --steer combined.yaml --workdir <dir for the throwaway .h5 files>

The steering files are given as separate arguments (one or more, separated by spaces). See
scripts/schedule_feature_conversion.sh for both steps in one go.

Merging rules
- interpret: entries with `names` are expanded to one entry per name. The converted item of a
  feature is stored under <source path>/items/<tree>.<branch>, independent of its name, so
  features are merged by tree and branch: a tree/branch read by several files is kept once (the
  first name wins), and different definitions of it (dtype, columns, clamp, nan_to, ...) raise
  an error, since they would write the same item with different contents. A name used for
  different items (e.g. bmax1 from EventObservablesLL and EventObservablesVV) is renamed to
  <name>__<tree>; this only affects the throwaway combined .h5 file, not the items.
- sources: union by name. path/root_files/ds_path must agree between the files. A source is
  enabled if it is enabled in at least one file. Sources whose root_files glob matches no file
  are disabled (with a warning) unless --keep-empty-sources is given. event_categorization is
  dropped (not used by the conversion; the categories differ between the channels).
- per source: every source gets an `interpret_only` list with the names of the features of the
  files that enable it (e.g. vvhh only gets the vvHHbbbb features). AnalysisCombine converts only
  these for the source. Unless --no-branch-check is given, features whose tree/branch is missing
  in a sample of the source's ROOT files (first, middle and last file) are removed from the list
  and reported: a job reading them would fail.
Environment variables ($DATA_PATH, $CONF_SUFFIX) are kept unexpanded, so the AnalysisCombine
plan_id does not depend on the machine.
"""

import argparse, os, os.path as osp, sys
from copy import deepcopy
from glob import glob

import yaml

SOURCE_KEYS = ('path', 'root_files', 'ds_path')
# keys that do not change the converted item
IGNORED_FEATURE_KEYS = ('name', 'names')


def warn(msg:str):
    print(msg, file=sys.stderr)


def expand_interpretations(interpret:list[dict])->list[dict]:
    expanded = []

    for entry in interpret:
        if 'names' in entry:
            for name in entry['names']:
                e = { k: deepcopy(v) for k, v in entry.items() if k != 'names' }
                e['name'] = name
                expanded.append(e)
        else:
            expanded.append(deepcopy(entry))

    return expanded


def signature(feature:dict)->dict:
    sig = { k: v for k, v in feature.items() if k not in IGNORED_FEATURE_KEYS }
    if 'tree' in feature:
        sig['branch'] = feature.get('branch', feature['name'])

    return sig


def item_key(feature:dict)->tuple|None:
    if 'tree' not in feature:
        return None

    return (feature['tree'], feature.get('branch', feature['name']))


def merge_features(steerings:list[tuple[str, dict]])->tuple[list[dict], dict[str, list[str]]]:
    """Returns the merged features and, per steering file, the names (in the merged list) of
    its features.
    """

    by_name:dict[str, tuple[dict, str]] = {}
    by_item:dict[tuple, tuple[dict, str]] = {}
    merged:list[dict] = []
    names_of_file:dict[str, list[str]] = {}
    errors:list[str] = []

    for file, steer in steerings:
        interpret = (steer.get('features') or {}).get('interpret') or []
        names = names_of_file.setdefault(file, [])

        for feature in expand_interpretations(interpret):
            name = feature['name']
            sig = signature(feature)
            key = item_key(feature)

            if key is None:
                # e.g. auto_increment columns; only exist in the per-hypothesis .h5 file
                if name in by_name:
                    if signature(by_name[name][0]) != sig:
                        errors.append(f'feature <{name}>: {by_name[name][1]}: {signature(by_name[name][0])} != {file}: {sig}')
                    names.append(name)
                    continue
            elif key in by_item:
                prev, prev_file = by_item[key]
                if signature(prev) != sig:
                    errors.append(f'item {key[0]}.{key[1]}: <{prev["name"]}> in {prev_file}: {signature(prev)} '
                                  f'!= <{name}> in {file}: {sig}')
                names.append(prev['name'])
                continue
            elif name in by_name:
                # same name, different item (e.g. bmax1 from EventObservablesLL and EventObservablesVV):
                # only the name in the throwaway combined .h5 file changes, the item path does not
                feature['branch'] = key[1]
                feature['name'] = f'{name}__{key[0]}'

            by_name[feature['name']] = (feature, file)
            if key is not None:
                by_item[key] = (feature, file)

            merged.append(feature)
            names.append(feature['name'])

    if errors:
        raise ValueError('Conflicting feature definitions:\n  ' + '\n  '.join(errors))

    return merged, names_of_file


def find_root_files(root_files:str|list[str])->list[str]:
    globs = [root_files] if isinstance(root_files, str) else root_files
    found = []

    for glb in globs:
        found.extend(glob(osp.expandvars(glb)))

    return sorted(found)


def missing_items(files:list[str], features:list[dict])->dict[str, str]:
    """Feature name => reason, for features whose tree/branch cannot be read from all files."""

    import uproot

    missing:dict[str, str] = {}

    for path in files:
        with uproot.open(path) as rf:
            for feature in features:
                key = item_key(feature)
                if key is None or feature['name'] in missing:
                    continue

                tree, branch = key
                try:
                    rf[tree][branch]
                except (KeyError, uproot.KeyInFileError) as e:
                    missing[feature['name']] = f'{tree}.{branch} not in {osp.basename(path)}'

    return missing


def merge_sources(steerings:list[tuple[str, dict]], features:list[dict], names_of_file:dict[str, list[str]],
                  keep_empty:bool, branch_check:bool, exclude:list[str]=[])->list[dict]:
    merged:dict[str, dict] = {}
    origin:dict[str, str] = {}
    enabled_in:dict[str, list[str]] = {}
    errors:list[str] = []

    for file, steer in steerings:
        for source in steer.get('sources') or []:
            name = source['name']
            entry = { 'name': name, **{ k: source[k] for k in SOURCE_KEYS if k in source } }

            if name in merged:
                for k in SOURCE_KEYS:
                    if merged[name].get(k) != entry.get(k):
                        errors.append(f'source <{name}>, {k}: {origin[name]}: {merged[name].get(k)} != {file}: {entry.get(k)}')
            else:
                merged[name] = entry
                origin[name] = file
                enabled_in[name] = []

            if not source.get('disabled', False):
                enabled_in[name].append(file)

    if errors:
        raise ValueError('Conflicting source definitions:\n  ' + '\n  '.join(errors))

    feature_by_name = { f['name']: f for f in features }

    for name, source in merged.items():
        files = enabled_in[name]
        source['disabled'] = not len(files)

        if name in exclude:
            if not source['disabled']:
                warn(f'Source <{name}> excluded by --exclude-sources')
            source['disabled'] = True

        if source['disabled']:
            continue

        root_files = find_root_files(source['root_files'])
        if not len(root_files):
            if keep_empty:
                warn(f'Warning: no ROOT files found for source <{name}> ({source["root_files"]})')
            else:
                warn(f'Warning: no ROOT files found for source <{name}> ({source["root_files"]}); disabling it')
                source['disabled'] = True
                continue

        selected:list[str] = []
        for file in files:
            selected.extend(n for n in names_of_file[file] if n not in selected)

        # keep the order of the merged list
        order = { f['name']: i for i, f in enumerate(features) }
        selected.sort(key=lambda n: order[n])

        if branch_check and len(root_files):
            sample = sorted({ root_files[0], root_files[len(root_files) // 2], root_files[-1] })
            missing = missing_items(sample, [feature_by_name[n] for n in selected])

            if len(missing):
                warn(f'Source <{name}>: {len(missing)} features are not in the ROOT files and will not be converted:')
                for n, reason in missing.items():
                    warn(f'    {n}: {reason}')

                selected = [n for n in selected if n not in missing]

        # stems only: values ending in .yaml/.json are read as file references by cutflow_parse_steering_file
        source['enabled_in'] = [osp.splitext(osp.basename(f))[0] for f in files]
        source['interpret_only'] = selected

    return list(merged.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('steering_files', nargs='+', help='one or more cutflow YAML steering files to merge, separated by spaces')
    parser.add_argument('-o', '--output', required=True, help='path of the merged steering file')
    parser.add_argument('--hypothesis', default='combined',
                        help='hypothesis of the merged file; names the throwaway <workdir>/<hypothesis>.<source>.h5 '
                             'files AnalysisCombine plans with. default: combined')
    parser.add_argument('--keep-empty-sources', action='store_true',
                        help='do not disable enabled sources whose root_files match no file')
    parser.add_argument('--no-branch-check', action='store_true',
                        help='do not remove features whose tree/branch is missing in the ROOT files of a source')
    parser.add_argument('--exclude-sources', nargs='*', default=[], metavar='SOURCE',
                        help='disable these sources, e.g. while their production is still running (converting an '
                             'incomplete file list fixes the chunking and makes later cutflow runs fail)')
    args = parser.parse_args()

    steerings = []
    for file in args.steering_files:
        with open(osp.expandvars(file), 'rt') as f:
            steerings.append((file, yaml.safe_load(f)))

    features, names_of_file = merge_features(steerings)
    sources = merge_sources(steerings, features, names_of_file, args.keep_empty_sources, not args.no_branch_check,
                            args.exclude_sources)

    combined = {
        'hypothesis': args.hypothesis,
        'sources': sources,
        'features': { 'interpret': features },
    }

    header = ('# Generated by scripts/combine_steering_features.py; features and sources only, no actions.\n'
              '# Merged from:\n' + ''.join(f'#   {osp.abspath(f)}\n' for f in args.steering_files))

    os.makedirs(osp.dirname(osp.abspath(args.output)), exist_ok=True)
    with open(args.output, 'wt') as f:
        f.write(header)
        yaml.safe_dump(combined, f, sort_keys=False, allow_unicode=True, width=160)

    warn(f'Wrote {args.output}: {len(features)} features')
    for s in sources:
        if s['disabled']:
            warn(f'    {s["name"]:<12} disabled')
        else:
            warn(f'    {s["name"]:<12} {len(s["interpret_only"]):>4} features (from {", ".join(s["enabled_in"])})')


if __name__ == '__main__':
    main()