"""Flavor-Aware Kinematic (FAK) reconstruction: likelihood ratios of the ZHH and ZZH hypotheses per event.

base.py holds the data container (KinematicDataChunk), the hypotheses and the bases of the models; each model is in
its own file (Model_*.py).
"""
from .base import Channel, FlavorTags, KinematicDataChunk, load_4v, load_fsc, expand_column_specs, load_columns, \
    relevant_permutations, v4_by_idx, inv_mass, pair_masses, dijet_masses, as_chunk_list, \
    resolve_process_codes, process_names, event_labels, \
    FAKinematicHypothesis, MEMHypothesisBase, FAKinematicScoringModel, FAKinematicParamModel, \
    class_hist_label, plot_log_likelihoods, plot_log_likelihood_ratios, plot_roc_curve
from .hypotheses import ZHHHypothesisLL, ZZHHypothesisLL, bbbb_flavor_score, quark_antiquark_probabilities, qqbar_pair_score
from .Model_MEM_v1 import Model_MEM_v1

__all__ = [
    # channels and data
    'Channel', 'FlavorTags',
    'KinematicDataChunk', 'load_4v', 'load_fsc', 'expand_column_specs', 'load_columns',
    # kinematics and truth helpers
    'relevant_permutations', 'v4_by_idx', 'inv_mass', 'pair_masses', 'dijet_masses', 'as_chunk_list',
    'resolve_process_codes', 'process_names', 'event_labels',
    # hypotheses and model bases
    'FAKinematicHypothesis', 'MEMHypothesisBase', 'FAKinematicScoringModel', 'FAKinematicParamModel',
    'ZHHHypothesisLL', 'ZZHHypothesisLL', 'bbbb_flavor_score', 'quark_antiquark_probabilities', 'qqbar_pair_score',
    # plotting
    'class_hist_label', 'plot_log_likelihoods', 'plot_log_likelihood_ratios', 'plot_roc_curve',
    # models
    'Model_MEM_v1',
]
