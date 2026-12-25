"""How well the neural player picks its land.

* Cluster stats at the last production (as the clustering study measured):
  adj% = own plots with an own neighbour, bonus% = working plots with an own
  neighbour on the same good; the net's seat vs the Adaptive Champion in the
  same seat of the same games.
* Land-grant regret, by replay: the games are deterministic (the net plays its
  best choice), so the game is played again with one grant pick changed - to
  each of the net's top-k plots and the adaptive's and the cunning
  computer's picks in that state - and the final margin over the best rival
  of each is compared. Regret of a pick = best candidate's margin - the
  pick's (one realised future each: noisy per pick, fair on average).

    python tools/neural_full/diagnose_land.py --net tools/neural_full/ckpt/small1.npz --games 16 --workers 2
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

import numpy as np                                                          # noqa: E402

TABLES = (("original", "original", "original"), ("p:adaptive", "cunning", "p:contender"),
          ("cunning", "cunning:ruthless", "p:powerlord"), ("p:adaptive", "p:champion", "original"))
_NETS: dict = {}


def cluster_stats(colony, p):
    plots = [pl for pl in colony.players[p].plots if not pl.is_town]
    prod = [pl for pl in plots if pl.outfit is not None]
    bonus = sum(1 for pl in prod if any(nb.outfit is pl.outfit and nb.owner is not None and nb.owner.number == p
                                        for nb in colony.neighbours(pl)))
    adj = sum(1 for pl in plots if any(nb.owner is not None and nb.owner.number == p
                                       for nb in colony.neighbours(pl)))
    return {"plots": len(plots), "prod": len(prod), "bonus": bonus, "adj": adj}


def make_net_strategy(net_path, seed, forced=None, log=None):
    from mods.ai_personalities.strategies import neural_full as NF
    from mods.ai_personalities.strategies.strategy import GenomeStrategy
    from mods.smart_ai import development as SD
    net = _NETS.get(net_path) or _NETS.setdefault(net_path, NF.NumpyNet(net_path))
    teacher = GenomeStrategy(C.teacher_genes("adaptive"), seed=seed)

    class Probe(NF.NeuralFullStrategy):
        calls = 0

        def land_grant_plot(self, colony, player, from_plot):
            i = self.calls
            self.calls += 1
            mask = NF.grant_mask(colony, from_plot)
            if not mask.any():
                return None
            if forced is not None and i in forced and mask[forced[i]]:
                self._observe(colony, player, "grant")          # (keep the memory as in the original line)
                return colony.all_plots()[forced[i]]
            if log is not None:
                obs = self._observe(colony, player, "grant")
                logits = self._forward(obs)[0][:, 0].copy()
                logits[~mask] = -1e9
                top = [int(j) for j in np.argsort(-logits)[:3] if mask[j]]
                a = teacher.land_grant_plot(colony, player, from_plot)
                c = SD.pick_land(colony, player, from_plot)
                log.append({"call": i, "round": colony.round, "net": top[0], "top": top,
                            "adaptive": a.index if a is not None and mask[a.index] else None,
                            "cunning": c.index if c is not None and mask[c.index] else None})
                return colony.all_plots()[top[0]]
            return super().land_grant_plot(colony, player, from_plot)

    return Probe(net, seed=seed, teacher_id="adaptive")


def play(seed, table, seat, who, forced=None, log=None, stats=None):
    from mule_game.sim.game import play_game
    me = make_net_strategy(who, seed * 4 + seat, forced, log) if who.endswith(".npz") else who
    ents = list(table)
    ents.insert(seat, me)

    def obs(stage, colony, info=None):
        if stage == "production" and stats is not None and colony.round == colony.last_round:
            stats.update(cluster_stats(colony, seat))
    r = play_game(seed, "tournament", ents, engine="c", observer=obs)
    return C.outcome(r, seat)


def one_game(task):
    seed, table, seat, net_path, k = task
    log, st_net, st_ad = [], {}, {}
    base = play(seed, table, seat, net_path, log=log, stats=st_net)
    ad = play(seed, table, seat, "p:adaptive", stats=st_ad)
    picks = []
    for d in log:
        cands = set(d["top"][:k])
        for key in ("adaptive", "cunning"):
            if d[key] is not None:
                cands.add(d[key])
        res = {}
        for c in cands:
            if c == d["net"]:
                res[c] = base["margin"]
            else:
                res[c] = play(seed, table, seat, net_path, forced={d["call"]: c})["margin"]
        best = max(res.values())
        picks.append(dict(d, margins={str(c): m for c, m in res.items()}, regret=best - res[d["net"]],
                          regret_adaptive=(best - res[d["adaptive"]]) if d["adaptive"] is not None else None,
                          regret_cunning=(best - res[d["cunning"]]) if d["cunning"] is not None else None))
    return {"seed": seed, "table": table, "seat": seat, "net": base, "adaptive": ad, "stats_net": st_net,
            "stats_adaptive": st_ad, "picks": picks}


def init():
    C.worker_init("below")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--net", required=True)
    ap.add_argument("--games", type=int, default=16)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--k", type=int, default=2)
    ap.add_argument("--first-seed", type=int, default=720000)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    tasks = [(a.first_seed + i, TABLES[i % len(TABLES)], (i // len(TABLES)) % 4, a.net, a.k) for i in range(a.games)]
    t0 = time.time()
    rows = []
    with mp.Pool(a.workers, initializer=init) as pool:
        for r in pool.imap_unordered(one_game, tasks):
            rows.append(r)
            print(f"{len(rows)}/{len(tasks)} {time.time() - t0:.0f}s", flush=True)
    picks = [p for r in rows for p in r["picks"]]

    def mean(xs):
        xs = [x for x in xs if x is not None]
        return (round(float(np.mean(xs)), 1), round(float(np.std(xs) / max(1, np.sqrt(len(xs)))), 1), len(xs))

    def ratio(rows, key, num, den):
        n = sum(r[key].get(num, 0) for r in rows)
        d = sum(r[key].get(den, 0) for r in rows)
        return round(n / max(1, d), 3)
    summary = {
        "net": a.net, "games": len(rows), "grant_decisions": len(picks),
        "agree_adaptive": round(float(np.mean([p["net"] == p["adaptive"] for p in picks if p["adaptive"] is not None])), 3),
        "agree_cunning": round(float(np.mean([p["net"] == p["cunning"] for p in picks if p["cunning"] is not None])), 3),
        "regret_net": mean([p["regret"] for p in picks]),
        "regret_adaptive_pick": mean([p["regret_adaptive"] for p in picks]),
        "regret_cunning_pick": mean([p["regret_cunning"] for p in picks]),
        "net_bonus%": ratio(rows, "stats_net", "bonus", "prod"), "net_adj%": ratio(rows, "stats_net", "adj", "plots"),
        "adaptive_bonus%": ratio(rows, "stats_adaptive", "bonus", "prod"),
        "adaptive_adj%": ratio(rows, "stats_adaptive", "adj", "plots"),
        "net_plots": round(float(np.mean([r["stats_net"].get("plots", 0) for r in rows])), 2),
        "adaptive_plots": round(float(np.mean([r["stats_adaptive"].get("plots", 0) for r in rows])), 2),
        "net_margin": mean([r["net"]["margin"] for r in rows]),
        "adaptive_margin": mean([r["adaptive"]["margin"] for r in rows]),
    }
    print(json.dumps(summary, indent=1))
    out = a.out or os.path.join(C.RESULTS, "neural_full_land_" + os.path.splitext(os.path.basename(a.net))[0] + ".json")
    with open(out, "w") as f:
        json.dump({"summary": summary, "games": rows}, f, indent=1)


if __name__ == "__main__":
    main()
