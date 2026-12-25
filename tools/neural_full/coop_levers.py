"""Hand-coded colony-wide rules on top of four copies of a net (the lever
tests: which cooperative rule moves the colony total most). Every variant
plays the land convention (only the lowest-scoring player bids) unless
named "noconv"; the market rules change only what each player offers the
store (Plan.store_units) and, for "hold" rules, keep its goods.

    python tools/neural_full/coop_levers.py --net <npz> --games 300 --workers 48 --variants base,nostore,...
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402
from tools.neural_full import rl_coop as R                                  # noqa: E402

import numpy as np                                                          # noqa: E402

FOOD, ENERGY, SMITHORE, CRYSTITE = 0, 1, 2, 3


def lever_class(variant: str):
    from mods.ai_personalities.strategies import neural_full as NF
    base = R.coop_strategy_class()

    class Lever(base):
        hunts_wampus = "wampus" in variant

        def hunt_wampus(self, colony, player, view):
            """(lever) wait where the wampus shows or was last seen; one catch a turn, then the pub."""
            if view.catches >= 1:
                return None
            lim = 0 if "wampus0" in variant else 20
            if view.time_left < lim:
                return None
            return view.seen or view.last_seen or view.at or view.mountains[(player.number * 3) % len(view.mountains)]
        def _plan(self, auction, p):
            plan = super()._plan(auction, p)
            g = int(auction.good)
            col = auction.colony
            rnd = col.round
            last = col.is_last_round
            price = col.store.price[g]
            mine = auction._goods(p)
            if "foodmax" in variant and g == FOOD:      # (buy up to the food need: a full development turn)
                need = int(auction.need[p])
                if mine < need:
                    from mods.ai_personalities.strategies.strategy import Plan
                    res = price + 10 if "foodmaxc" in variant else max(2 * price, price + 40)
                    return Plan(False, need - mine, reservation=res, mode="trade")
                if plan.sell:
                    plan.units = min(plan.units, max(0, mine - need))
            if not plan.sell:
                return plan
            for v in variant.split("+"):
                if v.startswith("foodmax"):
                    continue
                if v.startswith("wampus"):
                    continue
                plan = self._rule(v, plan, auction, p, g, col, rnd, last, price, mine)
            return plan

        def _rule(self, v, plan, auction, p, g, col, rnd, last, price, mine):
            keep = None                                 # (store units allowed)
            if v == "nostore":
                keep = 0
            elif v == "nostore_xcry":
                keep = 0 if g != CRYSTITE else None
            elif v == "nostore_spoil":
                keep = max(0, mine - 50) if g in (SMITHORE, CRYSTITE) else 0
            elif v == "peak":
                if g == SMITHORE:
                    keep = None if price >= 150 else max(0, mine - 50)
                elif g == CRYSTITE:
                    keep = None if price >= 120 else max(0, mine - 50)
                else:
                    keep = 0
            elif v in ("orehold", "orehold8"):          # sell smithore to the store until the late game, then hold it
                late = rnd >= (8 if v == "orehold8" else 10)
                if g == SMITHORE and late:
                    keep = max(0, mine - 50)
                elif g == CRYSTITE:
                    keep = None if price >= 110 or last else max(0, mine - 50)
            elif v[:3] in ("ore", "cry") and v[3:].isdigit():   # (ore150: smithore to the store only at $150+)
                gg = SMITHORE if v[:3] == "ore" else CRYSTITE
                if g == gg:
                    keep = None if price >= int(v[3:]) or last else max(0, mine - 50)
            elif v == "fe_nostore":                      # food and energy never to the store
                keep = 0 if g in (FOOD, ENERGY) else None
            if keep is not None:
                plan.store_units = min(plan.store_units, keep)
                if plan.store_units == 0:           # (and never down to the store's bid line: no store sale at all)
                    from mods.ai_personalities.strategies.strategy import store_lines
                    bid, _ = store_lines(auction)
                    plan.reservation = max(plan.reservation, bid + 2 * auction.price_step)
            return plan
    return Lever


def play(task):
    seed, diff, net_path, variant = task
    from mule_game.sim.game import play_game
    from mods.ai_personalities.strategies import neural_full as NF
    net = R._net(net_path)
    cls = lever_class(variant) if variant != "v8" else NF.NeuralFullStrategy
    ents = []
    for q in range(4):
        s = cls(net, seed=seed * 4 + q, temperature=0.0, teacher_id="adaptive")
        if variant not in ("v8", "noconv"):
            s.conv = 2
        ents.append(s)
    marks = [0, 0, 0]
    per_round = []

    def obs(stage, colony, info=None):
        from mule_game.world.model import Good
        if stage == "round":
            sm = getattr(colony, "shortage_marks", set()) or set()
            marks[0] += Good.FOOD in sm
            marks[1] += Good.ENERGY in sm
            marks[2] += bool(getattr(colony, "mule_shortage", False))
            h = colony.holdings()
            st = colony.store
            per_round.append({
                "round": colony.round, "total": info.colony_total if info is not None else 0,
                "plots": sum(h.plots[p] for p in range(4)),
                "mules": [sum(h.mules[g][p] for p in range(4)) for g in Good],
                "store_mules": st.mules, "store_stock": [st.stock[g] for g in Good],
                "price": [st.price[g] for g in Good],
                "held": [sum(pl.goods[g] for pl in colony.players) for g in Good],
                "money": sum(pl.money for pl in colony.players),
                "money_part": sum(s.money for s in info.players) if info is not None else 0,
                "land_part": sum(s.land for s in info.players) if info is not None else 0,
                "goods_part": sum(s.goods for s in info.players) if info is not None else 0})
    t0 = time.time()
    try:
        r = play_game(seed, diff, ents, engine="c", players=4, observer=obs,
                      computers_hunt_wampus="wampus" in variant)
    except Exception as e:                                          # noqa: BLE001
        return {"error": repr(e), "seed": seed}
    st = R.colony_stats(r, marks)
    st.update(seed=seed, diff=diff, per_round=per_round, sec=round(time.time() - t0, 2))
    return st


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--net", default="tools/neural_full/ckpt/v8cand_c_memlate.npz")
    ap.add_argument("--games", type=int, default=300)
    ap.add_argument("--first", type=int, default=91_000_000)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--variants", default="v8,base,nostore,nostore_xcry,nostore_spoil,peak,orehold,orehold8,fe_nostore")
    ap.add_argument("--diffs", default="standard,tournament")
    ap.add_argument("--tag", default="levers")
    a = ap.parse_args(argv)
    C.CFG = C.load_config([])
    net = a.net if os.path.isabs(a.net) else os.path.join(C.ROOT, a.net)
    diffs = a.diffs.split(",")
    ctx = mp.get_context("forkserver") if hasattr(os, "fork") else mp
    out = {}
    with ctx.Pool(a.workers, initializer=R.init, initargs=("below", []), maxtasksperchild=50) as pool:
        for v in a.variants.split(","):
            res = pool.map(play, [(a.first + i, diffs[i % len(diffs)], net, v) for i in range(a.games)], chunksize=1)
            ok = [x for x in res if "error" not in x]
            out[v] = ok
            line = {"variant": v, "games": len(ok), "errors": len(res) - len(ok)}
            for d in diffs:
                xs = [x for x in ok if x["diff"] == d]
                if not xs:
                    continue
                fin = [x["per_round"][-1] for x in xs]
                line[d] = {"total": round(np.mean([x["total"] for x in xs])),
                           "max": max(x["total"] for x in xs),
                           "money": round(np.mean([f["money_part"] for f in fin])),
                           "land": round(np.mean([f["land_part"] for f in fin])),
                           "goods": round(np.mean([f["goods_part"] for f in fin])),
                           "end_price": [round(float(np.mean([f["price"][g] for f in fin]))) for g in range(4)],
                           "end_held": [round(float(np.mean([f["held"][g] for f in fin]))) for g in range(4)],
                           "end_mules": [round(float(np.mean([f["mules"][g] for f in fin])), 1) for g in range(4)],
                           "plots": round(float(np.mean([f["plots"] for f in fin])), 1),
                           "store_mules_mean": round(float(np.mean([np.mean([r["store_mules"] for r in x["per_round"]]) for x in xs])), 1),
                           "shortages": round(float(np.mean([x["short_food"] + x["short_energy"] + x["short_mules"] for x in xs])), 2),
                           "land_paid": round(float(np.mean([x["land_paid"] for x in xs])))}
            print(json.dumps(line), flush=True)
    with open(os.path.join(C.RESULTS, f"coop_levers_{a.tag}.json"), "w") as f:
        json.dump(out, f)


if __name__ == "__main__":
    main()
