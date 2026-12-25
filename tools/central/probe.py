"""Where the colony's total comes from: per-round store state and the final
score's parts, for four copies of one player (a play_game spec or a .npz).

    python tools/central/probe.py --entrant mods/ai_personalities/personalities/colony.npz --games 16
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import numpy as np                                                          # noqa: E402


def play(task):
    seed, diff, spec = task
    from mule_game.sim.game import play_game
    from mule_game.world.model import Good
    from mule_game.world import store as S
    from tools.central import runner
    ents = runner.entrants(spec, seed)
    rows = []

    def obs(stage, colony, info=None):
        if stage == "production":
            st = colony.store
            rows.append({"r": colony.round, "price_set": [st.price[g] for g in Good],
                         "store_mules_dev": st.mules, "store_ore": st.stock[Good.SMITHORE]})
        if stage == "round":
            h = colony.holdings()
            st = colony.store
            rows[-1].update({
                "store_mules": st.mules, "store_stock": [st.stock[g] for g in Good],
                "mules": [sum(h.mules[g][p] for p in range(4)) for g in Good],
                "plots": sum(h.plots[p] for p in range(4)), "free": len(colony.free_plots()),
                "unmuled": sum(1 for pl in colony.all_plots() if pl.owner is not None and pl.outfit is None),
                "held": [sum(pl.goods[g] for pl in colony.players) for g in Good],
                "money": sum(pl.money for pl in colony.players),
                "total": info.colony_total,
                "money_part": sum(s.money for s in info.players),
                "land_part": sum(s.land for s in info.players),
                "goods_part": sum(s.goods for s in info.players)})
    r = play_game(seed, diff, ents, engine="c", players=4, observer=obs)
    return {"seed": seed, "diff": diff, "total": sum(r.scores), "rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--entrant", required=True)
    ap.add_argument("--games", type=int, default=16)
    ap.add_argument("--first", type=int, default=93_100_000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--diffs", default="standard,tournament")
    a = ap.parse_args(argv)
    diffs = a.diffs.split(",")
    with mp.Pool(a.workers) as pool:
        res = pool.map(play, [(a.first + i, diffs[i % len(diffs)], a.entrant) for i in range(a.games)])
    for d in diffs:
        xs = [x for x in res if x["diff"] == d]
        print(f"== {d}: total {np.mean([x['total'] for x in xs]):.0f} ({len(xs)} games)")
        nr = max(len(x["rows"]) for x in xs)
        keys = ["price_set", "store_mules_dev", "store_mules", "store_ore", "mules", "plots", "free", "unmuled",
                "held", "money", "money_part", "land_part", "goods_part", "total"]
        for i in range(nr):
            rr = [x["rows"][i] for x in xs if len(x["rows"]) > i and "total" in x["rows"][i]]
            if not rr:
                continue
            out = {"r": rr[0]["r"]}
            for k in keys:
                v = np.mean([np.asarray(x[k], float) for x in rr], 0)
                out[k] = np.round(v, 1).tolist() if np.ndim(v) else round(float(v), 1)
            print(json.dumps(out))


if __name__ == "__main__":
    main()
