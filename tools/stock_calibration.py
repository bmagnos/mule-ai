"""Calibration of the colony stock's price (mods/colony_stock/market.py):
simulated games with the mod on, and what buying a share would have paid.

    python tools/stock_calibration.py --games 60 --workers 2
    python tools/stock_calibration.py --games 30 --players 8 --map large

For every game and round k: a share bought from the store at round k (its
top line: the price + $10) and held to the end (where it counts at the
final price): the return final / cost. Prints the returns' spread by round
bought, how often "buy a share every round" beats "never buy", the price's
correlation with the colony's health (log, every round) and the final
price's with the final colony total, the price's range, and the crash's
numbers (how often, how often it recovered, returns with and without one).
The games run at a low priority (sim.priority).
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MOD = "colony_stock"


def one_game(job: dict) -> dict:
    from mule_game.sim import priority
    priority.set_priority("idle")
    from mule_game.sim.game import play_game
    from mule_game.world import maps
    from mods.colony_stock import market as M
    rows = []

    def watch(stage, c, scores):
        if stage == "round":
            m = c.mod_state[MOD]
            rows.append({"round": c.round, "price": m.price, "ask": M.store_ask(m),
                         "health": M.health(c, m), "total": scores.colony_total})
            if c.round == c.last_round or c.starved is not None:
                rows[-1].update(crash=m.crash_round if m.crashed else 0, recovers=m.recovers)

    kwargs = {}
    if job["players"] != 4:
        kwargs["players"] = job["players"]
        kwargs["planet_map"] = maps.presets()[job["map"]] if job["map"] else maps.nes_planet(13, 7)
    settings = {MOD: {"computers": job["computers"], "crash": job["crash"], "volatility": job["volatility"]}}
    play_game(job["seed"], job["difficulty"], mods=[MOD], settings=settings, observer=watch, **kwargs)
    return {"seed": job["seed"], "rows": rows}


def pct(values, q):
    values = sorted(values)
    if not values:
        return float("nan")
    return values[min(len(values) - 1, int(q * len(values)))]


def corr(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy) if sx and sy else float("nan")


def report(games: list[dict]) -> None:
    by_round: dict[int, list[float]] = {}
    all_returns, crash_returns, calm_returns = [], [], []
    after_crash = []
    beats = 0
    logs_h, logs_p, finals = [], [], []
    calm_h, calm_p, health_by_round = [], [], {}
    prices = []
    crashes = recovered = 0
    for g in games:
        rows = g["rows"]
        if not rows:
            continue
        final = rows[-1]["price"]
        last = rows[-1]
        crashed = last.get("crash", 0)
        if crashed:
            crashes += 1
            recovered += bool(last.get("recovers"))
        cost = 0
        for r in rows[:-1]:          # (bought at the last round's auction: no time to pay)
            ret = final / r["ask"]
            by_round.setdefault(r["round"], []).append(ret)
            all_returns.append(ret)
            (crash_returns if crashed else calm_returns).append(ret)
            if crashed and r["round"] >= crashed:
                after_crash.append(ret)
            cost += r["ask"]
        beats += final * (len(rows) - 1) > cost
        for r in rows:
            logs_h.append(math.log(r["health"]))
            logs_p.append(math.log(r["price"]))
            if not crashed:
                calm_h.append(logs_h[-1])
                calm_p.append(logs_p[-1])
            health_by_round.setdefault(r["round"], []).append(r["health"])
            prices.append(r["price"])
        finals.append((last["total"], final))
    n = len(games)

    def line(name, xs):
        if not xs:
            return f"{name:>22}: -"
        mean = sum(xs) / len(xs)
        return (f"{name:>22}: n={len(xs):4d} mean x{mean:4.2f} median x{pct(xs, .5):4.2f} "
                f"p10 x{pct(xs, .1):4.2f} p90 x{pct(xs, .9):4.2f} gains {sum(x > 1 for x in xs) / len(xs):4.0%} "
                f"doubles {sum(x >= 2 for x in xs) / len(xs):4.0%}")
    print(f"games {n}")
    print(line("buy round k, hold", all_returns))
    for k in sorted(by_round):
        print(line(f"bought in round {k}", by_round[k]))
    print(line("games with a crash", crash_returns))
    print(line("games without", calm_returns))
    print(line("bought after the crash", after_crash))
    print(f"'buy one every round' beats 'never buy' in {beats}/{n} games ({beats / max(n, 1):.0%})")
    print(f"crash in {crashes}/{n} games ({crashes / max(n, 1):.0%}), recovered {recovered}/{max(crashes, 1)}")
    print(f"corr(log price, log health) every round: {corr(logs_h, logs_p):.2f}")
    print(f"... in games without a crash: {corr(calm_h, calm_p):.2f}")
    print("mean health by round: " + " ".join(f"{sum(v) / len(v):.2f}" for _, v in sorted(health_by_round.items())))
    print(f"corr(final price, final colony total): {corr([a for a, _ in finals], [b for _, b in finals]):.2f}")
    print(f"price: median ${pct(prices, .5)}  p10 ${pct(prices, .1)}  p90 ${pct(prices, .9)}  "
          f"p99 ${pct(prices, .99)}  max ${max(prices)}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--games", type=int, default=40)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--difficulty", default="standard")
    ap.add_argument("--players", type=int, default=4)
    ap.add_argument("--map", default="", help="a preset map for --players 5-8 (default 13 x 7)")
    ap.add_argument("--computers", default="off")
    ap.add_argument("--crash", type=int, default=50)
    ap.add_argument("--volatility", default="normal")
    a = ap.parse_args(argv)
    jobs = [{"seed": s, "difficulty": a.difficulty, "players": a.players, "map": a.map, "computers": a.computers,
             "crash": a.crash, "volatility": a.volatility} for s in range(a.first, a.first + a.games)]
    workers = max(1, min(a.workers, 2))
    if workers == 1:
        games = [one_game(j) for j in jobs]
    else:
        with ProcessPoolExecutor(workers) as pool:
            games = list(pool.map(one_game, jobs))
    report(games)
    return 0


if __name__ == "__main__":
    sys.exit(main())
