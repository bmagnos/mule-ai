"""The computer players' league: plays many fast headless games between any
mix of computer strategies and rates them.

    python tools/ai_league.py run   [--entrants original,cunning,p:careful,...] [--games 200]
                                    [--mode mixed|gauntlet] [--difficulty standard] [--workers 2]
                                    [--out tools/league_results/league.jsonl] [--seed 0]
    python tools/ai_league.py report [--out tools/league_results/league.jsonl] [--difficulty all]
                                     [--md tools/league_results/league_summary.md]

Entrants (comma separated):

    original          the original computer player (no strategy)
    cunning[:level]   the smart_ai mod's player ("Cunning computers"; level
                      sharp or ruthless), through the mod's own setup
    p:<id>            a personality of mods/ai_personalities/personalities/<id>.json
    g:<path>          a genome file anywhere
    best              alias for p:champion if that file exists

Every game is a whole game with four computer players, headless and without
screens: the land grant, the colony's land auctions, the development turns
(M.U.L.E.s, the pub), production and the round events, the four goods
auctions - mule_game/sim's runner (fast auctions; --slow: the core's
auction classes, the same games frame by frame). A table of four entrants is
played in all four seat rotations on the same seed (common random numbers:
the same planet and the same luck for everybody), so no seat's advantage
counts.

Modes: ``mixed`` - each table is four entrants drawn at random (a table may
hold an entrant twice); ``gauntlet`` - each non-original entrant against
three original players.

Each game appends one JSON line to the results file (resumable: a game
already in the file is not played again) with the scores, ranks, money /
land / goods, and what every player did: plots taken at the grant and
bought at land auctions (and for how much), M.U.L.E.s run of each good every
round, units and dollars bought and sold of each good, pub winnings, the
round events.

The report rates the entrants (Bradley-Terry on every pair of players in a
game, on the Elo scale, 95% bootstrap intervals), with win rates (a seat's
fair share is 25%), win rates against the original players, a head-to-head
matrix (how often the row beats the column at the same table) and a "why"
profile of each strategy from the recorded play.

Runs at low priority with at most 4 worker processes.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import statistics
import sys
import time
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from mule_game import modding                                           # noqa: E402
from mule_game.world import ai, auction, events, planet, production, scoring, store, turn  # noqa: E402
from mule_game.world.model import Difficulty, Good                      # noqa: E402

import ai_duel                                                          # noqa: E402

RESULTS_DIR = os.path.join(ROOT, "tools", "league_results")
DEFAULT_OUT = os.path.join(RESULTS_DIR, "league.jsonl")
AUCTIONED = (Good.SMITHORE, Good.CRYSTITE, Good.FOOD, Good.ENERGY)
GOOD_NAMES = ("food", "energy", "smithore", "crystite")
MAX_WORKERS = 8
GAME_TIME_LIMIT = 150          # seconds: a game slower than this is recorded as an error


# ---------------------------------------------------------------- entrants
def _personality_genes(spec: str) -> tuple[dict, str]:
    from mods.ai_personalities.strategies import genome as G
    if spec.startswith("p:"):
        data = G.load(os.path.join(G.PERSONALITIES_DIR, spec[2:] + ".json"))
    elif spec.startswith("g:"):
        data = G.load(spec[2:])
    else:
        raise ValueError(spec)
    return data["genes"], data.get("name", spec)


def resolve(spec) -> object:
    """An entrant spec as given (a string, or a dict {"genes": {...}} for an
    in-memory genome) in a form that can be sent to a worker."""
    if spec == "best":
        return "p:champion"
    return spec


def label(spec) -> str:
    if isinstance(spec, dict):
        return spec.get("label", "genome")
    return str(spec)


# ---------------------------------------------------------------- one game
def _new_trades():
    return {g: [0, 0, 0, 0] for g in ("bought", "sold", "spent", "earned")}


def play_game(specs: list, seed: int, difficulty: str, sim: str | None = None) -> dict:
    """One whole game; a record of what happened (see the module docstring).
    mule_game/sim plays it (its fast auctions unless --slow). ``sim``: "exact"
    or "approx" for this game (else --sim's default: MULE_SIM); an
    approximate game's record has "sim": "approx"."""
    from mule_game.sim import play_game as sim_play
    from mule_game.sim.approx import hybrid
    mode = hybrid.game_mode(sim) if sim else None
    result = sim_play(seed, difficulty, specs, fast=ai_duel.FAST, time_limit=GAME_TIME_LIMIT, mode=mode)
    return result.record


def ranks(scores: list[int]) -> list[float]:
    """1 = best; ties share the average place."""
    out = []
    for s in scores:
        above = sum(1 for o in scores if o > s)
        same = sum(1 for o in scores if o == s)
        out.append(above + (same + 1) / 2)
    return out


# ---------------------------------------------------------------- many games
def game_key(specs: list, seed: int, difficulty: str, sim: str | None = None) -> str:
    """(An approximate game is a different game: its key says so.)"""
    key = f"{difficulty}|{seed}|" + ",".join(label(s) for s in specs)
    return key + "|approx" if sim == "approx" else key


def task_sim(task) -> str | None:
    """"approx" if the task (specs, seed, difficulty[, sim]) plays approximately."""
    from mule_game.sim.approx import hybrid
    sim = task[3] if len(task) > 3 and task[3] else None
    mode = hybrid.game_mode(sim) if sim else (hybrid.env_mode() or "fast")
    return "approx" if mode == "approx" else None


def _worker_init() -> None:
    """Worker processes run at idle priority (they only use spare CPU)."""
    ai_duel.low_priority("idle")


def _play_task(task):
    specs, seed, difficulty = task[:3]
    try:
        return play_game(specs, seed, difficulty, task[3] if len(task) > 3 else None)
    except Exception as exc:                 # keep the league going; the error is recorded
        import traceback
        return {"error": f"{exc!r}", "trace": traceback.format_exc()[-1500:], "seed": seed,
                "difficulty": difficulty, "entrants": [label(s) for s in specs]}


def rotations(specs: list) -> list[list]:
    return [specs[i:] + specs[:i] for i in range(4)]


def schedule(entrants: list, tables: int, mode: str, seed: int, difficulty: str, first_seed: int = 1000,
             paired: bool = False) -> list:
    """Tasks (specs, seed, difficulty): `tables` tables, each in 4 seat rotations.
    ``paired`` (gauntlet): every entrant plays all `tables` seeds (the same
    planets and luck for each, so their differences are paired)."""
    rng = random.Random(seed)
    tasks = []
    others = [e for e in entrants if e != "original"]
    if mode == "gauntlet" and paired:
        for t in range(tables):
            for hero in others:
                for rot in rotations([hero, "original", "original", "original"]):
                    tasks.append((rot, first_seed + t, difficulty))
        return tasks
    for t in range(tables):
        game_seed = first_seed + t
        if mode == "gauntlet":
            hero = others[t % len(others)]
            table = [hero, "original", "original", "original"]
        else:
            table = [rng.choice(entrants) for _ in range(4)]
            if len({label(s) for s in table}) == 1:
                table[rng.randrange(4)] = rng.choice(entrants)
        for rot in rotations(table):
            tasks.append((rot, game_seed, difficulty))
    return tasks


def run_tasks(tasks: list, out: str | None, workers: int = 2, verbose: bool = True,
              on_result=None) -> list[dict]:
    """Play the tasks (skipping games already in `out`), append each record to
    `out`, return the records of this run."""
    done = set()
    if out and os.path.exists(out):
        with open(out) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if "error" not in r:
                    done.add(game_key(r["entrants"], r["seed"], r["difficulty"], r.get("sim")))
    todo = [t for t in tasks if game_key(t[0], t[1], t[2], task_sim(t)) not in done]
    records = []
    if not todo:
        return records
    workers = max(1, min(workers, MAX_WORKERS))
    t0 = time.time()
    fh = open(out, "a") if out else None
    try:
        if workers == 1:
            _worker_init()
            results = map(_play_task, todo)
            pool = None
        else:
            import multiprocessing as mp
            pool = mp.get_context("spawn").Pool(workers, initializer=_worker_init)
            results = pool.imap_unordered(_play_task, todo, chunksize=1)
        for i, rec in enumerate(results, 1):
            records.append(rec)
            if fh:
                fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
                fh.flush()
            if on_result:
                on_result(rec)
            if verbose and (i % 20 == 0 or i == len(todo)):
                rate = i / max(1e-9, time.time() - t0)
                print(f"  {i}/{len(todo)} games, {rate:.2f} games/s", flush=True)
        if pool is not None:
            pool.close()
            pool.join()
    finally:
        if fh:
            fh.close()
    return records


# ---------------------------------------------------------------- analysis
def load_records(path: str, difficulty: str = "all", sim: str = "exact") -> list[dict]:
    """The games of the file; ``sim``: "exact" (default: the approximate games
    of a --sim approx/hybrid run left out), "approx" (only those) or "all"."""
    out = []
    if not os.path.exists(path):
        return out
    with open(path) as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if "error" in r or "scores" not in r:
                continue
            if difficulty != "all" and r["difficulty"] != difficulty:
                continue
            approx = r.get("sim") == "approx"
            if (sim == "exact" and approx) or (sim == "approx" and not approx):
                continue
            out.append(r)
    return out


def pairwise(records: list[dict]) -> dict:
    """wins[(a, b)]: times a outscored b at the same table (a tie counts half)."""
    wins = defaultdict(float)
    for r in records:
        e, s = r["entrants"], r["scores"]
        for i in range(4):
            for j in range(4):
                if i != j and e[i] != e[j]:
                    wins[(e[i], e[j])] += 1.0 if s[i] > s[j] else 0.5 if s[i] == s[j] else 0.0
    return wins


def bradley_terry(records: list[dict], iterations: int = 200) -> dict[str, float]:
    """Ratings on the Elo scale (400 log10 of the strength), the mean 1500."""
    wins = pairwise(records)
    names = sorted({n for r in records for n in r["entrants"]})
    if len(names) < 2:
        return {n: 1500.0 for n in names}
    strength = {n: 1.0 for n in names}
    total_wins = {n: 0.5 for n in names}           # (a small prior: half a win each)
    games = defaultdict(float)
    for (a, b), w in wins.items():
        total_wins[a] += w
        games[(a, b)] += w
        games[(b, a)] += w
    for _ in range(iterations):
        new = {}
        for a in names:
            denom = sum(games[(a, b)] / (strength[a] + strength[b]) for b in names if b != a and games[(a, b)])
            denom += 1.0 / (strength[a] + 1.0)        # prior game against a strength-1 player
            new[a] = total_wins[a] / denom if denom else strength[a]
        mean = math.exp(statistics.mean(math.log(x) for x in new.values()))
        strength = {a: x / mean for a, x in new.items()}
    return {a: 1500 + 400 * math.log10(x) for a, x in strength.items()}


def bootstrap(records: list[dict], samples: int = 60, seed: int = 1) -> dict[str, tuple[float, float]]:
    """95% interval of each rating, resampling the seeds (a seed's rotations together)."""
    by_seed = defaultdict(list)
    for r in records:
        by_seed[(r["difficulty"], r["seed"], tuple(sorted(r["entrants"])))].append(r)
    groups = list(by_seed.values())
    rng = random.Random(seed)
    draws = defaultdict(list)
    for _ in range(samples):
        sample = [r for _ in groups for r in rng.choice(groups)]
        for name, rating in bradley_terry(sample, iterations=60).items():
            draws[name].append(rating)
    out = {}
    for name, values in draws.items():
        values.sort()
        lo = values[int(0.025 * (len(values) - 1))]
        hi = values[int(0.975 * (len(values) - 1))]
        out[name] = (lo, hi)
    return out


def profile(records: list[dict]) -> dict[str, dict]:
    """Per entrant: games, win rate, score, and what it did (means per game)."""
    acc = defaultdict(lambda: defaultdict(list))
    for r in records:
        e = r["entrants"]
        originals = sum(1 for x in e if x == "original")
        for p, name in enumerate(e):
            a = acc[name]
            top = max(r["scores"])
            leaders = [q for q, s in enumerate(r["scores"]) if s == top]
            win = (1 / len(leaders)) if p in leaders else 0.0
            a["win"].append(win)
            if name != "original" and originals == 3:
                a["win_vs_original"].append(win)
            others = [s for q, s in enumerate(r["scores"]) if q != p]
            a["score"].append(r["scores"][p])
            a["colony"].append(sum(r["scores"]))         # the colony's total with it at the table
            a["margin"].append(r["scores"][p] - statistics.mean(others))
            a["money"].append(r["money"][p])
            a["land"].append(r["land"][p])
            a["goods"].append(r["goods"][p])
            a["plots"].append(r["plots"][p])
            a["granted"].append(len(r["grant"][p]))
            a["auction_plots"].append(len(r["land_bought"][p]))
            a["auction_paid"].append(sum(x[1] for x in r["land_bought"][p]))
            mr = r["mule_rounds"][p]
            total = sum(mr) or 1
            a["mule_rounds"].append(sum(mr))
            for gi, gname in enumerate(GOOD_NAMES):
                a[f"share_{gname}"].append(mr[gi] / total)
                t = r["trades"][gname]
                a[f"{gname}_bought"].append(t["bought"][p])
                a[f"{gname}_sold"].append(t["sold"][p])
                a[f"{gname}_net$"].append(t["earned"][p] - t["spent"][p])
            a["pub"].append(r["pub"][p])
            a["rank"].append(r["ranks"][p])
    out = {}
    for name, a in acc.items():
        out[name] = {k: statistics.mean(v) for k, v in a.items() if v}
        out[name]["games"] = len(a["win"])
        out[name]["vs_original_games"] = len(a["win_vs_original"])
    return out


WHY_FEATURES = [
    ("plots", "plots at the end", 0.8), ("auction_plots", "plots bought at land auctions", 0.5),
    ("auction_paid", "$ paid for land at auctions", 300), ("mule_rounds", "M.U.L.E.-rounds run", 6),
    ("share_food", "share of M.U.L.E.s on food", 0.08), ("share_energy", "share on energy", 0.08),
    ("share_smithore", "share on smithore", 0.08), ("share_crystite", "share on crystite", 0.08),
    ("money", "money at the end", 1500), ("land", "land score", 1000), ("goods", "goods score", 600),
    ("pub", "pub winnings", 150), ("food_net$", "food trade $ net", 150), ("energy_net$", "energy trade $ net", 150),
    ("smithore_net$", "smithore trade $ net", 200), ("crystite_net$", "crystite trade $ net", 200),
    ("smithore_bought", "smithore units bought", 8), ("crystite_bought", "crystite units bought", 6),
]


def _show(key: str, value: float) -> str:
    if key.startswith("share_"):
        return f"{value:.0%}"
    return f"{value:,.1f}" if abs(value) < 20 else f"{value:,.0f}"


def why(prof: dict[str, dict], name: str) -> list[str]:
    """The ways the entrant's play differs most from the field (all entrants' mean)."""
    field = {k: statistics.mean(p.get(k, 0) for p in prof.values()) for k, _t, _s in WHY_FEATURES}
    me = prof[name]
    notes = []
    for key, text, scale in WHY_FEATURES:
        d = (me.get(key, 0) - field[key]) / scale
        notes.append((abs(d), d, key, text))
    notes.sort(reverse=True)
    out = []
    for size, d, key, text in notes[:4]:
        if size < 0.5:
            break
        out.append(f"{'more' if d > 0 else 'less'} {text} ({_show(key, me.get(key, 0))} vs {_show(key, field[key])})")
    return out


def h2h_matrix(records: list[dict], names: list[str]) -> list[list[str]]:
    wins = pairwise(records)
    rows = []
    for a in names:
        row = []
        for b in names:
            if a == b:
                row.append("-")
                continue
            w, l = wins.get((a, b), 0.0), wins.get((b, a), 0.0)
            row.append(f"{w / (w + l) * 100:.0f}%" if w + l else "")
        rows.append(row)
    return rows


def report(records: list[dict], title: str = "League", md: str | None = None, ci: bool = True) -> str:
    if not records:
        return "no games"
    ratings = bradley_terry(records)
    intervals = bootstrap(records) if ci else {}
    prof = profile(records)
    names = sorted(ratings, key=lambda n: -ratings[n])
    lines = [f"## {title}", "", f"{len(records)} games ({', '.join(sorted({r['difficulty'] for r in records}))}).", "",
             "| # | entrant | rating (95% CI) | games | win % | win % vs 3 original | mean score | margin vs table "
             "| colony total |",
             "|---|---|---|---|---|---|---|---|---|"]
    for i, n in enumerate(names, 1):
        p = prof[n]
        lo, hi = intervals.get(n, (ratings[n], ratings[n]))
        vso = f"{p['win_vs_original'] * 100:.0f}% ({p['vs_original_games']})" if p.get("vs_original_games") else ""
        lines.append(f"| {i} | {n} | {ratings[n]:.0f} ({lo:.0f}-{hi:.0f}) | {p['games']} | {p['win'] * 100:.0f}% | {vso} "
                     f"| {p['score']:,.0f} | {p['margin']:+,.0f} | {p.get('colony', 0):,.0f} |")
    lines += ["", "Head to head (how often the row outscores the column at the same table):", "",
              "| | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    for n, row in zip(names, h2h_matrix(records, names)):
        lines.append(f"| {n} | " + " | ".join(row) + " |")
    lines += ["", "What they do (means per game):", "",
              "| entrant | plots | bought at auction ($) | M.U.L.E. mix F/E/S/C | money / land / goods | minerals bought S/C | pub |",
              "|---|---|---|---|---|---|---|"]
    for n in names:
        p = prof[n]
        mix = "/".join(f"{p['share_' + g] * 100:.0f}" for g in GOOD_NAMES)
        lines.append(f"| {n} | {p['plots']:.1f} | {p['auction_plots']:.1f} (${p['auction_paid']:,.0f}) | {mix} "
                     f"| {p['money']:,.0f} / {p['land']:,.0f} / {p['goods']:,.0f} "
                     f"| {p['smithore_bought']:.1f} / {p['crystite_bought']:.1f} | {p['pub']:.0f} |")
    lines += ["", "Why (how each differs most from the field):", ""]
    for n in names:
        lines.append(f"* **{n}**: " + ("; ".join(why(prof, n)) or "close to the field"))
    text = "\n".join(lines) + "\n"
    if md:
        with open(md, "w") as f:
            f.write(text)
    return text


# ---------------------------------------------------------------- command line
def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("--entrants", default="original,cunning,p:careful")
    run.add_argument("--games", type=int, default=40, help="tables (each played in 4 seat rotations)")
    run.add_argument("--mode", default="mixed", choices=["mixed", "gauntlet"])
    run.add_argument("--difficulty", default="standard", choices=[d.value for d in Difficulty])
    run.add_argument("--workers", type=int, default=2)
    run.add_argument("--seed", type=int, default=0)
    run.add_argument("--first-seed", type=int, default=1000)
    run.add_argument("--paired", action="store_true",
                     help="gauntlet: every entrant plays every seed (--games seeds each)")
    run.add_argument("--out", default=DEFAULT_OUT)
    run.add_argument("--slow", action="store_true", help="the core's auction classes (frame by frame)")
    run.add_argument("--engine", choices=("c", "python"), default=ai_duel.ENGINE, help="who runs the fast auctions: c (default; mule_game/sim/c_engine, the same games) or python")
    from mule_game.sim.approx import hybrid
    hybrid.add_arguments(run)
    rep = sub.add_parser("report")
    rep.add_argument("--sim", choices=("exact", "approx", "all"), default="exact",
                     help="which games to rate (default the exact ones)")
    rep.add_argument("--out", default=DEFAULT_OUT)
    rep.add_argument("--difficulty", default="all")
    rep.add_argument("--md", default=None)
    rep.add_argument("--no-ci", action="store_true")
    args = ap.parse_args(argv)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    if args.cmd == "run":
        ai_duel.use_engine(args.engine)
        if args.slow:
            ai_duel.use_slow_auctions()
        ai_duel.low_priority()
        entrants = [resolve(e.strip()) for e in args.entrants.split(",") if e.strip()]
        tasks = schedule(entrants, args.games, args.mode, args.seed, args.difficulty, args.first_seed,
                         args.paired)
        if args.sim != "exact":
            # approx: every table approximate; hybrid: every table approximate and
            # every --rebase-every-th table exact as well (the numbers to quote)
            tasks = [t + ("approx",) for t in tasks] + \
                    ([t + ("exact",) for i, t in enumerate(tasks) if (i // 4) % max(1, args.rebase_every) == 0]
                     if args.sim == "hybrid" else [])
        print(f"{len(tasks)} games ({len(tasks) // 4} tables x 4 rotations), {args.mode}, {args.difficulty}, "
              f"sim {args.sim}")
        run_tasks(tasks, args.out, args.workers)
        if args.sim != "exact":
            print(report(load_records(args.out, args.difficulty, "approx"),
                         f"League ({args.difficulty}, approximate games)", ci=False))
        if args.sim != "approx":
            print(report(load_records(args.out, args.difficulty), f"League ({args.difficulty})", ci=False))
    else:
        print(report(load_records(args.out, args.difficulty, args.sim), f"League ({args.difficulty})", md=args.md,
                     ci=not args.no_ci))


if __name__ == "__main__":
    main()
