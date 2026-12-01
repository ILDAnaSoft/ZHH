from ..CutflowProcessorAction import CutflowProcessorAction, CutflowProcessor
from ..Cuts import Cut
import os

class ApplyCutsAction(CutflowProcessorAction):
    interruptible = False # makes sure to delete HDF5 dataset to avoid corrupted datasets on interrupt

    def __init__(self, cp:CutflowProcessor, steer:dict, step:int, cuts:str, split:int|None=None,
                 cache:str|None=None, **kwargs):
        """Evaluates the cuts of a cut group on all events (see CutflowProcessor.process()). The
        masks do not depend on other cut groups; which cut groups are combined is selected by the
        actions using the masks (e.g. steps and base_steps of CreateCutflowTable).

        Args:
            cp (CutflowProcessor): _description_
            steer (dict): _description_
            step (int): Incrementing index of cut group
            cuts (str): Name of cut group
            split (int|None): data split the cuts are meant for, e.g. 1 for cuts on MVA outputs
                              which are only calculated for the test data. Every selection including
                              this cut group (and the cut groups following it in a table) is then
                              restricted to that split and uses its weights. Defaults to None (all events).
            cache (str|None): Path to pickle file for caching of the preselection
        """

        super().__init__(cp, steer)

        self._step = step
        self._cuts = steer['cuts'][cuts]
        self._split = split
        self._cache = os.path.expandvars(cache) if isinstance(cache, str) else None

    def fetchCuts(self):
        from zhh import cutflow_parse_cuts
        return cutflow_parse_cuts(self._cuts, mvas=self._cp._mvas) if not self._step in self._cp._cuts else self._cp._cuts[self._step]

    def run(self):
        self._cp.process(step=self._step, cuts=self.fetchCuts(), split=self._split, cache=self._cache)

    def complete(self)->bool:
        # preload from cache
        if self._step in self._cp._masks:
            return True
        elif self._step == 0 and self._cache is not None and os.path.isfile(self._cache):
            cuts_steer = self.fetchCuts()
            self._cp.process(step=self._step, cuts=cuts_steer, split=self._split, cache=self._cache)

            return Cut.hash_cuts(cuts_steer) == self._cp._cuts_hash
        else:
            return False
    
    def reset(self):
        # only preselection/step=0 is cached in CutflowProcessor.process()
        if self._cache is not None:
            if self._step == 0 and os.path.isfile(self._cache):
                os.remove(self._cache)

        # the masks of other cut groups do not depend on this one
        if self._step in self._cp._masks:
            del self._cp._masks[self._step]

        if self._step in self._cp._step_splits:
            del self._cp._step_splits[self._step]
