from typing import Optional
from tqdm.auto import tqdm
import numpy as np
import uproot as ur
from collections.abc import Callable, Sequence
from .TTreeInterface import TTreeInterface
from .DataStore import DataStore

# beam polarization and event weights: implemented in hep_workflows, re-exported here for backwards compatibility
from hep_workflows.utils.preselection_analysis import DEFAULTS, set_polarization, get_polarization, \
    get_polarization_weights, w_prefacs, combined_cross_section, get_pol_key, get_w_pol, sample_weight, \
    get_preselection_meta, parse_json, file_get_polarization

def extract_dijet_masses(dijetMass:ur.TBranch)->tuple[np.ndarray, np.ndarray]:
    import awkward as ak

    aka = dijetMass.array()
    mask = ak.num(aka) > 0

    mh1 = np.array(ak.fill_none(aka.mask[mask][:, 0], -1), dtype='f')
    mh2 = np.array(ak.fill_none(aka.mask[mask][:, 1], -1), dtype='f')
    
    return mh1, mh2

def extract_b_tagging_values(bTags:ur.TBranch)->tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    import awkward as ak
    
    btags = ak.sort(bTags.array(), ascending=False)

    return (
        np.array(ak.fill_none(btags.mask[ak.num(btags) > 0][:, 0], -1), dtype='f'),
        np.array(ak.fill_none(btags.mask[ak.num(btags) > 1][:, 1], -1), dtype='f'),
        np.array(ak.fill_none(btags.mask[ak.num(btags) > 2][:, 2], -1), dtype='f'),
        np.array(ak.fill_none(btags.mask[ak.num(btags) > 3][:, 3], -1), dtype='f')
    )

fs_columns = ['Nd', 'Nu', 'Ns', 'Nc', 'Nb', 'Nt', 'Ne1', 'Nv1', 'Ne2', 'Nv2', 'Ne3', 'Nv3', 'Ng', 'Ny', 'NZ', 'NW', 'NH']

class PDG2FSCMap:
    d = 0
    u = 1
    s = 2
    c = 3
    b = 4
    t = 5
    e1 = 6
    v1 = 7
    e2 = 8
    v2 = 9
    e3 = 10
    v3 = 11
    g = 12
    y = 13
    Z = 14
    W = 15
    H = 16

PDG2FSC = PDG2FSCMap()

def apply_order(categories:list[str], order:Sequence[str]|Callable)->list:
    if isinstance(order, Callable):
        return order(categories)
    elif isinstance(order, list):
        categories_new = order
        for cat in categories:
            if not cat in categories_new:
                categories_new.append(cat)
    
        return categories_new
    else:
        print(order)
        raise Exception('No implementation to process given order')

def weighted_counts_by_categories(presel_results:TTreeInterface|DataStore, categories_selected:Optional[np.ndarray]=None, weight_prop:str='weight', weights:np.ndarray|None=None):
    
    categories = np.array(categories_selected) if categories_selected is not None else np.unique(presel_results['event_category'])
    counts = np.zeros(len(categories), dtype=float)
    
    for i, cat in enumerate(categories):
        counts[i] += (weights if weights is not None else presel_results[weight_prop])[presel_results['event_category'] == cat].sum()
        
    return categories, counts

def calc_preselection_by_event_categories(subset:TTreeInterface|DataStore, processes:np.ndarray,
                                          quantity:Optional[str]=None,
                                          order:list[str]|Callable|None=None,
                                          categories_selected:Optional[list[int]]=None,
                                          categories_additional:Optional[int]=3,
                                          weighted:bool=True,
                                          weight_prop:str='weight',
                                          weights:np.ndarray|None=None,
                                          categories:Optional[np.ndarray]=None, counts:Optional[np.ndarray]=None)->dict[str, np.ndarray]:
    
    """Processes event categories. For a given TTreeInterface, in the default case,
    for all event categories, a list of events processes with weight and selected quantity
    (which must exist in TTreeInterface) is returned. categories_selected and
    categories_additional can be used to select the event categories to be included dyna-
    mically by their importance. The order of results will be descending with respect to
    the sum of event weights.

    Args:
        subset (np.ndarray): _description_
        processes (np.ndarray): _description_  
        weighted (bool, optional): Whether the correct proc_pol weighting should be used. Defaults to True.
        quantity (str, optional): _description_. Defaults to 'll_mz'.
        categories_selected (list, optional): Event categories to include in any case. Defaults to [17].
        categories_additional (Optional[int], optional): n-th most contributing categories to include as well. Defaults to 3.
        order (Optional[list, Callable]): Either Callable that sorts the given categories or list which may be used for sorting. Defaults to None.
        nbins (int, optional): _description_. Defaults to 100.
        yscale (Optional[str], optional): _description_. Defaults to None.
        ild_style_kwargs (dict, optional): _description_. Defaults to {}.

    Returns:
        _type_: _description_
    """
    
    from ..processes.EventCategories import EventCategories
    if categories_additional == 0:
        categories_additional = None
    
    if weights is not None:
        weighted = True
    
    # Find relevant event categories
    event_category = subset['event_category']
    pid_arr = subset['pid']
    weights = weights if weights is not None else subset[weight_prop]

    if weighted:
        if categories is None or counts is None:
            categories = np.array(categories_selected) if (categories_additional is None and categories_selected is not None) else np.unique(event_category)
            categories, counts = weighted_counts_by_categories(subset, categories, weights=weights)
        else:
            if categories_selected is not None and categories_additional is None:
                mask = np.isin(categories, categories_selected)
                categories, counts = categories[mask], counts[mask]
    else:
        categories, counts = np.unique(event_category, return_counts=True)
        
    # Sort and include categories_additional (descending)
    if categories_additional is not None:
        count_sort_ind = np.argsort(-counts)
        counts, categories = counts[count_sort_ind], categories[count_sort_ind]
        
        mask = np.isin(categories, categories_selected) if categories_selected is not None else np.zeros(len(categories), dtype='?')
        
        n_additional = 0
        for i in range(len(categories)):
            if not mask[i]:
                if n_additional < categories_additional:
                    mask[i] = True
                    n_additional += 1
                else:
                    break
                
        categories, counts = categories[mask], counts[mask]
    
    # Sort and include categories_additional (ascending for correct plotting)
    count_sort_ind = np.argsort(counts)
    counts, categories = counts[count_sort_ind], categories[count_sort_ind]
    categories_list = categories.tolist()
    
    if isinstance(order, Sequence):
        if isinstance(order, list):
            order = order.copy()
            
        categories_list = apply_order(categories_list, order)
    
    calc_dict  = {}
    
    for category in (pbar := tqdm(categories_list)):
        label = EventCategories.inverted[category]
        pbar.set_description(f'Processing event category {label}')
        
        covered_processes = []

        mask = (event_category == category)
        pids = np.unique(pid_arr[mask])
        
        process_masks = []
        
        # Collect contributions from all proc_pol combinations of a process
        for pid in pids:
            process_name = processes['process'][processes['pid'] == pid][0]
            
            if process_name in covered_processes:
                continue
            else:
                covered_processes.append(process_name)
            
            mask_process = np.zeros(len(mask), dtype='?')
            
            for pidc in processes['pid'][processes['process'] == process_name]:
                #print(f"> {processes['proc_pol'][processes['pid'] == pidc][0]}")
                mask_process = mask_process | (pid_arr == pidc)
            
            mask_process = mask & mask_process
            
            process_masks.append(mask_process)
        
        category_mask = np.logical_or.reduce(process_masks)
        
        if quantity is None:
            calc_dict[label] = (None, weights[category_mask])
        else:
            calc_dict[label] = (subset[quantity][category_mask], weights[category_mask])
            
    return calc_dict


def calc_preselection_by_processes(presel_results:np.ndarray, processes:np.ndarray, weights:np.ndarray,
                                    weighted:bool=True,
                                    quantity:Optional[str]=None,
                                    processes_selected:Optional[list]=None,
                                    processes_additional:Optional[int]=None,
                                    order:Optional[list]=None,
                                    xlim:Optional[tuple]=None,
                                    check_hypothesis:Optional[str]=None)->list[dict]:
    
    """Calculate the preselection results for a given hypothesis by event categories

    Args:
        presel_results (np.ndarray): _description_
        weights (np.ndarray): _description_
        processes (list, optional): _description_..
        quantity (str, optional): _description_. Defaults to 'll_mz'.
        mode (int): 0 for sorting by processes, 1 for sorting by event_categories
        weighted (bool, optional): Whether the correct proc_pol weighting should be used. Defaults to True.
        processes_selected (Optional[list[str]]): Processes to include in any case. Defaults to None.
        processes_additional (Optional[int], optional): n-th most-contributing processes are included. Defaults to None.
        order (Optional[list]): list of process names to sort by. Defaults to None.
        unit (str, optional): _description_. Defaults to 'GeV'.
        nbins (int, optional): _description_. Defaults to 100.
        xlim (Optional[tuple], optional): _description_. Defaults to None.
        check_hypothesis (str, optional): If either llHH, vvHH or qqHH, will check if events pass the respective total selection as well. Defaults to None.
        yscale (Optional[str], optional): _description_. Defaults to None.
        ild_style_kwargs (dict, optional): _description_. Defaults to {}.

    Returns:
        _type_: _description_
    """
    
    # Make sure that the weights are ordered exactly by index
    assert(np.sum(weights['pid'] == np.arange(len(weights))) == len(weights))
    
    if xlim is not None and isinstance(quantity, str):
        subset = presel_results[(presel_results[quantity] > xlim[0]) & (presel_results[quantity] < xlim[1])]
    else:
        subset = presel_results
    
    # Find relevant processes
    process_names = np.unique(processes['process'])
    process_counts = np.zeros(len(process_names), dtype=float if weighted else int)
        
    for i, process_name in enumerate(process_names):
        pids = processes['pid'][processes['process'] == process_name]
        
        if weighted:
            process_counts[i] += np.sum(np.isin(subset['pid'], pids) * weights['weight'][subset['pid']])
        else:
            process_counts[i] = np.sum(np.isin(subset['pid'], pids))
 
    count_sort_ind = np.argsort(-process_counts)
    process_names = process_names[count_sort_ind]
    
    mask = np.isin(process_names, processes_selected) if processes_selected is not None else np.zeros(len(process_names), dtype='?')
    
    if processes_additional is not None:
        n_additional = 0
        for i in range(len(process_names)):
            if not mask[i]:
                if n_additional < processes_additional:
                    mask[i] = True
                    n_additional += 1
                else:
                    break
                
    process_names = process_names[mask]
    
    calc_dict_all  = {}
    calc_dict_pass = {}
    
    for proccess_name in (pbar := tqdm(process_names)):
        pbar.set_description(f'Processing process {proccess_name}')
        
        process_masks = []
        
        # Collect contributions from all proc_pol combinations of a process
        for pid in processes['pid'][processes['process'] == proccess_name]:
            process_masks.append((subset['pid'] == pid))
        
        mask = np.logical_or.reduce(process_masks)
        
        if quantity is None:
            calc_dict_all[proccess_name] = (None, weights['weight'][subset['pid'][mask]])
        else:
            calc_dict_all[proccess_name] = (subset[quantity][mask], weights['weight'][subset['pid'][mask]])
        
        if check_hypothesis is not None:
            category_mask_pass = mask & subset[f'{check_hypothesis[:2]}_pass']
            if quantity is None:
                calc_dict_pass[proccess_name] = (None, weights['weight'][subset['pid'][category_mask_pass]])        
            else:
                calc_dict_pass[proccess_name] = (subset[quantity][category_mask_pass], weights['weight'][subset['pid'][category_mask_pass]])
    
    if check_hypothesis is not None:
        return [calc_dict_all, calc_dict_pass]
    else:
        return [calc_dict_all]
