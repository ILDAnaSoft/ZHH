from ..CutflowProcessorAction import FileBasedProcessorAction, CutflowProcessor
from ...processes.EventCategories import EventCategories
import numpy as np

class PlotObservableAction(FileBasedProcessorAction):
    def __init__(self, cp:CutflowProcessor, steer:dict, observable:str, file:str, steps:list[int]=[],
                 split:int|None=None, plotTop9:bool=False, signal_categories:list[str]|None=None,
                 plot_kwargs:dict={}, **kwargs):
        """Plots the distribution of an observable per event category.

        Args:
            observable (str): column to plot
            file (str): output file (PDF)
            steps (list[int], optional): plots the events passing all these cut groups, e.g. [0] for the events
                after the preselection. Defaults to [] (no cuts).
            split (int | None, optional): select events of this data split; the weights are chosen accordingly
                (see get_weight_column()). Defaults to None (all events).
            plotTop9 (bool, optional): plot the 9 largest background categories separately. Defaults to False.
            signal_categories (list[str] | None, optional): event categories to draw as signal. Defaults to the
                signal categories of the steering file.
            plot_kwargs (dict, optional): options passed on to the plotting function. Defaults to {}.
        """

        super().__init__(cp, steer)

        self._observable = observable
        self._plot_file = file

        self._steps = steps
        self._split = split
        self._plotTop9 = plotTop9
        self._signal_categories = signal_categories
        self._plot_kwargs = plot_kwargs

    def run(self):
        from phc import export_figures

        figure = self._cp.plotAt(self._observable, self._steps, self._split, self._plotTop9,
                                 signal_category_names=self._signal_categories, **self._plot_kwargs)

        export_figures(self._plot_file, [ figure ])

    def output(self):
        return self.localTarget(self._plot_file)
