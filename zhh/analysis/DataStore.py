from ..util.LazyTablelike import MixedLazyTablelike
import numpy as np
import h5py
import os.path as osp
from dataclasses import dataclass
from tqdm.auto import tqdm
from math import ceil
from typing import Any, cast
from .TTreeInterface import FinalStateCounts, FSC_KEYS, FSC_LABELS

class ReadonlyWriteAttempt(Exception):
    pass

class DATA_STORE_STATES:
    UNINITALIZED = 0
    READY = 10
    INITIALIZED_AND_READY = 20

DataStoreStates = DATA_STORE_STATES()    

class DataStore(MixedLazyTablelike):
    cache:dict[str, np.ndarray] = {}
    
    def __init__(self, h5_file:str, final_states:bool=True,
                 in_memory:list[str]=[],
                 in_memory_writable:list[str]=[],
                 n_jets:int|None=None,
                 h5_readonly:bool=False,
                 with_default_handler:bool=False):

        with h5py.File(h5_file) as hf:
            r_size = int(hf.attrs.get('nrows', 0))
            hf_keys = hf.keys()

            init_done = all([ item in hf_keys for item in ['event_category', 'pid', 'weight'] ])

            # 4 for lepton+neutrino channel, 6 for hadron channel
            if n_jets is None:
                n_jets = 0
                while f'jet{n_jets+1}_m' in hf_keys:
                    n_jets += 1
        
        if not r_size:
            raise Exception(f'The dataset file at {h5_file} seems corrupted. Please regenerate it')
        
        super().__init__(r_size)
        
        # this attaches the properties of the TTree
        self._h5_file = h5_file
        self._h5_readonly = h5_readonly
        self._in_memory = in_memory
        self._state = DataStoreStates.UNINITALIZED

        # only for development purposes
        if with_default_handler: 
            self._defaultHandler = self.fetch
        
        # readonly
        self['process'] = lambda intf: self.fetch('process')
        self['event'] = lambda intf: self.fetch('event')
            
        if final_states:
            from .PreselectionAnalysis import fs_columns
            
            for i in range(len(fs_columns)):
                self[fs_columns[i]] = NamedHDF5Mapping(self._h5_file, f'final_state_counts.dim{i}')
        
        self['sumBTags'] = lambda intf: ( np.sum( [ intf[f'bmax{i}'] for i in range(1, n_jets + 1) ], axis=0 ) )

        self['yminus_mod100'] = lambda intf: np.mod(intf['yminus2'], 100)
        self.propsFromFile()
        
        if not init_done:
            self.itemsInitialize(n_jets)
            self._state = DataStoreStates.INITIALIZED_AND_READY
        else:
            if len(in_memory_writable):
                for item in in_memory_writable:
                    self[item] = self.fromFile(item)[:]

            self._state = DataStoreStates.READY

    def fetch(self, key:str):                
        if key in self._in_memory:
            if key in self.cache:
                return self.cache[key]
            else:
                self.cache[key] = self.fromFile(key)
                return self.cache[key]
        else:
            # take value and dtype from HDF5
            return self.fromFile(key)

    def fromFile(self, prop:str)->np.ndarray:        
        with h5py.File(self._h5_file) as hf:
            return cast(h5py.Dataset, hf[prop])[:]

    def fromFileRange(self, prop:str, idx_or_mask)->np.ndarray:
        with h5py.File(self._h5_file) as hf:
            return cast(h5py.Dataset, hf[prop])[idx_or_mask]
    
    def itemsInitialize(self, n_jets:int):
        # writable
        self['event_category'] = np.zeros(len(self), dtype=np.uint8)
        
        # writable; attached by DataSource.weight()
        self['pid'] = np.zeros(len(self), dtype=np.uint32)
        self['weight'] = np.nan*np.ones(len(self), dtype=np.float32)
        
        jet_masses = np.zeros((len(self), n_jets), dtype=np.float32)

        for i in range(n_jets):
            #print(f'Fetching jet{i}_m')
            jet_masses[:, i] = self[f'jet{i+1}_m']
            
        jet_masses.sort(axis=1)
        
        for i in range(n_jets):
            #print(f'Assigning jet{i}_m')
            self[f'jet{i+1}_m'] = jet_masses[:, i]
    
    def propsFromFile(self):
        """Fetches data from the HDF5 file and attaches them as props to the DataStore
        for lazy-loading. Used together with itemsSnapshot
        """

        existing_keys = list(self._props.keys())

        with h5py.File(self._h5_file, 'r') as hf:
            for key in hf.keys():
                if key not in existing_keys:
                    self._props[key] = NamedHDF5Mapping(self._h5_file, key)
    
    def removeProperty(self, prop:str):
        del self._props[prop]
        
        with h5py.File(self._h5_file, 'a') as hf:
            del hf[prop]

    def itemsSnapshot(self, overwrite:bool=False, items:list[str]|None=None):
        """Saves a snapshot of all or a list of registered items to the HDF5 file.

        Args:
            overwrite (bool, optional): if False, each time a value would be overwritten,
                                        the used will be asked for confirmation via input().
                                        if True, will overwrite without further confirmation.
                                        Defaults to False.
            items (list[str] | None, optional): if None, all items are selected for saving.
                                                if a list of strings, only these are selected.
                                                Defaults to None.

        Raises:
            Exception: _description_
        """
        
        if items is None:
            items = list(self._items.keys())

        if self._h5_readonly:
            print(f'Info: Not saving items to HDF5 store at {self._h5_file} because it should be opened in readonly mode:', items)
            return
            
        print(f'Writing items <{", ".join(items)}> to file {self._h5_file}')
        
        with h5py.File(self._h5_file, 'a') as hf:
            for item in (pbar := tqdm(items)):
                value = self[item]
                pbar.set_description(f'Processing {item}...')

                if item in hf.keys():
                    cont = 'y' if overwrite else input(f'Item <{item}> already exists. ' +
                                                       'Should it be overwritten? (y=yes, n=skip, a=abort)')
                    match cont.lower():
                        case 'y':
                            pbar.set_description(f'Overwriting <{item}>')
                            del hf[item]
                        case 'n':
                            pbar.set_description(f'Skipping <{item}>')
                            continue
                        case _:
                            raise Exception(f'Item <{item}> already exists')
                pass

                dset = hf.create_dataset(item, value.shape, dtype=value.dtype, compression='gzip')
                dset[:] = value

class NamedHDF5Mapping:
    def __init__(self, file, item):
        self._file = file
        self._item = item
    
    def __call__(self, *args: Any, **kwds: Any) -> Any:
        with h5py.File(self._file, 'r') as hf:
            return cast(h5py.Dataset, hf[self._item])[:]

def parse_final_state_counts(store:DataStore)->FinalStateCounts:
    store.resetView()

    if 'fsc_coded' in store.keys():
        # load fsc from fsc_coded 
        fsc = FinalStateCounts.from_encoded(store['fsc_coded'])
    else:
        # load fsc from hdf files
        data = {
            'n_d': store['Nd'],
            'n_u': store['Nu'],
            'n_s': store['Ns'],
            'n_c': store['Nc'],
            'n_b': store['Nb'],
            'n_t': store['Nt'],
            'n_ve'  : store['Nv1'],
            'n_vmu' : store['Nv2'],
            'n_vtau': store['Nv3'],
            'n_e'  : store['Ne1'],
            'n_mu' : store['Ne2'],
            'n_tau': store['Ne3'],
            'n_b_from_higgs': store['n_b_from_higgs']
        }

        data['n_q']           = data['n_d'] + data['n_u'] + data['n_s'] + data['n_c'] + data['n_b'] + data['n_t']
        data['n_neutral_lep'] = data['n_ve'] + data['n_vmu'] + data['n_vtau']
        data['n_charged_lep'] = data['n_e'] + data['n_mu'] + data['n_tau']
        
        fsc = FinalStateCounts(**data)

    if not 'fsc_coded' in store.keys():
        store['fsc_coded'] = fsc.encode()
        store.itemsSnapshot(True, ['fsc_coded'])

    return fsc

class StoreLikeUproot(MixedLazyTablelike):
    def __init__(self, tree):
        """Provides a shim for DataStore-like access on uproot TTrees

        Args:
            tree (_type_): _description_
        """
        super().__init__(tree.num_entries)

        self.tree = tree

        def loadPropFromTree(prop:str):
            name = prop[0] if isinstance(prop, tuple) else prop
            dtype = prop[1] if isinstance(prop, tuple) else None
    
            return np.array(self.tree[name].array(), dtype=dtype)

        # register all TBranches as props
        for key in tree.keys():
            self[key] = lambda store, prop=key: loadPropFromTree(prop)

    def keys(self):
        return self.tree.keys()

class StoreLikeNumpy(MixedLazyTablelike):
    def __init__(self, array:np.ndarray):
        """Provides a shim for DataStore-like access on structured numpy arrays

        Args:
            tree (_type_): _description_
        """
        if not len(array) or not len(array.dtype):
            raise Exception('Only numpy structured arrays of non-zero size are supported')

        super().__init__(len(array))

        self.array = array

        # register all TBranches as props
        for key in array.dtype.names:
            self[key] = lambda store, prop=key: self.array[prop]

    def keys(self):
        return list(self.array.dtype.names)