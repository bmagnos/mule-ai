"""Tune the cunning computers' constants (mods/smart_ai) by self-play against
the original computers, and write the best set to mods/smart_ai/tuned.json
(the mod applies it when it starts).

    python tools/tune_smart_ai.py [--rounds 40] [--games 40] [--difficulty standard]
                                  [--level sharp] [--seed 1] [--from-scratch]

The search: a (1+1) evolution strategy with common random numbers. Every
candidate plays the same seeded games (``--games``, seats rotating, as
tools/ai_duel.py) as the current best, so the comparison is paired and far
less noisy than two separate win rates. A candidate moves a few of the
constants (``SPACE``: each with its range and step) from the best set; it
replaces the best set when its objective (mean score margin over the best
original player + 3000 x win rate) is higher. Every few rounds the seed set
moves on, so the result does not fit one set of games. Runs at low
priority; run one at a time.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import random
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import ai_duel                                                    # noqa: E402
from mule_game.world.model import Difficulty                       # noqa: E402

TUNED = os.path.join(ROOT, "mods", "smart_ai", "tuned.json")

# "module.CONSTANT": (low, high, kind) - every range holds the code's value
SPACE = {
    "land_auction.GENUINE_SHARE": (0.5, 1.6, float),
    "land_auction.LAND_MARGIN": (0, 200, int),
    "land_auction.RESERVE_AFTER": (-100, 200, int),
    "land_auction.OUTFIT_ALLOWANCE": (0, 200, int),
    "valuation.SHORT_FOOD_PREMIUM": (0, 300, int),
    "valuation.SHORT_ENERGY_PREMIUM": (50, 450, int),
    "valuation.SURPLUS_FOOD_KEEP": (0.2, 1.0, float),
    "valuation.SURPLUS_ENERGY_KEEP": (0.3, 1.0, float),
    "valuation.SURPLUS_FORECAST_CAP": (30, 250, int),
    "valuation.LEARNING_WEIGHT": (0.0, 3.0, float),
    "planner.SWITCH_MARGIN": (0, 300, int),
    "planner.BUY_SPREAD": (0, 60, int),
    "planner.FOOD_SAFETY": (0, 5, int),
    "planner.ENERGY_SAFETY": (0, 5, int),
    "planner.SMITHORE_NOW_WEIGHT": (0.0, 1.0, float),
    "development.WALK_PENALTY": (0, 20, int),
    "development.REOUTFIT_MARGIN": (0, 200, int),
    "development.MIN_GAIN": (0, 150, int),
    "development.KEEP_FOR_AUCTIONS": (0, 300, int),
    "goods_auction.CASH_TARGET": (0, 1500, int),
    "goods_auction.CORNER_STOCK_SLACK": (0, 12, int),
    "goods_auction.PLAYER_MARKUP": (0, 30, int),
    "goods_auction.SELL_RATIO": (0.7, 1.2, float),
    "goods_auction.SPEC_EDGE": (0, 40, int),
    "goods_auction.SPEC_BUDGET": (0.0, 1.0, float),
    "goods_auction.SMITHORE_CASH_IN": (20, 120, int),
}
WIN_WEIGHT = 6000               # objective of a game: margin over the best original + this x win


def module(name: str):
    return importlib.import_module("mods.smart_ai." + name)


def current() -> dict:
    return {key: getattr(module(key.split(".")[0]), key.split(".")[1]) for key in SPACE}


def apply(params: dict) -> None:
    for key, value in params.items():
        mod, attr = key.split(".")
        setattr(module(mod), attr, value)


def evaluate(params: dict, games: int, first: int, difficulty: Difficulty, level: str,
             sim: str = "exact") -> tuple[float, float, float]:
    """(objective, win rate, mean margin) of `params` over the seeded games
    (``sim="approx"``: with the approximate auctions, mule_game/sim/approx)."""
    saved = current()
    apply(params)
    fast = ai_duel.FAST
    exact = ("c" if ai_duel.ENGINE == "c" else True) if fast == "approx" else fast
    ai_duel.FAST = "approx" if sim == "approx" else exact
    try:
        results = ai_duel.play(games, difficulty, 1, level, [], {}, first)
    finally:
        apply(saved)
        ai_duel.FAST = fast
    wins = 0.0
    for r in results:
        top = max(r.scores)
        leaders = [p for p, s in enumerate(r.scores) if s == top]
        wins += sum(1 for p in leaders if p in r.smart) / len(leaders)
    wins /= games
    margin = statistics.mean(r.best_smart - r.best_other for r in results)
    return margin + 3000 * wins, wins, margin


def mutate(params: dict, rng: random.Random, sigma: float) -> dict:
    new = dict(params)
    for key in rng.sample(sorted(SPACE), k=rng.randint(1, 3)):
        low, high, kind = SPACE[key]
        value = new[key] + rng.gauss(0, sigma * (high - low))
        value = min(high, max(low, value))
        new[key] = round(value) if kind is int else round(value, 3)
    return new


# ---------------------------------------------------------------- paired racing (--race)
def _race_task(task):
    """One game in a worker: (params, game, difficulty, level) -> (game, win, margin)."""
    params, game, difficulty, level = task
    apply(params)
    r = ai_duel.play(1, Difficulty(difficulty), 1, level, [], {}, game)[0]
    top = max(r.scores)
    leaders = [p for p, s in enumerate(r.scores) if s == top]
    win = sum(1 for p in leaders if p in r.smart) / len(leaders)
    return game, win, r.best_smart - r.best_other


def _race_init():
    ai_duel.low_priority("idle")


def race_eval(pool, sets: list, games: list, difficulty: str, level: str) -> list:
    """Every parameter set on the same games -> per set {game: (objective, win, margin)}."""
    tasks = [(dict(ps), g, difficulty, level) for ps in sets for g in games]
    out = [dict() for _ in sets]
    for i, (g, win, m) in enumerate(pool.imap(_race_task, tasks, chunksize=1)):
        out[i // len(games)][g] = (m + WIN_WEIGHT * win, win, m)
    return out


def paired(a: dict, b: dict, i: int = 0) -> tuple[float, float]:
    d = [a[g][i] - b[g][i] for g in a if g in b]
    return statistics.mean(d), (statistics.stdev(d) / len(d) ** 0.5 if len(d) > 1 else 1e9)


def race(args) -> None:
    """(1 + lambda) with paired racing: every round the best set and
    ``--lam`` mutants play the same ``--games`` fresh games (screen); the
    mutants that lead play ``--confirm`` more fresh games with the best set,
    and one replaces it only if it leads there by ``--z`` standard errors.
    Training games from ``--first`` up (away from the reports' 0-299)."""
    import multiprocessing as mp
    rng = random.Random(args.seed)
    best = current()
    if not args.from_scratch and os.path.exists(TUNED):
        with open(TUNED) as f:
            best.update({k: v for k, v in json.load(f).get("params", {}).items() if k in SPACE})
    log = args.state
    st = {"next": args.first, "steps": [], "best": best, "rounds": 0}
    if os.path.exists(log):
        with open(log) as f:
            st = json.load(f)
        best = st["best"]
    pool = mp.get_context("spawn").Pool(args.workers, initializer=_race_init)
    deadline = time.time() + args.minutes * 60

    def fresh(n):
        games = list(range(st["next"], st["next"] + n))
        st["next"] += n
        return games
    try:
        while time.time() < deadline:
            t0 = time.time()
            sigma = rng.choice((0.05, 0.1, 0.2))
            cands = [mutate(best, rng, sigma) for _ in range(args.lam)]
            res = race_eval(pool, [best] + cands, fresh(args.games), args.difficulty, args.level)
            base = res[0]
            bw = statistics.mean(v[1] for v in base.values())
            scr = sorted(((paired(r, base)[0], n) for n, r in enumerate(res[1:])), reverse=True)
            line = f"r{st['rounds']} best win {bw * 100:.1f}% | screen " + " ".join(f"{d:+.0f}" for d, _n in scr)
            fin = [n for d, n in scr if d > 0][:args.finalists]
            if fin:
                res2 = race_eval(pool, [best] + [cands[n] for n in fin], fresh(args.confirm),
                                 args.difficulty, args.level)
                pick = None
                for r, n in zip(res2[1:], fin):
                    d, se = paired(r, res2[0])
                    dw, _ = paired(r, res2[0], 1)
                    line += f" | confirm {d:+.0f} +- {se:.0f} (win {dw * 100:+.1f}) " \
                            f"{ {k: v for k, v in cands[n].items() if v != best[k]} }"
                    if d > args.z * se and (pick is None or d > pick[0]):
                        pick = (d, n, se, dw)
                if pick is not None:
                    d, n, se, dw = pick
                    st["steps"].append({"round": st["rounds"], "from": best, "to": cands[n], "confirm": round(d),
                                        "se": round(se), "win_diff": round(dw, 4)})
                    best = cands[n]
                    line += " -> ACCEPT"
            st["best"] = best
            st["rounds"] += 1
            with open(log + ".tmp", "w") as f:
                json.dump(st, f, indent=1)
            os.replace(log + ".tmp", log)
            print(line + f" ({time.time() - t0:.0f}s)", flush=True)
    finally:
        pool.close()
        pool.join()


def test(args) -> None:
    """--test: the code's (+ tuned.json) set against --candidate's best (a race
    state file), paired on games --first.. (--games of them)."""
    import multiprocessing as mp
    base = current()
    if os.path.exists(TUNED):
        with open(TUNED) as f:
            base.update({k: v for k, v in json.load(f).get("params", {}).items() if k in SPACE})
    sets = [base]
    if args.candidate:
        with open(args.candidate) as f:
            sets.append(json.load(f)["best"])
    pool = mp.get_context("spawn").Pool(args.workers, initializer=_race_init)
    try:
        res = race_eval(pool, sets, list(range(args.first, args.first + args.games)), args.difficulty, args.level)
    finally:
        pool.close()
        pool.join()
    for name, r in zip(("current", "candidate"), res):
        w = [v[1] for v in r.values()]
        m = [v[2] for v in r.values()]
        print(f"{name}: win {statistics.mean(w) * 100:.1f}% +- {statistics.stdev(w) / len(w) ** 0.5 * 100:.1f}, "
              f"margin {statistics.mean(m):+.0f} ({len(w)} games)")
    if len(res) > 1:
        dw, sw = paired(res[1], res[0], 1)
        dm, sm = paired(res[1], res[0], 2)
        print(f"candidate - current: win {dw * 100:+.1f} +- {sw * 100:.1f} points, margin {dm:+.0f} +- {sm:.0f}")
        changed = {k: (base[k], v) for k, v in sets[1].items() if v != base.get(k)}
        print("changed:", changed)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rounds", type=int, default=40)
    ap.add_argument("--games", type=int, default=40)
    ap.add_argument("--difficulty", default="standard", choices=[d.value for d in Difficulty])
    ap.add_argument("--level", default="sharp", choices=["sharp", "ruthless"])
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--first", type=int, default=2000, help="first game number (away from the report's)")
    ap.add_argument("--from-scratch", action="store_true", help="start from the code's constants, not tuned.json")
    ap.add_argument("--race", action="store_true", help="(1 + lambda) paired racing over --workers processes")
    ap.add_argument("--test", action="store_true", help="the current set (and --candidate) on games --first..")
    ap.add_argument("--candidate", help="--test: a race state file whose best set to compare")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--lam", type=int, default=3)
    ap.add_argument("--confirm", type=int, default=200)
    ap.add_argument("--finalists", type=int, default=1)
    ap.add_argument("--z", type=float, default=1.0)
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--state", default=os.path.join(ROOT, "tools", "league_results", "tune_smart_race.json"))
    from mule_game.sim.approx import hybrid
    hybrid.add_arguments(ap)
    args = ap.parse_args(argv)
    if args.race or args.test:
        ai_duel.low_priority()
        (race if args.race else test)(args)
        return
    # --sim approx: every evaluation approximate; hybrid: candidates are screened
    # on approximate games and a candidate that beats the best there is played
    # exact before it is taken (the exact objective decides; tuned.json holds it)
    screen = "approx" if args.sim in ("approx", "hybrid") else "exact"
    ai_duel.low_priority()
    difficulty = Difficulty(args.difficulty)
    rng = random.Random(args.seed)
    best = current()
    if not args.from_scratch and os.path.exists(TUNED):
        with open(TUNED) as f:
            best.update({k: v for k, v in json.load(f).get("params", {}).items() if k in SPACE})
    first = args.first
    best_score = evaluate(best, args.games, first, difficulty, args.level, screen)
    best_exact = evaluate(best, args.games, first, difficulty, args.level) if args.sim == "hybrid" else None
    print(f"start {best_score[0]:8.0f} win {best_score[1]:.2f} margin {best_score[2]:+.0f}"
          + (f" (approx; exact {best_exact[0]:8.0f})" if best_exact else ""), flush=True)
    t = time.time()
    for n in range(args.rounds):
        if n and n % 8 == 0:                    # new games: re-measure the best on them
            first += args.games
            best_score = evaluate(best, args.games, first, difficulty, args.level, screen)
            if args.sim == "hybrid":
                best_exact = evaluate(best, args.games, first, difficulty, args.level)
            print(f"  new games from {first}: best {best_score[0]:8.0f}", flush=True)
        sigma = 0.25 * (1 - n / max(1, args.rounds)) + 0.05
        candidate = mutate(best, rng, sigma)
        score = evaluate(candidate, args.games, first, difficulty, args.level, screen)
        changed = {k: v for k, v in candidate.items() if v != best[k]}
        mark = " "
        if score[0] > best_score[0]:
            take, quote = True, score
            if args.sim == "hybrid":             # the rebase: confirm on the exact games
                exact = evaluate(candidate, args.games, first, difficulty, args.level)
                take = exact[0] > best_exact[0]
                print(f"   exact check: {exact[0]:8.0f} vs best {best_exact[0]:8.0f} -> "
                      f"{'taken' if take else 'rejected'}", flush=True)
                if take:
                    best_exact, quote = exact, exact
            if take:
                best, best_score, mark = candidate, score, "*"
                with open(TUNED, "w") as f:
                    json.dump({"difficulty": args.difficulty, "level": args.level, "games": args.games,
                               "objective": round(quote[0]), "win": quote[1], "sim": args.sim,
                               "margin": round(quote[2]), "params": best}, f, indent=1, sort_keys=True)
        print(f"{mark}{n:3d} {score[0]:8.0f} win {score[1]:.2f} margin {score[2]:+6.0f} {changed} "
              f"({time.time() - t:.0f} s)", flush=True)


if __name__ == "__main__":
    main()
