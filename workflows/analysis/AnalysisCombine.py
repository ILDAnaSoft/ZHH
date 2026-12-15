# coding: utf-8

import hashlib, json, os, os.path as osp
from typing import Any, cast

import law, luigi

from hep_workflows.framework import BaseWorkflowTask, HTCondorWorkflow

class AnalysisCombine(BaseWorkflowTask, HTCondorWorkflow, law.LocalWorkflow):
    """Converts the TTree branches requested by the features of a cutflow YAML steering file
    from ROOT files to HDF5 on HTCondor. Does the same conversion as cutflow_provision_features,
    but submits one job per chunk of ROOT files instead of using a local ProcessRunner.

    For each enabled source, cutflow_provision_features(..., return_feature_conversions=True)
    returns the items (TTree branches) that are not converted yet. They are planned with
    GroupedConversionPlan, and every conversion task of the plan becomes one branch: a job
    opens each ROOT file of its chunk once and writes one item.<chunk>.h5 per pending item.
    So a source with M chunks and N missing features gives M jobs (*NOT* N * M).

    The branch map is built once, by the submitting process, and saved as JSON under
    local_path(). Jobs read it from there and never plan again. Planning again in the middle of
    a run would not give the same result: partially converted items make
    ROOT2HDF5Converter.checkExisting() raise. The JSON also keeps the expanded paths, so jobs
    don't need $CONF_SUFFIX or $hypothesis.

    The jobs only write the item chunks. The virtual datasets in the per-source HDF5 files
    (ds_path) and their .meta.json are created by the next local cutflow run (potentially with
    the --discover-datasets option). It then finds all items converted and only links them.

    Usage (from the directory you run the cutflow in, which sets the default ds_path):
        law run AnalysisCombine --steer $REPO_ROOT/config/mmHHbbbb.yaml --poll-interval=60sec
    """

    steer = luigi.Parameter(
        description='path to the cutflow YAML steering file, e.g. $REPO_ROOT/config/mmHHbbbb.yaml')

    workdir = luigi.Parameter(
        default='',
        description='directory the cutflow is run from; ds_path of sources without an explicit '
                    'ds_path defaults to <workdir>/<hypothesis>.<source>.h5, exactly as with the '
                    'cutflow CLI. default: the current working directory')

    chunk_size = luigi.IntParameter(
        default=128,
        description='ROOT files per job for items that have not been converted at all yet; '
                    'existing items keep their chunking. default: 128')

    read_size = luigi.IntParameter(
        default=0,
        description='ROOT files a job holds in memory at a time; 0 chooses it from the number '
                    'of items to convert (see GroupedConversionPlan). default: 0')

    plan_id = luigi.Parameter(
        default='',
        description='identifies the conversion plan; derived from the features, sources, workdir '
                    'and chunk_size if empty. Do not set by hand')

    # law passes all parameters to the jobs, so the values resolved here
    # (absolute paths, plan_id) are the same on the submitting machine and on the workers
    @classmethod
    def modify_param_values(cls, params):
        params = super().modify_param_values(params)

        if params.get('steer'):
            params['steer'] = osp.abspath(osp.expandvars(str(params['steer'])))

        params['workdir'] = osp.abspath(osp.expandvars(str(params.get('workdir') or os.getcwd())))

        if not params.get('plan_id') and params.get('steer'):
            params['plan_id'] = cls.compute_plan_id(params['steer'], params['workdir'],
                                                    int(params.get('chunk_size', 128)),
                                                    int(params.get('read_size', 0)))

        return params

    @staticmethod
    def compute_plan_id(steer:str, workdir:str, chunk_size:int, read_size:int)->str:
        """Hash of everything the plan depends on. Only features and sources count, so editing
        e.g. cuts or actions in the steering file keeps the plan (and its job bookkeeping).
        Environment variables are hashed unexpanded, so the result is the same on every machine.
        """

        import yaml

        with open(steer, 'rt') as f:
            parsed = yaml.safe_load(f)

        relevant = {
            'hypothesis': parsed.get('hypothesis'),
            'features': parsed.get('features'),
            'sources': parsed.get('sources'),
            'workdir': workdir,
            'chunk_size': chunk_size,
            'read_size': read_size,
        }

        return hashlib.sha1(json.dumps(relevant, sort_keys=True, default=str).encode()).hexdigest()[:10]

    def local_path(self, *path):
        stem = osp.splitext(osp.basename(str(self.steer)))[0]
        parts = ('$DATA_PATH', self.__class__.__name__, '_conversion', f'{stem}.{self.plan_id}') + path

        return osp.join(*map(str, parts))

    def plan_file(self)->str:
        return osp.expandvars(self.local_path('branch_map.json'))

    # ---- branch map -------------------------------------------------------------------------

    _plan_cache:dict[str, dict] = {}

    def load_plan(self)->dict:
        path = self.plan_file()

        if path not in self._plan_cache:
            if not osp.isfile(path):
                self.build_plan(path)

            with open(path, 'rt') as jf:
                self._plan_cache[path] = json.load(jf)

        return self._plan_cache[path]

    def build_plan(self, path:str):
        """Runs cutflow_provision_features for every enabled source and writes the conversion
        tasks of all sources to path. Runs on the submitting machine only.
        """

        from zhh.util.cutflow_parse import cutflow_parse_steering_file, cutflow_provision_features
        from zhh.data.ROOT2HDF5Converter import ROOT2HDF5Converter, GroupedConversionPlan

        steer = cutflow_parse_steering_file(str(self.steer))
        interpretations = steer['features']['interpret'] if 'interpret' in steer.get('features', {}) else []

        branches:list[dict[str, Any]] = []
        sources:list[dict[str, Any]] = []

        for source_spec in steer['sources']:
            name = source_spec['name']

            if source_spec.get('disabled', False) == True or not len(interpretations):
                continue

            items_path = osp.expandvars(source_spec['path'])
            ds_path = source_spec['ds_path'] if 'ds_path' in source_spec else f'{self.workdir}/{steer["hypothesis"]}.{name}.h5'
            ds_path = osp.expandvars(ds_path)

            # optional per-source subset of the features (by name), written by
            # scripts/combine_steering_features.py when merging several steering files
            source_interpretations = interpretations
            if 'interpret_only' in source_spec:
                only = set(source_spec['interpret_only'])
                source_interpretations = [f for f in interpretations if f.get('name') in only]

                if not len(source_interpretations):
                    continue

            self.publish_message(f'Planning conversion for source <{name}>')

            result = cutflow_provision_features(source_interpretations, source_spec['root_files'],
                                                items_path=items_path, ds_path=ds_path,
                                                integrity_check=True, return_feature_conversions=True)
            if result is None:
                continue

            root_files, bname, ds_path, to_sync = result

            if not len(to_sync):
                continue

            # same as the local conversion in cutflow_provision_features
            converters:list[ROOT2HDF5Converter] = []
            for name_, tree, branch, dtype, nan_to, clamp_min, clamp_max in to_sync:
                converters.append(ROOT2HDF5Converter(root_files, ds_path, tree, branch,
                                    osp.expandvars(f'{bname}/{tree}.{branch.replace("/", ".")}/item'), name_, dtype,
                                    clamp=(clamp_min, clamp_max), nan_to=nan_to))

            plan = GroupedConversionPlan(converters, check_existing=True, use_vds=True,
                                         chunk_size=int(self.chunk_size),
                                         read_size=int(self.read_size) or None)

            for task in plan.conversion_tasks:
                chunk_idx, files, read_size, item_specs = cast(tuple, task._args)[0]

                branches.append({
                    'source': name,
                    'chunk_idx': chunk_idx,
                    'files': files,
                    'read_size': read_size,
                    'items': item_specs,
                })

            sources.append({
                'name': name,
                'ds_path': ds_path,
                'items': [f'{tree}.{branch} -> {name_}' for name_, tree, branch, *_ in to_sync],
                'n_chunks': len(plan.conversion_tasks),
            })

        os.makedirs(osp.dirname(path), exist_ok=True)

        # write atomically, so a job never reads a half-written plan
        with open(f'{path}.tmp', 'wt') as jf:
            json.dump({ 'steer': str(self.steer), 'sources': sources, 'branches': branches }, jf)

        os.replace(f'{path}.tmp', path)

        for source in sources:
            self.publish_message(f'Source <{source["name"]}>: {len(source["items"])} items in {source["n_chunks"]} jobs')

    def create_branch_map(self)->dict[int, dict]:
        return dict(enumerate(self.load_plan()['branches']))

    # ---- outputs ----------------------------------------------------------------------------

    def output(self):
        # written only after all items of the chunk were written and closed successfully;
        # the item files themselves are written in place and may be incomplete after a crash
        return self.local_target('chunks', f'{self.branch}.json')

    def workflow_branch_outputs(self):
        # see hep_workflows.framework.BranchMapOutputProxyMixin
        return { branch: self.local_target('chunks', f'{branch}.json') for branch in self.get_branch_map() }

    # ---- execution --------------------------------------------------------------------------

    def run(self):
        from zhh.data.ROOT2HDF5Converter import per_chunk_grouped

        data = cast(dict, self.branch_data)

        # JSON turns the tuples of GroupedItemSpec into lists
        items = [(tree, branch, output_file, overwrite, dtype, tuple(clamp), nan_to, keep_dim)
                 for tree, branch, output_file, overwrite, dtype, clamp, nan_to, keep_dim in data['items']]

        self.publish_message(f'Converting {len(items)} items from {len(data["files"])} files '
                             f'(source <{data["source"]}>, chunk {data["chunk_idx"]})')

        chunk_idx, results = per_chunk_grouped((data['chunk_idx'], data['files'], data['read_size'], items))

        output = self.output()
        cast(law.LocalDirectoryTarget, output.parent).touch()

        output.dump({
            'source': data['source'],
            'chunk_idx': chunk_idx,
            'results': { str(i): [list(map(int, shape)), str(dtype)] for i, (shape, dtype) in results.items() },
        }, formatter='json')
