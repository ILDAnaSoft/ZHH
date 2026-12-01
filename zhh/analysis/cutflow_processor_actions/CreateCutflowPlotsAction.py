from ..CutflowProcessorAction import FileBasedProcessorAction, CutflowProcessor
import os.path as osp

class CreateCutflowPlotsAction(FileBasedProcessorAction):
    # passed on to CutflowProcessor.cutflowPlots()
    forwarded_arguments = ('hist_kwargs', 'plot_options_call', 'signal_categories', 'bins', 'annotate_cut')

    def __init__(self, cp:CutflowProcessor, steer:dict, file:str, steps:list[int]=[0],
                 base_steps:list[int]=[], split:int|None|list[int|None]=None, **kwargs):
        """Creates the cutflow plots (distribution of the cut variable before each cut and event counts per category).

        Args:
            file (str): output file (PDF)
            steps (list[int], optional): cut groups, in this order, e.g. [0, 2] for the preselection followed
                by cut group 2, skipping group 1. Defaults to [0].
            base_steps (list[int], optional): cut groups applied before the shown ones without being shown.
                Defaults to [] (all events). See CreateCutflowTable.
            split (int | None | list, optional): requested data split of the shown cut groups (one value for all
                or one entry per cut group). Defaults to None, i.e. the splits of the cut groups. See CreateCutflowTable.
            **kwargs: further arguments of CutflowProcessor.cutflowPlots() (see forwarded_arguments)
        """
        super().__init__(cp, steer)
        self._file = osp.expandvars(file)
        self._steps = steps
        self._base_steps = base_steps
        self._split = split
        self._kwargs = kwargs

    def run(self):
        self._cp.cutflowPlots(display=False, file=self._file, steps=self._steps,
                              base_steps=self._base_steps, split=self._split, **self._kwargs)

    def output(self):
        return self.localTarget(self._file)
