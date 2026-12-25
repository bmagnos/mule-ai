"""Colony Builders at mixed tables: k colony seats (rotated) and 4-k of another
player (default the Neural Champion), on the same games as 4 of the other.
Colony total, and each kind's mean score and win share.

    python tools/neural_full/coop_mixed.py --games 600 --workers 48 [--other p:neural]
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402

import numpy as np                                                          # noqa: E402

DIFFS = ("beginner", "standard", "tournament")


def play(task):
    seed, diff, table = task
    from mule_game.sim.game import play_game
    r = play_game(seed, diff, list(table), engine="c", players=4)
    return seed, diff, list(table), list(r.scores), list(r.ranks)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=600)
    ap.add_argument("--first", type=int, default=92_000_000)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--colony", default="p:colony")
    ap.add_argument("--other", default="p:neural")
    a = ap.parse_args(argv)
    C.CFG = C.load_config([])
    tasks = []
    for k in (0, 1, 2, 3, 4):
        for i in range(a.games):
            seat = i % 4
            table = [a.other] * 4
            for j in range(k):
                table[(seat + j) % 4] = a.colony
            tasks.append((a.first + i, DIFFS[i % 3], tuple(table)))
    ctx = mp.get_context("forkserver") if hasattr(os, "fork") else mp
    with ctx.Pool(a.workers, initializer=C.worker_init) as pool:
        res = pool.map(play, tasks, chunksize=4)
    print(f"| colony seats | colony total | Beginner | Standard | Tournament | colony seat score | {a.other} seat score | colony seat wins |")
    print("|---|---|---|---|---|---|---|---|")
    for k in range(5):
        rs = res[k * a.games:(k + 1) * a.games]
        tot = [sum(s) for _, _, _, s, _ in rs]
        byd = [np.mean([sum(s) for _, d, _, s, _ in rs if d == dd]) for dd in DIFFS]
        cs = [s[q] for _, _, t, s, _ in rs for q in range(4) if t[q] == a.colony]
        os_ = [s[q] for _, _, t, s, _ in rs for q in range(4) if t[q] != a.colony]
        cw = [1.0 if rk[q] == 1 else 0.0 for _, _, t, _, rk in rs for q in range(4) if t[q] == a.colony]
        print(f"| {k} | {np.mean(tot):,.0f} | {byd[0]:,.0f} | {byd[1]:,.0f} | {byd[2]:,.0f} | "
              f"{np.mean(cs) if cs else float('nan'):,.0f} | {np.mean(os_) if os_ else float('nan'):,.0f} | "
              f"{100 * np.mean(cw) if cw else float('nan'):.0f}% |", flush=True)


if __name__ == "__main__":
    main()
