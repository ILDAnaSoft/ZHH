"""Base classes of the flavor-aware kinematic reconstruction (ZHH vs ZZH likelihood ratios).

- KinematicDataChunk: per-event 4C-fit momenta, flavor tags, truth and weights of one channel (Channel: LL, QQ)
- FAKinematicHypothesis / MEMHypothesisBase: per jet-permutation quantities of a physics hypothesis
- FAKinematicScoringModel / FAKinematicParamModel: bases of the scoring models (Model_*.py)
- helpers: loading, invariant masses, jet-parton matching, truth labels, plotting

Workflow:

chunks = [ KinematicDataChunk.fromTFile(f) for f in files ];
KinematicDataChunk.weight(chunks, processes);
kdc = KinematicDataChunk.selectAll(chunks, 'valid_bbbb');

ZHH.run(kdc);
ZZH.run(kdc);

model.fit(kdc_train);
model.score(kdc)
"""

import itertools
import numpy as np
from dataclasses import dataclass
from typing import ClassVar
from tqdm.auto import tqdm


class FlavorTags:
    def __init__(self, tags):
        self.tags = tags if isinstance(tags, np.ndarray) else np.array(tags.array())

    def getByFlavor(self, flavor:str)->np.ndarray:
        return self.tags[:, FlavorTags.flavorToIndex(flavor)]

    @staticmethod
    def fromTree(tree, key):
        return FlavorTags(np.array(tree[key].array()))

    @staticmethod
    def flavorToIndex(flavor:str)->int:
        return {
            'b': 0,
            'bbar': 1,
            'c': 2,
            'cbar': 3,
            'd': 4,
            'dbar': 5,
            'g': 6,
            's': 7,
            'sbar': 8,
            'u': 9,
            'ubar': 10,
        }[flavor]

def load_4v(tree, key:str)->np.ndarray:
    """Returns a four-vector in PxPyPzE order
    from a TBranch key in an uproot TTree tree

    Args:
        tree (_type_): _description_
        key (str): _description_

    Returns:
        np.ndarray: _description_
    """

    data = np.zeros((tree.num_entries, 4))

    for i, prop in enumerate(['fX', 'fY', 'fZ', 'fT']):
        data[:, i] = tree[f'{key}/fCoordinates.{prop}'].array()

    return data

def relevant_permutations(indices, symmetric_positions:list[tuple[int, int]]=[]):
    assert(len(indices) % 2 == 0)
    
    all_permutations = list(itertools.permutations(indices))

    if len(symmetric_positions):
        start_permutations = np.array(all_permutations, dtype=int)
        
        for pos_a, pos_b in symmetric_positions:
            permutations = []

            for perm in start_permutations:
                add = True
                for perm_ex in permutations:
                    non_matching_idx = np.where(perm != perm_ex)[0]

                    if len(non_matching_idx) == 2 and \
                        pos_a in non_matching_idx and \
                        pos_b in non_matching_idx:
                            add = False
                            print(f'Skipping {perm} because symmetric in {pos_a}<>{pos_b} with {perm_ex}')
                            break
                
                if add:
                    permutations.append(perm)

            start_permutations = permutations

        return [ list(perm) for perm in permutations ]
    else:
        return all_permutations

def load_fsc(rootFile)->np.ndarray:
    counts = np.array(rootFile['FinalStates/final_state_counts_signed/final_state_counts_signed.second'].array(), dtype=np.uint8)

    data = { f'n_{name}': counts[:, idx] for name, idx in KinematicDataChunk.FSC_KEYS_CHARGED.items() }
    data['n_b_from_higgs'] = np.array(rootFile['FinalStates/n_b_from_higgs'].array(), dtype=np.uint8)

    fsc = np.zeros(len(counts), dtype=[ (name, 'uint8') for name in data ])
    for key in data:
        fsc[key] = data[key]

    return fsc

def expand_column_specs(specs:list[dict])->list[dict]:
    """Normalizes column specs in the format of the features section of the cutflow configs
    (e.g. config/mmHHbbbb.yaml) to a list of { name, tree, branch, dtype, dim, fill }:

        { name: ZHH_FitChi2, tree: KinFitLL_ZHH, branch: FitChi2, dtype: float32 }
        { names: [ bmax1, bmax2 ], tree: EventObservablesLL }      # branch = name

    dtype, dim and fill are optional. dim pads/clips variable-length branches to a fixed length (default: the
    longest entry in the file); fill is the padding value (default: NaN for floats, -1 for integers)."""
    
    result = []
    for spec in specs:
        names = spec['names'] if 'names' in spec else [ spec['name'] ]
        for name in names:
            result.append({
                'name': name,
                'tree': spec['tree'],
                'branch': spec.get('branch', name) if 'names' not in spec else name,
                'dtype': spec.get('dtype'),
                'dim': spec.get('dim'),
                'fill': spec.get('fill'),
            })
    return result

def load_columns(rootFile, specs:list[dict], n_entries:int)->dict[str, np.ndarray]:
    """Loads the columns described by specs (see expand_column_specs) from an uproot file. Variable-length
    branches become (n_entries, dim) arrays, padded with fill"""

    import awkward as ak

    columns = {}
    for spec in expand_column_specs(specs):
        tree = rootFile[spec['tree']]
        if tree.num_entries != n_entries:
            raise ValueError(f'{spec["tree"]} has {tree.num_entries} entries, expected {n_entries}')

        arr = tree[spec['branch']].array()
        dtype = np.dtype(spec['dtype']) if spec['dtype'] is not None else None

        if arr.ndim > 1:
            counts = ak.num(arr)
            dim = spec['dim'] if spec['dim'] is not None else int(ak.max(counts, initial=0))
            if dtype is None:
                dtype = ak.to_numpy(ak.flatten(arr)[:0]).dtype if len(ak.flatten(arr)) else np.dtype('float32')
            fill = spec['fill'] if spec['fill'] is not None else (np.nan if np.issubdtype(dtype, np.floating) else -1)
            arr = ak.fill_none(ak.pad_none(arr, dim, axis=1, clip=True), fill)
            columns[spec['name']] = ak.to_numpy(arr).astype(dtype)
        else:
            columns[spec['name']] = np.asarray(ak.to_numpy(arr), dtype=dtype)

    return columns

@dataclass(frozen=True)
class Channel:
    """Analysis channel of the ntuples: name is the suffix of the EventObservables<name> and KinFit<name>_* trees.
    The number of leptons and jets fixes the layout of KinematicDataChunk.momenta"""

    name:str
    n_leptons:int
    n_jets:int

    # the known channels, set below the class: Channel.LL, Channel.QQ
    LL:ClassVar['Channel']
    QQ:ClassVar['Channel']

    @classmethod
    def all(cls)->tuple['Channel', ...]:
        return (cls.LL, cls.QQ)

    @classmethod
    def byName(cls, name:str)->'Channel':
        for channel in cls.all():
            if channel.name == name:
                return channel
        raise KeyError(f'Unknown channel {name}')

    @classmethod
    def detect(cls, rootFile)->'Channel':
        # the channel whose EventObservables tree has entries (LL if none has)

        for channel in cls.all():
            if channel.tree in rootFile and rootFile[channel.tree].num_entries > 0:
                return channel
        return cls.LL

    @property
    def tree(self)->str:
        return f'EventObservables{self.name}'

    def kinfitTree(self, suffix:str)->str:
        # e.g. kinfitTree('ZHH') = 'KinFitLL_ZHH'

        return f'KinFit{self.name}_{suffix}'

Channel.LL = Channel('LL', 2, 4) # Z -> l+ l-, HH -> bbbb
Channel.QQ = Channel('QQ', 0, 6) # Z -> q qbar, HH -> bbbb

class KinematicDataChunk:
    # final-state particle -> index in FinalStates/final_state_counts_signed (see load_fsc)
    FSC_KEYS_CHARGED:ClassVar[dict[str, int]] = {
        'd': 13,
        'u': 14,
        's': 15,
        'c': 16,
        'b': 17,
        'e1': 19,
        'v1': 20,
        'e2': 21,
        'v2': 22,
        'e3': 23,
        'v3': 24,
        'Wp': 28,      # PDG +24 (W+)
    
        'dbar': 12,
        'ubar': 11,
        'sbar': 10,
        'cbar': 9,
        'bbar': 8,
        'e1bar': 6,
        'v1bar': 5,
        'e2bar': 4,
        'v2bar': 3,
        'e3bar': 2,
        'v3bar': 1,
        'Wm': 0,    # PDG -24 (W-)
    
        'g': 25,
        'y': 26,
        'Z': 27,
        'H': 29
    }
    # mask names computed by mask() (registered masks take precedence)
    BUILTIN_MASKS:ClassVar[tuple[str, ...]] = ('valid', 'all', 'hhbbbb', 'bbbb', 'muon', 'truth')
    EXTRA_PREFIX:ClassVar[str] = 'extra__'
    MASK_PREFIX:ClassVar[str] = 'mask__'

    def __init__(self, process:np.ndarray, pol:np.ndarray, ftags:list[FlavorTags], momenta:np.ndarray, fsc:np.ndarray|None=None,
                 lepton_types:np.ndarray|None=None, jets_raw:np.ndarray|None=None,
                 partons:np.ndarray|None=None, sld:np.ndarray|None=None,
                 weights:np.ndarray|None=None, extra:dict[str, np.ndarray]|None=None, channel:Channel|None=None,
                 masks:dict[str, np.ndarray]|None=None):
        """Args:
            momenta: (N, 4 * (n_leptons + n_jets)) 4C-fit momenta, (px, py, pz, E) of the leptons (LL: lepton-,
                     lepton+) followed by the jets; also available split as lep_momenta and jet_momenta
            ftags: one FlavorTags per jet
            lepton_types: (N, 2) typel1, typel2 (PDG of the paired leptons, 0 if none); None without leptons
            jets_raw: (N, n_jets, 4) reconstructed jets before the 4C fit, (px, py, pz, E)
            partons: (N, n_jets, 4) generator quarks mcp_quark1.. (Higgs daughters first), (px, py, pz, E).
                     Only available in files with MC truth (e.g. DevBatch.MEM, not the production ntuples)
            sld: structured array with fields n_sl_b (semileptonic b-hadron decays) and n_sl_corrected
                 (decays for which a neutrino correction was applied), from KinFit<channel>_solveNu
            extra: further per-event columns by name, (N,) or (N, dim), e.g. loaded with
                   fromTFile(..., extra_columns=[...])
            channel: channel the events were reconstructed in (default Channel.LL)
            masks: named boolean event masks, see registerMask()
        """
        
        channel = Channel.LL if channel is None else channel
        if momenta.shape[1] != 4 * (channel.n_leptons + channel.n_jets) or len(ftags) != channel.n_jets:
            raise ValueError(f'momenta {momenta.shape} and {len(ftags)} flavor tags do not match channel {channel}')

        self.channel = channel
        self.process = process
        self.pol = pol
        self.ftags = ftags

        #self.pb    = np.stack([ ftag.getByFlavor('b')    for ftag in ftags ], axis=1)
        #self.pbbar = np.stack([ ftag.getByFlavor('bbar') for ftag in ftags ], axis=1)
        self.momenta = momenta

        self.fsc = fsc
        self.lepton_types = lepton_types
        self.jets_raw = jets_raw
        self.partons = partons
        self.sld = sld
        self.weights = weights if weights is not None else np.ones(len(momenta))
        self.extra = extra if extra is not None else {}

        self.length = len(momenta)

        self.masks:dict[str, np.ndarray] = {}
        for mask_name, mask in (masks or {}).items():
            self.registerMask(mask_name, mask)

    def registerMask(self, mask_name:str, mask:np.ndarray):
        """Stores a boolean event mask under mask_name (case-insensitive), so mask(mask_name), select(mask_name) and
        combinations like 'valid_<mask_name>' use it. A registered mask takes precedence over a built-in one of the
        same name. Registered masks are subset by select() and kept by concatenate() / serialize()."""

        mask = np.asarray(mask)
        if mask.dtype != bool or mask.shape != (len(self),):
            raise ValueError(f'mask {mask_name} must be a boolean array of shape ({len(self)},), not {mask.dtype} {mask.shape}')
        self.masks[mask_name.lower()] = mask

    @property
    def n_leptons(self)->int:
        return self.channel.n_leptons

    @property
    def n_jets(self)->int:
        return self.channel.n_jets

    @property
    def lep_momenta(self)->np.ndarray:
        """(N, n_leptons, 4) 4C-fit leptons, (px, py, pz, E); a view of momenta"""

        return self.momenta[:, :4 * self.n_leptons].reshape(len(self.momenta), self.n_leptons, 4)

    @property
    def jet_momenta(self)->np.ndarray:
        """(N, n_jets, 4) 4C-fit jets, (px, py, pz, E); a view of momenta"""

        return self.momenta[:, 4 * self.n_leptons:].reshape(len(self.momenta), self.n_jets, 4)

    def jets_fit(self)->np.ndarray:
        """(N, n_jets, 4) 4C-fit jets, (px, py, pz, E); same as jet_momenta"""

        return self.jet_momenta

    def __len__(self):
        return self.length

    def select(self, mask:str|np.ndarray)->'KinematicDataChunk':
        """A new chunk with only the events of mask: a mask name as for mask() (e.g. 'valid_bbbb'), a boolean array
        or event indices. All per-event arrays are subset, including weights and extra columns.

        Call KinematicDataChunk.weight() on the complete chunks before selecting, as the weights depend on the
        number of generated events. Registered masks are subset as well."""

        if isinstance(mask, str):
            mask = self.mask(mask)
        mask = np.asarray(mask)
        sub = lambda a: None if a is None else a[mask]

        return KinematicDataChunk(self.process[mask], self.pol[mask], [ FlavorTags(ftag.tags[mask]) for ftag in self.ftags ],
                                  self.momenta[mask], fsc=sub(self.fsc), lepton_types=sub(self.lepton_types),
                                  jets_raw=sub(self.jets_raw), partons=sub(self.partons), sld=sub(self.sld),
                                  weights=self.weights[mask].copy(), extra={ k: v[mask] for k, v in self.extra.items() },
                                  channel=self.channel, masks={ k: v[mask] for k, v in self.masks.items() })

    @staticmethod
    def selectAll(kdcs:list['KinematicDataChunk'], mask:str|None=None)->'KinematicDataChunk':
        """One chunk with the events of mask (see select()) of all chunks, concatenated; mask None keeps all events"""

        return KinematicDataChunk.concatenate([ kdc if mask is None else kdc.select(mask) for kdc in kdcs ])

    @staticmethod
    def concatenate(kdcs:list['KinematicDataChunk'])->'KinematicDataChunk':
        """One chunk with the events of all chunks (of the same channel). Optional arrays (truth, sld, ...) are
        kept if all chunks have them; extra columns if all chunks have them (with a warning otherwise)."""

        return KinematicDataChunk.deserialize(KinematicDataChunk.serialize(kdcs))

    def mask(self, name:str)->np.ndarray:
        """Boolean event mask by name (case-insensitive): a registered mask (registerMask) or one of BUILTIN_MASKS;
        names joined by '_' are combined with a logical and, e.g. 'valid_bbbb'"""

        name = name.lower()

        if name in self.masks:
            return self.masks[name]
        if '_' in name:
            return np.bitwise_and.reduce([ self.mask(_name) for _name in name.split('_') ])

        if name == 'valid':
            if self.n_leptons > 0:
                # require that lepton momenta are filled -> paired lepton was found
                momenta = self.momenta
                return ~((momenta[:, 0] == momenta[:, 4]) & (momenta[:, 0] == 0))
            # without leptons: all fitted jets are filled
            return (self.jet_momenta[:, :, 3] > 0).all(axis=1)
        if name == 'all':
            return np.ones(len(self), dtype=bool)
        elif name == 'hhbbbb':
            assert(self.fsc is not None), 'mask hhbbbb needs the final-state counts (fsc)'
            return self.fsc['n_b_from_higgs'] == 4
        elif name == 'bbbb':
            assert(self.fsc is not None), 'mask bbbb needs the final-state counts (fsc)'
            return (self.fsc['n_b'] + self.fsc['n_bbar']) == 4
        elif name == 'muon':
            assert(self.lepton_types is not None)
            return (np.abs(self.lepton_types) == 13).all(axis=1)
        elif name == 'truth':
            # all generator quarks and all raw jets are filled
            assert(self.partons is not None and self.jets_raw is not None)
            return (self.partons[:, :, 3] > 0).all(axis=1) & (self.jets_raw[:, :, 3] > 0).all(axis=1)
        else:
            raise KeyError(f'Unknown mask {name}; registered: {sorted(self.masks)}, built-in: {self.BUILTIN_MASKS}')

    @staticmethod
    def fromTFile(rootFile, load_truth:bool=True, extra_columns:list[dict]|None=None, channel:Channel|None=None):
        """load_truth: also load generator quarks and semileptonic-decay counts where the file has them
        extra_columns: column specs as in the features section of the cutflow configs, stored in kdc.extra, e.g.
            [ { 'name': 'ZHH_FitChi2PerPerm', 'tree': 'KinFitLL_ZHH', 'branch': 'FitChi2PerPerm', 'dim': 3 } ]
            (see expand_column_specs)
        channel: LL, QQ, ...; by default the one whose EventObservables tree has entries"""

        channel = Channel.detect(rootFile) if channel is None else channel
        tree = rootFile[channel.tree]
        n_jets = channel.n_jets

        lepton_types = None
        if channel.n_leptons == 2:
            lepton_types = np.stack([ np.array(tree[f'typel{i}'].array(), dtype=int) for i in (1, 2) ], axis=1)
        jets_raw = KinematicDataChunk.loadJetsFromTree(tree, 'jet{}_4v', n_jets)

        partons = None
        if load_truth and 'mcp_quark1_4v' in tree.keys():
            partons = KinematicDataChunk.loadJetsFromTree(tree, 'mcp_quark{}_4v', n_jets)

        sld = None
        if load_truth and channel.kinfitTree('solveNu') in rootFile:
            sld_tree = rootFile[channel.kinfitTree('solveNu')]

            if sld_tree.num_entries == tree.num_entries:
                sld = np.zeros(tree.num_entries, dtype=[ ('n_sl_b', 'uint8'), ('n_sl_corrected', 'uint8') ])
                sld['n_sl_b'] = sld_tree['nSLDecayBHadron'].array()
                sld['n_sl_corrected'] = sld_tree['nCorrectedSLD'].array()

        return KinematicDataChunk(
            np.array(rootFile['FinalStates/process'].array(), dtype=int),
            np.array(rootFile['FinalStates/polarization_code'].array(), dtype=np.uint8),
            [ FlavorTags(np.array(tree[f'jet{i+1}_tags'].array())) for i in range(n_jets) ],
            KinematicDataChunk.loadMomentaFromTFile(rootFile, channel=channel),
            fsc=load_fsc(rootFile),
            lepton_types=lepton_types,
            jets_raw=jets_raw,
            partons=partons,
            sld=sld,
            extra=load_columns(rootFile, extra_columns, tree.num_entries) if extra_columns else None,
            channel=channel
        )

    @staticmethod
    def loadJetsFromTree(tree, key_template:str, n_jets:int)->np.ndarray:
        """(N, n_jets, 4) in (px, py, pz, E) order; key_template e.g. 'jet{}_4v', filled with 1..n_jets"""

        return np.stack([ load_4v(tree, key_template.format(i + 1)) for i in range(n_jets) ], axis=1)

    @staticmethod
    def loadMomentaFromTFile(rootFile, mask:np.ndarray|None=None, channel:Channel|None=None)->np.ndarray:
        """(N, 4 * (n_leptons + n_jets)) 4C-fit momenta: leptons (LL: negative first, then positive), then jets"""

        channel = Channel.LL if channel is None else channel
        tree = rootFile[channel.tree]
        if mask is None:
            mask = np.ones(tree.num_entries, dtype=bool)

        jets = KinematicDataChunk.loadJetsFromTree(tree, 'jet{}_4CKF_4v', channel.n_jets)[mask]

        if channel.n_leptons == 0:
            return jets.reshape(len(jets), -1)
        if channel.n_leptons != 2:
            raise NotImplementedError(f'channel {channel}: only 0 or 2 leptons are supported')

        tLep1 = np.array(tree['typel1'].array(), dtype=int)[mask]
        leptons = KinematicDataChunk.orderLeptons(load_4v(tree, 'lep1_4CKF_4v')[mask], load_4v(tree, 'lep2_4CKF_4v')[mask], tLep1)

        return np.concatenate([ leptons, jets ], axis=1).reshape(len(jets), -1)

    @staticmethod
    def orderLeptons(lep1:np.ndarray, lep2:np.ndarray, type_lep1:np.ndarray)->np.ndarray:
        """(N, 2, 4) lepton momenta with the negatively charged lepton first; type_lep1: PDG of lep1 (> 0: negative)"""

        return np.where((type_lep1 > 0)[:, None, None], np.stack([ lep1, lep2 ], axis=1), np.stack([ lep2, lep1 ], axis=1))

    # --- DataStore of the cutflow
    N_FLAVOR_TAGS:ClassVar[int] = 11
    STORE_4V_COMPONENTS:ClassVar[tuple[str, ...]] = ('fX', 'fY', 'fZ', 'fT')

    @staticmethod
    def storeKeys(channel:Channel|None=None)->list[str]:
        """keys of the cutflow DataStore that fromDataStore() reads (besides process and pol_code), i.e. the features
        { names: [ lep1_4CKF_4v/fCoordinates, ..., jet1_4CKF_4v/fCoordinates, ... ], tree: EventObservables<channel>,
          columns: [ fCoordinates.fX, fCoordinates.fY, fCoordinates.fZ, fCoordinates.fT ] },
        { names: [ jet1_tags, ... ], tree: EventObservables<channel>, columns: 11 } and, with leptons,
        { names: [ typel1, typel2 ], tree: EventObservables<channel>, dtype: int32 }"""
        channel = Channel.LL if channel is None else channel
        v4 = lambda name: [ f'{name}.fCoordinates.fCoordinates.{c}' for c in KinematicDataChunk.STORE_4V_COMPONENTS ]

        keys = []
        for i in range(1, channel.n_leptons + 1):
            keys += v4(f'lep{i}_4CKF_4v')
        for i in range(1, channel.n_jets + 1):
            keys += v4(f'jet{i}_4CKF_4v')
            keys += [ f'jet{i}_tags.dim{k}' for k in range(KinematicDataChunk.N_FLAVOR_TAGS) ]
        if channel.n_leptons:
            keys += [ f'typel{i}' for i in range(1, channel.n_leptons + 1) ]
        return keys

    @staticmethod
    def fromDataStore(store, mask:np.ndarray|None=None, channel:Channel|None=None,
                      extra_columns:dict[str, int|None]|None=None, weight_column:str|None='weight')->'KinematicDataChunk':
        """Chunk from a DataStore of the cutflow (or any mapping of column name -> array), for the events of mask.

        Needs the columns of storeKeys(channel) plus process and pol_code (see the features of the cutflow configs).
        The final-state counts, generator quarks and semileptonic-decay counts are not loaded (masks needing them
        are unavailable).

        Args:
            extra_columns: further columns as kdc.extra, { name: dim }: dim None for a 1D column <name>, else the
                (N, dim) array of the columns <name>.dim0, ..., <name>.dim<dim-1>
            weight_column: column of the event weights; None or missing: ones
        """

        channel = Channel.LL if channel is None else channel
        keys = set(store.keys())
        missing = [ key for key in KinematicDataChunk.storeKeys(channel) + [ 'process', 'pol_code' ] if key not in keys ]
        for name, dim in (extra_columns or {}).items():
            missing += [ key for key in ([ name ] if dim is None else [ f'{name}.dim{i}' for i in range(dim) ]) if key not in keys ]
        if missing:
            raise KeyError(f'DataStore lacks the columns {missing[:6]}{" ..." if len(missing) > 6 else ""}; add them to '
                           'the features of the cutflow config (see KinematicDataChunk.storeKeys)')

        get = lambda key, dtype=None: np.asarray(store[key] if mask is None else store[key][mask], dtype=dtype)
        v4 = lambda name: np.stack([ get(f'{name}.fCoordinates.fCoordinates.{c}', np.float64)
                                     for c in KinematicDataChunk.STORE_4V_COMPONENTS ], axis=1)

        jets = np.stack([ v4(f'jet{i}_4CKF_4v') for i in range(1, channel.n_jets + 1) ], axis=1)
        lepton_types = None
        if channel.n_leptons == 0:
            momenta = jets.reshape(len(jets), -1)
        elif channel.n_leptons == 2:
            lepton_types = np.stack([ get('typel1', int), get('typel2', int) ], axis=1)
            leptons = KinematicDataChunk.orderLeptons(v4('lep1_4CKF_4v'), v4('lep2_4CKF_4v'), lepton_types[:, 0])
            momenta = np.concatenate([ leptons, jets ], axis=1).reshape(len(jets), -1)
        else:
            raise NotImplementedError(f'channel {channel}: only 0 or 2 leptons are supported')

        ftags = [ FlavorTags(np.stack([ get(f'jet{i}_tags.dim{k}') for k in range(KinematicDataChunk.N_FLAVOR_TAGS) ], axis=1))
                  for i in range(1, channel.n_jets + 1) ]
        extra = { name: (get(name) if dim is None else np.stack([ get(f'{name}.dim{i}') for i in range(dim) ], axis=1))
                  for name, dim in (extra_columns or {}).items() }
        weights = get(weight_column, np.float64) if weight_column is not None and weight_column in keys else None

        return KinematicDataChunk(get('process', int), get('pol_code', np.uint8), ftags, momenta,
                                  lepton_types=lepton_types, weights=weights, extra=extra, channel=channel)

    @staticmethod
    def serialize(kdcs:'KinematicDataChunk|list[KinematicDataChunk]')->dict[str, np.ndarray|None]:
        """Flat dict for np.savez of one chunk or of a list of chunks (concatenated); extra columns and registered
        masks are stored as 'extra__<name>' and 'mask__<name>' (only those present in all chunks)"""

        kdcs = as_chunk_list(kdcs)
        named = {}
        for attr, prefix in [ ('extra', KinematicDataChunk.EXTRA_PREFIX), ('masks', KinematicDataChunk.MASK_PREFIX) ]:
            names = set.intersection(*[ set(getattr(kdc, attr)) for kdc in kdcs ]) if len(kdcs) else set()
            missing = set.union(*[ set(getattr(kdc, attr)) for kdc in kdcs ]) - names if len(kdcs) else set()
            if missing:
                print(f'Warning: {attr} {sorted(missing)} are not present in all chunks and are not serialized')
            named.update({ f'{prefix}{name}': np.concatenate([ getattr(kdc, attr)[name] for kdc in kdcs ])
                           for name in sorted(names) })

        return { **named, **KinematicDataChunk._serializeBase(kdcs) }

    @staticmethod
    def _serializeBase(kdcs)->dict[str, np.ndarray|None]:
        channels = { kdc.channel for kdc in kdcs }
        if len(channels) > 1:
            raise ValueError(f'Cannot serialize chunks of different channels {channels}')

        return dict(
            channel=np.array(kdcs[0].channel.name),
            process=np.concatenate([ kdc.process for kdc in kdcs ]),
            pol=np.concatenate([ kdc.pol for kdc in kdcs ]),
            weights=np.concatenate([ kdc.weights for kdc in kdcs ]),
            momenta=np.concatenate([ kdc.momenta for kdc in kdcs ]),
            fsc=np.concatenate([kdc.fsc for kdc in kdcs]),
            ftags=np.concatenate([ np.stack([ ftags.tags for ftags in kdc.ftags ], axis=1) for kdc in kdcs ]),

            lepton_types=np.concatenate([ kdc.lepton_types for kdc in kdcs ]) if all([ kdc.lepton_types is not None for kdc in kdcs ]) else None,
            jets_raw=np.concatenate([ kdc.jets_raw for kdc in kdcs ]) if all([ kdc.jets_raw is not None for kdc in kdcs ]) else None,
            partons=np.concatenate([ kdc.partons for kdc in kdcs ]) if all([ kdc.partons is not None for kdc in kdcs ]) else None,
            sld=np.concatenate([ kdc.sld for kdc in kdcs ]) if all([ kdc.sld is not None for kdc in kdcs ]) else None
        )

    @staticmethod
    def deserialize(dump)->'KinematicDataChunk':
        """inverse of serialize(); dumps written before channels existed are LL"""

        keys = dump.files if hasattr(dump, 'files') else dump.keys()
        channel = Channel.byName(str(dump['channel'])) if 'channel' in keys else Channel.LL
        def optional(key):
            # None is stored by np.savez as a 0-d object array (not loadable without allow_pickle)
            if key not in keys:
                return None
            try:
                value = dump[key]
            except ValueError:
                return None
            return None if value is None or (value.dtype == object and value.shape == ()) else value

        ftags = [ FlavorTags(dump['ftags'][:, i, :]) for i in range(dump['ftags'].shape[1]) ]
        kdc = KinematicDataChunk(dump['process'], dump['pol'], ftags, dump['momenta'], fsc=dump['fsc'],
                                 lepton_types=optional('lepton_types'),
                                 jets_raw=optional('jets_raw'),
                                 partons=optional('partons'),
                                 sld=optional('sld'),
                                 weights=optional('weights'),
                                 extra={ key[len(KinematicDataChunk.EXTRA_PREFIX):]: dump[key] for key in keys
                                         if key.startswith(KinematicDataChunk.EXTRA_PREFIX) },
                                 masks={ key[len(KinematicDataChunk.MASK_PREFIX):]: dump[key] for key in keys
                                         if key.startswith(KinematicDataChunk.MASK_PREFIX) },
                                 channel=channel)

        return kdc

    @staticmethod
    def weight(kdcs:'KinematicDataChunk|list[KinematicDataChunk]', processes:np.ndarray, lumi_inv_ab:float=2.,
               verbose:bool=True)->np.ndarray:
        """Sets kdc.weights of all chunks to the physical event weights

            w = sigma[fb] * L[fb^-1] * w_pol / N_gen

        per (process, beam polarization) combination, as in DataSource.calcWeights of the cutflow.
        sigma is taken from processes (e.g. RawIndex/550-llhh-full/processes.npy, cross_sec in fb), w_pol is
        the fraction of the luminosity in that helicity combination for the default beam polarization
        (-0.8, +0.3), and N_gen is the number of events of that combination in kdcs (all events, before
        any selection). Weights are therefore only correct if kdcs contain complete files. kdcs: one chunk or a
        list of chunks (e.g. one per file, before KinematicDataChunk.selectAll()).

        Returns:
            structured array with one row per (process, polarization): process, proc_pol, pol_e, pol_p,
            cross_sec, n_events, weight
        """

        from zhh.processes import parse_polarization_code
        from zhh.processes.ProcessCategories import PROCESS_CATEGORIES
        from hep_workflows.utils.preselection_analysis import get_w_pol, get_pol_key, sample_weight

        # static process code -> name table (the GlobalProcessRegistry may be empty if nothing registered processes)
        process_names = PROCESS_CATEGORIES().inverted

        kdcs = as_chunk_list(kdcs)
        process_all = np.concatenate([ kdc.process for kdc in kdcs ])
        pol_all = np.concatenate([ kdc.pol for kdc in kdcs ])
        combinations = np.unique(np.stack([ process_all, pol_all ], axis=1), axis=0)

        summary = np.zeros(len(combinations), dtype=[
            ('process', '<U60'),
            ('proc_pol', '<U64'),
            ('pol_e', 'i'),
            ('pol_p', 'i'),
            ('cross_sec', 'f8'),
            ('n_events', 'i8'),
            ('weight', 'f8')
        ])

        for i, (process, pol_code) in enumerate(tqdm(combinations)):
            process_name = process_names[int(process)]
            pol_e, pol_p = parse_polarization_code(int(pol_code))

            row = processes[(processes['process'] == process_name) & (processes['pol_e'] == pol_e) & (processes['pol_p'] == pol_p)]
            if len(row) != 1:
                raise ValueError(f'Found {len(row)} entries for process {process_name} with polarization ({pol_e}, {pol_p}) in processes')

            cross_sec = float(row['cross_sec'][0])
            n_events = int(((process_all == process) & (pol_all == pol_code)).sum())
            w_pol = get_w_pol(pol_e, pol_p)
            wt = sample_weight(cross_sec, (pol_e, pol_p), n_events, lumi_inv_ab)

            summary[i] = (process_name, f'{process_name}_{get_pol_key(pol_e, pol_p)}', pol_e, pol_p, cross_sec, n_events, wt)

            for kdc in kdcs:
                kdc.weights[(kdc.process == process) & (kdc.pol == pol_code)] = wt

            if verbose:
                print(f'{summary[i]["proc_pol"]:16s} n_events={n_events:9d} xsec={cross_sec:.4E} fb '
                      f'w_pol={w_pol:.3f} weight={wt:.4E} expected={cross_sec * 1000 * lumi_inv_ab * w_pol:.1f}')

        return summary

def v4_by_idx(momenta, idx:int):
    return momenta[:, idx*4:idx*4+4]

def inv_mass(v4:np.ndarray):
    return np.sqrt(np.clip(v4[..., 3]**2 - v4[..., 0]**2 - v4[..., 1]**2 - v4[..., 2]**2, 0, np.inf))

def pair_masses(jets:np.ndarray, perm:list[int])->np.ndarray:
    """(N, len(perm) // 2) invariant masses of the jet pairs (perm[0], perm[1]), (perm[2], perm[3]), ...
    jets: (N, n_jets, 4) in (px, py, pz, E) order"""

    return np.stack([ inv_mass(jets[:, perm[2 * j]] + jets[:, perm[2 * j + 1]]) for j in range(len(perm) // 2) ], axis=1)

def dijet_masses(momenta:np.ndarray, perm:list[int], n_leptons:int=2):
    """as pair_masses, for the flat momenta of KinematicDataChunk (n_leptons leptons before the jets)"""

    return pair_masses(momenta[:, 4 * n_leptons:].reshape(len(momenta), -1, 4), perm)

def as_chunk_list(kdcs)->list[KinematicDataChunk]:
    return [ kdcs ] if isinstance(kdcs, KinematicDataChunk) else list(kdcs)

def resolve_process_codes(processes)->np.ndarray:
    """process codes (FinalStates/process) of a list of codes and/or names, e.g. [ 'e2e2hh' ] -> [ 1112 ]"""

    codes = []
    for process in processes:
        if isinstance(process, str):
            from zhh.processes.ProcessCategories import PROCESS_CATEGORIES
            codes.append(int(getattr(PROCESS_CATEGORIES(), process)))
        else:
            codes.append(int(process))
    return np.array(codes, dtype=int)

def process_names(codes)->list[str]:
    from zhh.processes.ProcessCategories import PROCESS_CATEGORIES
    inverted = PROCESS_CATEGORIES().inverted

    return [ inverted.get(int(code), str(code)) for code in codes ]

class FAKinematicHypothesis:
    """A physics hypothesis (e.g. ZHH or ZZH) evaluated per event for each assignment of the jets to its partons.

    run(kdc) fills, for all events of the chunk and each of the n_perms jet permutations:
        inv_masses (n, n_perms, n_jets // 2)  masses of the jet pairs (perm[0], perm[1]), (perm[2], perm[3]), ...
        wt_flavor  (n, n_perms)               flavor score of the permutation (calcFlavorScore, smaller = better)
    Subclasses add further per-permutation quantities by overriding _run() (e.g. MEMHypothesisBase: me).
    Event selections are applied to the chunk beforehand, e.g. ZHH.run(KinematicDataChunk.selectAll(kdcs, 'valid_bbbb')).

    Args:
        jet_permutations: list of jet index lists; works for any number of jets (4 for llbbbb, 6 for qqbbbb)
        name: short identifier, e.g. 'zhh'
        label: for plots, e.g. 'ZHH'
        process_list: processes (codes or names, e.g. [ 'e2e2hh' ]) whose events truly belong to the hypothesis;
            used by isTrue() and by the models for the truth labels
    name, label and process_list can also be set as class attributes of subclasses.
    """

    name:str|None = None
    label:str|None = None
    process_list:list[int|str]|None = None

    inv_masses:np.ndarray
    wt_flavor:np.ndarray

    def __init__(self, jet_permutations, name:str|None=None, label:str|None=None,
                 process_list:list[int|str]|None=None):
        self.jet_permutations = jet_permutations
        self.n_perms = len(jet_permutations)
        self.n_jets = len(jet_permutations[0])
        self.length = 0

        if name is not None:
            self.name = name
        if label is not None:
            self.label = label
        if process_list is not None:
            self.process_list = process_list

    @property
    def n_pairs(self)->int:
        return self.n_jets // 2

    def processCodes(self)->np.ndarray:
        if self.process_list is None:
            raise ValueError(f'{type(self).__name__} has no process_list')
        
        return resolve_process_codes(self.process_list)

    def isTrue(self, kdc:KinematicDataChunk)->np.ndarray:
        """per event of the chunk: whether it comes from a process in process_list"""

        return np.isin(kdc.process, self.processCodes())

    def run(self, kdc:KinematicDataChunk):
        """evaluates the hypothesis for all events of the chunk (select them beforehand)"""

        if kdc.n_jets < self.n_jets:
            raise ValueError(f'{type(self).__name__} permutes {self.n_jets} jets, but the chunk has {kdc.n_jets}')

        jets, ftags = kdc.jet_momenta, kdc.ftags#, kdc.pbbar

        n = len(jets)
        self.length = n
        self.inv_masses = np.zeros((n, self.n_perms, self.n_pairs))
        self.wt_flavor  = np.zeros((n, self.n_perms))

        for i, perm in enumerate(self.jet_permutations):
            self.inv_masses[:, i] = pair_masses(jets, perm)
            self.wt_flavor[:, i]  = self._calcFlavorScore(ftags, perm)

        self._run(kdc)

    def _run(self, kdc:KinematicDataChunk):
        """hook for further per-permutation quantities, called by run() after inv_masses and wt_flavor"""

        pass

    def _calcFlavorScore(self, ftags:list[FlavorTags], perm:list[int])->np.ndarray:
        """(n,) flavor score of a permutation; low level"""
        
        pb    = np.stack([ ftag.getByFlavor('b')    for ftag in ftags ], axis=1)
        pbbar = np.stack([ ftag.getByFlavor('bbar') for ftag in ftags ], axis=1)

        return self.calcFlavorScore(pb, pbbar, perm)

    def calcFlavorScore(self, pb:np.ndarray, pbbar:np.ndarray, perm:list[int])->np.ndarray:
        """(n,) flavor score of a permutation; using b and bbar scores only, implemented by classes"""

        raise NotImplementedError()

    def checkChunk(self, kdc:KinematicDataChunk):
        """raises if kdc is not (in number of events) the chunk the hypothesis was run on"""

        if len(kdc) != self.length:
            raise ValueError(f'{type(self).__name__} was run on {self.length} events, but the chunk has {len(kdc)}; '
                             'pass the same (selected) chunk to run() and to the model')

class MEMHypothesisBase(FAKinematicHypothesis):
    """Hypothesis with a Physsim matrix element per permutation (me, (n, n_perms)), from calcME(momenta, jm) with
    the flat momenta of the chunks and jm the (n, n_jets) jet indices of the permutation.

    Args (besides those of FAKinematicHypothesis):
        compute_me: evaluate the matrix elements in run(); False for models that only use masses and flavor scores
        pol_e, pol_p: beam polarizations of the matrix elements
        higgs_prop_type, higgs_prop_width: Higgs propagator of Physsim (0 = disabled, 1 = Breit-Wigner, 2 = Gaussian)
            and its width in GeV
        chunk_size: events per call of calcME
        progress: show a progress bar over the jet permutations in run()
    """

    # mapping of PDG of the Z decay fermion -> LCME (Physsim) decay mode code; see EventObservablesBase::m_pdg_to_lcme_mode
    PDG_TO_LCME_MODE:ClassVar[dict[int, int]] = { 5: 11, 11: 4, 13: 5, 15: 6, }

    # Physsim Z decay mode of the leptonic Z (5 = mu+ mu-, see PDG_TO_LCME_MODE).
    # Must be a valid mode (1-11): Physsim dereferences a null pointer and segfaults for 0
    z_lepton_mode:int = 5

    me:np.ndarray

    def __init__(self, jet_permutations, compute_me:bool=True, pol_e:float=-0.8, pol_p:float=0.3,
                 higgs_prop_type:int=0, higgs_prop_width:float=10., chunk_size:int=100000, progress:bool=True, **kwargs):
        super().__init__(jet_permutations, **kwargs)

        self.progress = progress
        self.compute_me = compute_me
        self.higgs_prop_type = higgs_prop_type
        self.higgs_prop_width = higgs_prop_width
        self.pol_e = pol_e
        self.pol_p = pol_p
        self.chunk_size = chunk_size

    def _run(self, kdc:KinematicDataChunk):
        if not self.compute_me:
            return
        if not 1 <= self.z_lepton_mode <= 11:
            raise ValueError(f'Invalid Physsim Z decay mode z_lepton_mode={self.z_lepton_mode}')

        momenta = kdc.momenta
        jm = np.zeros((len(momenta), self.n_jets), dtype=int)

        self.me = np.zeros((len(momenta), self.n_perms))
        for i, perm in enumerate(tqdm(self.jet_permutations, disable=not self.progress)):
            jm[:] = perm
            for start in range(0, len(momenta), self.chunk_size):
                chunk = slice(start, start + self.chunk_size)
                self.me[chunk, i] = self.calcME(momenta[chunk], jm[chunk])

    def calcME(self, momenta, jm):
        raise NotImplementedError()

def event_labels(kdc:KinematicDataChunk, signal_processes)->tuple[np.ndarray, np.ndarray]:
    """(is_signal, weight) of all events of the chunk; weight are the physical weights if
    KinematicDataChunk.weight() was called, else ones"""

    return np.isin(kdc.process, resolve_process_codes(signal_processes)), kdc.weights

# ---------------------------------------------------------------------------------------------------------------------
# Scoring models: likelihood ratios of a signal_hypothesis (ZHH) and a background_hypothesis (ZZH)
#
#   FAKinematicScoringModel          score() skeleton, truth labels, plots(); channel independent
#   |- Model_MEM_v1                  Physsim |M|^2 x Gaussian Higgs-mass weights; nothing learned
#   `- FAKinematicParamModel         learned parameters: fit(), save_model() / load_model(); channel independent
#
# Internally the two hypotheses are keyed 'zhh' (signal) and 'zzh' (background), e.g. in _data and the learned
# densities; their name/label/process_list only enter the truth labels and the plots.
# ---------------------------------------------------------------------------------------------------------------------

class FAKinematicScoringModel:
    """Base of the likelihood-ratio models. For each hypothesis, score() computes

        log_tot = logsumexp_perm[ t_perm - B * s_flavor ] - log n_perm + e

    and returns log_tot_zhh - log_tot_zzh (larger = more ZHH-like). Subclasses provide the per-pairing terms t_perm
    (logPermutationTerms) and optionally per-event terms e (logEventTerms).

    Common interface (what a cutflow action needs):
        kdc = KinematicDataChunk.selectAll(kdcs, 'valid_bbbb')  # one chunk with the selected events, after weight()
        model = Model_X(ZHH, ZZH, **parameters)
        model.fit(kdc_train) or model.load_model(path)         # models with learned distributions only
        ZHH.run(kdc); ZZH.run(kdc)                              # hypotheses on the events to score
        log_ratio = model.score(kdc)                            # one value per event of kdc
    fit() and score() use all events of the chunk they get; score() needs the chunk the hypotheses were run on.
    after which model.plots() gives the diagnostic figures and model._data the per-event quantities.

    The truth labels (_data['is_signal'], alias 'is_qqhh') are the events of the signal hypothesis' process_list
    (DEFAULT_SIGNAL_PROCESSES if it has none); all other events count as background.
    """

    # truth labels if the signal hypothesis has no process_list (llbbbb studies: e2e2hh vs the rest), and the
    # corresponding sample labels of the plots
    DEFAULT_SIGNAL_PROCESSES:ClassVar[tuple] = (1112,)
    DEFAULT_SAMPLE_LABELS:ClassVar[tuple[str, str]] = ('qqhh', 'qqqqh')
    LEGEND_FONTSIZE:ClassVar[str] = 'small'
    # whether the model uses the (Physsim) matrix elements of MEMHypothesisBase, i.e. hypotheses with compute_me
    USES_ME:ClassVar[bool] = False

    AVERAGE_PERMUTATIONS:bool = True # subtract log n_perm (uniform prior on the jet pairing)
    NEEDS_KDCS:bool = True           # score() needs the data chunk, not only the hypotheses
    AUTO_BINS:bool = True            # plots(): binnings from the value range instead of fixed defaults

    _score:np.ndarray|None = None

    def __init__(self, signal_hypothesis:FAKinematicHypothesis, background_hypothesis:FAKinematicHypothesis,
                 B:float=1., log_floor:float|None=None):
        """Args:
            B: weight of the flavor score
            log_floor: replaces a non-finite log_tot (no pairing with support), None to keep it
        """

        self.signal_hypothesis = signal_hypothesis
        self.background_hypothesis = background_hypothesis
        self.B = B
        self.log_floor = log_floor

    def signalProcesses(self)->np.ndarray:
        """process codes counted as signal in the truth labels"""

        if self.signal_hypothesis.process_list is not None:
            return self.signal_hypothesis.processCodes()
        return resolve_process_codes(self.DEFAULT_SIGNAL_PROCESSES)

    def isSignal(self, kdc:KinematicDataChunk)->np.ndarray:
        """(len(kdc),) truth label of all events of the chunk"""

        return np.isin(kdc.process, self.signalProcesses())

    def hypothesisLabels(self)->tuple[str, str]:
        """labels of the two hypotheses for plots, e.g. ('ZHH', 'ZZH')"""

        return (self.signal_hypothesis.label or 'ZHH', self.background_hypothesis.label or 'ZZH')

    def sampleLabels(self)->tuple[str, str]:
        """labels of the true signal and background events for plots: the process names of the hypotheses"""

        labels = []
        for hypothesis, default in zip((self.signal_hypothesis, self.background_hypothesis), self.DEFAULT_SAMPLE_LABELS):
            labels.append('+'.join(process_names(hypothesis.processCodes())) if hypothesis.process_list is not None else default)
        return tuple(labels)

    def hypotheses(self, kdc:KinematicDataChunk|None=None)->tuple[FAKinematicHypothesis, FAKinematicHypothesis]:
        """(ZHH, ZZH) after checking that both were run (on kdc, if given)"""

        zhh, zzh = self.signal_hypothesis, self.background_hypothesis
        assert(zhh.length == zzh.length and zhh.length > 0), 'run() both hypotheses on the same events first'
        if kdc is not None:
            zhh.checkChunk(kdc)
        return zhh, zzh

    @classmethod
    def descendants(cls)->list[type]:
        """all (direct and indirect) subclasses, including those that have subclasses themselves"""

        result = []
        for subclass in cls.__subclasses__():
            result += [ subclass ] + subclass.descendants()
        return result

    @classmethod
    def byName(cls, name:str)->type:
        """the model class (a descendant of this class) called name, e.g. 'Model_MEM_v2'"""
        
        for subclass in cls.descendants():
            if subclass.__name__ == name:
                return subclass
        raise KeyError(f'Unknown model {name}; available: {sorted({ c.__name__ for c in cls.descendants() })}')

    def requiredColumns(self)->dict[str, int|None]:
        """columns of kdc.extra the model reads, { name: dim } (see KinematicDataChunk.fromDataStore)"""

        return {}

    def prepareChunk(self, kdc:KinematicDataChunk):
        """computes inputs the model needs and that are not part of the data, e.g. matrix-element integrals; no-op by
        default. Called by the cutflow action before the hypotheses are run."""

        pass

    def logPermutationTerms(self, kdc:KinematicDataChunk|None)->tuple[np.ndarray, np.ndarray]:
        """(n_events, n_perm) log terms of ZHH and ZZH per jet pairing, without the flavor score"""

        raise NotImplementedError()

    def logEventTerms(self, kdc:KinematicDataChunk|None)->tuple[np.ndarray, np.ndarray]|None:
        """(n_events,) log terms of ZHH and ZZH added after the sum over pairings, or None"""

        return None

    def score(self, kdc:KinematicDataChunk|None=None)->np.ndarray:
        """log-likelihood ratio of the events the hypotheses were run on. With kdc, the truth labels and weights
        are stored as well (needed by plots())"""

        from scipy.special import logsumexp

        if kdc is None and self.NEEDS_KDCS:
            raise ValueError(f'{type(self).__name__} needs the data chunk; call score(kdc)')

        zhh, zzh = self.hypotheses(kdc)
        self._data = {} # logPermutationTerms() may add diagnostics

        terms = self.logPermutationTerms(kdc)
        log_tot = []
        for hypothesis, t in zip((zhh, zzh), terms):
            with np.errstate(invalid='ignore'):
                lt = logsumexp(t - self.B * hypothesis.wt_flavor, axis=1)
            if self.AVERAGE_PERMUTATIONS:
                lt = lt - np.log(hypothesis.n_perms)
            if self.log_floor is not None:
                lt = np.where(np.isfinite(lt), lt, self.log_floor)
            log_tot.append(lt)

        event_terms = self.logEventTerms(kdc)
        if event_terms is not None:
            log_tot = [ lt + e for lt, e in zip(log_tot, event_terms) ]

        log_tot_zhh, log_tot_zzh = log_tot
        log_ratio = log_tot_zhh - log_tot_zzh

        self._data.update({ 'log_tot_zhh': log_tot_zhh, 'log_tot_zzh': log_tot_zzh, 'log_ratio': log_ratio })

        if kdc is not None:
            self._data['is_signal'], self._data['weight'] = event_labels(kdc, self.signalProcesses())
            self._data['is_qqhh'] = self._data['is_signal'] # name of the llbbbb studies

        self._score = log_ratio
        return log_ratio

    def getScore(self):
        return self._score

    def plotLearnedDistributions(self)->list:
        """figures of what the model learned or assumes; appended to plots()"""

        return []

    def plots(self, bins1=None, bins2=None, n_boot:int=0):
        """Returns [ZHH log-likelihood, ZZH log-likelihood, log ratio with optimal cut, ROC curve] figures, followed
        by those of plotLearnedDistributions(). The optimal cut and the AUC are stored as self.threshold, self.auc.
        n_boot > 0 adds a bootstrap error to the AUC."""

        from sklearn.metrics import roc_auc_score

        if 'is_signal' not in self._data:
            raise ValueError('No truth labels available; call score(kdc) with the data chunk first')

        is_signal = self._data['is_signal']
        weights = self._data['weight']

        if np.all(weights == 1.):
            print('Warning: all event weights are 1; call KinematicDataChunk.weight() before score() to plot expected events')

        def auto_bins(*arrays, n=60):
            lo, hi = np.quantile(np.concatenate(arrays), [.005, .995])
            return np.linspace(np.floor(lo), np.ceil(hi), n)

        if self.AUTO_BINS and bins1 is None:
            bins1 = auto_bins(self._data['log_tot_zhh'], self._data['log_tot_zzh'])
        if self.AUTO_BINS and bins2 is None:
            bins2 = auto_bins(self._data['log_ratio'])

        labels, samples = self.hypothesisLabels(), self.sampleLabels()

        fig_roc, self.threshold = plot_roc_curve(self._data['log_ratio'], is_signal, n_resample=n_boot, weights=weights,
                                                 signal_label=samples[0], background_label=samples[1],
                                                 legend_fontsize=self.LEGEND_FONTSIZE)
        self.auc = roc_auc_score(is_signal, self._data['log_ratio'], sample_weight=weights)

        figs = plot_log_likelihoods(self._data['log_tot_zhh'], self._data['log_tot_zzh'], is_signal, bins=bins1, weights=weights,
                                    hypothesis_labels=labels, sample_labels=samples, legend_fontsize=self.LEGEND_FONTSIZE)
        figs += [ plot_log_likelihood_ratios(self._data['log_ratio'], is_signal, bins=bins2, threshold=self.threshold, auc=self.auc,
                                             weights=weights, hypothesis_labels=labels, sample_labels=samples,
                                             legend_fontsize=self.LEGEND_FONTSIZE) ]
        figs += [ fig_roc ]

        return figs + self.plotLearnedDistributions()


def _encode_json(x):
    if isinstance(x, np.ndarray):
        return { '__ndarray__': x.tolist(), 'dtype': str(x.dtype) }
    if isinstance(x, dict):
        return { k: _encode_json(v) for k, v in x.items() }
    if isinstance(x, (list, tuple)):
        return [ _encode_json(v) for v in x ]
    if isinstance(x, (np.integer, np.floating)):
        return x.item()
    return x

def _decode_json(x):
    if isinstance(x, dict):
        if '__ndarray__' in x:
            return np.asarray(x['__ndarray__'], dtype=x['dtype'])
        return { k: _decode_json(v) for k, v in x.items() }
    if isinstance(x, list):
        return [ _decode_json(v) for v in x ]
    return x

class FAKinematicParamModel(FAKinematicScoringModel):
    """Base of models with learned parameters (densities, templates, ...), independent of the channel.

    Subclasses implement fit(kdc_train) (returning self) and store what it learned via _modelState() /
    _setModelState(), calling super() so that the state of all base classes is kept. save_model() writes that
    state to a JSON file, load_model() restores it instead of fitting.

    fit_info holds diagnostics of the fit (e.g. expected events per bin and number of MC events), saved as well.
    """

    MODEL_FILE_VERSION = 1
    # constructor parameters that only weight the terms of the score (stored in the model file; load_model()
    # applies them only with parameters=True)
    SCORE_PARAMETERS:tuple[str, ...] = ('B',)

    def __init__(self, signal_hypothesis:FAKinematicHypothesis, background_hypothesis:FAKinematicHypothesis,
                 B:float=1., log_floor:float|None=None):
        super().__init__(signal_hypothesis, background_hypothesis, B=B, log_floor=log_floor)

        self.fit_info:dict = {}

    def fit(self, kdc:KinematicDataChunk):
        """Learns the parameters from all events of a labelled (selected) training chunk, independent of the events
        scored later; returns self"""

        raise NotImplementedError()

    def trainingLabels(self, kdc:KinematicDataChunk)->tuple[np.ndarray, np.ndarray]:
        """(is_signal, weight) of all events of the training chunk"""

        return event_labels(kdc, self.signalProcesses())

    # --- persistence of what fit() learned
    def _modelState(self)->dict:
        """everything fit() learned, plus the binnings it depends on"""

        return { 'fit_info': {} }

    def _setModelState(self, state:dict):
        self.fit_info.update(state.get('fit_info', {}))

    def save_model(self, path:str):
        """Writes what fit() learned to a JSON file. The score parameters (SCORE_PARAMETERS) are stored as well;
        load_model() only applies them with parameters=True."""

        import json

        doc = {
            'model': type(self).__name__,
            'version': self.MODEL_FILE_VERSION,
            'score_parameters': { p: getattr(self, p) for p in self.SCORE_PARAMETERS },
            'state': _encode_json(self._modelState()),
        }
        with open(path, 'w') as f:
            json.dump(doc, f)

    def load_model(self, path:str|dict, strict:bool=True, parameters:bool=False):
        """Restores a model written by save_model() (instead of calling fit()); returns self.

        Args:
            path: the JSON file, or its already parsed content
            strict: require the file to come from the same model class; otherwise only warn
            parameters: also take the score parameters (A, B, C, ...) from the file instead of the constructor
        """

        import json, warnings

        if isinstance(path, dict):
            doc, path = path, '<model dict>'
        else:
            with open(path) as f:
                doc = json.load(f)

        if doc.get('version') != self.MODEL_FILE_VERSION:
            raise ValueError(f'{path}: unsupported model file version {doc.get("version")}')
        if doc['model'] != type(self).__name__:
            msg = f'{path} holds a {doc["model"]}, not a {type(self).__name__}'
            if strict:
                raise ValueError(msg + ' (pass strict=False to load it anyway)')
            warnings.warn(msg)

        self._setModelState(_decode_json(doc['state']))

        if parameters:
            for p, value in doc.get('score_parameters', {}).items():
                if p in self.SCORE_PARAMETERS:
                    setattr(self, p, value)

        return self

def class_hist_label(label:str, mask:np.ndarray, weights:np.ndarray, data:np.ndarray|None=None, bins:np.ndarray|None=None)->str:
    """'<label> (<n MC events>, <expected events>, uf:<x>%, ov:<y>%)'; the expected events are only meaningful for
    physical weights. uf/ov: weighted fraction of the class below the first / above the last bin edge (not drawn)"""

    text = f'{label} ({mask.sum()} MC, {weights[mask].sum():.1f} exp.'

    if data is not None and bins is not None:
        w = weights[mask]
        x = data[mask]
        underflow = w[x < bins[0]].sum() / w.sum()
        overflow = w[x > bins[-1]].sum() / w.sum()
        text += f', uf:{underflow:.1%}, ov:{overflow:.1%}'

    return text + ')'

def plot_log_likelihoods(log_tot_zhh, log_tot_zzh, is_qqhh, bins=None, weights:np.ndarray|None=None,
                         hypothesis_labels:tuple[str, str]=('ZHH', 'ZZH'), sample_labels:tuple[str, str]=('qqhh', 'qqqqh'),
                         legend_fontsize:str='small'):
    """weights: per-event physical weights (KinematicDataChunk.weights after weight()); the histograms show
    expected events per bin. Without weights, MC events per bin are shown"""

    import matplotlib.pyplot as plt

    if weights is None:
        weights = np.ones(len(is_qqhh))

    figs = []

    for label, data in [
        (f'{hypothesis_labels[0]} wt. ME', log_tot_zhh),
        (f'{hypothesis_labels[1]} wt. ME', log_tot_zzh)
    ]:
        data_plot = data # np.exp(data)
        
        if bins is None:
            bins = np.linspace(-200, -30) # 10**np.linspace(0, 23, 20) # np.linspace(data_plot.min(), data_plot.max(), num=24)

        print(f'MIN_MAX_ALL: {data_plot.min()} {data_plot.max()}')
        print(f'Binning: {bins[0]} to {bins[-1]}')

        underflow = (data_plot <= bins[0]).sum()
        overflow = (data_plot >= bins[-1]).sum()

        print(f'Underflow: {underflow} ({underflow/len(data_plot):.2%}), Overflow: {overflow} ({overflow/len(data_plot):.2%})')

        fig, ax = plt.subplots()
        ax.set_title(label)

        for _label, _mask in [
            (sample_labels[0], is_qqhh),
            (sample_labels[1], ~is_qqhh)
        ]:
            print(f'{label} {_label} {data_plot[_mask].min()} {data_plot[_mask].max()}')

            ax.hist(data_plot[_mask], bins=bins, weights=weights[_mask],
                    label=class_hist_label(_label, _mask, weights, data_plot, bins), alpha=0.8, histtype='step')

        ax.set_yscale('log')
        #ax.set_xscale('log')
        ax.set_ylabel('expected events / bin')
        ax.legend(fontsize=legend_fontsize)

        figs += [fig]

    return figs

def plot_log_likelihood_ratios(log_ratio, is_qqhh, bins=None, threshold:float|None=None, auc:float|None=None,
                               weights:np.ndarray|None=None, hypothesis_labels:tuple[str, str]=('ZHH', 'ZZH'),
                               sample_labels:tuple[str, str]=('qqhh', 'qqqqh'), legend_fontsize:str='small'):
    """weights: per-event physical weights (KinematicDataChunk.weights after weight()); the histograms show
    expected events per bin. Without weights, MC events per bin are shown"""

    import matplotlib.pyplot as plt

    if weights is None:
        weights = np.ones(len(is_qqhh))

    fig, ax = plt.subplots()

    ax.set_title(f'LOG_WT_ME_{hypothesis_labels[0]} - LOG_WT_ME_{hypothesis_labels[1]}')

    for _label, _mask in [
        (sample_labels[0], is_qqhh),
        (sample_labels[1], ~is_qqhh)
    ]:
        data_plot = log_ratio # frac_avg # np.exp(data)
        
        #bins = 10 ** np.linspace(1, 4, num=24) # np.linspace(data_plot.min(), data_plot.max(), num=24)
        if bins is None:
            bins = np.linspace(-12, 34, 64)

        print(f'MIN_MAX_ALL: {data_plot.min()} {data_plot.max()}')
        print(f'Binning: {bins[0]} to {bins[-1]}')

        underflow = (data_plot <= bins[0]).sum()
        overflow = (data_plot >= bins[-1]).sum()

        print(f'Underflow: {underflow} ({underflow/len(data_plot):.2%}), Overflow: {overflow} ({overflow/len(data_plot):.2%})')
        
        ax.hist(data_plot[_mask], bins=bins, label=class_hist_label(_label, _mask, weights, data_plot, bins),
                weights=weights[_mask], alpha=0.8, histtype='step')

        ax.set_yscale('log')
        #ax.set_xscale('log')
        ax.set_ylabel('expected events / bin')

    if threshold is not None:
        cut_label = f'cut: log ratio >= {threshold:.2f}'
        if auc is not None:
            cut_label += f' (AUC = {auc:.3f})'

        ax.axvline(threshold, color='gray', ls='--', lw=1, label=cut_label)

    ax.legend(fontsize=legend_fontsize)

    return fig

def plot_roc_curve(score:np.ndarray, is_signal:np.ndarray, n_resample:int=0, seed:int=0,
                   signal_label:str='qqhh', background_label:str='qqqqh', weights:np.ndarray|None=None,
                   legend_fontsize:str='small'):
    """Plots a ROC curve (signal efficiency vs background rejection)

    Args:
        n_resample: number of bootstrap resamplings for the AUC uncertainty (0: no uncertainty, faster)
        weights: per-event weights (e.g. KinematicDataChunk.weights); efficiencies and AUC are weighted

    Returns:
        (fig, threshold)
    """

    import matplotlib.pyplot as plt
    from sklearn.metrics import roc_curve, roc_auc_score

    fpr, tpr, thresholds = roc_curve(is_signal, score, sample_weight=weights)
    auc = roc_auc_score(is_signal, score, sample_weight=weights)

    best = np.argmax(tpr - fpr)
    threshold = float(thresholds[best])

    auc_label = f'AUC = {auc:.3f}' + (' (weighted)' if weights is not None else '')
    if n_resample > 0:
        rng = np.random.default_rng(seed)
        n = len(score)
        boot = [ roc_auc_score(is_signal[idx], score[idx], sample_weight=None if weights is None else weights[idx])
                 for idx in rng.integers(0, n, size=(n_resample, n)) ]
        auc_label += f' ± {np.std(boot):.3f}'

    fig, ax = plt.subplots(figsize=(6, 5))

    ax.plot(tpr, 1 - fpr, lw=2, label=auc_label)
    ax.plot(tpr[best], 1 - fpr[best], 'o', color='black', ms=6,
            label=f'optimal cut >= {threshold:.2f}\n({signal_label} eff. {tpr[best]:.3f}, {background_label} rej. {1 - fpr[best]:.3f})')
    ax.plot([0, 1], [1, 0], color='gray', ls='--', lw=1, label='no separation')

    ax.set_xlabel(f'{signal_label} efficiency')
    ax.set_ylabel(f'{background_label} rejection (1 - efficiency)')
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1.02)
    ax.grid(alpha=0.3)
    ax.legend(loc='lower left', fontsize=legend_fontsize)

    for eff in [0.5, 0.8, 0.9]:
        idx = min(np.searchsorted(tpr, eff), len(tpr) - 1)  # first point reaching this signal efficiency
        print(f'{signal_label} eff >= {eff:.0%}: {background_label} rejection = {1 - fpr[idx]:.3f}, cut score >= {thresholds[idx]:.2f}')

    print(f'{auc_label}; optimal cut score >= {threshold:.2f}: {signal_label} eff. {tpr[best]:.3f}, {background_label} rej. {1 - fpr[best]:.3f}')

    return fig, threshold
