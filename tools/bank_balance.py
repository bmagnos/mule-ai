"""Balance of the colony stock's bank and share price (mods/colony_stock):
simulated games of the AI mods' computers with the mod on, the bank on and
off on the same seeds.

    python tools/bank_balance.py --games 40 --workers 2
    python tools/bank_balance.py --games 40 --set volatility=wild --set rates=low

Prints, for the price: the typical move a round (median and p90 of |%
change|, the crash's round left out), each game's high / low, how often a
round moves 10% or more, the return of buying from the store each round and
holding to the end, and of a "buy the dip" trader (buy when the price fell,
sell at the next round's store bid). For the bank: what each seat borrowed,
the interest it paid, how often it fell behind, its debt at the end, and its
score and wins with the bank on against the same games with it off.
The games run at a low priority (sim.priority).
"""
from __future__ import annotations

import argparse
import math
import os
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

MOD = "colony_stock"
TABLE = ["cunning", "p:adaptive", "p:gambler", "p:spoiler"]


def one_game(job: dict) -> dict:
    from mule_game.sim import priority
    priority.set_priority("idle")
    from mule_game.sim.game import play_game
    from mods.colony_stock import bank as B
    from mods.colony_stock import market as M
    rows, borrowed, repaid = [], {}, {}
    borrow, repay = getattr(B, "_original", (B.borrow, B.repay))
    B._original = (borrow, repay)

    def counted_borrow(colony, m, player, *args, **kw):
        loan = borrow(colony, m, player, *args, **kw)
        if loan is not None:
            borrowed[player.number] = borrowed.get(player.number, 0) + loan.balance
        return loan

    def counted_repay(m, player, *args, **kw):
        paid = repay(m, player, *args, **kw)
        repaid[player.number] = repaid.get(player.number, 0) + paid
        return paid
    B.borrow, B.repay = counted_borrow, counted_repay
    from mods.colony_stock import traders
    decide = getattr(traders, "_original", traders.loan_decision)
    traders._original = decide

    def greedy_decision(colony, player, style, percent):
        """--greedy: this seat borrows all it may over 4 rounds while 4 or
        more are left, then repays what it can (a human leaning on the bank)."""
        if player.number != job["greedy"]:
            return decide(colony, player, style, percent)
        m = M.market(colony)
        left = colony.last_round - colony.round
        if left >= 4:
            return B.headroom(colony, m, player, percent), 4
        return (-min(B.owed(m, player), max(0, player.money - 200)), 0) if B.owed(m, player) else (0, 0)
    traders.loan_decision = greedy_decision

    def watch(stage, c, scores):
        if stage != "round":
            return
        m = c.mod_state.get(MOD)
        if m is None:
            return
        rows.append({"round": c.round, "price": m.price, "bid": M.store_bid(m), "ask": M.store_ask(m),
                     "value": m.value, "crash": m.crash_round if m.crashed else 0,
                     "owed": [B.owed(m, p) for p in c.players],
                     "behind": [B.behind(m, p) for p in c.players],
                     "money": [p.money for p in c.players],
                     "paid": dict(m.paid)})

    settings = {MOD: dict(job["settings"])}
    r = play_game(job["seed"], job["difficulty"], job["table"], mods=[MOD] + job["mods"],
                  settings=settings, observer=watch, engine=job["engine"])
    return {"seed": job["seed"], "rows": rows, "scores": r.scores, "ranks": r.ranks,
            "borrowed": borrowed, "repaid": repaid}


def pct(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else float("nan")


def price_report(games):
    moves, ranges, big, buy_hold, dip, downs, turns, by_round = [], [], 0, [], [], 0, [], {}
    dip_p, cheap, anyround = [], [], []
    for g in games:
        rows = g["rows"]
        if len(rows) < 2:
            continue
        prices = [r["price"] for r in rows]
        crash = rows[-1]["crash"]
        for a, b in zip(rows, rows[1:]):
            if crash and b["round"] == crash:
                continue
            ch = b["price"] / a["price"] - 1
            moves.append(abs(ch))
            downs += ch < 0
            big += abs(ch) >= 0.10
        ranges.append(max(prices) / max(1, min(prices)))
        signs = [b > a for a, b in zip(prices, prices[1:]) if b != a]
        turns.append(sum(x != y for x, y in zip(signs, signs[1:])))
        for r in rows:
            by_round.setdefault(r["round"], []).append(r["price"])
        final = prices[-1]
        buy_hold += [final / r["ask"] for r in rows[:-1]]
        for a, b, c in zip(rows, rows[1:], rows[2:]):
            if b["price"] < a["price"]:
                dip.append(c["bid"] / b["ask"])
                dip_p.append(c["price"] / b["price"])
        for b, c in zip(rows, rows[1:]):
            anyround.append(c["price"] / b["price"])
            if b["price"] < 0.85 * b["value"]:
                cheap.append(c["price"] / b["price"])
    print(f"price move a round: median {pct(moves, .5):.1%}  mean {statistics.mean(moves):.1%}  "
          f"p90 {pct(moves, .9):.1%}  rounds moving 10%+ {big / max(1, len(moves)):.0%}")
    print(f"rounds the price falls {downs / max(1, len(moves)):.0%}; turns (up to down or back) a game: "
          f"median {pct(turns, .5)}")
    print("median price by round: " + " ".join(f"{pct(v, .5)}" for _, v in sorted(by_round.items())))
    print(f"a game's high / low: median x{pct(ranges, .5):.2f}  p10 x{pct(ranges, .1):.2f}  "
          f"p90 x{pct(ranges, .9):.2f}")
    print(f"buy from the store, hold to the end: mean x{statistics.mean(buy_hold):.2f} median "
          f"x{pct(buy_hold, .5):.2f} p10 x{pct(buy_hold, .1):.2f} p90 x{pct(buy_hold, .9):.2f} "
          f"gains {sum(x > 1 for x in buy_hold) / len(buy_hold):.0%}")
    if dip:
        print(f"buy the dip, sell next round: mean x{statistics.mean(dip):.3f} median x{pct(dip, .5):.3f} "
              f"gains {sum(x > 1 for x in dip) / len(dip):.0%} (n={len(dip)}); at the price (between players) "
              f"mean x{statistics.mean(dip_p):.3f}")
    print(f"any round, next round at the price: mean x{statistics.mean(anyround):.3f}")
    if cheap:
        print(f"buy under 85% of the (hidden) value, next round at the price: mean x{statistics.mean(cheap):.3f} "
              f"gains {sum(x > 1 for x in cheap) / len(cheap):.0%} (n={len(cheap)})")


def bank_report(on, off, table):
    seats = len(table)
    print(f"{'seat':>14} {'borrowed':>9} {'interest':>9} {'behind':>7} {'debt end':>9} {'neg $':>6} "
          f"{'score on':>9} {'score off':>9} {'wins on':>8} {'wins off':>8}")
    for s in range(seats):
        borrowed = [g["borrowed"].get(s, 0) for g in on]
        paid = [sum(r["paid"].get(s, 0) for r in g["rows"]) + g["repaid"].get(s, 0) for g in on]
        interest = [p - b + g["rows"][-1]["owed"][s] for p, b, g in zip(paid, borrowed, on)]
        behind = [any(r["behind"][s] for r in g["rows"]) for g in on]
        debt = [g["rows"][-1]["owed"][s] for g in on]
        neg = [any(r["money"][s] < 0 for r in g["rows"]) for g in on]
        s_on = statistics.mean(g["scores"][s] for g in on)
        s_off = statistics.mean(g["scores"][s] for g in off) if off else float("nan")
        w_on = sum(g["ranks"][s] == 1 for g in on) / len(on)
        w_off = sum(g["ranks"][s] == 1 for g in off) / len(off) if off else float("nan")
        print(f"{table[s][:14]:>14} {statistics.mean(borrowed):9.0f} {statistics.mean(interest):9.0f} "
              f"{sum(behind) / len(on):7.0%} {statistics.mean(debt):9.0f} {sum(neg) / len(on):6.0%} "
              f"{s_on:9.0f} {s_off:9.0f} {w_on:8.0%} {w_off:8.0%}")
    tot_on = statistics.mean(sum(g["scores"]) for g in on)
    tot_off = statistics.mean(sum(g["scores"]) for g in off) if off else float("nan")
    spread_on = statistics.mean(max(g["scores"]) - min(g["scores"]) for g in on)
    spread_off = statistics.mean(max(g["scores"]) - min(g["scores"]) for g in off) if off else float("nan")
    print(f"colony total: on {tot_on:.0f} off {tot_off:.0f};  first - last: on {spread_on:.0f} off {spread_off:.0f}")
    if off:
        same = sum(a["ranks"].index(1) == b["ranks"].index(1) for a, b in zip(on, off) if 1 in a["ranks"]
                   and 1 in b["ranks"])
        print(f"same winner with the bank on and off: {same}/{len(on)}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--games", type=int, default=40)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--difficulty", default="standard")
    ap.add_argument("--table", default=",".join(TABLE), help="the four entrants (sim.game's specs)")
    ap.add_argument("--engine", default="python")
    ap.add_argument("--set", action="append", default=[], help="a colony_stock setting, e.g. rates=low")
    ap.add_argument("--greedy", type=int, default=-1, help="this seat borrows all it may (see one_game)")
    ap.add_argument("--no-off", action="store_true", help="skip the games with the bank off")
    a = ap.parse_args(argv)
    settings = {}                       # (what is not given keeps the mod's default)
    for kv in a.set:
        k, v = kv.split("=", 1)
        settings[k] = int(v) if v.lstrip("-").isdigit() else {"true": True, "false": False}.get(v, v)
    settings.setdefault("computers", "ai")
    table = a.table.split(",")
    mods = ["ai_personalities"] if any(t.startswith("p:") for t in table) else []

    def jobs(loans):
        return [{"seed": s, "difficulty": a.difficulty, "table": table, "engine": a.engine, "mods": mods, "greedy": a.greedy,
                 "settings": dict(settings, loans=loans)} for s in range(a.first, a.first + a.games)]
    with ProcessPoolExecutor(max(1, a.workers)) as pool:
        on = list(pool.map(one_game, jobs(True)))
        off = [] if a.no_off else list(pool.map(one_game, jobs(False)))
    print(f"games {len(on)}  settings {settings}")
    price_report(on)
    bank_report(on, off, table)
    return 0


if __name__ == "__main__":
    sys.exit(main())
