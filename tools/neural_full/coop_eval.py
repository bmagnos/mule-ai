"""The colony's outcome with four copies of one player on the same games
(seeds from --first, Beginner / Standard / Tournament by turns): colony total,
rating, shortages and the mechanics (land-auction prices, specialization).

    python tools/neural_full/coop_eval.py --games 600 --workers 8 \
        --entrant coop=tools/neural_full/ckpt/coop1.npz --entrant v8=p:neural --entrant original=original
A .npz entrant plays at temperature 0 (--near-tie t: near-tie draws on the
auction heads, as the shipped Neural Champion). Writes
tools/league_results/coop_eval_<tag>.json."""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402
from tools.neural_full import rl_coop as R                                  # noqa: E402

import numpy as np                                                          # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--entrant", action="append", required=True, help="name=spec (.npz path or play_game spec)")
    ap.add_argument("--games", type=int, default=300)
    ap.add_argument("--first", type=int, default=90_000_000)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--near-tie", type=float, default=0.0)
    ap.add_argument("--diffs", default="beginner,standard,tournament")
    ap.add_argument("--tag", default="eval")
    ap.add_argument("--conv", type=int, default=0, help="2: the nets play the land convention (a ceiling)")
    ap.add_argument("--mconv", type=int, default=0, help="2: the nets play the market rule")
    ap.add_argument("--hunt", default="", help="the wampus switch on: 'rule' (the hand rule) or a hunt head .npz")
    a = ap.parse_args(argv)
    C.CFG = C.load_config([])
    diffs = a.diffs.split(",")
    ents = [e.split("=", 1) for e in a.entrant]
    ctx = mp.get_context("forkserver") if hasattr(os, "fork") else mp
    out = {}
    with ctx.Pool(a.workers, initializer=R.init, initargs=("below", []), maxtasksperchild=50) as pool:
        for name, spec in ents:
            if spec.endswith(".npz") and not os.path.isabs(spec):
                spec = os.path.join(C.ROOT, spec)
            temp = -a.near_tie if a.near_tie else 0.0
            hp = a.hunt if a.hunt in ("", "rule") or os.path.isabs(a.hunt) else os.path.join(C.ROOT, a.hunt)
            hunt = {"on": bool(a.hunt), "path": None if hp in ("", "rule") else hp, "temp": 0.0}
            tasks = [(a.first + i, diffs[i % len(diffs)], spec, temp, False, 0, a.conv, a.mconv,
                      ((2, 150), (3, 90)), hunt) for i in range(a.games)]
            sts = [st for _, st in pool.map(R.play_colony, tasks, chunksize=2)]   # ("pers:<id>": the game's loader)
            out[name] = sts
            print(name, json.dumps(R.summarize(sts)), flush=True)
    names = [n for n, _ in ents]
    print("\n| player | " + " | ".join(["colony total", "beginner", "standard", "tournament", "rating 5+ (12 rd)",
                                         "land paid/auction", "auctions", "M.U.L.E. on main good", "shortage marks/game",
                                         "starved"]) + " |")
    for n in names:
        s = R.summarize(out[n])
        ok = [x for x in out[n] if "error" not in x]
        rated = [x for x in ok if x["rounds"] == 12]
        succ = np.mean([x["rating"] >= 5 for x in rated]) if rated else float("nan")
        sh = np.mean([x["short_food"] + x["short_energy"] + x["short_mules"] for x in ok])
        print(f"| {n} | {s['total']:.0f} | {s.get('total_beg', 0)} | {s.get('total_sta', 0)} | {s.get('total_tou', 0)} | "
              f"{100 * succ:.0f}% | {s['land_price']:.0f} | {s['land_auctions']:.2f} | {s['spec_share']:.2f} | {sh:.2f} | "
              f"{s['starved']:.3f} |")
    base = names[0]
    for n in names[1:]:                                 # paired: same seeds
        by = {x["seed"]: x["total"] for x in out[n] if "error" not in x}
        d = [x["total"] - by[x["seed"]] for x in out[base] if "error" not in x and x["seed"] in by]
        if d:
            print(f"paired {base} - {n}: {np.mean(d):+.0f} +- {np.std(d) / np.sqrt(len(d)):.0f} ({len(d)} games)")
    with open(os.path.join(C.RESULTS, f"coop_eval_{a.tag}.json"), "w") as f:
        json.dump(out, f)


if __name__ == "__main__":
    main()
