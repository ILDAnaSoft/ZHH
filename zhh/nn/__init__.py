"""Neural network models of the ZHH analysis.

Importing this package does not import torch; the submodules are loaded on first access of their attributes:

    from zhh.nn import ParTEventClassifier   # numpy-only until predict() is called

Submodules:
    ParticleTransformerModels : torch modules (ParT variants on top of FlavorTag.nn.ParticleTransformer)
    EventClassifier           : ParTEventClassifier: exported model directory -> preprocessing + inference

All submodules only use relative imports within zhh.nn, so this directory can also be loaded as a standalone
package without importing zhh.
"""

import importlib

_LAZY = {
    'ParticleTransformerTaggerWithEventFeatures': 'ParticleTransformerModels',
    'ParticleTransformerTaggerMultiJetHypotheses': 'ParticleTransformerModels',
    'create_model': 'ParticleTransformerModels',
    'ParTEventClassifier': 'EventClassifier',
    'export_etag_run': 'EventClassifier',
}

__all__ = list(_LAZY)

def __getattr__(name:str):
    if name in _LAZY:
        module = importlib.import_module(f'.{_LAZY[name]}', __name__)
        return getattr(module, name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
