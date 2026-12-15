from collections.abc import Callable
from hep_workflows.utils.preselection_analysis import get_w_pol, get_pol_key, sample_weight
from ..processes.PolarizationCodes import PolarizationCodes
from .DataStore import DataStore, ReadonlyWriteAttempt, DataStoreStates
from zhh.analysis.TTreeInterface import FinalStateCounts
from typing import cast, TYPE_CHECKING
import json, warnings
import uproot as ur, h5py, os.path as osp, os, numpy as np

# largest relative difference of the cross-sections of the events of one (process, polarization) tolerated without
# warning, e.g. between productions of the same process integrated separately. All events of a (process, polarization)
# get the same weight, calculated with the cross-section of its first event
CROSS_SECTION_TOLERANCE = 0.005

class DataSource:
    def __init__(self, file:str, name:str, readonly:bool=False):
        """Helper class to calculate weights and prepare data for MVA.

        NEW: if fname ends with .h5, we assume we can read columnar feature data from
        it straight away (see the ROOT2HDF5Converter class). This is the recommended
        workflow. The default argument will remain for backwards compatability.

        Args:
            file (str): Path to HDF5 store file
            name (str): Name of this store.
            readonly (bool, optional): if True, will try to only use only readonly
                                       data IO. may be slower in repeated runs due
                                       to less agressive caching
        """

        self._is_ready = False
        
        self._name = name
        self._h5_file = file
        self._readonly = readonly
        
        self._npz_file = f'{osp.splitext(file)[0]}.npz'
        self._meta_file = f'{osp.splitext(file)[0]}.meta.json' # created by cutflow_parse.py
        
        # fetchData()
        self._store:DataStore|None = None
        self._size = -1
        
        # weight()
        self._processes:np.ndarray|None = None
        self._lumi_inv_ab:float = 0.
        
        # registerEventCategory(): event selection masks
        self._event_categories:dict[str, tuple[np.ndarray, int|None]] = {}
        self._event_category_resolvers:dict[str, tuple[Callable, int|None]] = {}
        self._event_category_order:list[str] = []
        self._evalutatedEventCategories = False
    
    def __repr__(self)->str:
        return f'DataSource<name={self._name}>'
    
    def __len__(self):
        return len(self.getStore())
    
    def getName(self)->str:
        return self._name
    
    def getCategoryOrder(self)->list[str]:
        return self._event_category_order

    def getCategories(self)->list[str]:
        return list(self._event_category_resolvers.keys())
    
    def initialize(self, lumi_inv_ab:float, evt_cat_default:int|None, evt_cat_order:list|None,
                    reset:bool=False):
        """Convenience function which fully initializes the DataSource. Either
        loads weights from cache or calculates them and makes them available there,
        if use_cache is True. Also evaluates the event_category column for each
        event using the categories that have been registered previously using
        registerEventCategory, and using the default and order parameter too.

        Args:
            lumi_inv_ab (float): integrated luminosity
            evt_cat_default (int | None): if None, no default category is applied
            evt_cat_order (list | None): if None, the order in which they were re-
                                        gistered is used for evaluation. if [], no
                                        category is registered after the default one
            reset (bool, optional): whether or not to delete all existing cache files.
                                    Defaults to False.
        """

        from os import unlink

        def load_from_npz():
            npz = np.load(self._npz_file)            
            self._processes = npz['processes']
            self._lumi_inv_ab = npz['lumi_inv_ab']

        # integrity check
        if osp.isfile(self._npz_file):
            assert(osp.isfile(self._h5_file))
            with h5py.File(self._h5_file) as hf:
                for key in ['event_category', 'pid', 'weight']:
                    if not key in hf.keys():
                        raise Exception(f'Inconsistent state encountered. Please delete {osp.splitext(self._h5_file)[0]}* and re-run again.')

        if self._readonly or reset or not osp.isfile(self._npz_file):
            store = self._store = DataStore(self._h5_file, final_states=True, h5_readonly=self._readonly)

            # INITIALIZED_AND_READY: data store is initialized the first time -> do event weighting
            if reset or store._state == DataStoreStates.INITIALIZED_AND_READY or not osp.isfile(self._npz_file):
                weight_data, processes = self.weight(lumi_inv_ab=lumi_inv_ab)
            
                # parses the final state counts, find the first matching category,
                # or set to default_category
                # if category_order is [], the default category is applied to all
                # events
                self.evaluateEventCategories(default_category=evt_cat_default, order=evt_cat_order)
            else:
                load_from_npz()
            
            if not self._readonly:
                # store the HDF5 file
                store.itemsSnapshot(overwrite=True)

                # store processes in NPZ file
                self.setAttribute('lumi_inv_ab', lumi_inv_ab)
                np.savez_compressed(self._npz_file, processes=processes, weight_data=weight_data, lumi_inv_ab=lumi_inv_ab)
                
        else:
            print(f'  Reading from <{self._h5_file}> and <{self._npz_file}>')

            # fetch from HDF5 and NPZ
            load_from_npz()
            self._store = DataStore(self._h5_file, final_states=True,
                                    #in_memory_writable=['pid', 'pol_code', 'weight', 'event_category'],
                                    h5_readonly=False)
    
    def getStore(self)->DataStore:
        """Returns the data store.

        Returns:
            DataStore: columnar interface to all event data
        """
        
        assert(self._store is not None)
        
        return self._store
    
    def getMeta(self)->dict:
        """Reads the meta information

        Returns:
            dict: _description_
        """
        
        with open(self._meta_file, 'rt') as jf:
            return json.load(jf)
        
    def whichFiles(self, mask:np.ndarray)->list[str]:
        """Given a binary mask, returns a list of source ROOT files the rows with mask=True correspond to.
        Useful for debugging. Consider using also store['event'] to get the event number and store['id'] for
        the ID within a store.

        Args:
            mask (np.ndarray): _description_

        Returns:
            list[str]: _description_
        """
        
        meta = self.getMeta()
        if meta.get('sizes', None) is None:
            raise Exception(f'{self._meta_file} has no rows per ROOT file (written by cutflow_discover_features); '
                            'run the cutflow once with the integrity check (and the meta file removed) to create them')
        
        ids = np.where(mask)[0]
        file_ids = np.digitize(ids, np.cumsum(meta['sizes']))
        
        return [meta['files'][id] for id in file_ids]
    
    def plotFinalStateCounts(self):
        from zhh import plot_final_state_counts 
        return plot_final_state_counts(self.getStore())

    def weight(self, lumi_inv_ab:float|None=None)->tuple[np.ndarray,np.ndarray]:
        """Extracts cross-sections and number of generated events for each
        polarization-process combination. Then calculates weights for each
        combination (processes, n x M) and event (weight_data, l x K). The
        results are given as two named numpy arrays. processes is stored in
        self._processes. Requires combine() and fetch(). Attached pid and
        weight columns to the preselection summary.

        For an unpolarized dataset, 
        
        n: number of process-polarization ("proc_pol") combinations
        M: 9 features, e.g. "cross_sec", "proc_pol", "n_events", "weight"
        
        l: number of events in Merged.root
        K: 6 features, e.g. "weight", "process", "polarization_code"

        Args:
            lumi_inv_ab (float, optional): _description_. Defaults to 2..

        Returns:
            tuple[np.ndarray,np.ndarray]: weight_data, processes
        """

        from zhh.processes import parse_polarization_code, ProcessCategories

        if lumi_inv_ab is not None:
            self._lumi_inv_ab = lumi_inv_ab

        # fetch data for weight calculation
        store = self.getStore()
        process = store['process']

        weight_data = np.zeros(len(self), dtype=[
            ('pid', 'I'),
            ('process', 'I'),
            ('polarization_code', 'B'),
            ('cross_section', 'f'),
            ('weight', 'f')])
        
        weight_data['process'] = process
        weight_data['polarization_code'] = store['pol_code']
        weight_data['cross_section'] = store['cross_section']

        # get number of processes and polarization combinations
        # and build proc-pol index
        n_combinations = 0
        unq_processes = np.unique(weight_data['process'], return_counts=True)
        for proc in unq_processes[0]:
            n_combinations += np.unique(weight_data[weight_data['process'] == proc]['polarization_code']).size    

        processes = np.zeros(n_combinations, dtype=[
            ('pid', 'I'), # id as in ProcessCategories
            ('process', '<U60'), # string name of process
            ('proc_pol', '<U64'),
            ('pol_e', 'i'),
            ('pol_p', 'i'),
            ('polarization_code', 'B'),
            ('cross_sec', 'f'),
            ('n_events', 'I'),
            ('weight', 'f')])

        idx = 0
        for proc in unq_processes[0]:
            proc = int(proc)
            for polarization_code in np.unique(weight_data[weight_data['process'] == proc]['polarization_code']):
                mask = (weight_data['process'] == proc) & (weight_data['polarization_code'] == polarization_code)
                
                process_name = ProcessCategories.inverted[proc]
                Pem, Pep = parse_polarization_code(polarization_code)

                cross_secs = weight_data[mask]['cross_section']
                cross_sec = cross_secs[0]
                n_gen = np.sum(mask)

                lowest, highest = float(np.min(cross_secs)), float(np.max(cross_secs))
                if highest - lowest > CROSS_SECTION_TOLERANCE * abs(cross_sec):
                    values, counts = np.unique(cross_secs, return_counts=True)
                    order = np.argsort(counts)[::-1][:5]
                    warnings.warn(f'Process {process_name} with Pol e{"L" if Pem == -1 else "R"}.p{"L" if Pep == -1 else "R"}: '
                                  f'the cross-sections of its events differ by {(highest - lowest) / abs(cross_sec):.2%} (from '
                                  f'{lowest:.6E} to {highest:.6E}), more than {CROSS_SECTION_TOLERANCE:.1%}. Using {cross_sec:.6E} '
                                  'for all events. Most common values (events): ' +
                                  ', '.join(f'{values[i]:.6E} ({counts[i]})' for i in order))

                w_pol = get_w_pol(Pem, Pep)
                wt = sample_weight(cross_sec, (Pem, Pep), n_gen, self.getIntegratedLuminosity())
                
                print(f'Process {process_name:12} with Pol e{"L" if Pem == -1 else "R"}.p{"L" if Pep == -1 else "R"}'+
                      f' has {n_gen:9} events xsec={cross_sec:.3E} wt={wt:.4E} (wt_pol={w_pol:.3E})')
                procpol = f'{process_name}_{get_pol_key(Pem, Pep)}'
                
                processes[idx]['process'] = process_name
                processes[idx]['proc_pol'] = procpol
                processes[idx]['pol_e'] = Pem
                processes[idx]['pol_p'] = Pep
                processes[idx]['polarization_code'] = polarization_code
                processes[idx]['cross_sec'] = cross_sec
                processes[idx]['n_events'] = n_gen
                processes[idx]['weight'] = wt
                processes[idx]['pid'] = proc
                
                weight_data['weight'][mask] = wt
                weight_data['pid'][mask] = proc
                
                idx += 1
                
        self.getStore()['pid'] = weight_data['pid']
        self.getStore()['weight'] = weight_data['weight']
        self._processes = processes
                
        return weight_data, processes
    
    def getAttribute(self, name:str, if_not_exists=None):
        with h5py.File(self._h5_file) as hf:
            return hf.attrs[name] if name in hf.attrs else if_not_exists                 
        
    def setAttribute(self, name:str, value):
        with h5py.File(self._h5_file, 'a') as hf:
            hf.attrs[name] = value
    
    def getIntegratedLuminosity(self)->float:
        """Returns the luminosity in ab^-1.

        Returns:
            float: luminosity
        """
        
        assert(self._lumi_inv_ab > 0.)
        
        return self._lumi_inv_ab
    
    def getProcesses(self)->np.ndarray:
        """Returns the processes array.

        Returns:
            np.ndarray: processes
        """
        
        assert(self._processes is not None)
        
        return self._processes

    def printProcesses(self):
        for proc in self.getProcesses():
            process_name = proc['process']
            Pem = proc['pol_e']
            Pep = proc['pol_p']
            n_gen = proc['n_events']
            cross_sec = proc['cross_sec']
            wt = proc['weight']

            print(f'Process {process_name:12} with Pol e{"L" if Pem == -1 else "R"}.p{"L" if Pep == -1 else "R"} has'+
                  f' {n_gen:9} events xsec={cross_sec:.3E} wt={wt:.3E}')
    
    def getFinalStateCounts(self)->FinalStateCounts:
        """Returns the final state counts array.

        Returns:
            np.ndarray: final state counts
        """
        
        from .DataStore import parse_final_state_counts
        
        assert(self._store is not None)
        
        return parse_final_state_counts(self.getStore())
    
    def registerEventCategory(self, name:str, mask_or_func:Callable|np.ndarray, category:int|None,
                              overwrite:bool=False):
        
        if (name in self._event_categories or name in self._event_category_resolvers) and not overwrite:
            print(f'Event category {name} already registered. Doing nothing.')
        else:
            if name in self._event_categories:
                del self._event_categories[name]
            
            if isinstance(mask_or_func, np.ndarray):
                self._event_categories[name] = (mask_or_func, category)
            elif callable(mask_or_func):
                self._event_category_resolvers[name] = (mask_or_func, category)
        
        return self
    
    def evaluateEventCategories(self, default_category:int|None, force:bool=False, order:list[str]|None=None,
                                reset=False)->'DataSource':
        """Evaluates event category definitions and saves them as numpy masks.
        default_category is assigned to all events first, if not None.
        After that, all categories for which the category paraemter in the
        registerEventCategory() call was not None, are assigned. If order is
        an empty array, nothing is changed after the default category is assigned.  

        Args:
            default_category (int | None): _description_
            force (bool, optional): _description_. Defaults to False.
            order (list[str]|None, optional): if None, all categories are considered
                in the order they were registered. If a list, ONLY the contained categories
                are considered. Defaults to None.

        Returns:
            DataSource: _description_
        """
        from .DataStore import parse_final_state_counts
        
        if not self._evalutatedEventCategories or force:
            print(f'Evaluating event categories for {self._name}...')
            
            store = self.getStore()
            store.resetView()
            
            fsc = parse_final_state_counts(store)

            #if not 'event_category' in store.keys():
            store['event_category'] = np.zeros(len(store), dtype='uint8')

            for name, (mask_func, category) in self._event_category_resolvers.items():
                mask = mask_func(self, fsc)
                self._event_categories[name] = (mask, category)
            
            if order is None:
                order = list(self._event_categories.keys())
            
            if default_category is not None:
                from zhh import EventCategories
                self._event_category_order.append(EventCategories.inverted[default_category])
                
                store['event_category'][:] = default_category
                print(f' Assigned default event category (ID={default_category}) to all' +
                      f'{len(store["event_category"]):d} events')
            else:
                print(f' No default event category assigned')
            
            mask_sum = np.zeros(len(self._event_categories[next(iter(self._event_categories))][0]), dtype='B')
            
            for i, category_name in enumerate(order):
                from zhh import EventCategories
                if not category_name in EventCategories.map:
                    raise Exception(f'Category {category_name} is not a registered event category')

                self._event_category_order.append(category_name)

                mask, replace = self._event_categories[category_name]
                
                print(f' Assigned event category {category_name} (ID={replace}) to {np.sum(mask):d} events with'+
                      f' weight {np.sum(store["weight"][mask]):3g}')
                if replace is not None:
                    store['event_category'][mask] = replace
                
                collision = np.logical_and(mask_sum > 0, mask)
                n_collisions = np.sum(collision)
                if n_collisions > 0:
                    print(f'  Warning: Event category {category_name} is not orthogonal to previous selection.'+
                          f' Found {n_collisions} collisions')
                
                mask_sum += mask
            
            n_assigned = np.sum(mask_sum > 0)
            
            print(f' Total:{ " (after default category)" if default_category is None else "" } Event categories'+
                  f' assigned to {n_assigned:d} events ({(n_assigned / len(mask_sum)):.2%})')
                
            self._evalutatedEventCategories = True
        
        return self
    
    def getCategoryMask(self, name:str)->np.ndarray:
        """Returns a binary mask specifying whether or not an event belongs to the
        event category given by name. 

        Args:
            name (str): event category; must be registered using registerEventCategory
                        before usage 

        Raises:
            ValueError: _description_

        Returns:
            np.ndarray: binary mask
        """

        if name not in self._event_categories:
            if name in self._event_category_resolvers:
                from .DataStore import parse_final_state_counts
                
                mask_func, category = self._event_category_resolvers[name]
                mask = mask_func(self, parse_final_state_counts(self.getStore()))
                self._event_categories[name] = (mask, category)
            else:
                raise ValueError(f'Event category {name} not registered.')
        
        return np.copy(self._event_categories[name][0])

    def getCategoryMasks(self, names:list[str])->dict[str, np.ndarray]:
        """Returns binary masks specifying whether or not an event belongs to the
        requested event categories. This may be faster than calling getCategoryMask()
        for multiple categories when called the first time.

        Args:
            names (list[str]): list of category names

        Raises:
            ValueError: _description_

        Returns:
            dict[str, np.ndarray]: dictionary of structure category => binary mask
        """
        fsc = None

        for name in names:
            if name not in self._event_categories:
                from .DataStore import parse_final_state_counts
                if fsc is None:
                    fsc = parse_final_state_counts(self.getStore())

                if name in self._event_category_resolvers:
                    mask_func, category = self._event_category_resolvers[name]
                    mask = mask_func(self, fsc)
                    self._event_categories[name] = (mask, category)
                else:
                    raise ValueError(f'Event category {name} not registered.')
        
        masks:dict[str, np.ndarray] = {}
        for name in names:
            masks[name] = np.copy(self._event_categories[name][0])
        
        return masks
    
    def containsProcess(self, process:str):
        """Checks if the process is in the processes array.

        Args:
            process (str): process name

        Returns:
            bool: True if process is in processes array
        """
        
        assert(self._processes is not None)
        return process in self._processes['process']
    
    def containsCategory(self, name:str):
        """Checks if the final state is in the processes array.

        Args:
            name (str): final state name

        Returns:
            bool: True if final state is in processes array
        """
        
        assert(self._processes is not None)
        return (name in self._event_categories or name in self._event_category_resolvers)

    @staticmethod
    def match_sources_to_categories(sources:list['DataSource'], categories:list[str])->dict[str, list[str]]:
        """For each category A in event_categories, finds a source in sources in which
        category A is registered. Throws an exception if no source can be found for A.

        Returns a dict of structure category => source_name.

        Args:
            sources (list[DataSource]): _description_
            categories (list[str]): _description_

        Raises:
            Exception: _description_

        Returns:
            dict[str, list[str]]: _description_
        """
        source_to_category_names:dict[str, list[str]] = {}

        for category in categories:
            found = False

            for source in sources:
                if source.containsCategory(category):
                    if source.getName() not in source_to_category_names:
                        source_to_category_names[source.getName()] = []
                    
                    source_to_category_names[source.getName()] += [category]

                    found = True
                    break

            if not found:
                raise Exception(f'Category <{category}> is unknown in all registered sources')

        return source_to_category_names

    @staticmethod
    def signal_background_masks(sources:list['DataSource'], masks:dict[str, np.ndarray], signal_categories:list[str], ignore_categories:list[str]=[]):
        tot_size = np.sum([ mask.sum() for mask in masks.values() ])

        is_signal = np.zeros(tot_size, dtype=bool)
        is_background = np.zeros(tot_size, dtype=bool)

        src_to_ignore_categories = DataSource.match_sources_to_categories(sources, ignore_categories)

        counter = 0
        for i, source in enumerate(sources):
            src_name = source.getName()
            mask = masks[src_name]
            size = mask.sum()

            matches = list(filter(lambda category: source.containsCategory(category), signal_categories))

            if len(matches):
                is_signal_current = source.getCategoryMasks(matches)
                is_signal_current = np.logical_or.reduce([ is_signal_current[category] for category in matches ])

                is_signal[counter:counter+size] = is_signal_current[mask]
                is_background[counter:counter+size] = ~is_signal_current[mask]
            else:
                is_signal[counter:counter+size] = False
                is_background[counter:counter+size] = True

            # handle categories ignored during optimization 
            if src_name in src_to_ignore_categories:
                ignore_masks = source.getCategoryMasks(src_to_ignore_categories[src_name])
                ignore_mask = np.logical_or.reduce(list(ignore_masks.values()))

                is_signal[counter:counter+size][ignore_mask[mask]] = False
                is_background[counter:counter+size][ignore_mask[mask]] = False
            
            counter += size

        return (
            is_signal,
            is_background
        )