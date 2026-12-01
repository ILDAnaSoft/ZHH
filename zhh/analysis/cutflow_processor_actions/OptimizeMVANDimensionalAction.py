from typing import Literal, get_args
from json import dumps, loads
import os.path as osp

from ..CutflowProcessorAction import CutflowProcessorAction, CutflowProcessor, FileBasedProcessorAction
from .CutGroupProviderInterface import CutGroupProviderInterface
from .mva_tools import get_signal_categories
from tqdm.auto import tqdm
from ..DataSource import DataSource
from ..Cuts import ValueCut, GreaterThanEqualCut, NDimensionalBinnedCut
import numpy as np

OptimizeMVANDimensionalMode = Literal['AGGREGATED_SUM', 'LINEAR_FIT', 'N_DIMENSIONAL_OR', 'N_DIMENSIONAL_AND', 'N_DIMENSIONAL_BINNED']

class OptimizeMVANDimensionalAction(CutGroupProviderInterface, FileBasedProcessorAction):
    cuts:list[ValueCut] = []

    def __init__(self, cp:CutflowProcessor, steer:dict, cut_group:str, step_out:int, step:int, mva:str, split:int,
                 weight_column:str, signal_categories:list[str], cut_file:str, plot_file:str,
                 ignore_categories:list[str]=[], aggregated_signal_column:str|None=None, *kwargs):
        
        assert('mvas' in steer)

        super().__init__(cp, steer, cut_group, step_out)

        from zhh import find_by

        mva_spec = find_by(steer['mvas'], 'name', mva, is_dict=True)

        self._step = step
        self._mva_name = mva
        self._mva_classes = [ item[1] for item in mva_spec['classes'] ]
        self._mva_label = mva_spec['label_name']
        self._split = split
        self._weight_column = weight_column
        self._signal_categories = signal_categories
        self._cut_file = cut_file
        self._plot_file = plot_file

        if not len(signal_categories):
            raise Exception('At least one signal category must be defined')

        found_signal_categories = list(set(self._mva_classes) & set(self._signal_categories))
        if len(found_signal_categories) != len(self._signal_categories):
            print(f'Warning: Did not find categories {list(set(self._signal_categories) - set(found_signal_categories))} in MVA classes.' + \
                  'Optimization performance may be severed because the MVA did not take the signal category into account.')
            
        self._signal_categories_found = found_signal_categories
        self._ignore_categories = ignore_categories
        self._aggregated_signal_column = aggregated_signal_column if aggregated_signal_column is not None else self._mva_label

        assert(len(steer['signal_categories']) == len(found_signal_categories))
    
    def run(self):
        # load all MVA signal outputs and aggregated sum at the end
        score_columns = [ f'{self._mva_label}#{class_name}' for class_name in self._signal_categories_found ] + [self._aggregated_signal_column]

        masks, data, weights, _1, _2 = self._cp.snapshotAt(score_columns, self._step, self._weight_column, self._split)
        is_signal, is_background = DataSource.signal_background_masks(self._cp._sources, masks, self._signal_categories, ignore_categories=self._ignore_categories)

        print(f'Total evt count: {weights.sum():.5g}')
        print(f'Signal evt count: {weights[is_signal].sum():.5g}')
        print(f'Background evt count: {weights[is_background].sum():.5g}')

        from zhh import PlotContext, CompositeBinaryModel
        from phc import export_figures
        from scipy.optimize import minimize, differential_evolution
        import matplotlib.pyplot as plt

        # optimize thresholds
        best_significance = 0
        best_mode = ''
        best_parameters:np.ndarray

        for mode in ['AGGREGATED_SUM', 'N_DIMENSIONAL_BINNED']:# get_args(OptimizeMVANDimensionalMode):
            probas = list(data.values())
            objective, guess, bounds = optimization_objective_factory(probas[:-1], weights, is_signal, is_background, mode=mode)
            
            res = differential_evolution(objective, x0=guess , bounds=bounds, seed=42) # fixed seed for reproducible cuts
            significance = 1/res.fun
            found_parameters:np.ndarray = res.x

            if significance > best_significance:
                best_significance = significance
                best_mode = mode
                best_parameters = found_parameters

        print(f'Found best significance {best_significance} with parameters {best_parameters}')

        assert(best_mode != 'LINEAR_FIT')
        # cutting on a transformation of a variable is not implemented; would need a FunctionalCut that takes in multiple columns associated with the cut
        
        self.saveCuts(mode=best_mode, parameters=np.round(best_parameters, decimals=4).tolist(),
                      columns=[ self._aggregated_signal_column ] if best_mode == 'AGGREGATED_SUM' else score_columns[:-1])

        # plot
        if best_mode == 'AGGREGATED_SUM':
            thresholds = CompositeBinaryModel.threshold_scan()
            discriminator = self._aggregated_signal_column

            statistics, best_threshold = CompositeBinaryModel.doThresholdScan(data[discriminator], thresholds, weights, is_signal, is_background)
            figures = CompositeBinaryModel.plotFn(statistics, f'{self._mva_name} Signal vs Background',
                                                  to_plot=[ (False, (0., 1.)) ], xlabel=self._aggregated_signal_column,
                                                  ild_style=self._cp.getILDStyleContext())
        elif best_mode == 'N_DIMENSIONAL_BINNED':
            own_thresholds = best_parameters[0::2]
            others_thresholds = best_parameters[1::2]

            figures = plot_binned_boxes(probas[:-1], weights, is_signal, is_background,
                                        own_thresholds, others_thresholds, labels=self._signal_categories_found)
        else:
            raise NotImplementedError(f'Plotting not implemented for mode <{best_mode}>')

        export_figures(self.output()[1].abspath, figures)

        self.attachCutGroup()

    def saveCuts(self, **kwargs):
        with self.output()[0].open('w') as jf:
            jf.write(dumps(kwargs))
    
    def loadCuts(self):
        with self.output()[0].open('r') as jf:
            dump = loads(jf.read())
            mode = dump['mode']

        cuts = []

        if mode == 'AGGREGATED_SUM':
            cuts += [ GreaterThanEqualCut(dump['columns'][0], dump['parameters'][0]) ]
        elif mode == 'N_DIMENSIONAL_BINNED':
            columns = dump['columns']
            parameters = dump['parameters']

            cuts += [ NDimensionalBinnedCut(columns, own_thresholds=parameters[0::2], others_thresholds=parameters[1::2]) ]
        elif mode == 'N_DIMENSIONAL_OR':
            raise Exception('WIP')

        return cuts
    
    def fetchCutGroup(self):
        if not len(self.cuts) and self.output()[0].exists():
            self.cuts = self.loadCuts()
        
        if len(self.cuts):
            return self.cuts
        else:
            raise Exception('No cuts could be found. Execute run() to find them.')

    def output(self):
        return [
            self.localTarget(self._cut_file),
            self.localTarget(self._plot_file)
        ]

    def complete(self) -> bool:
        files_exist = all([ target.exists() for target in self.output() ])
        if not files_exist:
            return False
        
        if not self._step_out in self._cp._cuts:
            print(f'Loading cuts from {self.output()[0].abspath}')

            from ..CutflowProcessor import MVAState

            self.fetchCutGroup()
            self.attachCutGroup()

        return (
            self._mva_name in self._cp._mvas and \
            self._step_out in self._cp._cuts
        )
    
    def reset(self):
        if self._step_out in self._cp._cuts:
            del self._cp._cuts[self._step_out]
        
        if self._mva_name in self._cp._mvas:
            del self._cp._mvas[self._mva_name]

def collect_mva_probabilities(cp:CutflowProcessor, mva_classes:list[str], step:int, split:int, label_name:str, weight_column:str, split_colum:str|None='split'):
    masks = {}
    masks_all = cp._masks[step][-1]
    tot_size = 0

    sources = cp._sources

    for source in sources:
        found = False

        for name, mask in masks_all:
            if name == source.getName():
                found = True
                break
            
        assert(found)
        masks[name] = (mask & (source.getStore()[split_colum] == split)) if split_colum is not None else mask
        tot_size += mask.sum()
    
    probas = np.zeros((tot_size, len(mva_classes)), dtype=np.float32)
    weights = np.zeros(tot_size, dtype=np.float32)

    counter = 0
    for i, source in enumerate(sources):
        src_name = source.getName()
        store = source.getStore()
        mask = masks[src_name]
        size = mask.sum()

        for j, (label, category) in enumerate(mva_classes):
            quantity = f'{label_name}#{category}'
            probas[counter:counter+size, j] = store[quantity][mask]
        
        weights[counter:counter+size] = store[weight_column][mask]

        counter += size

    return masks, probas, weights

def binned_box_selections(probas:list[np.ndarray], own_thresholds, others_thresholds)->list[np.ndarray]:
    """For each score column i in probas, builds the signal-enriched 'box' selection
    (own score high, summed score of all other columns low). See NDimensionalBinnedCut.

    Args:
        probas (list[np.ndarray]): one array per signal category, in the same order
            as own_thresholds/others_thresholds
        own_thresholds: per-category lower bound on the category's own score
        others_thresholds: per-category upper bound on the summed score of all other categories

    Returns:
        list[np.ndarray]: one boolean selection mask per category
    """
    total = np.sum(probas, axis=0)

    selections = []
    for i in range(len(probas)):
        own = probas[i]
        others = total - own
        selections.append((own >= own_thresholds[i]) & (others <= others_thresholds[i]))

    return selections

def plot_binned_boxes(probas:list[np.ndarray], weights:np.ndarray, is_signal:np.ndarray, is_background:np.ndarray,
                      own_thresholds, others_thresholds, labels:list[str], bins:int=40):
    """Plots, for each signal category, its own score vs. the summed score of all other
    categories, overlaid with the fitted signal-enriched box (own >= own_thresholds[i],
    others <= others_thresholds[i]).

    Args:
        probas (list[np.ndarray]): one array per signal category
        weights (np.ndarray): event weights
        is_signal (np.ndarray): mask selecting signal events (any category)
        is_background (np.ndarray): mask selecting background events
        own_thresholds: per-category lower bound on the category's own score
        others_thresholds: per-category upper bound on the summed score of all other categories
        labels (list[str]): per-category names, used for axis/title labels
        bins (int, optional): number of bins per axis for the background density. Defaults to 40.

    Returns:
        list[Figure]: one figure per signal category
    """
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from matplotlib.figure import Figure

    total = np.sum(probas, axis=0)
    figures:list[Figure] = []

    for i, label in enumerate(labels):
        own = probas[i]
        others = total - own

        fig, ax = plt.subplots(figsize=(5, 5))

        if is_background.sum():
            ax.hist2d(own[is_background], others[is_background], bins=bins, range=[[0, 1], [0, 1]],
                      weights=weights[is_background], cmap='Greys', norm='log')

        if is_signal.sum():
            ax.scatter(own[is_signal], others[is_signal], s=2, color='crimson', alpha=0.3, label='Signal', rasterized=True)

        ax.add_patch(Rectangle((own_thresholds[i], 0.), 1. - own_thresholds[i], others_thresholds[i],
                               fill=False, edgecolor='green', linewidth=2, label='Fitted box'))

        ax.set_xlim(0., 1.)
        ax.set_ylim(0., 1.)
        ax.set_xlabel(f'{label} score')
        ax.set_ylabel('Sum of other categories\' scores')
        ax.set_title(f'Signal-enriched box: {label}')
        ax.legend(loc='upper left')

        figures.append(fig)

    return figures

def optimization_objective_factory(probas:list[np.ndarray], weights:np.ndarray, is_signal:np.ndarray, is_background:np.ndarray, mode:str):

    n_unknowns = 0
    bounds = [(0, 1)]
    guess = [0.5]

    use_aggregated_sum = mode == 'AGGREGATED_SUM'
    use_linear_fit = mode == 'LINEAR_FIT'
    use_and = mode == 'N_DIMENSIONAL_AND'
    use_or = mode == 'N_DIMENSIONAL_OR'
    use_binned = mode == 'N_DIMENSIONAL_BINNED'

    if use_aggregated_sum:
        n_unknowns = 1
    elif use_binned:
        # per category: (lower bound on own score, upper bound on summed score of other categories)
        n_unknowns = 2 * len(probas)
        bounds = [(0.5, 1.), (0., 1.)] * len(probas)
        guess = [0.9, 0.1] * len(probas)
    else:
        if use_linear_fit:
            n_unknowns = len(probas)
        elif use_and or use_or:
            n_unknowns = len(probas)
        else:
            raise Exception('No mode selected. Please set either use_aggregated_sum, use_linear_fit, use_or or use_and')

        bounds = bounds * n_unknowns
        guess = guess * n_unknowns

    print(f'Optimizing for significance using MVA scores - Mode: <{mode}>')
    print('[Selected unweighted events] [Parameter values] [nSignal, nBackground -> Significance]')

    def objective(x, *args):
        if use_binned:
            # one box per signal category; keep events that fall into any of them
            box_selections = binned_box_selections(probas, x[0::2], x[1::2])
            selection = np.logical_or.reduce(box_selections)

            sig = np.array([ weights[box_selection & is_signal].sum() for box_selection in box_selections ])
            bkg = np.array([ weights[box_selection & is_background].sum() for box_selection in box_selections ])

            # combine the per-box significances in quadrature, as in SklearnMulticlassTrainingAction
            significances = np.nan_to_num(sig / np.sqrt(sig + bkg))
            significance = (significances ** 2).sum() ** 0.5
        else:
            selection = np.logical_and.reduce([ probas[i] >= x[i] for i in range(len(x)) ])

            if use_aggregated_sum:
                selection = np.sum(probas, axis=0) >= x[0]
            elif use_linear_fit:
                selection = probas[0] + ( np.sum([ [x[i] * probas[i+1]] for i in range(len(x) - 1)], axis=0) ) >= x[-1]
            elif use_and or use_or:
                # n-dimensional, and/or
                selection = (np.logical_and if use_and else np.logical_or).reduce([ probas[i] >= x[i] for i in range(len(x)) ])

            wt_sig = weights[selection & is_signal].sum()
            wt_bkg = weights[selection & is_background].sum()
            significance = wt_sig/(wt_sig + wt_bkg)**0.5

        wt_sig_total = weights[selection & is_signal].sum()
        wt_bkg_total = weights[selection & is_background].sum()

        print(f'[{selection.sum()}] [' + ', '.join([ f'{xi:.3g}' for xi in x ]) + f'] [{wt_sig_total:.3g}, {wt_bkg_total:.3g} -> {significance:.4g}]')
        return 1/significance if significance > 0 else np.inf

    return objective, guess, bounds