import numpy as np
from .base import FAKinematicScoringModel, MEMHypothesisBase

class Model_MEM_v1(FAKinematicScoringModel):
    """log ratio of ZHH and ZZH, each summed over jet permutations:

        log_tot = logsumexp_perm[ log ME + A * log w_mass - B * s_flavor ]

    with Gaussian Higgs-mass weights (both dijets for ZHH, only the Higgs dijet for ZZH, because
    Physsim's ZZH matrix element already contains the Breit-Wigner of the Z decaying to b bbar).
    Expects signal_hypothesis = ZHH and background_hypothesis = ZZH, both already run() on the same events.
    Nothing is learned (no fit()); score() works without the data chunks, but plots() needs them.
    """
    
    AVERAGE_PERMUTATIONS = False
    USES_ME = True
    NEEDS_KDCS = False
    AUTO_BINS = False

    def __init__(self, signal_hypothesis:MEMHypothesisBase, background_hypothesis:MEMHypothesisBase,
                 A:float=1., B:float=1., m_higgs:float=125., dijet_sigma:float=10.):
        super().__init__(signal_hypothesis, background_hypothesis, B=B)

        self.A = A
        self.m_higgs = m_higgs
        self.dijet_sigma = dijet_sigma

    def logPermutationTerms(self, kdc):
        zhh, zzh = self.signal_hypothesis, self.background_hypothesis
        gauss = lambda m: -(m - self.m_higgs)**2 / (2 * self.dijet_sigma**2)

        log_w_zhh = gauss(zhh.inv_masses[:, :, 0]) + gauss(zhh.inv_masses[:, :, 1])
        log_w_zzh = gauss(zzh.inv_masses[:, :, 0])

        return np.log(zhh.me) + self.A * log_w_zhh, np.log(zzh.me) + self.A * log_w_zzh
