"""Checks that the fast simulation (mule_game/sim) plays exactly the same games
as the core's auctions: every game is played twice on the same seed - with the
core's GoodsAuction / LandAuction (``fast=False``) and with the fast ones - and
the colony is compared after every step of every round (the land grant, the
land auctions, each development turn, production, each goods auction, the
round's end): every player's money, goods, species, plots (owner, M.U.L.E.,
production, crystite known), the store (stock, prices, M.U.L.E.s), the land
price, the food need, the random generator's whole state and how many bytes
it has drawn, each auction's units traded and price sum, each turn's time left
and what the computer did (M.U.L.E.s installed and where, assays, buildings,
pub winnings or time up), the round's event and the scores.

    python tools/check_fastsim.py [--games 200] [--first 0] [--workers 2]
                                  [--entrants original,cunning,p:champion,...] [--engine c]

``--engine c`` plays each game a third time with the C engine
(mule_game/sim/c_engine, built by tools/build_c_engine.ps1) and compares it
with the core's too.

Game n: difficulty n mod 3, a table drawn from the entrants (seeded by n),
seed 5000 + n. Prints the first difference of a game that differs, and the
time of both paths.
"""
from __future__ import annotations

import argparse
import os
import random
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mule_game.sim import play_game                       # noqa: E402
from mule_game.world import ai                            # noqa: E402
from mule_game.world.model import Good                    # noqa: E402

DIFFICULTIES = ("beginner", "standard", "tournament")
DEFAULT_ENTRANTS = "original,cunning,cunning:ruthless,p:champion,p:shark,p:gambler,p:trader,p:erratic,p:broker"


def snapshot(stage, colony, info) -> tuple:
    """Everything about the colony an outcome depends on."""
    players = tuple((p.money, tuple(p.goods[g] for g in Good), p.species.name) for p in colony.players)
    plots = tuple((pl.owner.number if pl.owner else -1, int(pl.outfit) if pl.outfit is not None else -1,
                   pl.production, pl.crystite_survey, bool(pl.crystite_guess), getattr(pl, "building", None))
                  for pl in colony.all_plots())
    st = colony.store
    store = (tuple(st.stock[g] for g in Good), tuple(st.price[g] for g in Good), st.mules, st.mule_price,
             st.land_price, tuple(sorted((int(g), v) for g, v in st.outfit_price.items())))
    rng = colony.rng
    extra = info
    if stage == "turn":
        number, time_left, steps = info
        extra = (number, time_left, tuple(_step(s) for s in steps))
    elif stage == "round":
        extra = tuple(s.total for s in info.players)
    elif stage == "production":
        extra = None if info is None else str(info)
    elif stage == "auction":
        extra = (int(info[0]), info[1], info[2])
    return (stage, colony.round, players, plots, store, colony.food_need, tuple(colony.turn_order),
            rng.first, rng.second, tuple(rng.table), rng.draws, extra)


def _step(s):
    if isinstance(s, ai.Gamble):
        return ("gamble", s.winnings)
    if isinstance(s, ai.TimeUp):
        return ("time_up",)
    fields = []
    for k, v in sorted(vars(s).items()):
        fields.append((k, v.index if hasattr(v, "index") else (int(v) if hasattr(v, "value") and isinstance(v.value, int) else v)))
    return (type(s).__name__, tuple(fields))


def table_for(n: int, entrants: list[str]) -> list[str]:
    rng = random.Random(n)
    return [rng.choice(entrants) for _ in range(4)]


def _first_difference(s0, f0, s1, f1):
    if f0 == f1 and s0 == s1:
        return None
    for i, (a, b) in enumerate(zip(s0, s1)):
        if a != b:
            names = ("stage", "round", "players", "plots", "store", "food_need", "order",
                     "rng.first", "rng.second", "rng.table", "rng.draws", "info")
            fields = [f"{names[k]}: {a[k]!r} != {b[k]!r}" for k in range(len(a)) if a[k] != b[k]]
            return f"step {i} ({a[0]}, round {a[1]}): " + "; ".join(f[:300] for f in fields)
    return f"final results differ ({len(s0)} vs {len(s1)} steps): {str(f0)[:300]} / {str(f1)[:300]}"


def one(task):
    """Game n played with the core's auctions, the Python fast path and (engine
    "c") the C engine; each compared with the core's step by step."""
    n, entrants, engine, py_strategies, skip_core = task
    difficulty = DIFFICULTIES[n % 3]
    table = table_for(n, entrants)
    seed = 5000 + n
    if py_strategies:
        # the C engine with the strategies in Python (the reference) and in C
        ways = [(True, "c-python-strategies"), (True, "c")]
    else:
        ways = ([] if skip_core else [(False, "python")]) + [(True, "python")] + \
            ([(True, "c")] if engine == "c" else [])
    out = []
    for fast, eng in ways:
        snaps = []
        t = time.process_time()
        try:
            if eng == "c-python-strategies":
                from mule_game.sim import c_engine
                c_engine.strategies_in_c(False)
            res = play_game(seed, difficulty, table, fast=fast, engine="c" if eng.startswith("c") else eng,
                            observer=lambda st, c, i: snaps.append(snapshot(st, c, i)))
            final = (res.scores, {k: v for k, v in res.record.items() if k != "seconds"})
        except Exception as exc:                  # noqa: BLE001
            import traceback
            final = ("error", repr(exc), traceback.format_exc()[-800:])
        finally:
            if eng == "c-python-strategies":
                c_engine.strategies_in_c(True)
        out.append((snaps, final, time.process_time() - t))
    s0, f0, _ = out[0]
    diff = None
    names = ("C strategies",) if py_strategies else (("fast", "c engine") if not skip_core else ("c engine",))
    for k, name in enumerate(names[:len(out) - 1], start=1):
        d = _first_difference(s0, f0, out[k][0], out[k][1])
        if d:
            diff = f"{name}: {d}"
            break
    times = [o[2] for o in out]
    return n, difficulty, table, len(s0), diff, times


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--games", type=int, default=200)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--entrants", default=DEFAULT_ENTRANTS)
    ap.add_argument("--engine", choices=("python", "c"), default="python",
                    help="c: also play every game with the C engine (sim/c_engine) and compare it too")
    ap.add_argument("--py-strategies", action="store_true",
                    help="(implies --engine c) play every game with the C engine twice - the mods' strategies "
                         "in Python and in C (c_engine traders and kernels) - and compare those two")
    ap.add_argument("--skip-core", action="store_true",
                    help="compare the C engine with the Python fast path only (no core auctions: quicker)")
    args = ap.parse_args(argv)
    if args.py_strategies:
        args.engine = "c"
    if args.engine == "c":
        from mule_game.sim import c_engine
        if not c_engine.available():
            print(f"--engine c: {c_engine.unavailable_reason()}")
            return 2
    entrants = args.entrants.split(",")
    tasks = [(n, entrants, args.engine, args.py_strategies, args.skip_core) for n in range(args.first, args.first + args.games)]
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import ai_duel
    ai_duel.low_priority()
    if args.workers > 1:
        import multiprocessing as mp
        from ai_league import _worker_init
        with mp.get_context("spawn").Pool(min(args.workers, 2), initializer=_worker_init) as pool:
            results = list(pool.imap_unordered(one, tasks))
    else:
        results = [one(t) for t in tasks]
    if args.py_strategies:
        labels = ("C engine, strategies in Python", "C engine, strategies in C")
    else:
        labels = (() if args.skip_core else ("core auctions",)) + ("fast",) + \
            (("C engine",) if args.engine == "c" else ())
    k_ways = len(labels)
    bad = 0
    total = [0.0] * k_ways
    steps = 0
    by_diff = {}
    for n, difficulty, table, count, diff, times in sorted(results):
        steps += count
        d = by_diff.setdefault(difficulty, [0] + [0.0] * k_ways)
        d[0] += 1
        for k in range(k_ways):
            total[k] += times[k]
            d[k + 1] += times[k]
        if diff:
            bad += 1
            print(f"game {n} {difficulty} {','.join(table)}: DIFFERS - {diff}")
    print(f"{len(results)} games ({', '.join(labels)}), {steps} steps compared: {len(results) - bad} identical, "
          f"{bad} differ")

    def line(ts, count):
        parts = [f"{name} {t / count * 1000:6.0f} ms/game" for name, t in zip(labels, ts)]
        if len(ts) > 1 and ts[-1]:
            parts[-1] += f" ({ts[0] / ts[-1]:4.1f}x the first" + (
                f", {ts[-2] / ts[-1]:4.1f}x the previous)" if len(ts) > 2 else ")")
        return ", ".join(parts)
    for difficulty, (count, *ts) in by_diff.items():
        print(f"  {difficulty:10s} {count:4d} games: " + line(ts, count))
    print("  all: " + line(total, len(results)))
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main())
