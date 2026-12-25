"""Held-out evaluation, paired: on each held-out game (seed, table, seat
rotated) the network plays the seat, and the Adaptive Champion plays the same
seat of the same game (the baseline's games are cached: they never change).

    python tools/neural_full/evaluate.py --net tools/neural_full/ckpt/bc1.npz --games 300 [--temperature 0]
    python tools/neural_full/evaluate.py --entrant p:adaptive ...   (any entrant instead of a net)

Writes tools/league_results/neural_full_eval_<name>.json."""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402

_NETS: dict = {}
BASELINE_CACHE = os.path.join(C.RESULTS, "neural_full_baseline_cache.json")


def tasks_for(cfg, games: int, first: int | None = None):
    tables = cfg["eval"]["tables"]
    first = cfg["eval"]["first_seed"] if first is None else first
    out = []
    for i in range(games):
        table = list(tables[i % len(tables)])
        n = int(cfg["eval"].get("players", 4))         # (5-8 seats: the table padded from eval.extra)
        extra = cfg["eval"].get("extra", ["p:adaptive", "cunning", "p:champion", "p:contender"])
        table = table + [extra[k % len(extra)] if table != ["original"] * 3 else "original" for k in range(n - 4)]
        seat = (i // len(tables)) % n
        diffs = cfg["eval"].get("difficulties") or [cfg["run"]["difficulty"]]    # (a mix: by turns)
        d = diffs[(i // (len(tables) * 4)) % len(diffs)]
        out.append((first + i, tuple(table), seat, d + "+mods" if cfg["eval"].get("mods") else d))
    return out


def play(task):
    (seed, table, seat, difficulty), who, temperature = task
    from mule_game.sim.game import play_game
    from mods.ai_personalities.strategies import neural_full as NF
    if isinstance(who, str) and who.endswith(".npz"):
        net = _NETS.get(who)
        if net is None or getattr(net, "_mtime", None) != os.path.getmtime(who):
            net = _NETS[who] = NF.NumpyNet(who)
            net._mtime = os.path.getmtime(who)
        me = NF.NeuralFullStrategy(net, seed=seed * 4 + seat + 999, temperature=temperature, teacher_id="adaptive")
        if os.environ.get("NEAR_HEADS"):
            me.near_heads = tuple(os.environ["NEAR_HEADS"].split(","))
        if os.environ.get("DEV_TEACHER"):           # (an experiment: development by the adaptive champion)
            from mods.ai_personalities.strategies.strategy import GenomeStrategy
            tch = GenomeStrategy(C.teacher_genes(os.environ["DEV_TEACHER"]), seed=seed * 4 + seat)
            me.mule_move = tch.mule_move
        me.executor = C.CFG["run"].get("executor", "genome")
        if os.environ.get("EXECUTOR"):
            me.executor = os.environ["EXECUTOR"]
        if os.environ.get("MARKET_TEACHER"):        # (an experiment: goods auctions by the cunning computer)
            _cunning_market(me, os.environ["MARKET_TEACHER"])
        if os.environ.get("GRANT_TEACHER"):         # (an experiment: land grant by a teacher, the rest the net)
            from tools.neural_full import teachers as TT
            b, f = (float(x) for x in os.environ["GRANT_TEACHER"].split(","))
            me.land_grant_plot = lambda colony, player, from_plot: TT.block_pick(colony, player, from_plot, b, f)
    else:
        me = who
    # ("net:<path>" in a table: a fixed net, as shipped - near-tie variety off the land heads)
    ents = [C.opponent_entrant(("fixed", os.path.join(C.ROOT, x[4:]) if not os.path.isabs(x[4:]) else x[4:], x),
                               seed, q, _NETS) if x.startswith("net:") else x for q, x in enumerate(table)]
    ents.insert(seat, me)
    t0 = time.time()
    mods, settings, diff = (), None, difficulty
    if diff.endswith("+mods"):                      # (random mods on: C.draw_mods)
        diff = diff[:-5]
        mods, settings = C.draw_mods(seed)
    r = play_game(seed, diff, ents, engine=C.CFG["run"]["engine"], players=len(ents), mods=mods, settings=settings)
    return (seed, table, seat, difficulty), C.outcome(r, seat), time.time() - t0


def _cunning_market(me, level):
    """The net's player with the cunning computer's goods trading (plan and
    moves); the net keeps its memory of the trades as usual."""
    from mods.smart_ai import SmartComputer
    from mule_game.world.model import Good
    sc = SmartComputer(level=level)

    def plan_goods(auction, p):
        colony = auction.colony
        good = Good(auction.good)
        me.ensure_memory(colony)
        sc.plan_goods(auction, p)
        me.open_auction = (good, [pl.goods[good] for pl in colony.players],
                           [pl.money for pl in colony.players], colony.store.price[good], colony.round, None)

    def goods_move(auction, p):
        if me.open_auction is not None and me.open_auction[0] == auction.good:
            colony = auction.colony
            g = Good(auction.good)
            me.open_auction = me.open_auction[:5] + (([pl.goods[g] for pl in colony.players],
                                                      [pl.money for pl in colony.players]),)
        return sc.goods_move(auction, p)
    me.plan_goods, me.goods_move = plan_goods, goods_move


def init(priority, sets):
    C.worker_init(priority)
    C.CFG = C.load_config(sets)


def summarize(rows):
    n = len(rows)
    if not n:
        return {}
    def ms(xs):
        m = sum(xs) / len(xs)
        sd = math.sqrt(sum((x - m) ** 2 for x in xs) / max(1, len(xs) - 1))
        return round(m, 4), round(sd / math.sqrt(len(xs)), 4)
    return {"n": n, "win": ms([r["win"] for r in rows]), "margin": ms([r["margin"] for r in rows]),
            "score": ms([r["score"] for r in rows]), "rank": ms([r["rank"] for r in rows])}


def run(who, games, cfg, sets=(), temperature=0.0, workers=3, first=None, pool=None):
    """Results of ``who`` and of the adaptive baseline on the held-out games, paired."""
    tasks = tasks_for(cfg, games, first)
    cache = {}
    if os.path.exists(BASELINE_CACHE):
        with open(BASELINE_CACHE) as f:
            cache = json.load(f)
    key = lambda t: f"{t[3]}|{t[0]}|{','.join(t[1])}|{t[2]}"          # noqa: E731
    todo = [(t, who, temperature) for t in tasks]
    todo += [(t, "p:adaptive", 0.0) for t in tasks if key(t) not in cache]
    own = pool is None
    if own:
        pool = (mp.get_context(cfg["run"]["mp_start"]) if cfg["run"].get("mp_start") else mp).Pool(workers, initializer=init, initargs=(cfg["run"]["priority"], list(sets)),
                       maxtasksperchild=cfg["run"].get("max_tasks") or None)
    mine = {}
    secs = []
    try:
        for (t, out, sec), (_, w, _) in zip(pool.imap(play, todo, chunksize=2), todo):
            if w == who:
                mine[t] = out
                secs.append(sec)
            else:
                cache[key(t)] = out
    finally:
        if own:
            pool.close()
            pool.join()
    with open(BASELINE_CACHE, "w") as f:
        json.dump(cache, f)
    rows, base, diffs = [], [], {"win": [], "margin": [], "rank": []}
    by_table: dict = {}
    by_diff: dict = {}
    for t in tasks:
        a, b = mine[t], cache[key(t)]
        rows.append(a)
        base.append(b)
        for k in diffs:
            diffs[k].append(a[k] - b[k])
        by_table.setdefault(",".join(t[1]), ([], []))
        by_table[",".join(t[1])][0].append(a)
        by_table[",".join(t[1])][1].append(b)
        by_diff.setdefault(t[3], ([], []))
        by_diff[t[3]][0].append(a)
        by_diff[t[3]][1].append(b)
        if t[1] == ("original", "original", "original"):
            by_diff.setdefault(t[3] + "|originals", ([], []))
            by_diff[t[3] + "|originals"][0].append(a)
            by_diff[t[3] + "|originals"][1].append(b)
    res = {"who": who, "games": games, "temperature": temperature, "sec_per_game": round(sum(secs) / len(secs), 2),
           "net": summarize(rows), "adaptive": summarize(base),
           "paired_diff": {k: summarize([{"win": x, "margin": x, "score": x, "rank": x} for x in v])["win"]
                           for k, v in diffs.items()},
           "by_table": {k: {"net": summarize(v[0]), "adaptive": summarize(v[1])} for k, v in by_table.items()},
           "by_difficulty": {k: {"net": summarize(v[0]), "adaptive": summarize(v[1])} for k, v in by_diff.items()},
           "per_game": [[t[0], ",".join(t[1]), t[2], mine[t]["win"], mine[t]["margin"], mine[t]["rank"], t[3], mine[t].get("rel"), mine[t].get("score")]
                        for t in tasks]}
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--net", default=None)
    ap.add_argument("--entrant", default=None)
    ap.add_argument("--games", type=int, default=None)
    ap.add_argument("--temperature", type=float, default=None, help="< 0: near-tie draws within -T logits")
    ap.add_argument("--name", default=None)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--hard", action="store_true", help="the strong-net tables (eval.hard_tables)")
    ap.add_argument("--originals", action="store_true", help="only the original computers' table")
    ap.add_argument("--players", type=int, default=4, help="seats a game (4-8, the original map)")
    ap.add_argument("--mix", action="store_true", help="difficulties by turns: beginner, standard, tournament")
    ap.add_argument("--mods", action="store_true", help="random mods on in every game (C.draw_mods)")
    ap.add_argument("--vs", default=None, help="head to head: the table is 3x this net (net:<path>), par 25%%")
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    cfg = C.CFG = C.load_config(a.set)
    if a.hard:
        cfg["eval"]["tables"] = cfg["eval"]["hard_tables"]
    if a.originals:
        cfg["eval"]["tables"] = [["original", "original", "original"]]
    if a.vs:
        cfg["eval"]["tables"] = [["net:" + a.vs] * 3]
    cfg["eval"]["players"] = a.players
    cfg["eval"]["mods"] = a.mods
    if a.mix:
        cfg["eval"]["difficulties"] = ["beginner", "standard", "tournament"]
    who = a.net or a.entrant
    temp = cfg["eval"]["temperature"] if a.temperature is None else a.temperature
    res = run(who, a.games or cfg["eval"]["games"], cfg, a.set, temp, a.workers or cfg["run"]["workers"])
    name = a.name or os.path.splitext(os.path.basename(who))[0].replace(":", "_")
    with open(os.path.join(C.RESULTS, f"neural_full_eval_{name}.json"), "w") as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: res[k] for k in ("who", "games", "temperature", "sec_per_game", "net", "adaptive",
                                          "paired_diff")}, indent=1))
    for k, v in res["by_table"].items():
        print(f"  {k:40s} net win {v['net']['win'][0]:.3f} margin {v['net']['margin'][0]:8.0f} | "
              f"adaptive win {v['adaptive']['win'][0]:.3f} margin {v['adaptive']['margin'][0]:8.0f}")


if __name__ == "__main__":
    main()
