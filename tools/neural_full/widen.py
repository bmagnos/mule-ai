"""Widen a net to a newer inputs version (new inputs and heads start so that it
plays exactly as before) and check it: the same games, move for move.

    python tools/neural_full/widen.py --init mods/ai_personalities/personalities/neural_full.npz --fv 7 --out v8w7 [--check 24]

Writes <ckpt_dir>/<out>.pt and .npz. ``--check N``: N games (mixed difficulties,
the evaluation tables) played by the old and the widened net in the same seat;
every game's scores must be equal ("maxdiff 0"), and the board head's numpy
forward must equal torch's.
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402

import numpy as np                                                          # noqa: E402


def play(task):
    seed, table, seat, diff, path = task
    from mule_game.sim.game import play_game
    from mods.ai_personalities.strategies import neural_full as NF
    me = NF.NeuralFullStrategy(NF.NumpyNet(path), seed=seed * 4 + seat + 999, temperature=-0.3, teacher_id="adaptive")
    me.near_heads = ("assay", "role", "units", "store", "res", "mode")      # (as shipped)
    ents = list(table)
    ents.insert(seat, me)
    r = play_game(seed, diff, ents, engine=C.CFG["run"]["engine"], players=len(ents))
    return list(r.scores)


def init(priority, sets):
    C.worker_init(priority)
    C.CFG = C.load_config(sets)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", required=True)
    ap.add_argument("--fv", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--check", type=int, default=24)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--first-seed", type=int, default=9_700_000)
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    cfg = C.CFG = C.load_config(a.set)
    import torch
    from tools.neural_full import model as Mo
    from tools.neural_full import evaluate as E
    from mods.ai_personalities.strategies import neural_full as NF
    net = Mo.widen(Mo.load(a.init), a.fv)
    ck = C.path(cfg, "ckpt_dir")
    out = os.path.join(ck, a.out)
    Mo.save(net, out + ".pt", {"widened_from": a.init, "fv": a.fv})
    Mo.export_npz(net, out + ".npz")
    print("wrote", out + ".npz", "meta", net.meta(), flush=True)
    if net.board:                               # (the board head: numpy == torch)
        nn_ = NF.NumpyNet(out + ".npz")
        x = np.random.default_rng(0).normal(size=(16, NF.BF)).astype(np.float32)
        with torch.no_grad():
            tl, tv = net.board_forward(torch.from_numpy(x))
        worst = 0.0
        for i in range(len(x)):
            lg, v = nn_.board_forward(x[i])
            worst = max(worst, float(np.abs(lg - tl[i].numpy()).max()), abs(v - float(tv[i])))
        print("board head numpy vs torch max diff", worst, flush=True)
    if getattr(net, "land", False):             # (the land head: numpy == torch)
        nn_ = NF.NumpyNet(out + ".npz")
        x = np.random.default_rng(1).normal(size=(16, NF.LF)).astype(np.float32)
        with torch.no_grad():
            tl, tv = net.land_forward(torch.from_numpy(x))
        worst = 0.0
        for i in range(len(x)):
            lg, v = nn_.land_forward(x[i])
            worst = max(worst, float(np.abs(lg - tl[i].numpy()).max()), abs(v - float(tv[i])))
        print("land head numpy vs torch max diff", worst, flush=True)
    if getattr(net, "decl", False):             # (the declare head: numpy == torch)
        nn_ = NF.NumpyNet(out + ".npz")
        x = np.random.default_rng(2).normal(size=(16, NF.DF)).astype(np.float32)
        with torch.no_grad():
            tl, tv = net.decl_forward(torch.from_numpy(x))
        worst = 0.0
        for i in range(len(x)):
            lg, v = nn_.decl_forward(x[i])
            worst = max(worst, float(np.abs(lg - tl[i].numpy()).max()), abs(v - float(tv[i])))
        print("declare head numpy vs torch max diff", worst, flush=True)
    if not a.check:
        return
    cfg["eval"]["difficulties"] = ["beginner", "standard", "tournament"]
    tasks = E.tasks_for(cfg, a.check, a.first_seed)
    old = a.init if os.path.isabs(a.init) else os.path.join(C.ROOT, a.init)
    with mp.Pool(a.workers, initializer=init, initargs=(cfg["run"]["priority"], a.set)) as pool:
        A = pool.map(play, [(s, t, seat, d, old) for s, t, seat, d in tasks])
        B = pool.map(play, [(s, t, seat, d, out + ".npz") for s, t, seat, d in tasks])
    diff = max(max(abs(x - y) for x, y in zip(sa, sb)) for sa, sb in zip(A, B))
    print(f"{len(A)} games: max score diff {diff} ({'identical' if diff == 0 else 'DIFFERENT'})", flush=True)
    if diff:
        sys.exit(1)


if __name__ == "__main__":
    main()
