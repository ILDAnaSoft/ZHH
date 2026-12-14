"""Inference of exported ParT event-taggers (ETag; e.g. llHH vs llqqH).

An exported model is a directory with
    model.json       spec: nn_type, nn_kwargs, input_order, inputs (group -> length, vars), labels
    preprocess.json  standardization per input group (format of MarlinMLFlavorTagging's TorchDataProvider)
    weights.pt       state_dict

The input variables are columns named <Group>_<Feature> (shape (N, P)).
Preprocessing is identical to the training (weaver 'auto': (x - median) * norm_factor, clipped, NaN -> 0, padded
objects -> 0). torch is only imported when the model is evaluated.
"""

import json, os, os.path as osp, shutil
import numpy as np

MODEL_FORMAT = 'zhh.nn.ParTEventClassifier/1'
# model string used for versioning; higher versions break backwards compatability

def mask_group_for(group:str, groups)->str|None:
    """jet4_features -> jet4_mask (if that group exists), as in the training"""

    name = f'{group.split("_")[0]}_mask'
    return name if name in groups else None

class ParTEventClassifier:
    def __init__(self, model_dir:str):
        self.model_dir = osp.expandvars(model_dir)

        with open(osp.join(self.model_dir, 'model.json')) as jf:
            self.spec:dict = json.load(jf)
            
        if self.spec.get('format') != MODEL_FORMAT:
            raise ValueError(f'{self.model_dir}/model.json has unknown format <{self.spec.get("format")}>')
        
        with open(osp.join(self.model_dir, 'preprocess.json')) as jf:
            self.preprocess:dict = json.load(jf)

        self.input_order:list[str] = self.spec['input_order']
        self.inputs:dict[str, dict] = self.spec['inputs']
        self.labels:list[str] = self.spec['labels']
        self._model = None
        self._device = None

    def __repr__(self):
        return f'ParTEventClassifier({self.spec.get("name")}, {self.spec["nn_type"]}, labels={self.labels})'

    def fingerprint(self)->str:
        """hash of model.json, preprocess.json and weights.pt; identifies the model a column was computed with"""
        import hashlib

        h = hashlib.sha1()
        for f in ('model.json', 'preprocess.json', 'weights.pt'):
            with open(osp.join(self.model_dir, f), 'rb') as bf:
                h.update(bf.read())
        
        return h.hexdigest()[:16]

    def requiredColumns(self)->list[str]:
        """input columns in the order of first appearance"""
        cols = []
        for g in self.input_order:
            for v in self.inputs[g]['vars']:
                if v not in cols:
                    cols.append(v)
        
        return cols

    def maskColumns(self)->list[str]:
        return [self.inputs[g]['vars'][0] for g in self.input_order if g.endswith('_mask')]

    def prepareInputs(self, columns:dict[str, np.ndarray])->dict[str, np.ndarray]:
        """columns: name -> (N, P) arrays (P = the length of the group). Returns group -> (N, C, P) float32 arrays,
        preprocessed as in the training."""
        raw = {}
        for g in self.input_order:
            length = self.inputs[g]['length']
            arrs = []
            for v in self.inputs[g]['vars']:
                a = np.asarray(columns[v])
                if a.ndim == 1:
                    a = a[:, None]
                if a.shape[1] != length:
                    raise ValueError(f'Column <{v}> has {a.shape[1]} entries per event, expected {length} (group {g})')
                arrs.append(a)
            raw[g] = np.stack(arrs, axis=1)

        out = {}
        for g in self.input_order:
            if g.endswith('_mask'):
                out[g] = raw[g].astype(np.float32)
                continue
            info = self.preprocess[g]['var_infos']
            names = self.preprocess[g]['var_names']
            if names != list(self.inputs[g]['vars']):
                raise ValueError(f'preprocess.json and model.json disagree on the variables of group <{g}>')
            par = lambda key: np.array([info[n][key] for n in names], dtype=np.float32)[None, :, None]

            x = ((raw[g].astype(np.float32) - par('median')) * par('norm_factor')).clip(par('lower_bound'), par('upper_bound'))
            x[~np.isfinite(x)] = 0.
            mg = mask_group_for(g, self.input_order)
            if mg is not None:
                x *= raw[mg][:, 0, :].astype(bool)[:, None, :].astype(np.float32)  # zero padded objects
            out[g] = x
        
        return out

    def model(self, device:str='auto'):
        """loads the torch model"""

        import warnings
        import torch
        from .ParticleTransformerModels import create_model

        # FlavorTag's ParT passes a bool key_padding_mask together with a float attn_mask (pair embedding)
        warnings.filterwarnings('ignore', message='Support for mismatched key_padding_mask and attn_mask')

        if device == 'auto':
            device = 'cuda' if torch.cuda.is_available() else 'cpu'

        if self._model is None or self._device != device:
            model = create_model(self.spec['nn_type'], self.input_order, self.inputs, len(self.labels), self.spec.get('nn_kwargs'))
            state = torch.load(osp.join(self.model_dir, 'weights.pt'), map_location=device, weights_only=True)
            model.load_state_dict(state)
            model.eval()
            self._model = model.to(device)
            self._device = device
        
        return self._model

    def predict(self, columns:dict[str, np.ndarray], batch_size:int=4096, device:str='auto')->np.ndarray:
        """Class probabilities (N, len(labels)) for the given input columns (see prepareInputs)."""

        import torch
        from tqdm.auto import tqdm

        inputs = self.prepareInputs(columns)
        model = self.model(device)
        n = len(next(iter(inputs.values())))
        out = np.zeros((n, len(self.labels)), dtype=np.float32)

        with torch.no_grad():
            for start in tqdm(range(0, n, batch_size), desc='ParT inference'):
                batch = [torch.from_numpy(inputs[g][start:start + batch_size]).to(self._device) for g in self.input_order]
                out[start:start + batch_size] = torch.softmax(model(*batch).float(), dim=1).cpu().numpy()
        
        return out

def export_etag_run(cfg:dict, out_dir:str, checkpoint:str|None=None)->str:
    """Exports a trained ETag_ParT run (its parsed config dict) to a model directory readable by ParTEventClassifier.
    Only uses the config and the files of cfg['output_dir'] (preprocess.json, checkpoints/best.pt, summary.json)."""

    run_dir = cfg['output_dir']
    checkpoint = checkpoint or osp.join(run_dir, 'checkpoints', 'best.pt')

    order = cfg['nn']['input_order']
    spec = {
        'format': MODEL_FORMAT,
        'name': cfg['name'],
        'nn_type': cfg['nn']['type'],
        'nn_kwargs': cfg['nn'].get('extra_kwargs', {}),
        'input_order': order,
        'inputs': {g: {'length': cfg['inputs'][g]['length'],
                       'vars': [v if isinstance(v, str) else v[0] for v in cfg['inputs'][g]['vars']]} for g in order},
        'labels': cfg['labels']['value'],
        'source': {'run_dir': osp.abspath(run_dir), 'checkpoint': osp.abspath(checkpoint)},
    }

    summary = osp.join(run_dir, 'summary.json')
    if osp.isfile(summary):
        with open(summary) as jf:
            spec['source']['summary'] = json.load(jf)

    os.makedirs(out_dir, exist_ok=True)

    with open(osp.join(out_dir, 'model.json'), 'w') as jf:
        json.dump(spec, jf, indent=2)

    shutil.copyfile(osp.join(run_dir, 'preprocess.json'), osp.join(out_dir, 'preprocess.json'))
    shutil.copyfile(checkpoint, osp.join(out_dir, 'weights.pt'))

    return out_dir
