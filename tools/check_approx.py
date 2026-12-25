"""How close the approximate simulation (mule_game/sim/approx) comes to the
exact game - auction by auction, and in what the league cares about: do the
strategies rank the same?

    python tools/check_approx.py auctions [--games 24] [--workers 2]
    python tools/check_approx.py games [--entrants original,cunning,p:champion,...] [--tables 40]
                                       [--difficulty tournament] [--workers 2] [--out FILE]
    python tools/check_approx.py fit [--games 60] [--workers 2]
    python tools/check_approx.py speed [--games 6]

``auctions``: exact games (tables drawn from a pool of strategies, every
difficulty); before each auction the colony is copied and the approximate
auction runs on the copy, so both start from the same market. Reports per
good the units traded and prices both ways, the mean absolute error of every
player's money and goods change (next to how much they move at all), the
same by kind of player (original, smart_ai, genome, spoiler, helper), and
for the land auctions how often the winner agrees and the price error.

``games``: league tables (four entrants, all four seat rotations, the same
seeds) played exact and approximate. Reports per entrant the win rate, mean
rank and mean score both ways, the rank correlation of the two orders and
the largest win-rate gap, and the time per game. The approximation is good
for training if it orders the strategies as the exact game does.

``fit``: fits the land auction's clock (``land_cycles`` per difficulty) to
exact games and writes mule_game/sim/approx/model.json.

At most 2 worker processes, at idle priority.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mule_game.sim.approx import data as D                      # noqa: E402

DEFAULT_ENTRANTS = "original,cunning,cunning:ruthless,p:champion,p:trader,p:baron,p:shark,p:spoiler,p:helper"


def _init():
    D.low_priority()


def _pool(workers):
    import multiprocessing as mp
    return mp.get_context("spawn").Pool(max(1, min(2, workers)), initializer=_init)


def _imap(fn, jobs, workers):
    if workers <= 1:
        _init()
        yield from map(fn, jobs)
        return
    pool = _pool(workers)
    try:
        yield from pool.imap_unordered(fn, jobs, chunksize=1)
    finally:
        pool.close()
        pool.join()


# ---------------------------------------------------------------- auctions
def _paired(job):
    from mule_game.sim.approx import validate
    seed, diff, ents = job
    try:
        return validate.paired_auctions(seed, diff, ents)
    except Exception as e:
        return [{"type": "error", "error": repr(e)}]


def cmd_auctions(args):
    from mule_game.sim.approx import validate
    jobs = D.tables(args.games, args.seed)
    rows = []
    for rs in _imap(_paired, jobs, args.workers):
        rows += [r for r in rs if r.get("type") != "error"]
    s = validate.summary(rows)
    if args.json:
        with open(args.json, "w") as f:
            json.dump(rows, f)
    print_auction_summary(s)
    return s


def print_auction_summary(s):
    print(f"{'good':9s} {'auctions':>8s} {'units ex/ap':>13s} {'price ex/ap':>15s} "
          f"{'money err/moved':>16s} {'goods err/moved':>16s}")
    for g in ("food", "energy", "smithore", "crystite"):
        if g not in s:
            continue
        v = s[g]
        print(f"{g:9s} {v['auctions']:8d} {v['units'][0]:6.2f}/{v['units'][1]:<6.2f} "
              f"{v['price'][0]:7.1f}/{v['price'][1]:<7.1f} {v['money_err']:7.1f}/{v['money_moved']:<8.1f} "
              f"{v['goods_err']:7.2f}/{v['goods_moved']:<8.2f}")
    print("\nmean change per player and auction, by kind (exact / approx):")
    for g in ("food", "energy", "smithore", "crystite"):
        if g not in s:
            continue
        parts = [f"{k} ${v['money'][0]:+.0f}/{v['money'][1]:+.0f} {v['goods'][0]:+.2f}/{v['goods'][1]:+.2f}u"
                 for k, v in sorted(s[g]["by_kind"].items())]
        print(f"  {g:9s} " + "  ".join(parts))
    if "land" in s:
        v = s["land"]
        print(f"\nland: {v['auctions']} auctions, same winner {v['same_winner'] * 100:.0f}%, sold "
              f"{v['sold'][0] * 100:.0f}%/{v['sold'][1] * 100:.0f}%, mean price {v['price'][0]}/{v['price'][1]}, "
              f"mean abs price error ${v['price_abs_err']:.0f}")


# ---------------------------------------------------------------- games
def _game(job):
    from mule_game.sim import play_game
    specs, seed, diff, mode = job
    t0 = time.process_time()
    try:
        r = play_game(seed, diff, specs, mode=mode)
    except Exception as e:
        return {"error": repr(e), "mode": mode, "seed": seed}
    rec = r.record
    rec["mode"] = mode
    rec["cpu"] = time.process_time() - t0
    return rec


def league_tables(entrants, tables, seed, difficulty, first_seed=7000):
    rnd = random.Random(seed)
    out = []
    for t in range(tables):
        table = [rnd.choice(entrants) for _ in range(4)]
        while len(set(table)) == 1:
            table[rnd.randrange(4)] = rnd.choice(entrants)
        for i in range(4):
            out.append((table[i:] + table[:i], first_seed + t, difficulty))
    return out


def standings(records):
    """Per entrant: games, win share, mean rank, mean score, mean margin."""
    acc = {}
    for r in records:
        sc = r["scores"]
        top = max(sc)
        lead = [q for q in range(4) if sc[q] == top]
        for p, name in enumerate(r["entrants"]):
            a = acc.setdefault(name, {"n": 0, "win": 0.0, "rank": 0.0, "score": 0.0, "margin": 0.0})
            a["n"] += 1
            a["win"] += (1 / len(lead)) if p in lead else 0
            a["rank"] += r["ranks"][p]
            a["score"] += sc[p]
            a["margin"] += sc[p] - (sum(sc) - sc[p]) / 3
    return {k: {"n": v["n"], "win": v["win"] / v["n"], "rank": v["rank"] / v["n"], "score": v["score"] / v["n"],
                "margin": v["margin"] / v["n"]} for k, v in acc.items()}


def pair_rates(records):
    """How often each entrant outscores each other one at the same table."""
    w, n = {}, {}
    for r in records:
        e, s = r["entrants"], r["scores"]
        for i in range(4):
            for j in range(4):
                if e[i] != e[j]:
                    k = (e[i], e[j])
                    w[k] = w.get(k, 0) + (1 if s[i] > s[j] else 0.5 if s[i] == s[j] else 0)
                    n[k] = n.get(k, 0) + 1
    return {k: w[k] / n[k] for k in n}


def spearman(a: list, b: list) -> float:
    def rk(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = pos
        return r
    ra, rb = rk(a), rk(b)
    n = len(a)
    if n < 2:
        return 1.0
    ma, mb = statistics.mean(ra), statistics.mean(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return num / den if den else 1.0


def compare(exact, approx, out=print):
    se, sa = standings(exact), standings(approx)
    names = sorted(se, key=lambda k: -se[k]["margin"])
    out(f"{'entrant':22s} {'games':>5s} {'win% ex/ap':>12s} {'rank ex/ap':>11s} {'margin ex/ap':>15s} "
        f"{'score ex/ap':>15s}")
    for k in names:
        e, a = se[k], sa.get(k, {"win": 0, "rank": 0, "score": 0, "margin": 0, "n": 0})
        out(f"{k:22s} {e['n']:5d} {e['win'] * 100:5.1f}/{a['win'] * 100:<5.1f} {e['rank']:5.2f}/{a['rank']:<5.2f} "
            f"{e['margin']:+7.0f}/{a['margin']:<+7.0f} {e['score']:7.0f}/{a['score']:<7.0f}")
    common = [k for k in names if k in sa]
    rho_margin = spearman([se[k]["margin"] for k in common], [sa[k]["margin"] for k in common])
    rho_win = spearman([se[k]["win"] for k in common], [sa[k]["win"] for k in common])
    gap = max(abs(se[k]["win"] - sa[k]["win"]) for k in common)
    mean_gap = statistics.mean(abs(se[k]["win"] - sa[k]["win"]) for k in common)
    pe, pa = pair_rates(exact), pair_rates(approx)
    keys = [k for k in pe if k in pa]
    agree = sum(1 for k in keys if (pe[k] - 0.5) * (pa[k] - 0.5) > 0 or pe[k] == pa[k] == 0.5) / max(1, len(keys))
    out(f"\nrank correlation (Spearman) of the entrants: by margin {rho_margin:+.2f}, by win rate {rho_win:+.2f}")
    out(f"win rate gap: mean {mean_gap * 100:.1f} points, largest {gap * 100:.1f} points")
    out(f"head-to-head: the same side ahead in {agree * 100:.0f}% of {len(keys)} pairs")
    ex_scores = [s for r in exact for s in r["scores"]]
    ap_scores = [s for r in approx for s in r["scores"]]
    out(f"scores: mean {statistics.mean(ex_scores):.0f} / {statistics.mean(ap_scores):.0f}, "
        f"sd {statistics.pstdev(ex_scores):.0f} / {statistics.pstdev(ap_scores):.0f}")
    for good in ("food", "energy", "smithore", "crystite"):
        def vol(rs):
            u = sum(sum(r["trades"][good]["bought"]) + sum(r["trades"][good]["sold"]) for r in rs) / max(1, len(rs))
            d = sum(sum(r["trades"][good]["spent"]) + sum(r["trades"][good]["earned"]) for r in rs)
            n = sum(sum(r["trades"][good]["bought"]) + sum(r["trades"][good]["sold"]) for r in rs)
            return u, d / max(1, n)
        (ue, pe_), (ua, pa_) = vol(exact), vol(approx)
        out(f"  {good:9s} units a game (bought+sold by players) {ue:6.1f} / {ua:<6.1f} mean price {pe_:6.1f} / {pa_:<6.1f}")
    te = statistics.mean(r["cpu"] for r in exact)
    ta = statistics.mean(r["cpu"] for r in approx)
    out(f"CPU time a game: exact {te * 1000:.0f} ms, approx {ta * 1000:.0f} ms ({te / ta:.1f}x)")
    return {"rho_margin": rho_margin, "rho_win": rho_win, "max_win_gap": gap, "mean_win_gap": mean_gap,
            "pairs_agree": agree, "speedup": te / ta}


def cmd_games(args):
    entrants = args.entrants.split(",")
    tables = league_tables(entrants, args.tables, args.seed, args.difficulty)
    jobs = [(s, seed, d, m) for (s, seed, d) in tables for m in ("fast", "approx")]
    done = {}
    if args.out and os.path.exists(args.out):
        with open(args.out) as f:
            for line in f:
                r = json.loads(line)
                if "error" not in r:
                    done[(tuple(r["entrants"]), r["seed"], r["mode"])] = r
    todo = [j for j in jobs if (tuple(j[0]), j[1], j[3]) not in done]
    fh = open(args.out, "a") if args.out else None
    t0 = time.time()
    for i, r in enumerate(_imap(_game, todo, args.workers), 1):
        if "error" in r:
            print("error:", r)
            continue
        done[(tuple(r["entrants"]), r["seed"], r["mode"])] = r
        if fh:
            fh.write(json.dumps(r, separators=(",", ":")) + "\n")
            fh.flush()
        if i % 20 == 0:
            print(f"  {i}/{len(todo)} games, {time.time() - t0:.0f}s", flush=True)
    if fh:
        fh.close()
    exact = [r for k, r in done.items() if k[2] == "fast"]
    approx = [r for k, r in done.items() if k[2] == "approx"]
    print(f"\n{len(exact)} exact and {len(approx)} approximate games, {args.difficulty}\n")
    return compare(exact, approx)


# ---------------------------------------------------------------- fit
def land_price(row, beta, cycles):
    """The approximate land auction's price for a paired row's market (see
    approx/land.py) with bluff effect ``beta`` and ``cycles`` per level."""
    m = row["model"]
    lowest = row["start"]
    lim = {int(k): v for k, v in m["limits"].items()}
    push = {int(k): v for k, v in m["pushes"].items()}
    top = m["top"]
    # the stored pushes are with the model's beta: undo it
    b0 = m.get("beta", 1.0) or 1.0
    drive = lowest - 4
    for p, pu in push.items():
        full = lim[p] + (pu - lim[p]) / b0 if pu > lim[p] else pu
        drive = max(drive, lim[p] + beta * (full - lim[p]) if full > lim[p] else full)
    k = max(0, int((drive - lowest) // 4) + 1)
    if lim[top] < lowest + k * 4:
        k = max(0, (lim[top] - lowest) // 4)
    return lowest + min(k, cycles.get(str(m["level"]), 10 ** 6)) * 4


def cmd_fit(args):
    """Fits the land auction's numbers to paired exact games: ``land_cycles``
    (per difficulty level: the most $4 steps the bid climbs above the lowest
    bid in the clock's time - the median of the auctions the clock ended) and
    ``land_bluff_effect`` (how much of a bluffer's push shows in the price:
    the value that leaves the mean price error at zero)."""
    from mule_game.sim.approx import model, validate
    jobs = D.tables(args.games, args.seed, difficulties=("standard", "tournament"))
    rows = []
    for rs in _imap(_paired, jobs, args.workers):
        rows += [r for r in rs if r.get("type") == "land" and r.get("model") and "top" in r["model"]]
    capped = {}
    for r in rows:
        if r["exact"]["winner"] < 0:
            continue
        limits = sorted(r["model"]["limits"].values())
        if len(limits) >= 2 and limits[-2] > r["exact"]["price"] + 8:
            capped.setdefault(str(r["model"]["level"]), []).append((r["exact"]["price"] - r["start"]) // 4)
    values = dict(model.MODEL)
    cycles = dict(values.get("land_cycles", {}))
    for level, ks in capped.items():
        ks.sort()
        cycles[level] = ks[len(ks) // 2]
        print(f"level {level}: {len(ks)} clock-ended land auctions, steps median {cycles[level]} "
              f"(quartiles {ks[len(ks) // 4]}..{ks[3 * len(ks) // 4]})")
    sold = [r for r in rows if r["exact"]["winner"] >= 0 and r["approx"]["winner"] >= 0]
    best = None
    for i in range(0, 21):
        beta = i / 20
        bias = statistics.mean(land_price(r, beta, cycles) - r["exact"]["price"] for r in sold) if sold else 0
        mae = statistics.mean(abs(land_price(r, beta, cycles) - r["exact"]["price"]) for r in sold) if sold else 0
        if best is None or abs(bias) < abs(best[1]):
            best = (beta, bias, mae)
    if best is not None:
        values["land_bluff_effect"] = best[0]
        print(f"land_bluff_effect {best[0]:.2f}: price bias {best[1]:+.0f}, mean abs error {best[2]:.0f} "
              f"({len(sold)} sold plots)")
    values["land_cycles"] = cycles
    model.save({k: v for k, v in values.items() if k not in model.DEFAULTS or v != model.DEFAULTS[k]})
    print("wrote", model.PATH)


# ---------------------------------------------------------------- speed
def cmd_speed(args):
    """CPU time a game: exact (Python fast path), exact with the C engine (if
    built), approximate."""
    from mule_game.sim import play_game
    _init()
    try:
        from mule_game.sim import c_engine
        have_c = c_engine.auction_classes() is not None
    except Exception:
        have_c = False
    tables = [["original"] * 4, ["original", "cunning", "p:champion", "p:spoiler"],
              ["p:trader", "p:baron", "cunning:ruthless", "p:helper"]]
    ways = [("fast", "python"), ("fast", "c"), ("approx", "python")] if have_c else \
        [("fast", "python"), ("approx", "python")]
    print("CPU ms a game: " + ", ".join(f"{m}/{e}" for m, e in ways))
    for diff in args.difficulties.split(","):
        for t in tables:
            row = []
            for mode, engine in ways:
                t0 = time.process_time()
                for s in range(args.games):
                    play_game(9000 + s, diff, t, mode=mode, engine=engine)
                row.append((time.process_time() - t0) / args.games)
            print(f"{diff:10s} {','.join(t):45s} " + "  ".join(f"{x * 1000:6.0f}" for x in row)
                  + f"   approx {row[0] / row[-1]:4.1f}x python" + (f", {row[1] / row[-1]:4.1f}x C" if have_c else ""))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("auctions")
    a.add_argument("--games", type=int, default=24)
    a.add_argument("--seed", type=int, default=0)
    a.add_argument("--workers", type=int, default=2)
    a.add_argument("--json", default="")
    g = sub.add_parser("games")
    g.add_argument("--entrants", default=DEFAULT_ENTRANTS)
    g.add_argument("--tables", type=int, default=40)
    g.add_argument("--difficulty", default="tournament")
    g.add_argument("--seed", type=int, default=0)
    g.add_argument("--workers", type=int, default=2)
    g.add_argument("--out", default="")
    f = sub.add_parser("fit")
    f.add_argument("--games", type=int, default=30)
    f.add_argument("--seed", type=int, default=1)
    f.add_argument("--workers", type=int, default=2)
    s = sub.add_parser("speed")
    s.add_argument("--games", type=int, default=3)
    s.add_argument("--difficulties", default="beginner,standard,tournament")
    args = ap.parse_args(argv)
    {"auctions": cmd_auctions, "games": cmd_games, "fit": cmd_fit, "speed": cmd_speed}[args.cmd](args)


if __name__ == "__main__":
    main()
