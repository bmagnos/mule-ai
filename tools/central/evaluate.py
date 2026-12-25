"""Colony totals of four-seat entrants on the same games (paired), Beginner /
Standard / Tournament by turns.

    python tools/central/evaluate.py --games 60 --workers 6 \
        --entrant colony=colony --entrant dir=central:squeeze=8 [--entrant v8=v8]
Spec: see tools/central/runner.py. --seats 0,1: the spec on those seats only
(the rest: --other). Writes tools/league_results/central_eval_<tag>.json.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import numpy as np                                                          # noqa: E402

RESULTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "league_results")


def play(task):
    seed, diff, spec, seats, other, wampus = task
    from mule_game.sim.game import play_game
    from mule_game.world.model import Good
    from mule_game.sim.priority import set_priority
    from tools.central import runner
    set_priority("below")
    t0 = time.time()
    marks = [0, 0, 0]
    end = {}

    def obs(stage, colony, info=None):
        if stage == "round":
            sm = getattr(colony, "shortage_marks", set()) or set()
            marks[0] += Good.FOOD in sm
            marks[1] += Good.ENERGY in sm
            marks[2] += bool(getattr(colony, "mule_shortage", False))
            st = colony.store
            end.update(price=[st.price[g] for g in Good], store_mules=st.mules,
                       held=[sum(pl.goods[g] for pl in colony.players) for g in Good],
                       money=sum(s.money for s in info.players), land=sum(s.land for s in info.players),
                       goods=sum(s.goods for s in info.players))
    try:
        ents = runner.entrants(spec, seed, seats, other)
        r = play_game(seed, diff, ents, engine="c", players=4, observer=obs, computers_hunt_wampus=bool(wampus))
    except Exception as e:                                                  # noqa: BLE001
        import traceback
        return {"seed": seed, "diff": diff, "error": repr(e), "tb": traceback.format_exc()[-1500:]}
    land = [p for w in r.record.get("land_bought", []) for _, p in w]
    return {"seed": seed, "diff": diff, "total": int(sum(r.scores)), "scores": list(r.scores),
            "seat_total": int(sum(r.scores[q] for q in seats)), "rounds": r.rounds, "starved": bool(r.starved),
            "shortages": sum(marks), "land_paid": int(sum(land)), "sec": round(time.time() - t0, 1), **end}


def summary(xs, diffs):
    ok = [x for x in xs if "error" not in x]
    out = {"games": len(ok), "errors": len(xs) - len(ok), "total": round(float(np.mean([x["total"] for x in ok])))}
    for d in diffs:
        v = [x for x in ok if x["diff"] == d]
        if v:
            out[d[:3]] = round(float(np.mean([x["total"] for x in v])))
            out[d[:3] + "_ore$"] = round(float(np.mean([x["price"][2] for x in v])))
            out[d[:3] + "_fe$"] = [round(float(np.mean([x["price"][g] for x in v]))) for g in (0, 1)]
    for k in ("money", "land", "goods", "shortages", "land_paid", "store_mules", "sec"):
        out[k] = round(float(np.mean([x[k] for x in ok])), 1)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--entrant", action="append", required=True)
    ap.add_argument("--games", type=int, default=60)
    ap.add_argument("--first", type=int, default=94_000_000)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--diffs", default="beginner,standard,tournament")
    ap.add_argument("--seats", default="0,1,2,3")
    ap.add_argument("--other", default="colony")
    ap.add_argument("--wampus", type=int, default=0)
    ap.add_argument("--tag", default="")
    a = ap.parse_args(argv)
    diffs = a.diffs.split(",")
    seats = tuple(int(s) for s in a.seats.split(","))
    ents = [e.split("=", 1) for e in a.entrant]
    out = {}
    with mp.get_context("spawn").Pool(a.workers, maxtasksperchild=40) as pool:
        for name, spec in ents:
            tasks = [(a.first + i, diffs[i % len(diffs)], spec, seats, a.other, a.wampus) for i in range(a.games)]
            out[name] = pool.map(play, tasks, chunksize=1)
            errs = [x for x in out[name] if "error" in x]
            if errs:
                print("ERROR", errs[0]["error"], errs[0].get("tb", ""), flush=True)
            print(name, json.dumps(summary(out[name], diffs)), flush=True)
    base = ents[0][0]
    for name, _ in ents[1:]:
        by = {x["seed"]: x["total"] for x in out[name] if "error" not in x}
        d = [by[x["seed"]] - x["total"] for x in out[base] if "error" not in x and x["seed"] in by]
        if d:
            line = f"paired {name} - {base}: {np.mean(d):+.0f} +- {np.std(d) / np.sqrt(len(d)):.0f} ({len(d)} games)"
            for dd in diffs:
                dv = [by[x["seed"]] - x["total"] for x in out[base]
                      if "error" not in x and x["seed"] in by and x["diff"] == dd]
                if dv:
                    line += f" {dd[:3]} {np.mean(dv):+.0f}"
            print(line, flush=True)
    if a.tag:
        with open(os.path.join(RESULTS, f"central_eval_{a.tag}.json"), "w") as f:
            json.dump(out, f)


if __name__ == "__main__":
    main()
