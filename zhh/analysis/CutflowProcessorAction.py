from os import getcwd, path as osp
from .CutflowProcessor import CutflowProcessor
from law.target.local import LocalTarget, LocalFileSystem, LocalFileTarget, LocalDirectoryTarget
from law.util import flatten
from collections.abc import Iterable, Sequence

config = {
    'relative_filesystem': LocalFileSystem(base=getcwd()),
    'absolute_filesystem': LocalFileSystem()
}

class CutflowProcessorAction:
    # all non-complete actions with transforms_data=True will trigger
    # a rescheduling of downstream actions with transforms_data=True
    transforms_data = True

    # if interruptible=False, will catch a KeyboardInterrupt to reset()
    # the affected action
    interruptible = True

    # arguments accepted in addition to the parameters of __init__, e.g. because the
    # action forwards them to another function (see checkArguments())
    forwarded_arguments:tuple[str, ...] = ()

    def __init__(self, cp:CutflowProcessor, steer:dict):
        self._cp = cp
        self._steer = steer

    @classmethod
    def checkArguments(cls, arguments:dict):
        """Raises a ValueError if arguments (e.g. from a steering file) contain any argument the
        action does not accept, i.e. which is neither a parameter of its __init__ nor listed in
        forwarded_arguments. This prevents removed or misspelled arguments from being ignored.

        Args:
            arguments (dict): keyword arguments the action is instantiated with
        """
        import inspect

        name = cls.__name__.removesuffix('Action')

        # TODO: remove this check in the future; afterwards, step_start/step_end are reported as unknown arguments below
        removed = [ arg for arg in ['step_start', 'step_end'] if arg in arguments ]
        if len(removed):
            raise ValueError(f'{name}: the arguments {removed} have been removed. Use steps instead, a list of cut groups, '
                             'e.g. steps: [0, 1] for step_start: 0 and step_end: 1')

        parameters = inspect.signature(cls.__init__).parameters.values()
        accepted = { parameter.name for parameter in parameters
                     if parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY) } | set(cls.forwarded_arguments)

        unknown = sorted(set(arguments) - accepted)
        if len(unknown):
            raise ValueError(f'{name}: unknown arguments {unknown}. Accepted arguments: {sorted(accepted - {"self", "cp", "steer"})}')
    
    def run(self):
        raise Exception('NotImplemented')
    
    def complete(self)->bool:
        raise Exception('NotImplemented')
    
    def reset(self):
        raise Exception('NotImplemented')

class FileBasedProcessorAction(CutflowProcessorAction):
    def __init__(self, cp: CutflowProcessor, steer:dict, **kwargs):
        super().__init__(cp, steer)

    def output(self)->LocalTarget|Sequence[LocalTarget]:
        raise Exception('NotImplemented')

    def complete(self)->bool:
        targets = self.output()
        if not isinstance(targets, Iterable):
            targets = [targets]
        
        for target in targets:
            if not target.exists():
                return False

        return True

    def reset(self):
        for target in flatten(self.output()):
            target.remove()
    
    @classmethod
    def localTarget(cls, path:str, is_file:bool=True, abs_path:bool|None=None):
        """Shorthand for defining a target

        Args:
            path (str): _description_
            is_file (bool, optional): _description_. Defaults to True.
            abs_path (bool, optional): _description_. Defaults to False.

        Returns:
            _type_: _description_
        """
        
        if abs_path is None:
            abs_path = osp.isabs(path)

        return (LocalFileTarget if is_file else LocalDirectoryTarget)(path,
            fs=config['absolute_filesystem'] if abs_path else config['relative_filesystem'])