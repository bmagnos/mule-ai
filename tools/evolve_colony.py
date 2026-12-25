"""Train and test the colony-minded personalities: the **spoiler** (makes the
colony do as badly as possible) and the **helper** (as well as possible).

Neither is judged by its own score: the objective is the colony's total at
the end (the four players' scores added up - the number the game rates the
colony by after round 12: total // 20000 below 3 FAILED, 3-4 SURVIVED BARELY,
5 or more SUCCEEDED), measured against the same game with an original
computer in that seat (paired seeds: the same planet, the same luck until the
first different decision).

    python tools/evolve_colony.py evolve --objective spoil --minutes 60
    python tools/evolve_colony.py evolve --objective help --minutes 60
    python tools/evolve_colony.py test --objective spoil --games 200 [--others cunning,original,original]
    python tools/evolve_colony.py ablate --objective spoil --games 120
    python tools/evolve_colony.py show --objective spoil

Per game it also counts the harm (or help) along the way: rounds with a
colony shortage of food / energy / M.U.L.E.s (the status screen's message),
the other players' development turns shortened by a food shortage (and the
time lost), the M.U.L.E.s installed at the end, the starved colonies.

The search: a population of genomes, every generation all of them (and the
elites again) play the same fresh seeds (the subject's seat rotating), the
fitness is the mean colony change over every game a genome played; children
by crossover and mutation of the best. The archive (``--archive``, default
tools/league_results/colony_<objective>_<difficulty>.json) keeps every
genome's games and is checkpointed every generation; ``--export`` writes the
best distinct genomes as personality files.

Runs at idle priority (``--priority below``: below normal) with at most two
worker processes; ``--engine c`` (default) runs the auctions in the C
engine (mule_game/sim/c_engine: the same games, falls back to Python with a
notice when it is not built).
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import random
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from mule_game.sim import play_game                     # noqa: E402
from mule_game.world import turn                        # noqa: E402
from mule_game.world.model import Good                  # noqa: E402
from mods.ai_personalities.strategies import helper as H, spoiler as S   # noqa: E402

RESULTS = os.path.join(HERE, "league_results")
PERSONALITIES = os.path.join(ROOT, "mods", "ai_personalities", "personalities")
FULL_TIME = turn.FULL_TURN + turn.TURN_BONUS
RATING_DIVISOR = 20000


# ---------------------------------------------------------------- one game
class Subject:
    """A picklable entrant: builds the strategy once a game (per colony)."""

    def __init__(self, kind: str, genes: dict, seed: int, label: str):
        self.kind, self.genes, self.seed, self.label = kind, genes, seed, label
        self.made = {}

    @property
    def name(self):
        return self.label

    def __call__(self, colony, player):
        key = id(colony)
        if key not in self.made:
            cls = S.SpoilerStrategy if self.kind == "spoil" else H.HelperStrategy
            self.made = {key: cls(self.genes, seed=self.seed)}
        return self.made[key]


def measure(seed: int, difficulty: str, entrants: list, mode: str | None = None) -> dict:
    """One game; the colony's total and the harm/help along the way."""
    stats = {"short_turns": [0] * 4, "lost_time": [0] * 4, "food_short": 0, "energy_short": 0,
             "mule_short": 0, "store_mules_zero": 0}

    def observer(stage, colony, info=None):
        if stage == "land_auction":
            for pl in colony.players:
                t = turn.development_time(colony, pl)
                if t < FULL_TIME:
                    stats["short_turns"][pl.number] += 1
                    stats["lost_time"][pl.number] += FULL_TIME - t
        elif stage == "turn":
            if colony.store.mules == 0:
                stats["store_mules_zero"] += 1
        elif stage == "round":
            if Good.FOOD in colony.shortage_marks:
                stats["food_short"] += 1
            if Good.ENERGY in colony.shortage_marks:
                stats["energy_short"] += 1
            if colony.mule_shortage:
                stats["mule_short"] += 1

    r = play_game(seed, difficulty, entrants, observer=observer, mode=mode,
                  engine=os.environ.get("MULE_SIM_ENGINE", "c"))
    total = sum(r.scores)
    mules = sum(sum(row) for row in r.record["mules_by_round"][-1]) if r.record["mules_by_round"] else 0
    rated = r.rounds >= 12 and not r.starved
    return {"seed": seed, "scores": r.scores, "total": total,
            "rating": (total // RATING_DIVISOR) if rated else 0, "starved": r.starved, "rounds": r.rounds,
            "mules": mules, "species": r.record.get("species"), "seconds": r.seconds, **stats}


def _task(args):
    kind, genes, seed, seat, difficulty, others, tag = args[:7]
    mode = args[7] if len(args) > 7 else None          # "approx": the approximate auctions
    entrants = list(others)
    if kind == "entrant":                  # any league entrant in the seat (genes = its name)
        entrants.insert(seat, genes)
    elif kind is not None:
        entrants.insert(seat, Subject(kind, genes, seed * 4 + seat, kind))
    else:
        entrants.insert(seat, "original")
    out = measure(seed, difficulty, entrants, mode)
    out["seat"], out["tag"], out["others"] = seat, tag, list(others)
    return out


PRIORITY = {"idle": 0x40, "below": 0x4000}


def _worker_init(level: str = "below"):
    """Low priority: below normal by default, ``--priority idle`` for idle
    (the handle typed as a pointer: an int would cut the 64-bit
    pseudo-handle and the call would fail)."""
    from mule_game.sim.priority import set_priority
    set_priority(level)


class Runner:
    def __init__(self, workers: int, difficulty: str, others: list, cache_path: str, priority: str = "below"):
        self.difficulty, self.others = difficulty, list(others)
        self.pool = mp.get_context("spawn").Pool(min(4, max(1, workers)), initializer=_worker_init,
                                                 initargs=(priority,)) if workers > 1 else None
        if self.pool is None:
            _worker_init(priority)
        self.cache_path = cache_path
        self.base = {}
        if os.path.exists(cache_path):
            with open(cache_path) as f:
                self.base = json.load(f)

    def key(self, seed, seat, mode=None):
        return f"{self.difficulty}|{','.join(self.others)}|{seed}|{seat}" + ("|approx" if mode else "")

    def map(self, tasks):
        if self.pool is None:
            return [_task(t) for t in tasks]
        return self.pool.map(_task, tasks, chunksize=1)

    def baselines(self, pairs, mode=None):
        need = [(s, seat) for s, seat in pairs if self.key(s, seat, mode) not in self.base]
        if self.others == ["original"] * 3:      # every seat is the same game: play it once
            uniq = sorted({s for s, _ in need})
            res = self.map([(None, None, s, 0, self.difficulty, self.others, "base", mode) for s in uniq])
            for r in res:
                for seat in range(4):
                    self.base[self.key(r["seed"], seat, mode)] = r
        else:
            res = self.map([(None, None, s, seat, self.difficulty, self.others, "base", mode) for s, seat in need])
            for r in res:
                self.base[self.key(r["seed"], r["seat"], mode)] = r
        if need:
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.base, f)
            os.replace(tmp, self.cache_path)
        return [self.base[self.key(s, seat, mode)] for s, seat in pairs]

    def play(self, jobs, mode=None):
        """jobs: (kind, genes, seed, seat, tag) -> results paired with the baseline
        (``mode`` "approx": both played with the approximate auctions)."""
        base = self.baselines([(j[2], j[3]) for j in jobs], mode)
        res = self.map([(k, g, s, seat, self.difficulty, self.others, tag, mode) for k, g, s, seat, tag in jobs])
        for r, b in zip(res, base):
            r["base_total"], r["base_rating"] = b["total"], b["rating"]
            r["delta"] = r["total"] - b["total"]
            r["base"] = b
        return res

    def close(self):
        if self.pool is not None:
            self.pool.close()
            self.pool.join()


# ---------------------------------------------------------------- the search
def sign(objective):
    return -1 if objective == "spoil" else 1


def lib(objective):
    return S if objective == "spoil" else H


def archive_path(args):
    return args.archive or os.path.join(RESULTS, f"colony_{args.objective}_{args.difficulty}.json")


def fitness(entry, objective):
    """Mean colony change: the exact games if it has any, else the
    approximate ones (--sim approx / hybrid)."""
    d = entry["deltas"] or entry.get("approx_deltas", [])
    return sign(objective) * statistics.mean(d) if d else -1e9


def games_of(entry):
    return entry["deltas"] or entry.get("approx_deltas", [])


def evolve(args):
    L = lib(args.objective)
    path = archive_path(args)
    rng = random.Random(args.seed)
    arch = {"objective": args.objective, "difficulty": args.difficulty, "genomes": {}, "generation": 0,
            "next_seed": args.first_seed}
    if os.path.exists(path):
        with open(path) as f:
            arch = json.load(f)
    G = arch["genomes"]
    if not G:
        starts = [L.clip({})]
        for extra in args.start or []:
            starts.append(L.load(extra)["genes"])
        if args.objective == "spoil":
            d = S.defaults()
            starts += [S.clip({**d, "max_mules": 0, "burn_outfits": 3, "burn_last": 1}),      # burner
                       S.clip({**d, "hoard_food": 20, "hoard_energy": 20, "hoard_share": 0.9}),  # hoarder
                       S.clip({**d, "ore_buy": 50, "ore_premium": 40, "hog_store": 6}),          # M.U.L.E. starver
                       S.clip({**d, "bid_up": 0.95, "land_buy": 0.5})]                         # land war
            starts += [S.random_genome(rng) for _ in range(max(0, args.pop - len(starts)))]
        else:
            from mods.ai_personalities.strategies import genome as GG
            champ = GG.load(os.path.join(PERSONALITIES, "champion.json"))["genes"]
            starts.append(H.clip(champ))
            starts += [H.mutate(starts[-1], rng, 0.4, 0.2) for _ in range(args.pop - len(starts))]
        for i, genes in enumerate(starts[:args.pop]):
            G[f"g{i}"] = {"genes": genes, "deltas": [], "born": 0}
        arch["next_id"] = len(G)
    if G and args.start:                       # resuming: add these genomes as newcomers
        for extra in args.start:
            G[f"g{arch['next_id']}"] = {"genes": L.load(extra)["genes"] if extra.endswith(".json")
                                        else L.clip({}), "deltas": [], "born": arch["generation"]}
            arch["next_id"] += 1
    runner = Runner(args.workers, args.difficulty, args.others.split(","), cache_path(args), args.priority)
    t_end = time.time() + args.minutes * 60
    try:
        while time.time() < t_end:
            gen = arch["generation"]
            seeds = list(range(arch["next_seed"], arch["next_seed"] + args.games))
            arch["next_seed"] += args.games
            ranked = sorted(G, key=lambda k: fitness(G[k], args.objective), reverse=True)
            # who plays this generation: the elites and the newest children
            fresh = [k for k in G if not games_of(G[k])]
            elites = [k for k in ranked if games_of(G[k])][:args.elites]
            players = fresh + [k for k in elites if k not in fresh]
            approx = args.sim in ("approx", "hybrid")
            # --sim approx / hybrid: the generation plays approximately; an
            # entry with exact games keeps being judged (and re-played) exact
            exact_players = [k for k in players if not approx or G[k]["deltas"]]
            approx_players = [k for k in players if k not in exact_players]
            if args.sim == "hybrid" and gen % args.rebase_every == args.rebase_every - 1:
                for k in [k for k in ranked if not G[k]["deltas"] and G[k].get("approx_deltas")][:args.rebase_top]:
                    if k not in exact_players:
                        exact_players.append(k)
                    if k in approx_players:
                        approx_players.remove(k)
            t0 = time.time()
            res = []
            if exact_players:
                res += runner.play([(args.objective, G[k]["genes"], s, s % 4, k) for k in exact_players for s in seeds])
            if approx_players:
                for r in runner.play([(args.objective, G[k]["genes"], s, s % 4, k) for k in approx_players
                                      for s in seeds], "approx"):
                    r["approx"] = True
                    res.append(r)
            jobs = res
            for r in res:
                if r.get("approx"):
                    G[r["tag"]].setdefault("approx_deltas", []).append(r["delta"])
                else:
                    G[r["tag"]]["deltas"].append(r["delta"])
                    G[r["tag"]].setdefault("failed", []).append(int(r["rating"] < 3))
            ranked = sorted(G, key=lambda k: fitness(G[k], args.objective), reverse=True)
            best = ranked[0]
            print(f"gen {gen}: {len(jobs)} games in {time.time() - t0:.0f}s; best {best} "
                  f"{statistics.mean(games_of(G[best])):+.0f} over {len(games_of(G[best]))} games; "
                  f"top5 " + " ".join(f"{k}:{statistics.mean(games_of(G[k])):+.0f}/{len(games_of(G[k]))}"
                                      + ("" if G[k]["deltas"] else "~") for k in ranked[:5])
                  + f"  ({len(jobs) / max(1e-9, time.time() - t0):.1f} games/s)", flush=True)
            # children of the best (fitness-proportional by rank)
            parents = [k for k in ranked if len(games_of(G[k])) >= args.games][:max(2, args.elites)]
            for _ in range(args.pop - args.elites):
                a = G[rng.choice(parents)]["genes"]
                if rng.random() < 0.3:
                    child = L.crossover(a, G[rng.choice(parents)]["genes"], rng)
                    child = L.mutate(child, rng, 0.15, 0.1)
                else:
                    child = L.mutate(a, rng, 0.25, 0.15)
                name = f"g{arch['next_id']}"
                arch["next_id"] += 1
                G[name] = {"genes": child, "deltas": [], "born": gen + 1}
            # forget the losers (keep the archive small)
            keep = set(ranked[:40])
            for k in list(G):
                if games_of(G[k]) and k not in keep:
                    del G[k]
            arch["generation"] = gen + 1
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(arch, f, indent=1)
            os.replace(tmp, path)
    finally:
        runner.close()


def cache_path(args):
    """The baseline games (an original in the seat); one file per command and
    objective, so two runs at once never write the same file."""
    tag = "evolve_" + args.objective if args.command == "evolve" else "test"
    return os.path.join(RESULTS, f"colony_baseline_{args.difficulty}_{tag}.json")


def show(args):
    with open(archive_path(args)) as f:
        arch = json.load(f)
    G = arch["genomes"]
    ranked = sorted((k for k in G if G[k]["deltas"]), key=lambda k: fitness(G[k], args.objective), reverse=True)
    print(f"generation {arch['generation']}, {len(G)} genomes")
    for k in ranked[:args.top]:
        d = G[k]["deltas"]
        se = statistics.pstdev(d) / len(d) ** 0.5 if len(d) > 1 else 0
        print(f"{k}: {statistics.mean(d):+.0f} +-{se:.0f} ({len(d)} games, failed "
              f"{100 * statistics.mean(G[k].get('failed', [0])):.0f}%)")
        if args.genes:
            print("   ", json.dumps(G[k]["genes"]))


def export(args):
    """The best genomes that differ from each other (genes moved by at least
    ``--min-distance`` of their range, root mean square) - the distinct
    local optima - printed, and with ``--write`` saved as personality files
    (``<kind>.json`` the best, ``<kind>_2.json``... the variants)."""
    L = lib(args.objective)
    kind = "spoiler" if args.objective == "spoil" else "helper"
    with open(archive_path(args)) as f:
        arch = json.load(f)
    G = arch["genomes"]
    ranked = sorted((k for k in G if len(G[k]["deltas"]) >= args.min_games),
                    key=lambda k: fitness(G[k], args.objective), reverse=True)
    space = L.SPACE if args.objective == "spoil" else {**__import__(
        "mods.ai_personalities.strategies.genome", fromlist=["SPACE"]).SPACE, **H.SPACE}

    def dist(a, b):
        return (sum(((a.get(k, g.default) - b.get(k, g.default)) / ((g.high - g.low) or 1)) ** 2
                    for k, g in space.items()) / len(space)) ** 0.5
    chosen = []
    for k in ranked:
        if all(dist(G[k]["genes"], G[c]["genes"]) >= args.min_distance for c in chosen):
            chosen.append(k)
        if len(chosen) >= args.export:
            break
    for i, k in enumerate(chosen):
        d = G[k]["deltas"]
        print(f"{k}: {statistics.mean(d):+.0f} over {len(d)} games")
        print("   ", json.dumps(G[k]["genes"]))
        if args.write:
            name = kind if i == 0 else f"{kind}_{i + 1}"
            path = os.path.join(PERSONALITIES, name + ".json")
            data = {"name": kind.title() if i == 0 else f"{kind.title()} {i + 1}", "strategy": kind,
                    "description": args.description or "", "genes": G[k]["genes"],
                    "stats": {"genome": k, "games": len(d), "colony_change": round(statistics.mean(d)),
                              "difficulty": args.difficulty}}
            if os.path.exists(path):
                with open(path) as f:
                    old = json.load(f)
                data["description"] = args.description or old.get("description", "")
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
            print("    ->", path)


# ---------------------------------------------------------------- tests
def load_subject(args):
    L = lib(args.objective)
    path = args.genome or os.path.join(PERSONALITIES, ("spoiler" if args.objective == "spoil" else "helper") + ".json")
    return L.load(path)["genes"]


def summarize(res, title, subject_seat=True):
    n = len(res)
    d = [r["delta"] for r in res]
    base_total = statistics.mean(r["base_total"] for r in res)
    tot = statistics.mean(r["total"] for r in res)
    se = statistics.pstdev(d) / n ** 0.5
    def cat(x):
        return "failed" if x < 3 else ("survived" if x < 5 else "succeeded")
    cats = {c: [0, 0] for c in ("failed", "survived", "succeeded")}
    for r in res:
        cats[cat(r["base_rating"])][0] += 1
        cats[cat(r["rating"])][1] += 1
    def m(key, base=False):
        return statistics.mean((r["base"][key] if base else r[key]) for r in res)
    def others(r, base=False):
        src = r["base"] if base else r
        return [src["scores"][q] for q in range(4) if q != r["seat"]]
    def lost(r, base=False):
        src = r["base"] if base else r
        return sum(src["short_turns"][q] for q in range(4) if q != r["seat"])
    out = [f"### {title}", "",
           f"{n} games. Colony total {base_total:,.0f} -> {tot:,.0f} ({tot - base_total:+,.0f}, "
           f"{100 * (tot - base_total) / base_total:+.1f}%, +-{se:,.0f} s.e.)", "",
           "| | 4 originals (same seeds) | with it |", "|---|---|---|"]
    for c in cats:
        out.append(f"| colony {c} | {100 * cats[c][0] / n:.0f}% | {100 * cats[c][1] / n:.0f}% |")
    out.append(f"| rounds with a food shortage | {m('food_short', True):.2f} | {m('food_short'):.2f} |")
    out.append(f"| rounds with an energy shortage | {m('energy_short', True):.2f} | {m('energy_short'):.2f} |")
    out.append(f"| rounds with a M.U.L.E. shortage | {m('mule_short', True):.2f} | {m('mule_short'):.2f} |")
    out.append(f"| turns with the store out of M.U.L.E.s | {m('store_mules_zero', True):.2f} | "
               f"{m('store_mules_zero'):.2f} |")
    out.append(f"| others' food-shortened turns | {statistics.mean(lost(r, True) for r in res):.2f} | "
               f"{statistics.mean(lost(r) for r in res):.2f} |")
    out.append(f"| M.U.L.E.s at the end | {m('mules', True):.1f} | {m('mules'):.1f} |")
    out.append(f"| its seat's score | {statistics.mean(r['base']['scores'][r['seat']] for r in res):,.0f} | "
               f"{statistics.mean(r['scores'][r['seat']] for r in res):,.0f} |")
    out.append(f"| the others' mean score | {statistics.mean(statistics.mean(others(r, True)) for r in res):,.0f} | "
               f"{statistics.mean(statistics.mean(others(r)) for r in res):,.0f} |")
    out.append(f"| its seat wins | {100 * statistics.mean(int(max(range(4), key=lambda q: r['base']['scores'][q]) == r['seat']) for r in res):.0f}% | "
               f"{100 * statistics.mean(int(max(range(4), key=lambda q: r['scores'][q]) == r['seat']) for r in res):.0f}% |")
    labels = sorted(set(others_labels)) if (others_labels := (res[0].get("others") or [])) else []
    for name in labels:
        if name == "original" and len(labels) == 1:
            break
        def seat_of(r, name=name):
            ent = list(r["others"])
            ent.insert(r["seat"], "<subject>")
            return [q for q in range(4) if ent[q] == name]
        def mean_of(key, base, name=name):
            vals = []
            for r in res:
                src = r["base"] if base else r
                for q in seat_of(r):
                    if key == "score":
                        vals.append(src["scores"][q])
                    else:
                        vals.append(int(max(range(4), key=lambda x: src["scores"][x]) == q))
            return statistics.mean(vals) if vals else 0
        out.append(f"| {name}'s score | {mean_of('score', True):,.0f} | {mean_of('score', False):,.0f} |")
        out.append(f"| {name} wins | {100 * mean_of('win', True):.0f}% | {100 * mean_of('win', False):.0f}% |")
    out.append(f"| starved colonies | {sum(r['base']['starved'] for r in res)} | {sum(r['starved'] for r in res)} |")
    out.append("")
    return "\n".join(out)


def test(args):
    genes = args.subject if args.subject else load_subject(args)
    kind = "entrant" if args.subject else args.objective
    runner = Runner(args.workers, args.difficulty, args.others.split(","), cache_path(args), args.priority)
    seeds = list(range(args.first_seed, args.first_seed + args.games))
    try:
        res = runner.play([(kind, genes, s, s % 4, "test") for s in seeds])
    finally:
        runner.close()
    who = args.subject or ("Spoiler" if args.objective == "spoil" else "Helper")
    title = f"{who} + {args.others} ({args.difficulty})"
    text = summarize(res, title)
    print(text)
    if args.json:
        with open(args.json, "w") as f:
            json.dump(res, f)
    return res


def ablate(args):
    """Each tactic turned off in turn (the colony change with it off)."""
    L = lib(args.objective)
    genes = load_subject(args)
    runner = Runner(args.workers, args.difficulty, args.others.split(","), cache_path(args), args.priority)
    seeds = list(range(args.first_seed, args.first_seed + args.games))
    variants = {"full": genes}
    for name, off in L.TACTICS.items():
        variants[f"no {name}"] = L.clip({**genes, **off})
    variants = {k: v for k, v in variants.items() if k == "full" or v != genes}
    try:
        jobs = [(args.objective, g, s, s % 4, name) for name, g in variants.items() for s in seeds]
        res = runner.play(jobs)
    finally:
        runner.close()
    by = {}
    for r in res:
        by.setdefault(r["tag"], []).append(r)
    full = statistics.mean(r["delta"] for r in by["full"])
    print(f"| variant | colony change | s.e. | vs full | failed |\n|---|---|---|---|---|")
    for name, rs in by.items():
        d = [r["delta"] for r in rs]
        print(f"| {name} | {statistics.mean(d):+,.0f} | {statistics.pstdev(d) / len(d) ** 0.5:,.0f} | "
              f"{statistics.mean(d) - full:+,.0f} | {100 * statistics.mean(int(r['rating'] < 3) for r in rs):.0f}% |")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["evolve", "test", "ablate", "show", "export"])
    ap.add_argument("--objective", choices=["spoil", "help"], default="spoil")
    ap.add_argument("--difficulty", default="tournament")
    ap.add_argument("--others", default="original,original,original",
                    help="the other three seats (league entrant names)")
    ap.add_argument("--games", type=int, default=24)
    ap.add_argument("--pop", type=int, default=10)
    ap.add_argument("--elites", type=int, default=4)
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--priority", choices=["below", "idle"], default="idle")
    ap.add_argument("--sim", choices=("exact", "approx", "hybrid"), default="exact",
                    help="evolve: approx = approximate auctions (mule_game/sim/approx), hybrid = approximate "
                         "plus the best played exact every --rebase-every generations; tests are always exact")
    ap.add_argument("--rebase-every", type=int, default=5)
    ap.add_argument("--rebase-top", type=int, default=3)
    ap.add_argument("--engine", choices=("c", "python"), default=os.environ.get("MULE_SIM_ENGINE", "c"),
                    help="who runs the fast auctions: c (default; the same games) or python")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--first-seed", type=int, default=1000)
    ap.add_argument("--archive")
    ap.add_argument("--start", action="append")
    ap.add_argument("--genome")
    ap.add_argument("--subject", help="test: a league entrant (p:champion, cunning...) in the seat instead")
    ap.add_argument("--json")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--genes", action="store_true")
    ap.add_argument("--export", type=int, default=5)
    ap.add_argument("--min-games", type=int, default=48)
    ap.add_argument("--min-distance", type=float, default=0.15)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--description")
    args = ap.parse_args(argv)
    os.environ["MULE_SIM_ENGINE"] = args.engine          # (worker processes inherit it)
    os.makedirs(RESULTS, exist_ok=True)
    {"evolve": evolve, "test": test, "ablate": ablate, "show": show, "export": export}[args.command](args)


if __name__ == "__main__":
    main()
