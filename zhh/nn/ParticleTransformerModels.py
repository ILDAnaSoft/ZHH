"""ParticleTransformer variants for event classification, built on FlavorTag.nn.ParticleTransformer
(see https://gitlab.desy.de/bryan.bliewert/FlavorTagging_ML). Imports torch.

Models (nn_type in a model spec, see create_model):
    ParticleTransformer                     : FlavorTag's ParticleTransformerTagger; pf = jets, neu = leptons
    ParticleTransformerWithEventFeatures    : + event-level features concatenated to the class token before the MLP
    ParticleTransformerMultiJetHypotheses   : one shared ParT per jet-clustering hypothesis (e.g. 4, 5, 6 jets)
"""

import torch
import torch.nn as nn

from FlavorTag.nn.ParticleTransformer import ParticleTransformerTagger

def _mlp_head(in_dim:int, fc_params, num_classes:int)->nn.Sequential:
    layers = []

    for out_dim, drop_rate in fc_params:
        layers.append(nn.Sequential(nn.Linear(in_dim, out_dim), nn.ReLU(), nn.Dropout(drop_rate)))
        in_dim = out_dim

    layers.append(nn.Linear(in_dim, num_classes))

    return nn.Sequential(*layers)

class ParticleTransformerTaggerWithEventFeatures(ParticleTransformerTagger):
    """ParticleTransformerTagger plus event-level features.

    The transformer (self-attention + class-attention blocks) is unchanged. Its normalized class token
    is concatenated with the (standardized) event-level features and passed through an MLP that
    replaces the original final FC layers, i.e. the event features enter just before the softmax:

        cls = ParT(pf, neu)                         (embed_dim)
        logits = MLP([cls, event_features])         fc_params hidden layers, then num_classes

    With event_input_dim = 0 this is identical in structure to ParticleTransformerTagger.
    """

    def __init__(self, pf_input_dim, neu_input_dim, event_input_dim, num_classes=None,
                 embed_dims=[128, 512, 128], fc_params=[], for_inference=False, **kwargs) -> None:
        # build the parent without its final FC layers: part(...) then returns the class token
        super().__init__(pf_input_dim, neu_input_dim, num_classes=None, embed_dims=embed_dims,
                         fc_params=None, for_inference=for_inference, **kwargs)

        self.event_input_dim = event_input_dim
        self.for_inference = for_inference
        self.head = _mlp_head(embed_dims[-1] + event_input_dim, fc_params, num_classes)

    def forward(self, pf_x, pf_v=None, pf_mask=None, neu_x=None, neu_v=None, neu_mask=None, event_x=None):
        # event_x: (N, C_event) or (N, C_event, 1)
        x_cls = super().forward(pf_x, pf_v, pf_mask, neu_x, neu_v, neu_mask)  # (N, embed_dim)

        if event_x is not None:
            if event_x.dim() == 3:
                event_x = event_x.squeeze(-1)
            x_cls = torch.cat([x_cls, event_x.to(x_cls.dtype)], dim=1)

        output = self.head(x_cls)
        if self.for_inference:
            output = torch.softmax(output, dim=1)
        
        return output

class ParticleTransformerTaggerMultiJetHypotheses(ParticleTransformerTagger):
    """ParticleTransformerTagger over several jet-clustering hypotheses (e.g. 4, 5 and 6 jets).

    For each hypothesis h, the token set is {jets of h} + {leptons}. All sets share the jet and lepton
    embeddings and the transformer (self-attention + class-attention). A learned hypothesis embedding
    is added to all tokens of a set. Pairwise (ee) features are only built within a set, so jets of
    different clusterings (which share constituents) are never paired.

    The class tokens of all hypotheses are concatenated and passed through an MLP (fc_params), as in
    the original final FC layers:

        tokens_h = [embed(jets_h), embed(leptons)] + hyp_embed[h]
        cls_h    = ParT(tokens_h)                      for h in hypotheses
        logits   = MLP([cls_h1, cls_h2, ...])

    All hypotheses are padded to the same number of jets and evaluated in a single batched call.
    """

    def __init__(self, pf_input_dim, neu_input_dim, n_hypotheses, num_classes=None,
                 embed_dims=[128, 512, 128], fc_params=[], for_inference=False, **kwargs) -> None:
        super().__init__(pf_input_dim, neu_input_dim, num_classes=None, embed_dims=embed_dims,
                         fc_params=None, for_inference=for_inference, **kwargs)

        self.n_hypotheses = n_hypotheses
        self.for_inference = for_inference
        embed_dim = embed_dims[-1]

        self.hyp_embed = nn.Parameter(torch.zeros(n_hypotheses, embed_dim))
        nn.init.trunc_normal_(self.hyp_embed, std=.02)

        self.head = _mlp_head(n_hypotheses * embed_dim, fc_params, num_classes)

    @torch.jit.ignore
    def no_weight_decay(self):
        return {'part.cls_token', 'hyp_embed'}

    def forward(self, *inputs):
        """inputs: (jet_x, jet_v, jet_mask) for each hypothesis, then (lep_x, lep_v, lep_mask).
        x: (N, C, P), v: (N, 4, P), mask: (N, 1, P)."""

        assert len(inputs) == 3 * (self.n_hypotheses + 1)

        lep_x, lep_v, lep_mask = inputs[-3:]
        jets = [inputs[3 * h: 3 * h + 3] for h in range(self.n_hypotheses)]
        n = lep_x.size(0)
        p_max = max(j[0].size(-1) for j in jets)

        def pad(t, p):  # pad the object dimension with zeros (masked)
            return nn.functional.pad(t, (0, p - t.size(-1)))

        with torch.no_grad():
            jet_x = torch.cat([pad(x, p_max) for x, _, _ in jets], dim=0)                 # (H*N, C, Pmax)
            jet_v = torch.cat([pad(v, p_max) for _, v, _ in jets], dim=0)
            jet_m = torch.cat([pad(m, p_max) for _, _, m in jets], dim=0)
            rep = lambda t: t.repeat(self.n_hypotheses, *([1] * (t.dim() - 1)))
            v = torch.cat([jet_v, rep(lep_v)], dim=2)
            mask = torch.cat([jet_m, rep(lep_mask)], dim=2).bool()

        with torch.autocast('cuda', enabled=self.use_amp):
            x = torch.cat([self.pf_embed(jet_x), self.neu_embed(rep(lep_x))], dim=0)       # (P, H*N, C)
            hyp = self.hyp_embed.repeat_interleave(n, dim=0)                               # (H*N, C)
            x = x + hyp.unsqueeze(0)
            cls = self.part(x, v, mask)                                                    # (H*N, C)
            cls = torch.cat(cls.split(n, dim=0), dim=1)                                    # (N, H*C)
            output = self.head(cls)

        if self.for_inference:
            output = torch.softmax(output, dim=1)
        
        return output

def create_model(nn_type:str, input_order:list[str], inputs:dict[str, dict], n_classes:int,
                 nn_kwargs:dict|None=None)->nn.Module:
    """Creates a model from its spec.

    Args:
        nn_type: ParticleTransformer, ParticleTransformerWithEventFeatures or ParticleTransformerMultiJetHypotheses
        input_order: input groups in the order of the forward() arguments:
            ParticleTransformer(WithEventFeatures): pf_features, pf_vectors, pf_mask, neu_features, neu_vectors,
                                                    neu_mask[, event_features]
            ParticleTransformerMultiJetHypotheses : (jet<N>_features, jet<N>_vectors, jet<N>_mask) per hypothesis,
                                                    then lep_features, lep_vectors, lep_mask
        inputs: group -> {'length': int, 'vars': [...]}
        n_classes: number of output classes
        nn_kwargs: keyword arguments of the model (embed_dims, num_heads, pair_input_type, ...)
    """

    kwargs = dict(nn_kwargs or {})
    dim = lambda g: len(inputs[g]['vars'])

    if nn_type == 'ParticleTransformer':
        return ParticleTransformerTagger(dim(input_order[0]), dim(input_order[3]), num_classes=n_classes, **kwargs)
    elif nn_type == 'ParticleTransformerWithEventFeatures':
        return ParticleTransformerTaggerWithEventFeatures(dim(input_order[0]), dim(input_order[3]), dim(input_order[6]),
                                                          num_classes=n_classes, **kwargs)
    elif nn_type == 'ParticleTransformerMultiJetHypotheses':
        n_hyp = len(input_order) // 3 - 1
        jet_dims = {dim(input_order[3 * h]) for h in range(n_hyp)}

        if len(jet_dims) != 1:
            raise ValueError('All jet hypotheses must have the same number of jet features')
        
        return ParticleTransformerTaggerMultiJetHypotheses(jet_dims.pop(), dim(input_order[-3]), n_hyp,
                                                           num_classes=n_classes, **kwargs)
    raise ValueError(f'Unknown nn_type <{nn_type}>')
