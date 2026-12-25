"""Record games for behaviour cloning: a teacher seat (a GenomeStrategy
computer) plays through the network's action space and every decision is
kept with what the player could see (``--mode teacher``); or the network
plays and the teacher labels each state it reaches (``--mode dagger``).

    python tools/neural_full/collect.py --games 1500 --out bc0 [--mode dagger --net ckpt.npz --beta 0.5]
"""
from __future__ import annotations

import argparse
import multiprocessing as mp
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402

import numpy as np                                                          # noqa: E402

_NETS: dict = {}


def play_one(task):
    seed, teacher, table, seat, mode, net_path, temperature, tid_drop = task[:8]
    cunning_label = len(task) > 8 and task[8]
    cunning_market = len(task) > 9 and task[9]
    difficulty = task[10] if len(task) > 10 and task[10] else C.CFG["run"]["difficulty"]
    from mule_game.sim.game import play_game
    from mods.ai_personalities.strategies import neural_full as NF
    from mods.ai_personalities.strategies.strategy import GenomeStrategy
    rec: list = []
    t = GenomeStrategy(C.teacher_genes(teacher), seed=seed * 4 + seat, name=teacher)
    net = None
    if mode in ("dagger", "self") and net_path:
        net = _NETS.get(net_path) or _NETS.setdefault(net_path, NF.NumpyNet(net_path))
    s = NF.NeuralFullStrategy(net, seed=seed * 4 + seat, recorder=rec, teacher=t,
                              teacher_id=None if tid_drop else teacher, temperature=temperature,
                              genes=C.teacher_genes("adaptive"))
    if mode == "self":                  # distillation: the net plays; its own choices are the labels
        s.teacher, s.teacher_id = None, "adaptive"
        s.near_heads = ("assay", "role", "units", "store", "res", "mode")
        s.temperature = -0.3 if temperature < 0 else temperature
    s.follow = mode not in ("dagger", "self")
    s.feature_version = max(s.feature_version, C.CFG["model"].get("fv", 1))
    if cunning_label:
        s.cunning_teacher = True
    if cunning_market:
        s.cunning_market_teacher = True
        s.executor = "cunning"
    ents = [C.opponent_entrant(x, seed, q, _NETS) for q, x in enumerate(table)]
    ents.insert(seat, s)
    t0 = time.time()
    try:
        r = play_game(seed, difficulty, ents, engine=C.CFG["run"]["engine"])
    except Exception as e:                                          # noqa: BLE001
        return None, f"{seed} {table}: {e!r}"
    out = C.outcome(r, seat)
    if mode == "self":
        for x in rec:
            x["label"] = dict(x["action"])
    n = len(r.scores)
    rs = [(r.ranks[(seat + k) % n] - 1) / max(1, n - 1) if k < n else float("nan") for k in range(NF.MAXP)]
    packed = C.pack(rec, dict(out, seed=seed, seat=seat, ranks_slot=rs)) if rec else None
    return packed, (seed, teacher, [C.label_of(x) for x in table], seat, out, round(time.time() - t0, 2))


def init(priority, sets):
    C.worker_init(priority)
    C.CFG = C.load_config(sets)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", default="teacher")
    ap.add_argument("--net", default=None)
    ap.add_argument("--beta", type=float, default=0.0, help="dagger: share of games the teacher plays")
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--first-seed", type=int, default=100000)
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--shard", type=int, default=250)
    ap.add_argument("--cunning-grant", action="store_true", help="land-grant labels (and picks) from the cunning computer")
    ap.add_argument("--cunning-market", action="store_true",
                    help="goods-plan labels from the cunning computer; the plans traded with its moves")
    ap.add_argument("--difficulties", default="", help="a mix by turns, e.g. beginner,standard,tournament")
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    cfg = C.CFG = C.load_config(a.set)
    games = a.games or cfg["bc"]["games"]
    rng = random.Random(a.first_seed)
    tw = {k: v for k, v in cfg["teachers"].items() if k != "teacher_dropout"}
    opp = {k: v for k, v in cfg["opponents"].items() if k not in ("self", "pfsp", "floor")}
    if a.mode == "self" and a.net:
        opp["net:" + a.net] = 2.0                   # (and itself, as shipped)
    tasks = []
    for i in range(games):
        seed = a.first_seed + i
        teacher = C.draw_weighted(rng, tw)
        mode = a.mode
        if mode == "dagger" and rng.random() < a.beta:
            mode = "teacher"
        diffs = [x for x in a.difficulties.split(",") if x]
        tasks.append((seed, teacher, C.draw_table(rng, opp), rng.randrange(4), mode, a.net, a.temperature,
                      rng.random() < cfg["teachers"]["teacher_dropout"], a.cunning_grant, a.cunning_market,
                      diffs[i % len(diffs)] if diffs else None))
    out_dir = C.path(cfg, "data_dir")
    workers = a.workers or cfg["run"]["workers"]
    parts, n_shard, done, t0 = [], 0, 0, time.time()
    log = open(os.path.join(out_dir, a.out + ".log"), "a")
    ctx = mp.get_context(cfg["run"]["mp_start"]) if cfg["run"].get("mp_start") else mp
    with ctx.Pool(workers, initializer=init, initargs=(cfg["run"]["priority"], a.set),
                  maxtasksperchild=cfg["run"].get("max_tasks") or None) as pool:
        for packed, info in pool.imap_unordered(play_one, tasks, chunksize=2):
            done += 1
            print(info, file=log, flush=True)
            if packed is not None:
                parts.append(packed)
            if len(parts) >= a.shard or (done == len(tasks) and parts):
                data = C.concat(parts)
                np.savez(os.path.join(out_dir, f"{a.out}_{n_shard:03d}.npz"), **data)
                n_shard += 1
                parts = []
            if done % 50 == 0:
                print(f"{done}/{len(tasks)} games, {time.time() - t0:.0f} s", flush=True)
    print(f"done: {done} games in {time.time() - t0:.0f} s", flush=True)


if __name__ == "__main__":
    main()
