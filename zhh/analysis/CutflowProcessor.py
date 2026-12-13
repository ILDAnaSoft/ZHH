from .DataSource import DataSource
from .Cuts import Cut, ValueCut, NDimensionalBinnedCut
from ..util.PlotContext import PlotContext
from ..plot.ild_style import ILDStyleContext
from typing import Sequence, Any
from copy import deepcopy
from .TTreeInterface import TTreeInterface
from ..util.deepmerge import deepmerge
from typing import TypedDict, Required, Mapping, Union, cast, TYPE_CHECKING
import numpy as np
import os.path as osp, pickle

if TYPE_CHECKING:
    from matplotlib.colors import Colormap

def flatten(a):
    b = []
    for c in a:
        b.extend(c)

    return b

class MVAState(TypedDict):
    features: Required[list[str]]
    classes: Required[list[tuple[int, str]]]
    label_name: Required[str]
    mva_file: Required[str]
    threshold: Required[float|int|None]

def find_entry(entries:list[tuple[str, Any]], name:str):
    for entry in entries:
        if entry[0] == name:
            return entry
        
    raise Exception(f'Entry <{name}> not found')

# globally defined columns (written by SplitDatasetsAction, used throughout)
# split: an integer value assining each event to e.g. a training/test/validation dataset
# weights_split: scaled such that the weights within each split sum up to the full integrated luminosity
#                i.e. for split in [0,1,2], sum(weights_split) = 3 * sum(weight)
SPLIT_COLUMN = 'split'
SPLIT_WEIGHT_COLUMN = 'weights_split'

def get_weight_column(split:int|None)->str:
    """Returns the column of the event weights to use for the events of a data split: 'weight' for
    all events (split=None) and SPLIT_WEIGHT_COLUMN for the events of one split. In both cases, the
    sum of weights corresponds to the full integrated luminosity."""
    return 'weight' if split is None else SPLIT_WEIGHT_COLUMN

class CutflowProcessor:
    def __init__(self,
                 sources:list[DataSource],
                 hypothesis:str,
                 signal_categories:list[int],
                 cuts:Sequence[ValueCut],
                 sqrt_s:int|float,
                 beam_polarization:tuple[float, float],
                 analysis_name:str,
                 colormap:Union['Colormap', None]=None,
                 plot_options:dict[str, dict[str, dict]]|None=None,
                 plot_context:PlotContext|None=None,
                 ild_style:ILDStyleContext|None=None,
                 work_dir:str|None=None,
                 ild_status:str='preliminary'
    ):
        """Class used to combine multiple DataSource items and process
        cuts over all data. Can be used for preselection analysis and final
        event selection after MVA outputs are attached. See the process method
        for more information.

        Args:
            sources (list[DataSource]): _description_
            hypothesis (str): _description_
            signal_categories (list[int]): list of process categories, see ProcessCategories. Used for plotting later. 
            cuts (Sequence[ValueCut]): Cuts to apply. May also be supplied to process().
            sqrt_s (int | float, optional): center-of-mass energy in GeV. Only used if
                            ild_style is None. Defaults to 550.
            colormap (_type_, optional): Cuts used for preselection. Defaults to None.
            plot_options (dict[str, dict[str, dict]]): _description_. Defaults to {}.
            work_dir (str | None, optional): _description_. Defaults to None.
            ild_style (ILDStyleContext | None, optional): context used for the ILD style
                of all plots. If None, one is created from sqrt_s, the luminosity of the
                sources, beam_polarization and ild_status. Defaults to None.
            ild_status (str, optional): status shown in the ILD label of plots. Only
                used if ild_style is None. Defaults to 'preliminary'.

        Raises:
            ValueError: _description_
        """

        from zhh.analysis.figure_options import figure_options as figure_options_zhh
        
        assert(len(sources) > 0)
        self._sources = sources
        
        assert(isinstance(signal_categories, list) and len(signal_categories) > 0)
        
        # make sure integrated lumi is the same across all sources
        for source in self._sources:
            if source.getIntegratedLuminosity() != self._sources[0].getIntegratedLuminosity():
                raise ValueError(f"All sources must have the same luminosity. Found {source.getIntegratedLuminosity()} and {self._sources[0].getIntegratedLuminosity()}.")
        
        if work_dir is None:
            work_dir = osp.abspath('')
            
        self._work_dir = work_dir
        self._luminosity = self._sources[0].getIntegratedLuminosity()
        self._beam_polarization = beam_polarization
        self._sqrt_s = sqrt_s
        self._analysis_name = analysis_name

        self._cuts:dict[int, Sequence[ValueCut]] = { 0: zhh_cuts(hypothesis) if cuts is None else cuts }
        self._cuts_hash:str|None = None if self._cuts is None else Cut.hash_cuts(flatten(self._cuts.values()))

        self._plot_options:dict[str, dict[str, dict]] = deepcopy(figure_options_zhh if plot_options is None else plot_options)
        
        self._hypothesis = hypothesis
        
        if colormap is None:
            if True:
                from zhh import colormap_desy
                colormap = colormap_desy
            else:
                import matplotlib as mpl
                colormap = mpl.colormaps['viridis'].resampled(20) # if full, 20 is needed
        
        # process(): per cut group (step) and cut, the masks (source name, mask) of the events passing that cut
        self._signal_categories = signal_categories
        self._masks:dict[int, list[list[tuple[str, np.ndarray]]]] = {}

        # process(): per cut group (step), the data split a cut group was applied on (None: all events), e.g. 1
        # for MVA outputs calculated only on the test data. Selections including that cut group are restricted
        # to this split and use its weights (see resolveSplits()).
        self._step_splits:dict[int, int|None] = {}

        # MVA states including thresholds
        self._mvas:dict[str, MVAState] = {}
        
        # cutflowPlots()
        plot_context = plot_context if plot_context is not None else PlotContext(colormap)
        for sig_cat in signal_categories:
            from zhh.processes.EventCategories import EventCategories
            plot_context.getColorByKey(EventCategories.inverted[sig_cat])
        
        self._plot_context:PlotContext = plot_context
        self._ild_style:ILDStyleContext = ild_style if ild_style is not None else ILDStyleContext(
            sqrt_s, self._luminosity, beam_polarization, ild_status=ild_status)
        
        # cutflowTable()

    def getSource(self, name:str)->DataSource:
        for source in self._sources:
            if source.getName() == name:
                return source
        
        raise Exception(f'Source <{name}> not found')

    def getSources(self)->list[DataSource]:
        return self._sources

    def sorting_key(self, x):
        id, name, values, weights = x
        
        if id in self._signal_categories:
            return (10**(12 + self._signal_categories.index(id)))
        else:
            return -np.sum(weights)

    def process(self, step:int|None=None, cuts:Sequence[ValueCut]|None=None, split:int|None=None,
                cache:str|None='cutflow_presel.pickle'):
        """Evaluates the cuts of the cut group step on all events of all sources and stores,
        for the i-th cut, the masks of the events passing that cut in _masks[step][i] as
        list of (source name, mask). The masks of a cut group neither depend on other cut
        groups nor on a data split; they are combined by getEventMasks().

        Args:
            step (int|None, optional): index of the cut group. Use 0 for the preselection.
                Defaults to None, i.e. the number of processed cut groups.
            cuts (Sequence[Cut], optional): Defaults to None.
            split (int|None, optional): data split the cuts are meant for, e.g. 1 for cuts on MVA
                outputs which are only calculated for the test data. Every selection including this
                cut group is then restricted to that split and uses its weights (see resolveSplits()).
                The masks themselves are not restricted. Defaults to None (all events).
            cache (str, optional): If a string, will be used as filepath to
                                    cache the masks of the preselection (step 0)
                                    in pickle format. If None, no file will be
                                    read (use this to study different cut values).
                                    Caches of earlier versions hold cumulative
                                    masks, which give the same results.

        Returns:
            list[list[tuple[str, np.ndarray]]]: per cut, the masks (source name, mask)
        """

        if cuts is not None:
            if step is None:
                raise Exception('When supplying cuts, step must be supplied')

            self._cuts[step] = cuts
        elif step is None:
            step = len(self._masks)

        self._step_splits[step] = split

        if (step > 0) or cache is None or not osp.isfile(cache):
            # for now, only compute cuts_hash for preselection
            if step == 0:
                self._cuts_hash = Cut.hash_cuts(list(self._cuts.values())[0])

            masks:list[list[tuple[str, np.ndarray]]] = []

            # for the printout: events of the split passing all previous cuts of this cut group
            passing:dict[str, np.ndarray] = {}
            for source in self._sources:
                store = source.getStore()
                store.resetView()
                passing[source.getName()] = np.ones(len(store), dtype=bool) if split is None else (store[SPLIT_COLUMN] == split)

            for cut in self._cuts[step]:
                masks_current_cut = []

                for source in self._sources:
                    source_name = source.getName()
                    store = source.getStore()
                    store.resetView()

                    mask = np.asarray(cut(store), dtype=bool)
                    wt = store[get_weight_column(split)]

                    before = wt[passing[source_name]].sum()
                    passing[source_name] = passing[source_name] & mask
                    after = wt[passing[source_name]].sum()

                    print(f'{source_name} Processing {cut} before: {before} after {after} ({(after/before if before else 0.):.1%})')

                    masks_current_cut.append((source_name, mask))

                masks.append(masks_current_cut)

            self._masks[step] = masks

            if cache is not None and step == 0:
                print(f'Storing preselection in cache at {cache}')
                with open(cache, 'wb') as f:
                    pickle.dump({
                        'masks': masks,
                        'cuts_hash': self._cuts_hash,
                        'cuts': self._cuts
                    }, f)
        else:
            print('Using cached preselection')
            with open(cache, 'rb') as f:
                data = pickle.load(f)

                self._masks[step] = data['masks']

                # TODO: Remove if... (kept for backwards compatability)
                self._cuts = data['cuts'] if 'cuts' in data else self._cuts
                self._cuts_hash = data['cuts_hash'] if 'cuts_hash' in data else Cut.hash_cuts(flatten(self._cuts.values()))

        # reset the view of the sources
        for source in self._sources:
            source.getStore().resetView()

        return self._masks[step]

    def resolveSplits(self, steps:Sequence[int], split:int|None|Sequence[int|None]=None)->list[int|None]:
        """Resolves the data split of each cut group of a series of cut groups, i.e. of the events passing
        steps[0] .. steps[i]: the split of a cut group is the one it was processed with (see process()) or the
        requested one. Once a cut group has a split, all following cut groups inherit it, since their events
        passed it. A different split of a following cut group (processed with or requested) raises a ValueError.

        Args:
            steps (Sequence[int]): the cut groups, in this order
            split (int | None | Sequence[int|None], optional): requested split for all cut groups or one entry
                per cut group (None: no request). Defaults to None.

        Returns:
            list[int|None]: data split per cut group (None: all events)
        """

        steps = list(steps)

        if isinstance(split, (list, tuple)):
            if len(split) != len(steps):
                raise ValueError(f'split must have one entry per step {steps}, got {split}')

            requested = list(split)
        else:
            requested = [ cast(int|None, split) ] * len(steps)

        current:int|None = None
        origin = ''
        splits:list[int|None] = []

        for step, request in zip(steps, requested):
            for value, what in [ (self._step_splits.get(step), f'the split of cut group {step}'),
                                 (request, f'the requested split for cut group {step}') ]:
                if value is None:
                    continue

                if current is None:
                    current, origin = value, what
                elif value != current:
                    raise ValueError(f'Inconsistent data splits for cut groups {steps}: {what} is {value}, but {origin} is {current}. '
                                     'Once a cut group has a split, all following cut groups must have the same split or none.')

            splits.append(current)

        return splits

    def getEffectiveSplit(self, steps:Sequence[int], split:int|None=None)->int|None:
        """Returns the data split of the events passing all cut groups in steps: the split of the cut
        groups (see process()) or the requested split. Raises a ValueError if they differ."""

        steps = list(steps)
        effective = self.resolveSplits(steps)[-1] if len(steps) else None

        if split is not None and effective is not None and split != effective:
            raise ValueError(f'The requested split {split} differs from the split {effective} of the cut groups {steps}')

        return split if effective is None else effective

    def getEventMaskByName(self, source_name:str, steps:Sequence[int], split:int|None=None)->np.ndarray:
        """Returns the mask of the events of a source passing all cuts of the cut groups
        in steps and belonging to their data split (see getEffectiveSplit()).

        Args:
            source_name (str): name of the source
            steps (Sequence[int]): cut groups whose cuts must be passed, e.g. [0] for the
                events after the preselection. If empty, all events are selected.
            split (int | None, optional): requested data split (see SplitDatasetsAction). Must
                match the split of the cut groups, if any. Defaults to None.

        Returns:
            np.ndarray: boolean mask over all events of the source
        """

        split = self.getEffectiveSplit(steps, split)
        store = self.getSource(source_name).getStore()
        store.resetView()

        mask = np.ones(len(store), dtype=bool)

        for step in steps:
            if not step in self._masks:
                raise RuntimeError(f'Cut group <{step}> not processed yet. Please call process() first.')

            for cut_masks in self._masks[step]:
                mask &= find_entry(cut_masks, source_name)[1]

        if split is not None:
            mask &= (store[SPLIT_COLUMN] == split)

        return mask

    def getEventMasks(self, steps:Sequence[int], split:int|None=None)->dict[str, np.ndarray]:
        """Returns, per source name, the mask of the events passing all cuts of the cut
        groups in steps and belonging to the data split. See getEventMaskByName()."""

        return { source.getName(): self.getEventMaskByName(source.getName(), steps, split) for source in self._sources }

    def snapshotAt(self, columns:list[str], steps:Sequence[int], split:int|None=None):
        """Extracts data for the M requested columns from all sources for the events passing all
        cut groups in steps (e.g. [0] for the events after the preselection).
        A split may be used for selecting events, as well. Assuming the total selection includes N entries, the result
        will be:
        - masks: a dictionary of structure source_name => binary mask accross all events
            (i.e. the sum of all masks will be N),
        - data: dict of structure (str) column => np.ndarray of length N with extracted column data and their corresponding data type,
        - weights: float array of length N with the event weights for the split (see get_weight_column()),
        - source_id: uint8 array of length N including the index of the sources the data was extracted from
        - event_id: uint64 array of length N holding the event ID as assigned by cutflow. may be used to find the
            source ROOT/LCIO files using DataSource.whichFiles and the event ID within the file by matching with
            store['event'].

        Args:
            columns (list[str]): _description_
            steps (Sequence[int]): cut groups whose cuts must be passed
            split (int | None, optional): data split. Defaults to None.

        Returns:
            tuple[
                dict[str, np.ndarray],
                dict[str, np.ndarray],
                np.ndarray,
                np.ndarray,
                np.ndarray
            ]: masks, data, weights, source_id, event_id
        """

        split = self.getEffectiveSplit(steps, split)
        weight_column = get_weight_column(split)
        masks = self.getEventMasks(steps, split)
        tot_size = sum([ mask.sum() for mask in masks.values() ])

        sources = self._sources

        data_all = {}
        source_id = np.zeros((tot_size), dtype=np.uint8)
        event_id = np.zeros((tot_size), dtype=np.uint64)
        weights = np.zeros(tot_size, dtype=np.float32)

        counter = 0
        for i, source in enumerate(sources):
            src_name = source.getName()
            store = source.getStore()
            store.resetView()

            mask = masks[src_name]
            size = mask.sum()

            for j, quantity in enumerate(columns):
                subset = store[quantity][mask]

                if i == 0:
                    # fetch correct data type
                    data = np.zeros(tot_size, dtype=subset.dtype)
                    data_all[quantity] = data

                data_all[quantity][counter:counter+size] = subset
            
            source_id[counter:counter+size] = i
            event_id[counter:counter+size] = store['id'][mask]
            weights[counter:counter+size] = store[weight_column][mask]

            counter += size

        return masks, data_all, weights, source_id, event_id
    
    def cutflowPrint(self, steps:list[int]=[0], base_steps:list[int]|None=None, split:int|None|list[int|None]=None):
        """Prints the weighted event counts per category before each cut. See resolveSteps()."""

        steps, splits = self.resolveSteps(steps, split, base_steps)
        cuts, calc_dicts = self.getCutflowCalcDicts(steps, splits, base_steps)

        return cutflowPrint(cuts, calc_dicts)

    def cutflowPlots(self, steps:list[int]=[0], display:bool=True,
                    file:str|None='cutflow_plots.pdf',
                    hist_kwargs:dict={}, plot_options_call:dict[str, dict]={},
                    signal_categories:list[str]|None=None, bins:int|np.ndarray=100,
                    annotate_cut:bool=True,
                    base_steps:list[int]|None=None, split:int|None|list[int|None]=None):
        """Creates plots for signal/background separation
        after each cut. When return_last_calc_dict is True, a separate plot
        showing the event count per category after the last cut is created.
        Creates multiple PDF files with the plots.

        Args:
            steps (list[int], optional): cut groups to consider, in this order (e.g. [0, 2] for the
                preselection followed by cut group 2, skipping group 1). Defaults to [0].
            base_steps (list[int], optional): cut groups applied before, but not shown. See getCutflowCalcDicts().
            split (int | None | list, optional): data split per shown cut group. See resolveSteps().
            display (bool, optional): whether to display the created plots.
                Defaults to True.
            file (str): file in which all plots to store
            hist_kwargs (dict, optional): _description_. Defaults to {}.
            signal_categories (list[str] | None, optional): _description_.
                Defaults to None.

        Returns:
            _type_: _description_
        """
        
        context_and_figures = cutflowPlots(self, f'{self._work_dir}/{file}' if file is not None else None, display,
                              hist_kwargs=hist_kwargs, plot_options_call=plot_options_call,
                              signal_categories=signal_categories,
                              bins=bins, annotate_cut=annotate_cut, steps=steps,
                              base_steps=base_steps, split=split)

        return context_and_figures
    
    def getPlotContext(self)->PlotContext:
        """Returns the plot context for the preselection processor.

        Returns:
            PlotContext: The plot context.
        """
        if self._plot_context is None:
            raise RuntimeError("Plot context is not set. Please call process() first.")
        
        return self._plot_context
    
    def getILDStyleContext(self)->ILDStyleContext:
        """Returns the ILD style context holding the center-of-mass energy,
        luminosity and beam polarization of this CutflowProcessor.

        Returns:
            ILDStyleContext: The ILD style context.
        """
        return self._ild_style
    
    def resolveSteps(self, steps:Sequence[int], split:int|None|Sequence[int|None]=None,
                     base_steps:Sequence[int]|None=None)->tuple[list[int], list[int|None]]:
        """Validates the selection of cut groups of the cutflow tables/plots and resolves the data split per cut group
        (see resolveSplits(); the cut groups base_steps come first).

        Args:
            steps (Sequence[int]): the cut groups, in this order
            split (int | None | Sequence[int|None], optional): requested data split for all cut groups, or a list
                with one entry per cut group. None: the split of the cut group (see process()) or of a previous one,
                otherwise all events. Defaults to None, which is sufficient if the cut groups were processed with
                their split (e.g. [None, 1] for the preselection followed by MVA cuts processed with split=1).
            base_steps (Sequence[int], optional): cut groups applied before steps. Defaults to None.

        Returns:
            tuple[list[int], list[int|None]]: steps, data split per step
        """

        steps = list(steps)
        base_steps = list(base_steps) if base_steps is not None else []

        if not len(steps):
            raise ValueError('steps must contain at least one step')

        if len(set(steps)) != len(steps):
            raise ValueError(f'steps must be unique, got {steps}')

        if len(set(steps) & set(base_steps)):
            raise ValueError(f'steps {steps} and base_steps {base_steps} must not overlap')

        for step in base_steps + steps:
            if not (step in self._masks and step in self._cuts):
                raise RuntimeError(f'Cut group {step} has not been processed (available: {sorted(self._masks.keys())})')

        if isinstance(split, (list, tuple)):
            if len(split) != len(steps):
                raise ValueError(f'split must have one entry per step {steps}, got {split}')

            requested = list(split)
        else:
            requested = [ cast(int|None, split) ] * len(steps)

        splits = self.resolveSplits(base_steps + steps, [None] * len(base_steps) + requested)[len(base_steps):]

        return steps, splits

    def getCutflowCalcDicts(self, steps:Sequence[int], splits:Sequence[int|None], base_steps:Sequence[int]|None=None
                            )->tuple[list[ValueCut], list[dict[str, tuple[np.ndarray, np.ndarray]]]]:
        """Returns the cuts of the cut groups in steps (in this order) and, for each cut, per event category
        the values of the cut quantity and the weights of the events *before* that cut, i.e. of the events
        passing the cut groups base_steps, the previous cut groups in steps and the previous cuts of the
        same cut group, which belong to the data split of the cut group (splits[i] for steps[i]; see
        get_weight_column() for the weights). For an NDimensionalBinnedCut, the values have the shape
        (n_events, n_quantities).

        Returns:
            tuple[list[ValueCut], list[dict[str, tuple[np.ndarray, np.ndarray]]]]: cuts, calc_dicts
        """

        from zhh import calc_preselection_by_event_categories
        from zhh.processes.EventCategories import EventCategories

        assert(len(steps) == len(splits))

        passing = self.getEventMasks(base_steps if base_steps is not None else [])
        cuts:list[ValueCut] = []
        calc_dicts:list[dict[str, tuple[np.ndarray, np.ndarray]]] = []

        for step, split in zip(steps, splits):
            weight_column = get_weight_column(split)

            for i, cut in enumerate(self._cuts[step]):
                flattened = []

                for source in self._sources:
                    source_name = source.getName()
                    store = source.getStore()
                    store.resetView()

                    selected = passing[source_name] if split is None else (passing[source_name] & (store[SPLIT_COLUMN] == split))
                    subset = store[selected]
                    processes = source.getProcesses()
                    wt = subset[weight_column]

                    calc_dict = calc_preselection_by_event_categories(subset, processes, quantity=cut.quantity, categories_additional=None, weights=wt)

                    # cuts on multiple quantities: store the values of all quantities as array of shape (n_events, n_quantities)
                    if isinstance(cut, NDimensionalBinnedCut):
                        calc_dicts_quantities = [ calc_dict ] + [
                            calc_preselection_by_event_categories(subset, processes, quantity=quantity, categories_additional=None, weights=wt)
                            for quantity in cut.quantities[1:] ]

                        calc_dict = { name: (np.stack([ cd[name][0] for cd in calc_dicts_quantities ], axis=1), calc_dict[name][1]) for name in calc_dict }

                    for name in calc_dict:
                        values, weights = calc_dict[name]
                        assert(len(values) == len(weights))

                        flattened.append((getattr(EventCategories, name), name, values, weights))

                    store.resetView()
                    passing[source_name] = passing[source_name] & find_entry(self._masks[step][i], source_name)[1]

                selected_sorted = sorted(flattened, key=self.sorting_key)

                # construct the final calc dict
                calc_dict = {}
                for id, name, values, weights in reversed(selected_sorted):
                    calc_dict[name] = (values, weights)

                cuts.append(cast(ValueCut, cut))
                calc_dicts.append(calc_dict)

        return cuts, calc_dicts

    def getSubsetsAt(self, steps:Sequence[int], split:int|None=None)->dict[str, TTreeInterface]:
        """Returns, for each source, the events passing all cut groups in steps and belonging to
        the data split. Use steps=[] for all events and e.g. steps=[0] for the events after the
        preselection.

        Args:
            steps (Sequence[int]): cut groups whose cuts must be passed
            split (int | None, optional): if not None, additionally selects events of this data split (see
                the SplitDatasets action). Defaults to None.

        Returns:
            dict[str, TTreeInterface]: source name => events
        """

        subsets = {}
        for source in self._sources:
            mask = self.getEventMaskByName(source.getName(), steps, split)

            store = source.getStore()
            store.resetView()
            subsets[source.getName()] = store[mask]

        return subsets

    def getCalcDictAt(self, quantity:str, steps:Sequence[int], split:int|None=None)->dict[str, tuple[np.ndarray, np.ndarray]]:
        """Returns, per event category, the values of a quantity and the event weights for the events
        passing all cut groups in steps and belonging to the data split. See getSubsetsAt().

        Args:
            quantity (str): column to extract
            steps (Sequence[int]): see getSubsetsAt()
            split (int | None, optional): see getSubsetsAt(). Defaults to None.

        Returns:
            dict[str, tuple[np.ndarray, np.ndarray]]: event category => (values, weights)
        """

        from zhh import EventCategories, calc_preselection_by_event_categories

        split = self.getEffectiveSplit(steps, split)
        subsets = self.getSubsetsAt(steps, split)
        flattened = []

        for src_name, subset in subsets.items():
            source = self.getSource(src_name)
            processes = source.getProcesses()

            calc_dict = calc_preselection_by_event_categories(subset, processes, quantity=quantity, categories_additional=None,
                                                              weight_prop=get_weight_column(split))
        
            for name in calc_dict:
                values, weights = calc_dict[name]
                assert(len(values) == len(weights))
                
                flattened.append((getattr(EventCategories, name), name, values, weights))

        selected_sorted = flattened
        selected_sorted = sorted(selected_sorted, key=self.sorting_key)

        # construct the final calc dict
        calc_dict = {}
        for id, name, values, weights in reversed(selected_sorted):
            calc_dict[name] = (values, weights)
            
        return calc_dict
            
    def plotAt(self, quantity:str, steps:Sequence[int], split:int|None=None, plotTop9:bool=False,
               signal_category_names:list[str]|None=None, **plot_kwargs):
        """Plots the distribution of a quantity per event category for the events passing all cut
        groups in steps (e.g. [] for no cuts, [0] for after the preselection, see getSubsetsAt()).

        Args:
            quantity (str): column to plot
            steps (Sequence[int]): see getSubsetsAt()
            split (int | None, optional): see getSubsetsAt(). Defaults to None.
            plotTop9 (bool, optional): if True, plots the 9 largest background categories one by one together
                with the signal. Defaults to False (stacked plot of all categories).
            signal_category_names (list[str] | None, optional): categories to treat as signal. Defaults to the
                signal categories of the CutflowProcessor.
            **plot_kwargs: passed on to plot_combined_hist() (or plotCalcDictTopN() if plotTop9)
        """

        from zhh import plot_combined_hist
        from zhh.processes.EventCategories import EventCategories

        signal_category_names = [EventCategories.inverted[cat] for cat in self._signal_categories] if signal_category_names is None else signal_category_names

        #plot_kwargs['ild_style_kwargs']['title_postfix'] = rf' before cut on ${cut.formula(unit=plot_kwargs["xunit"] if ("xunit" in plot_kwargs) else None)}$'
        calc_dict = self.getCalcDictAt(quantity, steps, split)

        # stacked plot
        if not plotTop9:
            plot_kwargs_defaults = {
                'bins': 100,
                'xlabel': quantity,
                'yscale': 'log',
                'ild_style_kwargs': {},
                'plot_hist_kwargs': { 'int_bins': False },
                'plot_context': self._plot_context
            }
            plot_kwargs = deepmerge(plot_kwargs_defaults, plot_kwargs)
        
            plot_kwargs.setdefault('ild_style', self._ild_style)
        
            return plot_combined_hist(calc_dict=calc_dict, hypothesis=self._hypothesis, analysis_name=self._analysis_name, **plot_kwargs)
        else:
            return plotCalcDictTopN(self.getPlotContext(), calc_dict, quantity, signal_category_names,
                                    analysis_name=self._analysis_name, hypothesis=self._hypothesis, plot_options=plot_kwargs, nrows=3, ncols=3,
                                    ild_style=self._ild_style)

    def registerMVA(self, name:str, features:list[str], classes:list[tuple[int, str]],
                    label_name:str, mva_file:str, threshold:float|int|None=None, **kwargs):
        
        if name in self._mvas:
            raise Exception(f'MVA with name <{name}> already registered')
        
        self._mvas[name] = MVAState(features=features, classes=classes, label_name=label_name,
                                    mva_file=mva_file, threshold=threshold)

def cutflowPlots(cp:CutflowProcessor, output_file:str|None, display:bool=True,
                 hist_kwargs:dict={}, plot_options_call:dict[str, dict]={}, signal_categories:list[str]|None=None, bins:int|np.ndarray=100,
                 annotate_cut:bool=True, steps:list[int]=[0], base_steps:list[int]|None=None,
                 split:int|None|list[int|None]=None):

    assert(cp._signal_categories is not None)

    from zhh.processes.EventCategories import EventCategories

    signal_category_names = [EventCategories.inverted[cat] for cat in cp._signal_categories] if signal_categories is None else signal_categories

    steps, splits = cp.resolveSteps(steps, split, base_steps)
    cuts, calc_dicts = cp.getCutflowCalcDicts(steps, splits, base_steps)

    return cutflowPlotsFn(signal_category_names,
        cuts,
        calc_dicts,
        cp._analysis_name,
        cp._hypothesis,
        cp._plot_options,
        plot_options_call,
        display,
        output_file,
        cp._plot_context,
        hist_kwargs,
        bins,
        annotate_cut,
        cp.getILDStyleContext())

def plotCalcDictTopN(context:PlotContext, calc_dict:dict[str, tuple[np.ndarray, np.ndarray]], quantity:str, signal_category_names:list[str],
                     plot_options:dict={}, hist_kwargs:dict={}, analysis_name:str|None=None, hypothesis:str|None=None, bins:int=100,
                     xlim:tuple[float, float]|None=None, nrows:int=3, ncols:int=3, figsize:tuple[int, int]=(18,18),
                     ild_style:ILDStyleContext|None=None):
    from zhh import plot_combined_hist
    import matplotlib.pyplot as plt
    
    fig_tot, axes = plt.subplots(nrows=nrows, ncols=ncols, figsize=figsize);
    flattened_axes = axes.flatten()

    categories = list(calc_dict.keys())
    for sig_cat in signal_category_names:
        if sig_cat in categories:
            categories.remove(sig_cat)
            
    wt_sum_max = np.nanmax([ cd[1].sum() for cd in calc_dict.values() ])
    xlim_min = np.nanmin([ np.nanmin(cd[0]) for cd in calc_dict.values() ]) if xlim is None else xlim[0]
    xlim_max = np.nanmax([ np.nanmax(cd[0]) for cd in calc_dict.values() ]) if xlim is None else xlim[1]

    for j, key in enumerate(list(reversed(categories))[:9]):
        plot_dict = { key: calc_dict[key] }
        for sig_key in signal_category_names:
            if sig_key in calc_dict:
                plot_dict[sig_key] = calc_dict[sig_key]
            else:
                print(f'Warning: No data for signal {sig_key} found. Skipping...')
        
        # stop plotting if the current entry does not contain any data to plot (-> less than 9 filled histograms)
        # if plot_dict[sig_key] == 
        
        ax = flattened_axes[j]

        hist_kwargs_overwrite = deepcopy(hist_kwargs)
        hist_kwargs_overwrite[key] = { 'color': context.getColorByKey(key), 'histtype': 'stepfilled' }
        
        plot_kwargs = deepmerge({
            'ax': ax,
            'bins': bins,
            'yscale': 'log',
            'ild_style_kwargs': { 'title': key, 'legend_kwargs': { 'loc': 'upper right' } },
            'plot_hist_kwargs': {
                'stacked': False,
                'show_stats': False,
                'ylim': [1e-3, wt_sum_max*1.3],
                'custom_styling': False,
                'hist_kwargs': { 'hatch': None }
            },
            'xlabel': quantity,
            'plot_context': context,
            'hypothesis': hypothesis,
            'analysis_name': analysis_name,
            'xlim': [xlim_min, xlim_max]
        }, deepcopy(plot_options))
        plot_kwargs['ild_style_kwargs']['ild_text_position'] = 'upper left'

        if 'hist_kwargs_overwrite' in plot_options:
            deepmerge(hist_kwargs_overwrite, plot_options['hist_kwargs_overwrite'])

        fig = plot_combined_hist(plot_dict, plot_hist_kwargs_overwrite=hist_kwargs_overwrite, ild_style=ild_style, **plot_kwargs);
        
    return fig_tot

def cutflowPlotsFn(signal_category_names:list[str],
                 cuts:Sequence[ValueCut],
                 calc_dicts:list[dict[str, tuple[np.ndarray, np.ndarray]]],
                 analysis_name:str,
                 hypothesis:str,
                 plot_options:dict[str, dict[str, dict]],
                 plot_options_call:dict[str, dict[str, dict]],
                 display:bool,
                 output_file:str|None,
                 plot_context:PlotContext,
                 hist_kwargs:dict,
                 bins,
                 do_annotate_cut,
                 ild_style:ILDStyleContext|None=None):
    
    import matplotlib.pyplot as plt
    from phc import export_figures
    from zhh import plot_combined_hist, annotate_cut, EventCategories
    
    if ild_style is None:
        ild_style = ILDStyleContext.fromDefaults()
    
    figs_stacked = []
    figs_sigvbkg = []
    
    for i, cut in enumerate(cuts):
        calc_dict = calc_dicts[i]

        # cuts on multiple quantities: plot the distribution of the first one
        if isinstance(cut, NDimensionalBinnedCut):
            calc_dict = { name: (values[:, 0], weights) for name, (values, weights) in calc_dict.items() }
        
        plot_options_quantity = {}
        if hypothesis in plot_options and cut.quantity in plot_options[hypothesis]:
            plot_options_quantity = deepcopy(plot_options[hypothesis][cut.quantity])
        elif 'default' in plot_options and cut.quantity in plot_options['default']:
            plot_options_quantity = deepcopy(plot_options['default'][cut.quantity])
            
        if cut.quantity in plot_options_call:
            plot_options_quantity = deepmerge(plot_options_quantity, plot_options_call[cut.quantity])
        
        plot_kwargs = {
            'bins': bins,
            #'xlabel': cut.label, #rf'${cut.quantity}$',
            'yscale': 'log',
            'ild_style_kwargs': {},
            'plot_hist_kwargs': {}, # hist_kwargs
            'hypothesis': hypothesis,
            'signal_keys': signal_category_names
        }
        plot_kwargs = deepmerge(plot_kwargs, plot_options_quantity)
        plot_kwargs['ild_style_kwargs']['title_postfix'] = rf' before cut on ${cut.latex(unit=plot_kwargs["xunit"] if ("xunit" in plot_kwargs) else None)}$'
        
        if cut.xlim_view is not None:
            plot_kwargs['xlim'] = cut.xlim_view

        if not 'xlabel' in plot_kwargs:
            plot_kwargs['xlabel'] = rf'${cut.label}$'

        # stacked plot
        fig1 = plot_combined_hist(calc_dict, plot_context=plot_context, ild_style=ild_style, **deepcopy(plot_kwargs));
        if do_annotate_cut:
            annotate_cut(fig1.axes[0], cut);
        
        figs_stacked.append(fig1)
        
        # non-stacked plot
        fig2 = plotCalcDictTopN(plot_context, calc_dict, rf'${cut.label}$', signal_category_names, plot_options_quantity,
                                hist_kwargs=hist_kwargs, analysis_name=analysis_name, hypothesis=hypothesis, bins=bins,
                                xlim=plot_kwargs['xlim'] if 'xlim' in plot_kwargs else None, ild_style=ild_style);
        
        figs_sigvbkg.append(fig2)
        
        if not display:
            plt.close(fig1)
            plt.close(fig2)
    
    # create a plot with the event counts per category after the last cut
    
    counts_final = []
    counts_start = {}
    calc_dict_final = calc_dicts[-1]
    last_cut = cuts[-1]

    for cat in calc_dict_final:    
        last_cut_value = calc_dict_final[cat][0]
        try:
            mask = last_cut.raw(last_cut_value)
        except ValueError as e:
            raise ValueError(f'Evaluating the last cut {type(last_cut).__name__} for category {cat} failed: {e}') from e
        counts_final.append((cat, calc_dict_final[cat][1][mask].sum()))
    
    calc_dict_first = calc_dicts[0]
    for cat in calc_dict_first:
        counts_start[cat] = calc_dict_first[cat][1].sum()

    fig, ax = plt.subplots(figsize=(15,6))

    bar_colors = []
    bar_labels = []
    bar_counts = []
    bar_descriptions = []

    for name, count in sorted(counts_final, key=lambda x: x[1]):
        bar_colors.append(plot_context.getColorByKey(name))
        bar_labels.append(name)
        bar_counts.append(count)
        #print(counts_start)
        bar_descriptions.append(f'{format_ndigits(count)} ({(count / counts_start[name]):.1%})' if name in counts_start else 'No data') # TODO: 'No data' should not appear, why does it?
        
    bar_container = ax.bar(bar_labels, bar_counts, label=bar_labels, color=bar_colors)
    ax.bar_label(bar_container, labels=bar_descriptions, label_type='edge', fontname=plot_context.getFont(), fontsize=9)
    ax.set_yscale('log')
    ax.legend(title='Event categories', loc='upper left', **ild_style.legend_kwargs_fn(plot_context))
    
    ild_style.update_plot(ax, x_label=None, y_label='Event count', title='wt. events after selection', context=plot_context)
    
    all_figs = []
    for i in range(len(figs_stacked)):
        all_figs.append(figs_stacked[i])
        all_figs.append(figs_sigvbkg[i])
    all_figs.append(fig)
    
    all_figs.append(cutflowPlotSummaryFn(signal_category_names, cuts, calc_dicts, display=display, plot_context=plot_context, ild_style=ild_style))
    
    if output_file is not None:
        export_figures(output_file, all_figs)
    
    if not display:
        plt.close(fig)
    
    return plot_context, figs_stacked, figs_sigvbkg, fig

def order_categories(calc_dicts:list[dict], signal_categories:list[str], step:int=0)->list[str]:
    order = []

    keys_to_order = list(calc_dicts[step].keys())

    for cat_string in signal_categories:
        if cat_string in calc_dicts[step]:
            order.append(cat_string)
            keys_to_order.remove(cat_string)

    while len(keys_to_order):
        order.append(keys_to_order.pop(0))
        
    return order

def cutflowPrint(cuts:list[ValueCut], calc_dicts:list[dict[str, tuple[np.ndarray, np.ndarray]]])->str:
    res = ''
    
    for i_cut, cut in enumerate(cuts):
        calc_dict = calc_dicts[i_cut]
        
        s = f'{cut.__repr__()[1:-1][:32]:<32}: '
        for category in calc_dict:
            s += f'{category:<8}: {calc_dicts[i_cut][category][1].sum():.3e} | '
            # print(calc_dicts[i_cut]['μμHHbbbb'][1].sum())
            
        res += f'{s[:-2]}\n'
    
    return res

def cutflowPlotSummaryFn(signal_category_names:list[str], cuts:Sequence[ValueCut], calc_dicts:list[dict[str, tuple[np.ndarray, np.ndarray]]],
                         plot_context:PlotContext, display:bool=True, output_file:str|None=None,
                         ild_style:ILDStyleContext|None=None):
    
    import matplotlib.pyplot as plt
    from phc import export_figures
    
    if ild_style is None:
        ild_style = ILDStyleContext.fromDefaults()
    
    order = order_categories(calc_dicts, signal_category_names)
    
    labels = ['before cuts'] + [rf'${cut.latex()}$' for cut in cuts]
    x = np.arange(len(labels)) # x positions

    fig, ax = plt.subplots(figsize=(12, 6))

    values_before = np.zeros(len(labels))

    for category in order:
        values = np.zeros(len(labels))
        
        for i_cut in range(len(cuts) + 1):
            is_last = i_cut == len(cuts)

            if is_last:
                values_and_weights = calc_dicts[i_cut - 1][category] if category in calc_dicts[i_cut - 1] else None
                passed_cut = cuts[-1].raw(values_and_weights[0]) if values_and_weights is not None else None
                values[i_cut] = values_and_weights[1][passed_cut].sum() if values_and_weights is not None else 0.
            else:
                values_and_weights = calc_dicts[i_cut][category] if category in calc_dicts[i_cut] else None
                values[i_cut] = values_and_weights[1].sum() if values_and_weights is not None else 0.
        
        ax.bar(x, values, .9, bottom=values_before, label=category, color=plot_context.getColorByKey(category), linewidth=1.)
        
        values_before += values

    ax.set_ylabel('wt. events')
    ax.set_yscale('log')
    ax.set_ylim(1e-2, 1.2*np.sum([calc_dicts[0][category][1].sum() for category in order]))
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=8)
    ax.grid(axis='y', alpha=0.25, color='black')

    legend = ax.legend(bbox_to_anchor=(1.01, 0.5), loc='center left', reverse=True, borderaxespad=0., **ild_style.legend_kwargs_fn(plot_context))
    legend.get_frame().set_edgecolor('none')

    ild_style.update_plot(ax, fontname=plot_context.getFont(), tick_label_size=10, labelsize=12)
        
    plt.tight_layout()
    
    if output_file is not None:
        export_figures(output_file, [fig])
    
    if not display:
        plt.close(fig)
    
    return fig

# for table
def format_ndigits(x:float, ndigits:int=3):
    if x > 999:
        return rf'${x:.2E}$'.replace('E+0', r'\cdot 10^')
    elif x > 99:
        return rf'${x:.3g}$'
    else:
        return significant_digits(x, ndigits) #f'{x:.3g}'

def significant_digits(num:float|int, ndigits=3):
    return f'${num:.{ndigits}}$'

def calc_cross_section(analysis:DataSource, process:str):
    from hep_workflows.utils.preselection_analysis import combined_cross_section
    return combined_cross_section(analysis.getProcesses(), process)

def evaluate_categories(source:DataSource, categories:list[str], category_column:str)->dict[str, np.ndarray]:
    """For a given DataSource, returns binary event masks for each of the supplied categories
    by matching a previously evaluated event category in column category_column.  

    Args:
        source (DataSource): _description_
        categories (list[str]): _description_
        category_column (str): _description_

    Returns:
        dict[str, np.ndarray]: _description_
    """
    from zhh.processes.EventCategories import EventCategories

    store = source.getStore()
    eval_category = store[category_column]

    masks = {}
    for category in categories:
        masks[category] = eval_category == EventCategories.map[category]

    # compile other category
    covered = np.logical_or.reduce([ masks[category] for category in categories ])

    masks['other'] = ~covered

    return masks

def evaluate_categories_ordered(source:DataSource, categories:list[str], overlap_free:bool=True)->dict[str, np.ndarray]:
    """For a given DataSource, evaluates a list of categories in the given order
    and will produce (per-default) overlap-free binary masks for each category.
    If overlap_free=True, in cases where one event matches multiple categories,
    only the last one will be assigned.
    An additional category 'other' is added which will include True for all un-
    matched events.

    Args:
        source (DataSource): _description_
        categories (list[str]): _description_

    Raises:
        Exception: _description_

    Returns:
        dict[str, np.ndarray]: _description_
    """

    for category in categories:
        if not source.containsCategory(category):
            raise Exception(f'Category <{category}> is unknown in source <{source.getName()}>')
            
    masks = source.getCategoryMasks(categories)
    
    if overlap_free:
        for i, category in enumerate(categories):
            if i+1 < len(categories):
                for category_rewrite in categories[i+1:]:
                    masks[category][masks[category_rewrite]] = False
    
    # compile other category
    covered = np.logical_or.reduce([ masks[category] for category in categories ])

    masks['other'] = ~covered

    return masks

def invert_dict(a:Mapping[str, str|list[str]])->dict[str, str]:
    """Inverts a mapping (here usually a dict), i.e. transforms values to key and
    vice-versa. If the value is a list, each item will be treated as a value.

    Args:
        a (Mapping[str, str | list[str]]): _description_

    Returns:
        dict[str, str]: _description_
    """
    b = {}

    for item, var in a.items():
        if isinstance(var, str):
            b[var] = item
        else:
            for c in var:
                b[c] = item

    return b