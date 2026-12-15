from collections.abc import Callable, Mapping, Sequence
from typing import Any, Dict, TypeVar
import numpy as np

class LazilyLoadedObject(Sequence):
    def __getitem__(self, key:str|tuple)->np.ndarray:
        raise Exception(f'__getitem__ not implemented')

class LazyTablelike(LazilyLoadedObject):
    def __init__(self, length:int):
        self._length = length
        self._props = {}
        
    def __len__(self)->int:
        return self._length
    
    def keys(self):
        return self._props.keys()
        
    def __setitem__(self, key, fetch_func:Callable[[], Any]):
        if not isinstance(fetch_func, Callable):
            raise Exception(f'fetch_func for property <{key}> must be a callable')
        
        self._props[key] = fetch_func
    
    def __getitem__(self, key):
        if key in self._props:
            return self._props[key]()
        
        raise Exception(f'Property <{key}> not found')

T = TypeVar('T', bound='MixedLazyTablelike')

class MixedLazyTablelike(LazilyLoadedObject):
    """Interface to data from mixed sources: Properties and items.
    Properties may be loaded lazily from arbitrary underlying data sour-
    ces, while items should be loaded immediately from memory. Should
    behave like a named numpy array, but only load properties when they
    are accessed.
    Items are writable, in-memory properties assigned using a np array.
    Props are read-only and assigned using a function returning the ac-
    tual value. If the value given to the assignment operator is a call-
    able, it is treated as a property, otherwise as an item. Resolution
    order for a given key is props/items, then the default handler (if
    specified). Overwriting an existing key (either prop/item) will re-
    move the previous assignment and register the new value as either
    prop or item.

    Args:
        LazilyLoadedObject (_type_): _description_
    """
    def __init__(self, length:int, mask:np.ndarray|None=None,
                 defaultHandler:Callable|None=None):
        
        """_summary_

        Args:
            length (int): _description_
            mask (np.ndarray | None, optional): _description_. Defaults to None.
            defaultHandler (Callable | None, optional): If a Callable,
                will be used at the very end of the resolution order
                to fetch a value. Defaults to None.
        """
        
        self._l0 = length
        self._length = length
        
        self._props = {}
        self._items = {}
        
        self._masks = []
        self._mask = None
        self._defaultHandler = defaultHandler
                
        if mask:
            self.maskAppend(mask)
            
    def setDefaultHandler(self, handler:Callable):
        """Sets a default handler for the container. This handler is called
        when an item is not found in the container.
        
        Args:
            handler (Callable): A callable that takes a key and returns a value.
        """
        self._defaultHandler = handler
    
    def maskAppend(self, mask:np.ndarray):
        self._masks.append(mask)
        if self._mask is None:
            self._mask = mask
        else:
            self._mask = self.masksResolve(self._masks)
            
        self._length = int(np.sum(self._mask))
        
    def masksResolve(self, masks:list[np.ndarray]):
        all = np.arange(self._l0)
        subset = np.copy(all)
        
        for mask in masks:
            subset = subset[mask]
        
        return np.isin(all, subset)
    
    def resetView(self):
        """Resets the container to its original state by clearing
        masks and setting the length to the original value.
        """
        
        self._length = self._l0
        self._masks.clear()
        self._mask = None
    
    def R(self:T)->T:
        """Resets the container using resetView() and returns it
        """

        self.resetView()
        return self
        
    def __len__(self)->int:
        return self._length
    
    def keys(self):
        return set(self._props.keys()) | set(self._items.keys())
    
    def hasProperty(self, name):
        return name in self._props
    
    def hasItem(self, name):
        return name in self._items
    
    def __contains__(self, key):
        return key in self.keys()
        
    def __setitem__(self, key, any_value):
        if key in self._props:
            del self._props[key]
        elif key in self._items:
            del self._items[key]

        if isinstance(any_value, Callable):
            self._props[key] = any_value
        else:
            self._items[key] = any_value  
    
    def __getitem__(self, key)->np.ndarray|Any:
        if isinstance(key, np.ndarray):
            self.maskAppend(key)
            
            return self
        else: 
            res = None
            if key in self._props:
                res = self._props[key](self)
            elif key in self._items:
                res = self._items[key]
            elif self._defaultHandler is not None:
                res = self._defaultHandler(key)
            else:
                raise Exception(f'Property <{key}> not found')
            
            if res is not None and self._mask is not None:
                if len(res) == len(self._mask):
                    res = res[self._mask]
                
                # the following check can be ambigious
                # if len(res) == self._mask.sum() just by chance
                # consider more explicit approach (e.g. .RAW()
                # method that returns a context in which values
                # are returned without any masking)
                elif len(res) < len(self._mask):
                    if len(res) != self._mask.sum():
                        raise Exception(f'The property {key} with shape {res.shape} does not match the required shape {self._mask.shape}') 
            
            return res