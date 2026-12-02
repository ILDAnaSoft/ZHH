from ..CutflowProcessorAction import CutflowProcessorAction, CutflowProcessor
from ..CutflowProcessor import SPLIT_COLUMN, SPLIT_WEIGHT_COLUMN, get_weight_column

class SplitDatasetsAction(CutflowProcessorAction):
    def __init__(self, cp:CutflowProcessor, steer:dict, fractions:list[float], **kwargs):
        """Randomly splits all datasets associated with a CutflowProcessor into len(fractions)+1 categories
        by a label column named SPLIT_COLUMN (split), where the fraction of each label is given by fractions.
        Re-calculated weights are calculated such that the sum of weights within dataset matches the sum
        before the split and assigned to the column SPLIT_WEIGHT_COLUMN (weights_split). Actions selecting a
        split use these weights (see get_weight_column()).

        Args:
            cp (CutflowProcessor): _description_
            steer (dict): _description_
            fractions (list[float]): list of n fractions for each of the n+1 categories
                                    fraction of category n+1 is calculated as 1-(...)
        """
        super().__init__(cp, steer)

        self._fractions = fractions

    def run(self):
        from zhh import apply_split, mod_weights_from_split

        for source in self._cp.getSources():
            store = source.getStore()
            store.resetView()

            apply_split(*self._fractions, source=source, name=SPLIT_COLUMN)
            store[SPLIT_WEIGHT_COLUMN] = mod_weights_from_split(source, split_prop=SPLIT_COLUMN, weight_prop=get_weight_column(None))

            store.itemsSnapshot(overwrite=True, items=[SPLIT_COLUMN, SPLIT_WEIGHT_COLUMN])

    def reset(self):
        for source in self._cp.getSources():
            store = source.getStore()
            [store.removeProperty(prop) for prop in [SPLIT_COLUMN, SPLIT_WEIGHT_COLUMN]]

    def complete(self):
        for source in self._cp.getSources():
            store = source.getStore()
            if not SPLIT_COLUMN in store or not SPLIT_WEIGHT_COLUMN in store:
                return False

        return True
