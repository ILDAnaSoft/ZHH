"""ZHH and ZZH hypotheses of the lepton channel (LL: Z -> l+ l-, HH -> b bbar b bbar) with Physsim matrix elements.

Both evaluate the dijet masses and the quark-antiquark flavor score of each jet pairing (quark-like probability:
sum of the b, c, d, s and u scores of a jet, antiquark-like: sum of the bbar, ... ubar scores; the gluon score is not
used); with compute_me=True (default) also
the Physsim matrix element with the jet pairing. Models that do not use the matrix elements (all but Model_MEM_v1)
run them with compute_me=False. The Whizard matrix elements of Model_MEM_v2 are integrals over the parton energies
and are attached to the chunk instead (mem_integration.attach_tf_integrals, Model_MEM_v2.prepareChunk).
"""
import numpy as np
from typing import ClassVar
from .base import MEMHypothesisBase, FlavorTags

QUARK_FLAVORS:tuple[str, ...] = ('b', 'c', 'd', 's', 'u')
ANTIQUARK_FLAVORS:tuple[str, ...] = ('bbar', 'cbar', 'dbar', 'sbar', 'ubar')

def quark_antiquark_probabilities(ftags:list[FlavorTags])->tuple[np.ndarray, np.ndarray]:
    """(pq, pqbar), each of shape (n, n_jets): per jet the summed quark-like (b, c, d, s, u) and antiquark-like
    (bbar, cbar, dbar, sbar, ubar) flavor-tag scores"""

    pq    = np.stack([ np.sum([ ftag.getByFlavor(f) for f in QUARK_FLAVORS ], axis=0) for ftag in ftags ], axis=1)
    pqbar = np.stack([ np.sum([ ftag.getByFlavor(f) for f in ANTIQUARK_FLAVORS ], axis=0) for ftag in ftags ], axis=1)

    return pq, pqbar

def qqbar_pair_score(pq:np.ndarray, pqbar:np.ndarray, i:int, j:int, ordered:bool=False, eps:float=1e-20)->np.ndarray:
    """-log P(q qbar) of the jet pair (i, j). If ordered, jet i must be the quark and jet j the antiquark (e.g. the
    Z -> q qbar of ZZH, whose matrix element distinguishes charge asymmetry); else either assignment counts"""

    if ordered:
        return -np.log(eps + pq[:, i] * pqbar[:, j])

    return -np.log(eps + pq[:, i] * pqbar[:, j] + pqbar[:, i] * pq[:, j])

def bbbb_flavor_score(pb:np.ndarray, pbbar:np.ndarray, perm:list[int], eps:float=1e-20)->np.ndarray:
    """-log P(b bbar) of the jet pairs (perm[0], perm[1]) and (perm[2], perm[3]), summed; per-jet b / bbar
    probabilities pb, pbbar of shape (n, n_jets)"""

    s12_bb = -np.log(eps + pb[:, perm[0]] * pbbar[:, perm[1]] + pbbar[:, perm[0]] * pb[:, perm[1]])
    s34_bb = -np.log(eps + pb[:, perm[2]] * pbbar[:, perm[3]] + pbbar[:, perm[2]] * pb[:, perm[3]])

    return s12_bb + s34_bb

class ZHHHypothesisLL(MEMHypothesisBase):
    """e+e- -> Z H H -> l+ l- (b bbar)(b bbar). The jet permutations pair the four jets into two Higgs candidates
    (3 pairings, the two Higgs bosons are interchangeable).

    Args:
        z_lepton_pdg: |PDG| of the leptons from the Z decay (13: muons); sets the Physsim decay mode
        kwargs: see MEMHypothesisBase (compute_me, pol_e, pol_p, higgs_prop_type, higgs_prop_width, chunk_size) and
            FAKinematicHypothesis (name, label, process_list)
    """

    name = 'zhh'
    label = 'ZHH'
    JET_PERMS:ClassVar[list[list[int]]] = [[0, 1, 2, 3], [0, 2, 1, 3], [0, 3, 1, 2]]

    def __init__(self, z_lepton_pdg:int=13, **kwargs):
        super().__init__(self.JET_PERMS, **kwargs)
        self.z_lepton_mode = self.PDG_TO_LCME_MODE[z_lepton_pdg]

    def calcME(self, momenta, jm):
        from zhh.mem.Physsim.build.PhyssimWrapper import calc_me_zhh_jm

        return calc_me_zhh_jm(self.pol_e, self.pol_p, self.z_lepton_mode,
                              momenta, jm, self.higgs_prop_type, self.higgs_prop_width)

    def _calcFlavorScore(self, ftags, perm):
        return self.calcFlavorScore(*quark_antiquark_probabilities(ftags), perm)

    def calcFlavorScore(self, pq, pqbar, perm):
        """both Higgs candidates H -> q qbar, either jet may be the quark"""

        return qqbar_pair_score(pq, pqbar, perm[0], perm[1]) + qqbar_pair_score(pq, pqbar, perm[2], perm[3])

class ZZHHypothesisLL(MEMHypothesisBase):
    """e+e- -> Z Z H -> l+ l- (b bbar) H(b bbar). The first jet pair of each permutation is the Higgs, the second the
    Z -> b bbar with the third jet as b and the fourth as bbar (12 permutations, as Physsim distinguishes b and bbar).

    Args: as ZHHHypothesisLL
    """

    name = 'zzh'
    label = 'ZZH'
    JET_PERMS:ClassVar[list[list[int]]] = [[0, 1, 2, 3], [0, 2, 1, 3], [0, 3, 1, 2], [1, 2, 0, 3], [1, 3, 0, 2], [2, 3, 0, 1],
                                           [0, 1, 3, 2], [0, 2, 3, 1], [0, 3, 2, 1], [1, 2, 3, 0], [1, 3, 2, 0], [2, 3, 1, 0]]
    
    # Physsim decay mode of the second Z (to b bbar)
    zzh_z2_lepton_mode:int = MEMHypothesisBase.PDG_TO_LCME_MODE[5]

    def __init__(self, z_lepton_pdg:int=13, **kwargs):
        super().__init__(self.JET_PERMS, **kwargs)
        self.z_lepton_mode = self.PDG_TO_LCME_MODE[z_lepton_pdg]

    def calcME(self, momenta, jm):
        from zhh.mem.Physsim.build.PhyssimWrapper import calc_me_zzh_jm

        return calc_me_zzh_jm(self.pol_e, self.pol_p, self.z_lepton_mode, self.zzh_z2_lepton_mode,
                              momenta, jm, self.higgs_prop_type, self.higgs_prop_width)

    def _calcFlavorScore(self, ftags, perm):
        return self.calcFlavorScore(*quark_antiquark_probabilities(ftags), perm)

    def calcFlavorScore(self, pq, pqbar, perm):
        """Higgs candidate (perm[0], perm[1]) H -> q qbar, either jet may be the quark; Z candidate with charge
        asymmetry: the matrix element distinguishes the quark (perm[2]) from the antiquark (perm[3]), and both orders
        are among the permutations, so only the ordered assignment counts"""

        return qqbar_pair_score(pq, pqbar, perm[0], perm[1]) + qqbar_pair_score(pq, pqbar, perm[2], perm[3], ordered=True)
