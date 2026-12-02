from ..CutflowProcessorAction import FileBasedProcessorAction, CutflowProcessor
import numpy as np

class WriteMVADataAction(FileBasedProcessorAction):
    def __init__(self, cp: CutflowProcessor, steer: dict, mva:str,
                 steps:list[int]=[0], train_split:int=0, test_split:int=1, val_split:int|None=None, **kwargs):
        """Writes out MVA data for training and testing. Assumes a splitting into different categories
        has been performed previously using SplitDatasetsAction. The physical weights are those of the
        respective split (see get_weight_column()).

        Args:
            cp (CutflowProcessor): _description_
            steer (dict): _description_
            mva (str): name of MVA to use
            steps (list[int]): uses the events passing all these cut groups. Defaults to [0] (after the preselection).
            train_split (int, optional): split of training dataset. Defaults to 0.
            test_split (int, optional): split of test dataset. Defaults to 1.
            val_split (int, optional): split of validation dataset. if None, no _val
                                       columns will be written. Defaults to None.
        """
        super().__init__(cp, steer)
        
        from zhh import find_by

        mva_spec:dict = find_by(steer['mvas'], 'name', mva, is_dict=True)

        self._mva = mva
        self._classes = mva_spec['classes']
        self._features = mva_spec['features']
        self._data_file = mva_spec['data_file']
        self._ignore_categories:list[str] = mva_spec.get('ignore_categories', [])

        self._steps = steps

        self._train_split = train_split
        self._test_split = test_split
        self._val_split = val_split

    def run(self):
        from zhh import DataExtractor
        extractor = DataExtractor(self._cp, features=self._features)

        dump = {
            'features': self._features,
            'classes': self._classes }

        src_idx_train, event_num_train, \
        y_train, w_train, w_train_phys, X_train = extractor.extract(self._classes, steps=self._steps,
                                                                    split=self._train_split, ignore_categories=self._ignore_categories)
        
        dump['src_idx_train'] = src_idx_train
        dump['event_num_train'] = event_num_train
        dump['y_train'] = y_train
        dump['w_train'] = w_train
        dump['w_train_phys'] = w_train_phys
        dump['X_train'] = X_train

        src_idx_test, event_num_test, \
        y_test, w_test, w_test_phys, X_test = extractor.extract(self._classes, steps=self._steps,
                                                                split=self._test_split, ignore_categories=self._ignore_categories)
        
        dump['src_idx_test'] = src_idx_test
        dump['event_num_test'] = event_num_test
        dump['y_test'] = y_test
        dump['w_test'] = w_test
        dump['w_test_phys'] = w_test_phys
        dump['X_test'] = X_test
        
        if self._val_split is not None:
            src_idx_val, event_num_val, \
            y_val, w_val, w_val_phys, X_val = extractor.extract(self._classes, steps=self._steps,
                                                                split=self._val_split, ignore_categories=self._ignore_categories)

            dump['src_idx_val'] = src_idx_val
            dump['event_num_val'] = event_num_val
            dump['y_val'] = y_val
            dump['w_val'] = w_val
            dump['w_val_phys'] = w_val_phys
            dump['X_val'] = X_val

        np.savez_compressed(self._data_file, **dump)

    def output(self):
        return self.localTarget(self._data_file)