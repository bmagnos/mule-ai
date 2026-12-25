"""Auction-only rollout labels for the in-auction goods-board head (expert
iteration). In real games (the net in one seat, a league table in the others),
at sampled goods auctions the colony and every seat's strategy are copied, and
the rest of that auction alone is played again from each sampled decision of
the net with each board choice forced from there on (for ``horizon`` decisions,
0: to the auction's end). A choice's value: the net's money change plus its goods
at the board reward's valuation (units within its need at the store's selling
price, the rest at the store's price), at the auction's end. Exact
counterfactuals: the copies replay the same auction deterministically.

    python tools/neural_full/auction_rollouts.py --net ckpt/X.npz --games 100 --out runs/ao_X.npz
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import numpy as np

OPPONENTS = ["v8", "v8", "p:adaptive", "cunning", "original", "original", "p:champion"]
DIFFS = ["beginner", "standard", "tournament"]
_S = {}


class _Forcer:
    """The net with its board choices recorded (inputs, context) and, from decision
    ``at`` on (for ``horizon`` decisions), forced to ``action``."""

    def __init__(self, net, at=-1, action=0, horizon=0):
        self._net, self.at, self.action, self.horizon = net, at, action, horizon
        self.n, self.xs, self.ctx = 0, [], None

    def __getattr__(self, k):
        return getattr(self._net, k)

    def board_context(self, ctx):
        self.ctx = None if ctx is None else np.asarray(ctx, np.float32).copy()
        return self._net.board_context(ctx)

    def board_forward(self, x, ctxp=None):
        lg, v = self._net.board_forward(x, ctxp)
        i = self.n
        self.n += 1
        if self.at < 0:
            self.xs.append(np.asarray(x, np.float16).copy())
        elif i >= self.at and (self.horizon <= 0 or i < self.at + self.horizon):
            lg = np.full_like(lg, -60.0)
            lg[self.action] = 60.0
        return lg, v


def _value(strat, pl, money0, goods0, good):
    from mule_game.world.model import Good
    b = getattr(strat, "_ao_b", None)
    if b is None:
        return None
    return (pl.money - money0) + strat._goods_value(pl.goods[Good(good)], b) - strat._goods_value(goods0, b)


def _rollout(colony, good, fast, me, at, action, horizon, net=None, gate=None, k=0):
    from mule_game.sim import game as G
    seats = _S["seats"]
    memo = {id(n): n for n in _S["nets"]}
    col2, objs2 = copy.deepcopy((colony, seats.objects), memo)
    strat = objs2[me]
    f = _Forcer(net if net is not None else strat.net, at, action, horizon)
    strat.net = f
    if gate is not None:
        strat.board_gate = gate
    strat._ao_b = None
    saved = seats.objects
    seats.objects = objs2
    try:
        _S["in_roll"] = True
        _S["orig"](col2, good, fast, None)
        if _S.get("score_rounds") and at >= 0:
            b_seen = strat._ao_b
            strat.net = _S["base"]              # (the choice is this auction's only: the rest as the net plays)
            col2.rng = colony.rng.copy()        # (common random numbers: every choice meets the same future)
            col2.rng.skip(977 * k + 1)
            sc = _play_on(col2, good, fast)
            strat._ao_b = b_seen
            return f, (None if getattr(strat, "_ao_b", None) is None else
                       sc[me] - (sum(sc) - sc[me]) / (len(sc) - 1))
    finally:
        seats.objects = saved
        _S["in_roll"] = False
    from mule_game.world.model import Good
    pl0 = colony.players[me]
    return f, _value(strat, col2.players[me], pl0.money, pl0.goods[Good(good)], good)


class _Stop(Exception):
    pass


def _play_on(colony, good, fast):
    """The copy played on from just after this goods auction: the round's other
    auctions, its end, then ``score_rounds`` more whole rounds (spoilage,
    production, prices: the real game's), to the scores at that round's end."""
    from mule_game.sim import game as G
    keep = []
    goods = list(G.AUCTIONED)
    for g in goods[goods.index(good) + 1:]:
        keep.append(_S["orig"](colony, g, fast, None))
    for a, _ in G.modding.mod_auctions(colony):
        keep.append(G._run_slow(a))
    if not colony.is_last_round:
        G.store.build_mules(colony)
    G.modding.round_ended(colony)
    scores = G.scoring.compute_scores(colony)
    left = [_S["score_rounds"]]
    out = {}

    def obs(stage, col, info=None):
        if stage == "round":
            left[0] -= 1
            if left[0] <= 0:
                out["s"] = info
                raise _Stop
    if not colony.is_last_round and colony.starved is None:
        try:
            G._play_colony(colony, fast, None, obs, None)
        except _Stop:
            pass
        scores = out.get("s") or G.scoring.compute_scores(colony)
    return [s.total for s in scores.players]


def _install(args):
    from mule_game.sim import game as G
    from mule_game.sim import seats as SE
    from mods.ai_personalities.strategies import neural_full as NF
    if "orig" in _S:
        return
    import cffi                             # (the C engine's buffers are shared, not copied: a goods
    f = cffi.FFI()                          # auction changes none of what they hold)
    for t in {type(f.new("int[]", 1)), type(f.new("int *")), type(f.cast("int *", 0))}:
        copy._deepcopy_dispatch[t] = lambda x, memo: x
    _S["orig"] = G.run_goods_auction
    od = NF.NeuralFullStrategy._board_decide

    def dec(self, auction, p, move, b):
        self._ao_b = b
        return od(self, auction, p, move, b)
    NF.NeuralFullStrategy._board_decide = dec
    oi = SE.Seats.__init__

    def init(self, *a, **k):
        oi(self, *a, **k)
        _S["seats"] = self
    SE.Seats.__init__ = init

    def run(colony, good, fast=True, trace=None):
        if _S.get("on") and not _S.get("in_roll") and fast == "c" and _S["rng"].random() < args.p_auction:
            try:
                _probe(colony, good, fast, args)
            except Exception as e:          # (a probe must never break the game)
                _S["errors"] = _S.get("errors", 0) + 1
                if _S["errors"] < 3:
                    import traceback
                    traceback.print_exc()
        return _S["orig"](colony, good, fast, trace)
    G.run_goods_auction = run


def _probe(colony, good, fast, args):
    me = _S["me"]
    base, v0 = _rollout(colony, good, fast, me, -1, 0, 0)
    if v0 is None or base.n == 0:
        return
    if args.eval_net:                       # (held-out check: the new head, free, against follow)
        if "evalnet" not in _S:
            from mods.ai_personalities.strategies import neural_full as NF
            _S["evalnet"] = NF.NumpyNet(args.eval_net)
            _S["nets"].append(_S["evalnet"])
        K = args.k if args.score_rounds else 1
        vf = np.mean([_rollout(colony, good, fast, me, 0, 0, 0, k=k)[1] or 0.0 for k in range(K)])
        res = []
        for g in args.gates:
            v1 = [_rollout(colony, good, fast, me, 10 ** 9, 0, 0, net=_S["evalnet"], gate=g, k=k)[1] for k in range(K)]
            res.append(np.nan if any(v is None for v in v1) else float(np.mean(v1)))
        _S["out"].append((None, None, np.array([vf] + res, np.float32), int(good), colony.round,
                          colony.level, -1, base.n, float(v0)))
        return
    rng = _S["rng"]
    pts = sorted(rng.choice(base.n, size=min(args.points, base.n), replace=False))
    for j in pts:
        vals = []
        for a in range(4):
            vs = []
            for k in range(args.k if args.score_rounds else 1):
                _, v = _rollout(colony, good, fast, me, int(j), a, args.horizon, k=k)
                vs.append(np.nan if v is None else v)
            vals.append(float(np.mean(vs)))
        _S["out"].append((base.xs[j], base.ctx, np.array(vals, np.float32), int(good), colony.round,
                          colony.level, int(j), base.n, float(v0)))


def work(task):
    seed, args = task
    os.environ.setdefault("MULE_QUIET", "1")
    _install(args)
    from tools.neural_full import common as C
    from mule_game.sim.game import play_game
    from mods.ai_personalities.strategies import neural_full as NF
    net = NF.NumpyNet(args.net)
    rng = np.random.default_rng(seed)
    _S.update(rng=rng, out=[], on=True, score_rounds=args.score_rounds)
    me = int(rng.integers(4))
    _S["me"] = me
    _S["base"] = net
    strat = NF.NeuralFullStrategy(net, seed=seed * 4 + me, teacher_id="adaptive")
    opp = [OPPONENTS[i] for i in rng.integers(len(OPPONENTS), size=3)]
    if "v8" in opp:
        v8 = _S.get("v8net") or NF.NumpyNet(args.v8)
        _S["v8net"] = v8
        opp = [NF.NeuralFullStrategy(v8, seed=seed * 4 + 1 + k, teacher_id="adaptive") if o == "v8" else o
               for k, o in enumerate(opp)]
    _S["nets"] = [net] + ([_S["v8net"]] if "v8net" in _S else []) + list(NF._NETS.values())
    ents = opp[:me] + [strat] + opp[me:]
    play_game(seed, DIFFS[seed % 3], ents, engine="c", players=4)
    return _S["out"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--net", required=True)
    ap.add_argument("--games", type=int, default=10)
    ap.add_argument("--first-seed", type=int, default=9100000)
    ap.add_argument("--points", type=int, default=4, help="decisions probed in a probed auction")
    ap.add_argument("--p-auction", type=float, default=0.25, help="share of the net's goods auctions probed")
    ap.add_argument("--horizon", type=int, default=0, help="decisions the choice is forced for (0: to the end)")
    ap.add_argument("--v8", default=os.path.join(ROOT, "mods", "ai_personalities", "personalities", "neural_full.npz"))
    ap.add_argument("--eval-net", default=None, help="held-out check: this net's head, free, against follow")
    ap.add_argument("--gates", type=float, nargs="*", default=[0.0])
    ap.add_argument("--score-rounds", type=int, default=0,
                    help="value a choice by the score lead (me less the rivals' mean) after this many more rounds (0: the auction's $)")
    ap.add_argument("--k", type=int, default=2, help="futures per choice (common random numbers) with --score-rounds")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    from multiprocessing import get_context
    t0 = time.time()
    rows = []
    with get_context("spawn").Pool(args.workers, maxtasksperchild=8) as pool:
        for r in pool.imap_unordered(work, [(args.first_seed + i, args) for i in range(args.games)]):
            rows.extend(r)
    if args.eval_net:
        v = np.stack([r[2] for r in rows])
        d = v[:, 1:] - v[:, :1]
        lv = np.array([r[4] for r in rows])
        print(f"{args.games} games in {time.time() - t0:.0f} s; {len(rows)} auctions; the new head against follow, $ per auction:")
        for i, g in enumerate(args.gates):
            x = d[:, i][~np.isnan(d[:, i])]
            print(f"  gate {g}: {x.mean():+.2f} +- {x.std() / np.sqrt(len(x)):.2f} (changed {np.mean(x != 0):.3f} of auctions, "
                  f"better {np.mean(x > 0):.3f}, worse {np.mean(x < 0):.3f})")
        np.savez_compressed(args.out, v=v, meta=np.array([r[3:] for r in rows], np.float32))
        return
    xs = np.stack([r[0] for r in rows])
    ctx = np.stack([np.zeros(1, np.float16) if r[1] is None else r[1].astype(np.float16) for r in rows]) \
        if len({0 if r[1] is None else r[1].size for r in rows}) == 1 else None
    vals = np.stack([r[2] for r in rows])
    meta = np.array([r[3:] for r in rows], np.float32)
    np.savez_compressed(args.out, x=xs, ctx=ctx if ctx is not None else np.zeros(0), v=vals, meta=meta)
    adv = vals[:, 1:] - vals[:, :1]
    best = np.nanmax(np.maximum(adv, 0), 1)
    print(f"{args.games} games in {time.time() - t0:.0f} s; {len(rows)} decisions probed (horizon {args.horizon})")
    print(f"best choice over follow per decision: mean ${np.nanmean(best):.1f}, median ${np.nanmedian(best):.1f}, "
          f"p90 ${np.nanpercentile(best, 90):.0f}, share > $5 {np.mean(best > 5):.3f}; "
          f"per choice mean adv hold {np.nanmean(adv[:, 0]):+.1f} toward {np.nanmean(adv[:, 1]):+.1f} away {np.nanmean(adv[:, 2]):+.1f}")
    print(f"argmax shares follow/hold/toward/away: {np.bincount(np.nanargmax(np.nan_to_num(vals, nan=-1e9), 1), minlength=4) / len(vals)}")


if __name__ == "__main__":
    main()
