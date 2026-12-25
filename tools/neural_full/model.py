"""The fully neural player's network in torch (training) and its export to
numpy (mods/ai_personalities/strategies/neural_full.py ``NumpyNet`` runs the
same arithmetic in the game).

Tokens: one per plot, one per player seat (absent seats masked), one for the
colony and the decision. Pre-LN transformer blocks over all tokens, with a
learned attention bias per head for neighbouring plots and for a plot and its
owner's token. Heads: per-plot logits (land grant, develop each good, soil
sample) and the colony token's heads (pass, land limit, goods plan, value,
next prices)."""
from __future__ import annotations

import json
import math

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from mods.ai_personalities.strategies import neural_full as NF


BOARD_H = 128                   # the in-auction decision's hidden width
WIDEN_FOLLOW_BIAS = 4.0         # a widened net's "follow" logit over the others' 0 (plays as before)


class Block(nn.Module):
    def __init__(self, d, heads, mlp):
        super().__init__()
        self.heads = heads
        self.ln1 = nn.LayerNorm(d)
        self.qkv = nn.Linear(d, 3 * d)
        self.proj = nn.Linear(d, d)
        self.ln2 = nn.LayerNorm(d)
        self.fc1 = nn.Linear(d, mlp)
        self.fc2 = nn.Linear(mlp, d)
        self.adj_bias = nn.Parameter(torch.zeros(heads))
        self.own_bias = nn.Parameter(torch.zeros(heads))

    def forward(self, h, adj, own, neg):
        B, T, D = h.shape
        H = self.heads
        dh = D // H
        a = self.ln1(h)
        qkv = self.qkv(a).view(B, T, 3, H, dh)
        q, k, v = qkv[:, :, 0].transpose(1, 2), qkv[:, :, 1].transpose(1, 2), qkv[:, :, 2].transpose(1, 2)
        att = q @ k.transpose(-1, -2) / math.sqrt(dh)              # B H T T
        att = att + self.adj_bias.view(1, H, 1, 1) * adj[:, None] + self.own_bias.view(1, H, 1, 1) * own[:, None]
        att = att + neg[:, None, None, :]
        att = att.softmax(-1)
        o = (att @ v).transpose(1, 2).reshape(B, T, D)
        h = h + self.proj(o)
        h = h + self.fc2(F.relu(self.fc1(self.ln2(h))))
        return h


class Net(nn.Module):
    def __init__(self, d=128, heads=4, layers=3, mlp=None, fv=1, fp=None, fg=None, fpl=None, opp=False, board=False,
                 land=False, decl=False):
        super().__init__()
        self.fv = fv
        self.fp = fp or NF.FP
        self.fg = fg or NF.FG
        self.fpl = fpl or NF.FPL
        self.opp = bool(opp)
        self.d, self.nheads, self.nlayers = d, heads, layers
        mlp = mlp or 4 * d
        self.mlp = mlp
        self.plot_in = nn.Linear(self.fp, d)
        self.player_in = nn.Linear(self.fpl, d)
        self.glob_in = nn.Linear(self.fg, d)
        self.blocks = nn.ModuleList([Block(d, heads, mlp) for _ in range(layers)])
        self.ln_f = nn.LayerNorm(d)
        self.plot_ctx = nn.Linear(d, d)
        self.plot_h = nn.Linear(d, d)
        self.plot_out = nn.Linear(d, NF.PLOT_OUT)
        self.glob_h1 = nn.Linear(3 * d, 2 * d)
        self.glob_h2 = nn.Linear(2 * d, 2 * d)
        self.glob_out = nn.Linear(2 * d, sum(NF.GLOB_OUT.values()))
        if self.opp:                        # (training only) each player's next round (NF.MEMF) + final rank
            self.opp_h = nn.Linear(d, d)
            self.opp_out = nn.Linear(d, NF.MEMF + 1)
        self.board = bool(board)
        if self.board:                      # (inputs version 7) the in-auction decision: its own small MLP
            self._add_board()
        self.land = bool(land)
        if self.land:                       # (inputs version 7) the land auction's decision
            self._add_land()
        self.decl = bool(decl)
        if self.decl:                       # (inputs version 8) the declaring clock's decision
            self._add_decl()

    def _add_decl(self, follow_bias: float = 0.0):
        self.decl = True
        self.decl_fc1 = nn.Linear(NF.DF, BOARD_H)
        self.decl_fc2 = nn.Linear(BOARD_H, BOARD_H)
        self.decl_out = nn.Linear(BOARD_H, len(NF.DECL_CHOICES) + 1)
        self.decl_ctx = nn.Linear((1 + NF.MAXP) * self.d, BOARD_H, bias=False)
        if follow_bias:
            self.decl_ctx.weight.data.zero_()
            self.decl_out.weight.data.zero_()
            self.decl_out.bias.data.zero_()
            self.decl_out.bias.data[0] = follow_bias

    def decl_forward(self, x, ctx=None):
        """x [B, >= DF], ctx -> logits [B, len(DECL_CHOICES)], value [B]."""
        pre = self.decl_fc1(x[:, :NF.DF])
        if ctx is not None and ctx.shape[1] == self.decl_ctx.in_features:
            pre = pre + self.decl_ctx(ctx)
        h = F.relu(self.decl_fc2(F.relu(pre)))
        o = self.decl_out(h)
        k = len(NF.DECL_CHOICES)
        return o[:, :k], o[:, k]

    def _add_land(self, follow_bias: float = 0.0):
        self.land = True
        self.land_fc1 = nn.Linear(NF.LF, BOARD_H)
        self.land_fc2 = nn.Linear(BOARD_H, BOARD_H)
        self.land_out = nn.Linear(BOARD_H, len(NF.LAND_CHOICES) + 1)
        self.land_ctx = nn.Linear((1 + NF.MAXP) * self.d, BOARD_H, bias=False)
        if follow_bias:
            self.land_ctx.weight.data.zero_()
            self.land_out.weight.data.zero_()
            self.land_out.bias.data.zero_()
            self.land_out.bias.data[0] = follow_bias

    def land_forward(self, x, ctx=None):
        """x [B, >= LF], ctx -> logits [B, len(LAND_CHOICES)], value [B]."""
        pre = self.land_fc1(x[:, :NF.LF])
        if ctx is not None and ctx.shape[1] == self.land_ctx.in_features:
            pre = pre + self.land_ctx(ctx)
        h = F.relu(self.land_fc2(F.relu(pre)))
        o = self.land_out(h)
        k = len(NF.LAND_CHOICES)
        return o[:, :k], o[:, k]

    def _add_board(self, follow_bias: float = 0.0):
        self.board = True
        self.board_fc1 = nn.Linear(NF.BF, BOARD_H)
        self.board_fc2 = nn.Linear(BOARD_H, BOARD_H)
        self.board_out = nn.Linear(BOARD_H, len(NF.BOARD_CHOICES) + 1)        # logits + value
        self.board_ctx = nn.Linear((1 + NF.MAXP) * self.d, BOARD_H, bias=False)  # (the trunk's colony + player tokens)
        if follow_bias:                     # (widened: always "follow the executor" until trained)
            self.board_ctx.weight.data.zero_()
            self.board_out.weight.data.zero_()
            self.board_out.bias.data.zero_()
            self.board_out.bias.data[0] = follow_bias

    def board_forward(self, x, ctx=None):
        """x [B, BF], ctx [B, (1 + MAXP) d] (or None) -> logits [B, len(BOARD_CHOICES)], value [B]."""
        pre = self.board_fc1(x)
        if ctx is not None and ctx.shape[1] == self.board_ctx.in_features:
            pre = pre + self.board_ctx(ctx)
        h = F.relu(self.board_fc2(F.relu(pre)))
        o = self.board_out(h)
        k = len(NF.BOARD_CHOICES)
        return o[:, :k], o[:, k]

    def forward(self, plots, players, glob, pmask, adj_pp):
        """plots [B,P,FP], players [B,M,FPL], glob [B,FG], pmask [B,M], adj_pp [P,P] or [B,P,P]."""
        B, P, _ = plots.shape
        M = players.shape[1]
        h = torch.cat([self.plot_in(plots[:, :, :self.fp]), self.player_in(players[:, :, :self.fpl]), self.glob_in(glob[:, :self.fg])[:, None]], 1)
        T = h.shape[1]
        adj = plots.new_zeros(B, T, T)
        adj[:, :P, :P] = adj_pp if adj_pp.dim() == 3 else adj_pp[None]
        own = plots.new_zeros(B, T, T)
        ownpm = plots[:, :, 9:9 + M]
        own[:, :P, P:P + M] = ownpm
        own[:, P:P + M, :P] = ownpm.transpose(1, 2)
        valid = torch.cat([plots.new_ones(B, P), pmask, plots.new_ones(B, 1)], 1)
        neg = (1 - valid) * -1e9
        for blk in self.blocks:
            h = blk(h, adj, own, neg)
        h = self.ln_f(h)
        hp, hy, hg = h[:, :P], h[:, P:P + M], h[:, -1]
        ph = F.relu(self.plot_h(hp) + self.plot_ctx(hg)[:, None])
        plot_logits = self.plot_out(ph)
        pooled = torch.cat([hg, hp.mean(1), hy[:, 0]], -1)
        gh = F.relu(self.glob_h2(F.relu(self.glob_h1(pooled))))
        out = self.glob_out(gh)
        heads, i = {}, 0
        for name, size in NF.GLOB_OUT.items():
            heads[name] = out[:, i:i + size]
            i += size
        if self.opp:
            heads["opp"] = self.opp_out(F.relu(self.opp_h(hy)))
        return plot_logits, heads

    def meta(self):
        return {"d": self.d, "heads": self.nheads, "layers": self.nlayers, "mlp": self.mlp, "fv": self.fv,
                "fp": self.fp, "fpl": self.fpl, "fg": self.fg, "opp": self.opp, "board": self.board, "land": self.land, "decl": self.decl}


def export_npz(net: Net, path: str, extra: dict | None = None) -> None:
    arrays = {k: v.detach().cpu().numpy().astype(np.float32) for k, v in net.state_dict().items()}
    meta = dict(net.meta(), **(extra or {}))
    tmp = path + ".tmp.npz"                  # (written whole, then moved: game workers may be reading it)
    np.savez(tmp, meta=np.array(json.dumps(meta)), **arrays)
    import os
    os.replace(tmp, path)


def build(meta: dict) -> Net:
    return Net(meta["d"], meta["heads"], meta["layers"], meta.get("mlp"), meta.get("fv", 1), meta.get("fp", 64),
               meta.get("fg", 160), meta.get("fpl", 64), meta.get("opp", False), meta.get("board", False),
               meta.get("land", False), meta.get("decl", False))


def widen(net: Net, fv: int) -> Net:
    """The net with all plot inputs (NF.FP) and inputs version ``fv``; the new
    inputs start with zero weights, so it plays as before."""
    if net.fp < NF.FP:
        w = net.plot_in.weight.data
        new = nn.Linear(NF.FP, net.d)
        new.weight.data.zero_()
        new.weight.data[:, :net.fp] = w
        new.bias.data = net.plot_in.bias.data.clone()
        net.plot_in, net.fp = new, NF.FP
    if net.fv < 3 <= fv:                    # (colony inputs 147-158 were always 0: their weights untrained)
        net.glob_in.weight.data[:, 147:159] = 0
    if fv >= 6 and net.fpl < NF.FPL:        # (inputs version 6: players' memory 64-127; zero weights)
        w = net.player_in.weight.data
        new = nn.Linear(NF.FPL, net.d)
        new.weight.data.zero_()
        new.weight.data[:, :net.fpl] = w
        new.bias.data = net.player_in.bias.data.clone()
        net.player_in, net.fpl = new, NF.FPL
    if fv >= 6 and not net.opp:             # (and the opponent-model head)
        net.opp = True
        net.opp_h = nn.Linear(net.d, net.d)
        net.opp_out = nn.Linear(net.d, NF.MEMF + 1)
    if net.fv < 5 <= fv:                    # (inputs version 5: plots 68-71, players 60-63 were always 0)
        net.plot_in.weight.data[:, 68:72] = 0
        net.player_in.weight.data[:, 60:64] = 0
    if fv >= 4 and net.fg < NF.FG:          # (inputs version 4: colony inputs 160-189, zero weights)
        w = net.glob_in.weight.data
        new = nn.Linear(NF.FG, net.d)
        new.weight.data.zero_()
        new.weight.data[:, :net.fg] = w
        new.bias.data = net.glob_in.bias.data.clone()
        net.glob_in, net.fg = new, NF.FG
    if fv >= 7 and not net.board:          # (inputs version 7: the in-auction decision, "follow" until trained)
        net._add_board(follow_bias=WIDEN_FOLLOW_BIAS)
    if fv >= 7 and not getattr(net, "land", False):   # (and the land auction's head, "follow" until trained)
        net._add_land(follow_bias=WIDEN_FOLLOW_BIAS)
    if fv >= 8 and not getattr(net, "decl", False):   # (inputs version 8: the declaring clock's head, "keep")
        net._add_decl(follow_bias=WIDEN_FOLLOW_BIAS)
    net.fv = max(net.fv, fv)
    return net


def save(net: Net, path: str, extra: dict | None = None) -> None:
    state = {k: v.detach().cpu() for k, v in net.state_dict().items()}       # (CPU weights, whatever the device)
    torch.save({"meta": net.meta(), "state": state, "extra": extra or {}}, path)


def device(cfg=None):
    """The learner's device: run.device in the config ("cuda", "cpu"), else cuda if available."""
    want = (cfg or {}).get("run", {}).get("device") or ("cuda" if torch.cuda.is_available() else "cpu")
    return torch.device(want)


def load(path: str) -> Net:
    if path.endswith(".npz"):                   # (an exported net, e.g. the shipped one: the same weights)
        data = np.load(path, allow_pickle=False)
        net = build(json.loads(str(data["meta"])))
        net.load_state_dict({k: torch.from_numpy(data[k].astype(np.float32)) for k in data.files if k != "meta"})
        return net
    ck = torch.load(path, map_location="cpu", weights_only=False)
    net = build(ck["meta"])
    net.load_state_dict(ck["state"])
    return net
