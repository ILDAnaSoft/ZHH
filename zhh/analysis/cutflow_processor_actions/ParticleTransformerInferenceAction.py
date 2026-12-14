from ..CutflowProcessorAction import CutflowProcessorAction, CutflowProcessor
from tqdm.auto import tqdm
import numpy as np

class ParticleTransformerInferenceAction(CutflowProcessorAction):
    """Evaluates an exported ParT event classifier (zhh.nn.ParTEventClassifier, e.g. from the ETag_ParT study) for the
    events passing the cut groups <steps> and attaches the summed probability of the <signal_labels> classes as column
    <output_name>. The input columns (<Group>_<Feature>, shape (N, P)) must already be in the DataStore.

    The output columns carry the attribute cutflow_model (fingerprint of the model files); if the model changes, the
    action is no longer complete and recomputes them.

    Events are scored if they pass the cut group and every object group of the model has at least one object (e.g. a
    lepton pair was found). All other rows get <invalid_output_value>. torch is only imported when the action runs.
    """

    def __init__(self, cp:CutflowProcessor, steer:dict, model_dir:str, output_name:str, steps:list[int]=[0],
                 signal_labels:list[str]|None=None, class_outputs:bool=False, batch_size:int=4096,
                 device:str='auto', n_threads:int|None=None, invalid_output_value:float=np.nan,
                 overwrite:bool=True, **kwargs):
        """
        Args:
            cp (CutflowProcessor): _description_
            steer (dict): _description_
            model_dir (str): directory with model.json, preprocess.json, weights.pt (see zhh.nn.EventClassifier)
            output_name (str): column for the summed probability of the signal_labels classes
            steps (list[int]): the events passing all these cut groups are scored. Defaults to [0] (after the
                               preselection)
            signal_labels (list[str]|None): classes counted as signal. Defaults to the last label of the model
            class_outputs (bool): if True, also write the probability of each class as <output_name>#<label>
            batch_size (int): events per forward pass
            device (str): 'auto' (cuda if available), 'cpu' or 'cuda'
            n_threads (int|None): torch CPU threads; None keeps the torch default
            invalid_output_value (float): value of rows that are not scored. Defaults to NaN
            overwrite (bool): overwrite existing output columns without asking
        """
        
        super().__init__(cp, steer)

        from zhh.nn.EventClassifier import ParTEventClassifier

        self._clf = ParTEventClassifier(model_dir)
        self._output_name = output_name
        self._steps = list(steps)

        labels = self._clf.labels
        self._signal_labels = list(signal_labels) if signal_labels is not None else [labels[-1]]
        unknown = set(self._signal_labels) - set(labels)
        if unknown:
            raise ValueError(f'Unknown signal labels {sorted(unknown)}; the model has {labels}')

        self._class_outputs = class_outputs
        self._batch_size = batch_size
        self._device = device
        self._n_threads = n_threads
        self._invalid_output_value = invalid_output_value
        self._overwrite = overwrite
        self._fingerprint = self._clf.fingerprint()

    def outputColumns(self)->list[str]:
        cols = [self._output_name]

        if self._class_outputs:
            cols += [f'{self._output_name}#{label}' for label in self._clf.labels]
        return cols

    def run(self):
        if self._n_threads is not None:
            import torch
            torch.set_num_threads(self._n_threads)

        labels = self._clf.labels
        signal_idx = [labels.index(l) for l in self._signal_labels]

        for source in self._cp.getSources():
            store = source.getStore()
            store.resetView()

            missing = [c for c in self._clf.requiredColumns() if c not in store]
            if len(missing):
                raise ValueError(f'Source <{source.getName()}> lacks the input columns {missing[:5]}{" ..." if len(missing) > 5 else ""}')

            selected = self._cp.getEventMaskByName(source.getName(), self._steps, split=None).copy()
            for c in self._clf.maskColumns():
                selected &= np.asarray(store[c]).astype(bool).any(axis=1)
            rows = np.flatnonzero(selected)

            print(f'ParticleTransformerInference: scoring {len(rows)}/{len(selected)} events of source <{source.getName()}> '
                  f'with {self._clf}')

            outputs = {c: np.full(len(selected), self._invalid_output_value, dtype=np.float32) for c in self.outputColumns()}

            if len(rows):
                columns = {}
                for c in tqdm(self._clf.requiredColumns(), desc='Loading input columns'):
                    columns[c] = np.asarray(store[c])[rows]

                probs = self._clf.predict(columns, batch_size=self._batch_size, device=self._device)
                del columns

                outputs[self._output_name][rows] = probs[:, signal_idx].sum(axis=1)
                if self._class_outputs:
                    for i, label in enumerate(labels):
                        outputs[f'{self._output_name}#{label}'][rows] = probs[:, i]

            for c, values in outputs.items():
                store[c] = values
            store.itemsSnapshot(items=list(outputs), overwrite=self._overwrite)
            self.writeFingerprint(store)

    def writeFingerprint(self, store):
        import h5py

        with h5py.File(store._h5_file, 'a') as hf:
            for c in self.outputColumns():
                hf[c].attrs['cutflow_model'] = self._fingerprint

    def hasCurrentOutputs(self, store)->bool:
        import h5py

        if any(c not in store for c in self.outputColumns()):
            return False
        with h5py.File(store._h5_file, 'r') as hf:
            return all(c in hf and hf[c].attrs.get('cutflow_model') == self._fingerprint for c in self.outputColumns())

    def complete(self)->bool:
        for source in self._cp.getSources():
            if not self.hasCurrentOutputs(source.getStore()):
                return False
            
        return True

    def reset(self):
        for source in self._cp.getSources():
            store = source.getStore()

            for c in self.outputColumns():
                if store.hasProperty(c):
                    store.removeProperty(c)
