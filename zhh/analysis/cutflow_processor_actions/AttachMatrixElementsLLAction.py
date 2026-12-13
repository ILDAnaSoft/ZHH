from ..CutflowProcessorAction import CutflowProcessorAction, CutflowProcessor
from tqdm.auto import tqdm
import numpy as np
import os.path as osp

class CandidateRows:
    """Mapping column -> values at the rows idx (sorted) of a DataStore. Columns in its HDF5 file are read only in
    the row blocks that contain candidates, so few candidates of a large source (e.g. 4flh) do not load the full
    columns. The rows are read as contiguous blocks of block_rows rows, and the candidates are then selected with
    numpy."""
    
    def __init__(self, store, idx:np.ndarray, max_fraction:float=0.1, block_rows:int=1_000_000):
        self._store = store
        self._idx = np.asarray(idx)
        self._partial = len(idx) < max_fraction * len(store)
        self._mask = None
        self._block_rows = block_rows

    def keys(self):
        return self._store.keys()

    def _fromFileBlocks(self, key):
        import h5py

        with h5py.File(self._store._h5_file, 'r') as hf:
            if key not in hf:
                raise KeyError(key)

            dset = hf[key]
            out = np.empty((len(self._idx),) + dset.shape[1:], dtype=dset.dtype)
            # candidate positions where each block of block_rows rows starts; empty blocks are skipped
            starts = np.searchsorted(self._idx, np.arange(0, len(dset) + self._block_rows, self._block_rows))

            for b in range(len(starts) - 1):
                lo, hi = starts[b], starts[b + 1]
                if lo == hi:
                    continue

                first, last = int(self._idx[lo]), int(self._idx[hi - 1])
                out[lo:hi] = dset[first:last + 1][self._idx[lo:hi] - first]

        return out

    def __getitem__(self, key):
        if self._partial and not self._store.hasItem(key):
            try:
                return self._fromFileBlocks(key)
            except KeyError:
                pass
        if self._mask is None:
            self._mask = np.zeros(len(self._store), dtype=bool)
            self._mask[self._idx] = True
        return self._store[key][self._mask]

class AttachMatrixElementsLLAction(CutflowProcessorAction):
    """Attaches the ZHH vs ZZH log-likelihood ratio of a kinematic scoring model (zhh.kin_reco.Model_*) in the lepton
    channel (LL). The signal and background hypotheses are zhh.kin_reco.ZHHHypothesisLL and ZZHHypothesisLL."""

    # suffixes of the columns with the log-likelihoods of the two hypotheses (write_components)
    COMPONENT_SUFFIXES = { 'zhh': '_zhh', 'zzh': '_zzh' }

    def __init__(self, cp:CutflowProcessor, steer:dict, output_name:str, model_name:str='Model_MEM_v1',
                 model_kwargs:dict|None=None, model_file:str|dict|None=None, steps:list[int]=[],
                 write_components:bool=True, block_size:int=50000, progress:bool=True,
                 z_lepton_pdg:int=13, propagator_type:int=0, higgs_width:float=10., chunk_size:int=100000,
                 invalid_output_value:float=np.nan, overwrite:bool=True, **kwargs):
        """Attaches the log-likelihood ratio log L(ZHH) - log L(ZZH) of the model <model_name> as column <output_name>
        to the DataStore of each source. It is evaluated for the events passing selectEvents(); for all other events,
        <output_name> is set to <invalid_output_value>.

        The DataStore must contain the columns of zhh.kin_reco.KinematicDataChunk.storeKeys() (4C-fit lepton and jet
        momenta, jet flavor tags, lepton types) and those of model.requiredColumns() (e.g. the per-pairing kinematic-
        fit chi2 for Model_KinFit_v1); see the MEM features in config/mmHHbbbb.yaml.

        Args:
            cp (CutflowProcessor): _description_
            steer (dict): steering dict; beam_polarization is used as polarization of the matrix elements
            output_name (str): name of the column to write
            model_name (str): class name of the model, any descendant of zhh.kin_reco.FAKinematicScoringModel,
                              e.g. Model_MEM_v1, Model_InvMass_v2, Model_KinFit_v1 or Model_MEM_v2
            model_kwargs (dict): keyword arguments of the model constructor (e.g. A, B, C, D; for Model_MEM_v2 also
                                 tf: path of the jet-energy transfer function, to compute the Whizard integrals)
            model_file (str): file written by model.save_model(); required for models with learned parameters
                              (descendants of FAKinematicParamModel), which are not fitted here. Environment
                              variables (e.g. $DATA_PATH) are expanded. A dict is taken as the parsed file content
            steps (list[int]): only score the events passing all these cut groups ([0] = after the preselection).
                               If empty, all events with valid inputs are scored. Defaults to []
            write_components (bool): also write the log-likelihoods of the two hypotheses as columns
                                     <output_name>_zhh and <output_name>_zzh (log_ratio = zhh - zzh). Defaults to True
            block_size (int): events scored at once (progress bar granularity, memory). Defaults to 50000
            progress (bool): show progress bars. Defaults to True
            z_lepton_pdg (int): PDG ID (absolute) of the leptons from the Z decay; 13 for the muon channel
            propagator_type (int): Higgs propagator of the Physsim matrix elements (only used by models with
                                   USES_ME, i.e. Model_MEM_v1). 0 = disabled (default, as Model_MEM_v1 has its
                                   own Higgs-mass weights), 1 = Breit-Wigner with the SM width, 2 = Gaussian
            higgs_width (float): width of the Higgs propagator in GeV
            chunk_size (int): number of events per call to the Physsim matrix element code
            invalid_output_value (float): value set for events that are not scored. defaults to np.nan
            overwrite (bool): overwrite existing output columns in the HDF5 files without asking. Defaults to True
        """

        from zhh.kin_reco import FAKinematicScoringModel, MEMHypothesisBase

        super().__init__(cp, steer)

        assert(z_lepton_pdg in MEMHypothesisBase.PDG_TO_LCME_MODE)
        assert(block_size > 0)

        self._output_name = output_name
        self._model_class = FAKinematicScoringModel.byName(model_name)
        self._model_kwargs = dict(model_kwargs or {})
        # a dict is taken as the parsed content of the file
        self._model_file = osp.expandvars(model_file) if isinstance(model_file, str) else model_file
        self._steps = list(steps)
        self._write_components = write_components
        self._block_size = block_size
        self._progress = progress
        self._z_lepton_pdg = z_lepton_pdg
        self._propagator_type = propagator_type
        self._higgs_width = higgs_width
        self._chunk_size = chunk_size
        self._pol_e, self._pol_p = steer.get('beam_polarization', [-.8, .3])
        self._invalid_output_value = invalid_output_value
        self._overwrite = overwrite

        from zhh.kin_reco import FAKinematicParamModel
        if issubclass(self._model_class, FAKinematicParamModel) and model_file is None:
            raise ValueError(f'{model_name} has learned parameters; pass model_file (written by save_model())')

    def outputColumns(self)->dict[str, str]:
        """{ key: column }, key one of log_ratio, log_tot_zhh, log_tot_zzh (the latter two if write_components)"""

        columns = { 'log_ratio': self._output_name }
        if self._write_components:
            for key, suffix in self.COMPONENT_SUFFIXES.items():
                columns[f'log_tot_{key}'] = f'{self._output_name}{suffix}'
        return columns

    def createHypotheses(self):
        """(signal, background) hypotheses; Physsim matrix elements only if the model uses them"""

        from zhh.kin_reco import ZHHHypothesisLL, ZZHHypothesisLL

        settings = dict(z_lepton_pdg=self._z_lepton_pdg, compute_me=self._model_class.USES_ME,
                        pol_e=self._pol_e, pol_p=self._pol_p, higgs_prop_type=self._propagator_type,
                        higgs_prop_width=self._higgs_width, chunk_size=self._chunk_size, progress=False)

        return ZHHHypothesisLL(**settings), ZZHHypothesisLL(**settings)

    def createModel(self, signal_hypothesis, background_hypothesis):
        model = self._model_class(signal_hypothesis, background_hypothesis, **self._model_kwargs)
        if self._model_file is not None:
            model.load_model(self._model_file)
        return model

    def candidateEvents(self, source)->np.ndarray:
        """Boolean mask over all events of the store of the events to consider: those passing the cut groups
        steps, or all if steps is empty"""

        return np.asarray(self._cp.getEventMaskByName(source.getName(), self._steps, split=None), dtype=bool).copy()

    def selectEvents(self, kdc)->np.ndarray:
        """Boolean mask over the events of the chunk kdc selecting those that are scored: both leptons found and all
        momenta and flavor tags finite. Override to restrict further."""

        tags = np.stack([ ftag.tags for ftag in kdc.ftags ], axis=1) # (n, n_jets, n_flavors)
        finite = np.isfinite(kdc.momenta).all(axis=1) & np.isfinite(tags).all(axis=(1, 2))
        return kdc.mask('valid') & finite & (kdc.jet_momenta[:, :, 3] > 0).all(axis=1)

    def scoreChunk(self, kdc, model, zhh, zzh)->dict[str, np.ndarray]:
        """{ log_ratio, log_tot_zhh, log_tot_zzh } of all events of kdc"""
        
        model.prepareChunk(kdc)
        zhh.run(kdc)
        zzh.run(kdc)

        model.score(kdc)
        return { key: model._data[key] for key in ('log_ratio', 'log_tot_zhh', 'log_tot_zzh') }

    def run(self):
        from zhh.kin_reco import KinematicDataChunk, Channel

        zhh, zzh = self.createHypotheses()
        model = self.createModel(zhh, zzh)
        columns = self.outputColumns()

        for source in self._cp.getSources():
            name = source.getName()
            store = source.getStore()
            store.resetView()

            candidates = np.flatnonzero(self.candidateEvents(source))
            print(f'AttachMatrixElementsLL: loading kinematics of {len(candidates)}/{len(store)} events of source <{name}>'
                  + ('' if not len(self._steps) else f' (passing cut groups {self._steps})'))

            # float64: log ratios of matrix elements can exceed the float32 range
            outputs = { key: np.full(len(store), self._invalid_output_value, dtype=np.float64) for key in columns }

            if len(candidates):
                # only the rows of the candidates are kept in memory
                kdc_cand = KinematicDataChunk.fromDataStore(CandidateRows(store, candidates), channel=Channel.LL,
                                                            extra_columns=model.requiredColumns())
                selected = self.selectEvents(kdc_cand)
                idx = np.flatnonzero(selected)

                print(f'AttachMatrixElementsLL: scoring {len(idx)}/{len(candidates)} events of source <{name}> with '
                      f'{self._model_class.__name__} (others: invalid inputs)')

                with tqdm(total=len(idx), unit='evt', disable=not self._progress,
                          desc=f'{self._output_name} <{name}>') as pbar:
                    for start in range(0, len(idx), self._block_size):
                        block = idx[start:start + self._block_size]
                        result = self.scoreChunk(kdc_cand.select(block), model, zhh, zzh)

                        for key in columns:
                            outputs[key][candidates[block]] = result[key]
                        pbar.update(len(block))

                del kdc_cand

            # assign and save to HDF5
            for key, column in columns.items():
                store[column] = outputs[key]
            store.itemsSnapshot(items=list(columns.values()), overwrite=self._overwrite)

    def complete(self) -> bool:
        for source in self._cp.getSources():
            store = source.getStore()

            if any(column not in store for column in self.outputColumns().values()):
                return False

        return True

    def reset(self):
        for source in self._cp.getSources():
            store = source.getStore()

            for column in self.outputColumns().values():
                if store.hasProperty(column):
                    store.removeProperty(column)
