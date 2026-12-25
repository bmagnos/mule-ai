"""Evolve computer personalities (mods/ai_personalities genomes) by playing
many league games, and keep the best of each style.

    python tools/evolve_ai.py [--minutes 90] [--difficulty standard] [--batch 8]
                              [--state tools/league_results/evolve_standard.json]
    python tools/evolve_ai.py --show [--state ...]          (the archive, best first)
    python tools/evolve_ai.py --export 8 [--state ...]      (write the best distinct
                                                             elites as personalities)

The search is MAP-Elites: an archive of cells, one per *style* of play, each
keeping the best genome found with that style. The style of a genome is
measured from its games (tools/ai_league.py records), not from its genes:

    mining   share of its M.U.L.E.-rounds on smithore + crystite: low / mid / high
    power    more energy than food M.U.L.E.s, or not
    land     plots bought at land auctions per game: none-ish / some / many
    trading  smithore + crystite units bought per game: few / many

Each generation makes ``--batch`` children (a parent picked from the archive
by fitness, mutated, sometimes crossed with another elite) and re-plays a few
of the best elites (their fitness is an average over more and more games, so a lucky
first table does not keep a cell). Every evaluation is one table - the genome
and three opponents (original players, elites of the archive, the cunning
computer, the hand-made archetypes) - in all four seat rotations on a new
seed. Fitness = the mean score margin over the other three (in $1000s) +
2 x (win share - 1/4).

Distinct cells are the local maxima: a cell's elite is the best genome found
that plays that way. The state is checkpointed after every generation;
running again resumes. Games go to <state>.games.jsonl (raw, not in git).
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
sys.path.insert(0, os.path.join(ROOT, "tools"))

import ai_duel                                                            # noqa: E402
import ai_league as L                                                     # noqa: E402
from mods.ai_personalities.strategies import genome as G                  # noqa: E402

DEFAULT_STATE = os.path.join(L.RESULTS_DIR, "evolve_standard.json")
STRONG = ("champion", "lucky", "baron", "homestead", "crystal", "broker", "trader", "grabber", "shark",
          "dynamo", "grocer", "contender", "powerlord", "adaptive")   # (--opponents personality: the named strong ones)
ARCHETYPES = ("careful", "baron", "hoarder", "gambler", "miner", "grabber",
              "saver", "trader", "erratic")
OPPONENTS = (("original", 0.45), ("elite", 0.35), ("cunning", 0.1), ("archetype", 0.1))


# ---------------------------------------------------------------- style and fitness
def style(stats: dict, species: int | None = None) -> str:
    """The style cell. With ``species`` (the Tournament search) the mining share
    is split into crystite (low / mid / high) and the species is a dimension."""
    land = "land-0" if stats["auction_plots"] < 0.5 else "land-1" if stats["auction_plots"] < 1.5 else "land-2"
    trade = "trader" if stats["smithore_bought"] + stats["crystite_bought"] >= 4 else "holder"
    power = "energy" if stats["share_energy"] > stats["share_food"] else "food"
    if species is not None:          # Tournament: crystite is everybody's money crop
        cr = stats["share_crystite"]
        c = "cry-low" if cr < 0.4 else "cry-mid" if cr < 0.65 else "cry-high"
        if stats["share_smithore"] > max(stats["share_energy"], stats["share_food"]):
            power = "smithore"
        a = stats["auction_plots"]
        land = "land-0" if a < 1.5 else "land-1" if a < 3 else "land-2"
        sp = {5: "flapper", 7: "humanoid"}.get(species, "mechtron")
        return "/".join((c, power, land, trade, sp))
    mining = stats["share_smithore"] + stats["share_crystite"]
    m = "mine-low" if mining < 0.4 else "mine-mid" if mining < 0.6 else "mine-high"
    return "/".join((m, power, land, trade))


def seat_stats(records: list[dict], who: str) -> dict:
    """Fitness parts and behaviour of entrant `who` over its games."""
    acc: dict[str, list] = {}
    for r in records:
        for p, name in enumerate(r["entrants"]):
            if name != who:
                continue
            others = [s for q, s in enumerate(r["scores"]) if q != p]
            top = max(r["scores"])
            leaders = [q for q, s in enumerate(r["scores"]) if s == top]
            mr = r["mule_rounds"][p]
            total = sum(mr) or 1
            row = {
                "margin": (r["scores"][p] - statistics.mean(others)) / 1000,
                "win": (1 / len(leaders)) if p in leaders else 0.0,
                "score": r["scores"][p],
                "auction_plots": len(r["land_bought"][p]),
                "smithore_bought": r["trades"]["smithore"]["bought"][p],
                "crystite_bought": r["trades"]["crystite"]["bought"][p],
            }
            for gi, gname in enumerate(L.GOOD_NAMES):
                row["share_" + gname] = mr[gi] / total
            for k, v in row.items():
                acc.setdefault(k, []).append(v)
    return {k: statistics.mean(v) for k, v in acc.items()} | {"games": len(acc.get("win", []))}


WIN_WEIGHT = 2.0                # --win-weight


def fitness(stats: dict) -> float:
    return stats["margin"] + WIN_WEIGHT * (stats["win"] - 0.25)


# ---------------------------------------------------------------- the archive
class Archive:
    def __init__(self, path: str):
        self.path = path
        self.cells: dict[str, dict] = {}         # style -> elite
        self.hall: list[dict] = []               # best genomes ever (any style), by fitness
        self.generation = 0
        self.next_id = 0
        self.games = 0
        self.seed_counter = 50000
        self.history: list = []
        if os.path.exists(path):
            with open(path) as f:
                data = json.load(f)
            self.__dict__.update({k: data[k] for k in ("cells", "hall", "generation", "next_id", "games",
                                                       "seed_counter", "history") if k in data})

    def restyle(self) -> None:
        """Re-sort every entry into the cells by the current style()."""
        entries = {e["id"]: e for e in list(self.cells.values()) + self.hall}
        self.cells = {}
        for e in sorted(entries.values(), key=lambda e: -e["fitness"]):
            e["style"] = style(e["stats"], G.clip(e["genes"])["species"] if SPECIES_STYLE else None)
            self.cells.setdefault(e["style"], e)

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({k: getattr(self, k) for k in ("cells", "hall", "generation", "next_id", "games",
                                                     "seed_counter", "history")}, f, indent=1)
        os.replace(tmp, self.path)

    def new_id(self) -> str:
        self.next_id += 1
        return f"g{self.next_id:05d}"

    def elites(self) -> list[dict]:
        return sorted(self.cells.values(), key=lambda e: -e["fitness"])

    def offer(self, entry: dict) -> bool:
        """Put an evaluated genome in its style's cell if it beats the elite there."""
        cell = entry["style"]
        old = self.cells.get(cell)
        placed = False
        if old is None or old["id"] == entry["id"] or entry["fitness"] > old["fitness"]:
            self.cells[cell] = entry
            placed = True
        hall = [h for h in self.hall if h["id"] != entry["id"]] + [entry]
        hall.sort(key=lambda e: -(e["fitness"] - 0.6 / max(1, e["games"]) ** 0.5))   # (a little caution for few games)
        self.hall = hall[:40]
        return placed


SPECIES_STYLE = False           # the Tournament search: crystite and species in the style


def merge(old: dict | None, stats: dict, genes: dict, entry_id: str, origin: str) -> dict:
    """An archive entry: its stats averaged over every game it played."""
    if old is not None:
        n0, n1 = old["games"], stats["games"]
        merged = {k: (old["stats"].get(k, 0) * n0 + stats.get(k, 0) * n1) / (n0 + n1)
                  for k in stats if k != "games"}
        merged["games"] = n0 + n1
        stats = merged
        origin = old.get("origin", origin)
    return {"id": entry_id, "genes": genes, "stats": stats, "games": stats["games"],
            "fitness": round(fitness(stats), 4),
            "style": style(stats, G.clip(genes)["species"] if SPECIES_STYLE else None), "origin": origin}


# ---------------------------------------------------------------- evolution
GAUNTLET_SHARE = 0.0            # --gauntlet: share of tables against three original players


def opponents(archive: Archive, rng: random.Random, exclude: str) -> list:
    if rng.random() < GAUNTLET_SHARE:
        return ["original"] * 3
    out = []
    elites = [e for e in archive.elites() if e["id"] != exclude] + \
             [h for h in archive.hall[:10] if h["id"] != exclude]
    for _ in range(3):
        r = rng.random()
        for kind, weight in OPPONENTS:
            r -= weight
            if r <= 0:
                break
        if kind == "elite" and elites:
            e = rng.choice(elites)
            out.append({"label": e["id"], "genes": e["genes"]})
        elif kind == "cunning":
            out.append("cunning")
        elif kind == "ruthless":
            out.append("cunning:ruthless")
        elif kind == "personality":
            out.append("p:" + rng.choice(STRONG))
        elif kind == "archetype":
            out.append("p:" + rng.choice(ARCHETYPES))
        else:
            out.append("original")
    return out


def table_tasks(candidate: dict, opps: list, seed: int, difficulty: str) -> list:
    table = [candidate] + opps
    return [(rot, seed, difficulty) for rot in L.rotations(table)]


SIM = "exact"                   # --sim exact|approx|hybrid (mule_game/sim/approx/hybrid.py)
REBASE = None                   # hybrid.Rebase: when to play the best exact


def _sim_tasks(tasks: list, sim: str | None) -> list:
    """The tasks played approximately (--sim approx / hybrid) or as they are."""
    if sim in ("approx", "hybrid"):
        return [t + ("approx",) for t in tasks]
    return tasks


def rebase(archive: Archive, pool, rng: random.Random, args, games_file: str) -> None:
    """Hybrid: the best of the hall and the cells (--rebase-top) play a table
    exact on a new seed; their exact results replace the approximate ones (an
    entry rebased once is played exact from then on, and only at rebases), so
    selection, the hall and the export rest on exact games. Prints how far
    the approximate fitness was from the exact one (the drift)."""
    top = sorted({e["id"]: e for e in archive.hall + archive.elites()}.values(), key=lambda e: -e["fitness"])
    top = top[:REBASE.top]
    tasks = []
    for c in top:
        archive.seed_counter += 1
        spec = {"label": c["id"], "genes": c["genes"]}
        for t in table_tasks(spec, opponents(archive, rng, c["id"]), archive.seed_counter, args.difficulty):
            tasks.append(t + ("exact",))
    t0 = time.time()
    records = [r for r in pool.imap_unordered(L._play_task, tasks, chunksize=1)]
    good = [r for r in records if "error" not in r]
    with open(games_file, "a") as f:
        for r in records:
            f.write(json.dumps(r, separators=(",", ":")) + "\n")
    archive.games += len(good)
    pairs = []
    for c in top:
        mine = [r for r in good if c["id"] in r["entrants"]]
        if not mine:
            continue
        stats = seat_stats(mine, c["id"])
        was_exact = c.get("sim", "exact") == "exact"
        entry = merge(c if was_exact else None, stats, c["genes"], c["id"], c.get("origin", ""))
        entry["sim"] = "exact"
        if not was_exact:
            entry["approx_fitness"] = c["fitness"]
            pairs.append((c["fitness"], fitness(stats)))
        for k, e in list(archive.cells.items()):
            if e["id"] == c["id"]:
                del archive.cells[k]
        archive.hall = [h for h in archive.hall if h["id"] != c["id"]]
        archive.offer(entry)
    drift = REBASE.note(pairs, f"gen {archive.generation}")
    print(f"  rebase: {len(good)} exact games in {time.time() - t0:.0f}s; "
          + (f"{drift['n']} new: approx fitness {drift['approx']:+.2f} -> exact {drift['exact']:+.2f} "
             f"(mean gap {drift['mean_abs_gap']:.2f}, rank corr {drift['rank_corr']})" if drift else "no new entries"),
          flush=True)


def pick_parent(archive: Archive, rng: random.Random) -> dict:
    pool = archive.elites() + archive.hall[:10]
    if not pool:
        return {"genes": G.defaults(), "id": "default"}
    k = min(len(pool), 3)
    contenders = rng.sample(pool, k)
    return max(contenders, key=lambda e: e["fitness"])


def evolve(args) -> None:
    ai_duel.low_priority()
    archive = Archive(args.state)
    archive.restyle()
    rng = random.Random(args.seed + archive.generation * 7919)
    games_file = args.state.replace(".json", "") + ".games.jsonl"
    import multiprocessing as mp
    pool = mp.get_context("spawn").Pool(min(L.MAX_WORKERS, args.workers), initializer=L._worker_init)
    deadline = time.time() + args.minutes * 60
    try:
        if not archive.cells:
            starts = args.start.split(",") if args.start else list(ARCHETYPES)
            if starts == ["all"]:
                starts = list(G.personalities())
            seeds = [(a, G.load(a if a.endswith(".json") else os.path.join(G.PERSONALITIES_DIR, a + ".json"))["genes"])
                     for a in starts]
            seeds += [(f"random{i}", G.random_genome(rng)) for i in range(args.batch)]
            candidates = [{"id": archive.new_id(), "genes": genes, "origin": origin} for origin, genes in seeds]
            reeval = []
        while time.time() < deadline:
            if archive.cells:
                candidates = []
                for _ in range(args.batch):
                    parent = pick_parent(archive, rng)
                    genes = parent["genes"]
                    origin = f"mutant of {parent['id']}"
                    if rng.random() < 0.3 and len(archive.cells) > 1:
                        other = rng.choice(archive.elites())
                        genes = G.crossover(genes, other["genes"], rng)
                        origin = f"cross {parent['id']} x {other['id']}"
                    genes = G.mutate(genes, rng, rate=rng.choice((0.1, 0.2, 0.35)), scale=rng.choice((0.06, 0.12, 0.25)))
                    candidates.append({"id": archive.new_id(), "genes": genes, "origin": origin})
                # re-play the best elites (and hall) with too few games
                top = sorted({e["id"]: e for e in archive.elites() + archive.hall[:8]}.values(),
                             key=lambda e: -e["fitness"])[:max(6, 2 * args.reeval)]
                firm = sorted(top, key=lambda e: (e["games"], -e["fitness"]))
                seen, reeval = set(), []
                for e in firm:
                    if SIM == "hybrid" and e.get("sim", "exact") == "exact":
                        continue                 # (rebased: played exact, at the rebases only)
                    if e["id"] not in seen and e["games"] < args.max_games:
                        seen.add(e["id"])
                        reeval.append({"id": e["id"], "genes": e["genes"], "origin": e.get("origin", "")})
                    if len(reeval) >= args.reeval:
                        break
            batch = candidates + reeval
            tasks, owner = [], {}
            if args.paired:                      # one planet for the whole generation
                archive.seed_counter += 1
            for c in batch:
                if not args.paired:
                    archive.seed_counter += 1
                spec = {"label": c["id"], "genes": c["genes"]}
                for t in table_tasks(spec, opponents(archive, rng, c["id"]), archive.seed_counter, args.difficulty):
                    tasks.append(t)
            t0 = time.time()
            tasks = _sim_tasks(tasks, SIM)
            records = [r for r in pool.imap_unordered(L._play_task, tasks, chunksize=1)]
            good = [r for r in records if "error" not in r]
            errors = [r for r in records if "error" in r]
            with open(games_file, "a") as f:
                for r in records:
                    f.write(json.dumps(r, separators=(",", ":")) + "\n")
            archive.games += len(good)
            placed = 0
            for c in batch:
                mine = [r for r in good if r["entrants"][0] == c["id"] or c["id"] in r["entrants"]]
                if not mine:
                    continue
                stats = seat_stats(mine, c["id"])
                old = next((e for e in list(archive.cells.values()) + archive.hall if e["id"] == c["id"]), None)
                entry = merge(old, stats, c["genes"], c["id"], c.get("origin", ""))
                if SIM != "exact":
                    entry["sim"] = "approx"
                if old is not None:          # its cell may change as games pile up
                    for k, e in list(archive.cells.items()):
                        if e["id"] == c["id"]:
                            del archive.cells[k]
                    for i, h in enumerate(archive.hall):
                        if h["id"] == c["id"]:
                            archive.hall[i] = entry
                placed += archive.offer(entry)
            archive.generation += 1
            if REBASE is not None and REBASE.due(archive.generation):
                rebase(archive, pool, rng, args, games_file)
            best = archive.hall[0] if archive.hall else None
            archive.history.append([archive.generation, archive.games, len(archive.cells),
                                    best["id"] if best else None, best["fitness"] if best else None])
            archive.save()
            print(f"gen {archive.generation:4d}: {len(good)} games in {time.time() - t0:.0f}s "
                  f"({len(errors)} errors), {placed} placed, {len(archive.cells)} cells, "
                  f"best {best['id']} {best['fitness']:+.2f} over {best['games']} games [{best['style']}]",
                  flush=True)
            if errors:
                print("  error:", errors[0].get("error"), errors[0].get("trace", "")[-400:], flush=True)
    finally:
        pool.close()
        pool.join()


# ---------------------------------------------------------------- results
def show(args) -> None:
    archive = Archive(args.state)
    print(f"generation {archive.generation}, {archive.games} games, {len(archive.cells)} cells")
    print("\ncells (local maxima, one per style):")
    for e in archive.elites():
        s = e["stats"]
        print(f"  {e['fitness']:+.2f} {e['id']} {e['games']:4d} games  win {s['win'] * 100:3.0f}%  "
              f"margin {s['margin'] * 1000:+6.0f}  {e['style']}" + ("  [approx]" if e.get("sim") == "approx" else ""))
    print("\nhall of fame:")
    for e in archive.hall[:15]:
        print(f"  {e['fitness']:+.2f} {e['id']} {e['games']:4d} games  {e['style']}  ({e.get('origin', '')})"
              + ("  [approx]" if e.get("sim") == "approx" else ""))


def export(args) -> list[dict]:
    """The best elites of distinct styles with enough games, written as
    personality files evolved_<n>.json (to be renamed by hand)."""
    archive = Archive(args.state)
    pool = [e for e in archive.elites() + archive.hall if e["games"] >= args.min_games
            and e.get("sim", "exact") == "exact"]           # (hybrid / approx runs: exact results only)
    pool.sort(key=lambda e: -e["fitness"])
    chosen, styles = [], set()
    for e in pool:
        if e["style"] in styles or any(G.distance(e["genes"], c["genes"]) < 0.08 for c in chosen):
            continue
        chosen.append(e)
        styles.add(e["style"])
        if len(chosen) >= args.export:
            break
    for i, e in enumerate(chosen, 1):
        path = os.path.join(G.PERSONALITIES_DIR, f"evolved_{i}.json")
        G.save(path, f"Evolved {i}", e["genes"], f"style {e['style']}", origin=f"evolve_ai {e['id']}",
               stats={k: round(v, 3) if isinstance(v, float) else v for k, v in e["stats"].items()})
        print(f"wrote {path}: {e['id']} {e['fitness']:+.2f} {e['style']}")
    return chosen


# ---------------------------------------------------------------- refine (per personality)
REFINE_STATE = os.path.join(L.RESULTS_DIR, "refine_tournament.json")
# refine: changes tried on every personality before the random mutants (the
# cunning computer's findings - mods/smart_ai - and the switches)
DIRECTED = (
    ("energy premium 250", {"short_energy_premium": 250}),
    ("energy premium 150 + safety 2", {"short_energy_premium": 150, "energy_safety": 2}),
    ("food premium 100", {"short_food_premium": 100}),
    ("bid_wait flipped", lambda g: {"bid_wait": 0.0 if g["bid_wait"] > 0.5 else 1.0}),
    ("map, carry-over, fill first on", {"crystite_insight": 1.0, "carry_exact": 1.0, "fill_first": 1.0}),
    ("unmuled_reserve flipped", lambda g: {"unmuled_reserve": 0.0 if g["unmuled_reserve"] > 0.5 else 1.0}),
    ("food safety +1", lambda g: {"food_safety": g["food_safety"] + 1}),
    ("land share x1.25", lambda g: {"land_share": g["land_share"] * 1.25}),
)


def game_score(r: dict, who: str) -> list[tuple]:
    """(seed, seat, f, win, margin_best, mule shares) of entrant `who` in one record:
    f = margin over the best other ($1000s) + WIN_WEIGHT x win."""
    out = []
    for p, name in enumerate(r["entrants"]):
        if name != who:
            continue
        sc = r["scores"]
        top = max(sc)
        leaders = [q for q, s in enumerate(sc) if s == top]
        win = (1 / len(leaders)) if p in leaders else 0.0
        best_other = max(s for q, s in enumerate(sc) if q != p)
        mr = r["mule_rounds"][p]
        tot = sum(mr) or 1
        out.append((r["seed"], p, (sc[p] - best_other) / 1000 + WIN_WEIGHT * win, win,
                    sc[p] - best_other, [m / tot for m in mr]))
    return out


def _paired(a: dict, b: dict) -> tuple[float, float, int]:
    """Mean and s.e. of a - b over the (seed, seat) games both played."""
    keys = sorted(set(a) & set(b))
    d = [a[k] - b[k] for k in keys]
    if len(d) < 2:
        return 0.0, 1e9, len(d)
    return statistics.mean(d), statistics.stdev(d) / len(d) ** 0.5, len(d)


def refine(args) -> None:
    """Each personality improved on its own: a (1 + lambda) search with paired
    racing against three original computers. Every round the incumbent and
    ``--batch`` mutants (species kept; the M.U.L.E. mix may move at most
    ``--style-tol`` from the incumbent's, so the personality keeps its style)
    play the same fresh seeds in all four seats (screen, ``--screen`` seeds);
    the best mutants that lead it play ``--confirm`` more fresh seeds, and a
    mutant replaces the incumbent only if it leads there by ``--z`` standard
    errors (paired). The state (incumbents, every accepted step) is in
    ``--refine-state``; running again resumes."""
    ai_duel.low_priority()
    names = args.refine.split(",")
    st = {"seed_counter": args.refine_first_seed, "games": 0, "rounds": 0, "personalities": {}}
    if os.path.exists(args.refine_state):
        with open(args.refine_state) as f:
            st = json.load(f)
    for n in names:
        if n not in st["personalities"]:
            genes = G.load(os.path.join(G.PERSONALITIES_DIR, n + ".json"))["genes"]
            st["personalities"][n] = {"genes": genes, "original": genes, "steps": [], "rounds": 0,
                                      "shares": None, "next": 0}
    rng = random.Random(args.seed + st["rounds"] * 7919)
    import multiprocessing as mp
    pool = mp.get_context("spawn").Pool(min(L.MAX_WORKERS, args.workers), initializer=L._worker_init)
    deadline = time.time() + args.minutes * 60
    games_file = args.refine_state.replace(".json", "") + ".games.jsonl"

    def play(specs: dict, seeds: list) -> dict:
        """label -> {(seed, seat): (f, win, margin, shares)}"""
        tasks = []
        for label, genes in specs.items():
            spec = {"label": label, "genes": genes}
            for s in seeds:
                tasks += table_tasks(spec, ["original"] * 3, s, args.difficulty)
        out = {label: {} for label in specs}
        errors = 0
        with open(games_file, "a") as fh:
            for r in pool.imap_unordered(L._play_task, tasks, chunksize=1):
                if "error" in r:
                    errors += 1
                    print("  error:", r.get("error"), r.get("trace", "")[-300:], flush=True)
                    continue
                fh.write(json.dumps({k: r[k] for k in ("seed", "entrants", "scores")}, separators=(",", ":")) + "\n")
                for label in specs:
                    for seed, p, f, win, m, shares in game_score(r, label):
                        out[label][(seed, p)] = (f, win, m, shares)
        st["games"] += len(tasks) - errors
        return out

    def fresh(n: int) -> list:
        seeds = list(range(st["seed_counter"], st["seed_counter"] + n))
        st["seed_counter"] += n
        return seeds

    def col(res: dict, i: int) -> dict:
        return {k: v[i] for k, v in res.items()}

    def shares_of(res: dict) -> list:
        rows = [v[3] for v in res.values()]
        return [statistics.mean(r[i] for r in rows) for i in range(4)] if rows else [0.25] * 4

    try:
        while time.time() < deadline:
            for name in names:
                if time.time() >= deadline:
                    break
                P = st["personalities"][name]
                inc = P["genes"]
                t0 = time.time()
                cands = {}
                todo = [(o, G.clip({**inc, **(patch(inc) if callable(patch) else patch)}))
                        for o, patch in DIRECTED if o not in P.setdefault("tried", [])]
                todo = [(o, g) for o, g in todo if g != inc]
                for i in range(args.batch):
                    if todo:                    # the directed patches first (each once)
                        origin, genes = todo.pop(0)
                        P["tried"].append(origin)
                    else:
                        genes = G.mutate(inc, rng, rate=rng.choice((0.06, 0.12, 0.2)),
                                         scale=rng.choice((0.05, 0.1, 0.2)))
                        genes["species"] = inc["species"]
                        origin = "mutant"
                    P["next"] += 1
                    cands[f"{name}-r{P['rounds']}c{i}"] = (genes, origin)
                specs = {f"{name}-inc": inc} | {k: g for k, (g, _o) in cands.items()}
                res = play(specs, fresh(args.screen))
                base = res[f"{name}-inc"]
                base_shares = shares_of(base)
                P["shares"] = base_shares
                ranked = []
                for k, (genes, origin) in cands.items():
                    d, se, n = _paired(col(res[k], 0), col(base, 0))
                    drift = sum(abs(a - b) for a, b in zip(shares_of(res[k]), base_shares))
                    ok = drift <= args.style_tol
                    ranked.append((d, k, se, drift, ok))
                ranked.sort(reverse=True)
                inc_win = statistics.mean(col(base, 1).values())
                line = (f"[{name} r{P['rounds']}] inc win {inc_win * 100:4.1f}% | screen "
                        + " ".join(f"{d:+.2f}{'' if ok else '(style)'}" for d, k, se, dr, ok in ranked))
                finalists = [(d, k) for d, k, se, dr, ok in ranked if ok and d > 0][:args.finalists]
                accepted = None
                if finalists:
                    specs2 = {f"{name}-inc": inc} | {k: cands[k][0] for _d, k in finalists}
                    res2 = play(specs2, fresh(args.confirm))
                    base2 = res2[f"{name}-inc"]
                    best = None
                    for d1, k in finalists:
                        d2, se2, n2 = _paired(col(res2[k], 0), col(base2, 0))
                        dw, _sw, _n = _paired(col(res2[k], 1), col(base2, 1))
                        line += f" | confirm {k}: {d2:+.2f} +- {se2:.2f} (win {dw * 100:+.1f})"
                        if d2 > args.z * se2 and (best is None or d2 > best[0]):
                            best = (d2, k, se2, dw, d1)
                    if best is not None:
                        d2, k, se2, dw, d1 = best
                        accepted = k
                        P["steps"].append({"round": P["rounds"], "id": k, "origin": cands[k][1], "screen": round(d1, 3),
                                           "confirm": round(d2, 3), "se": round(se2, 3), "win_diff": round(dw, 4),
                                           "games": st["games"], "genes_before": inc})
                        P["genes"] = cands[k][0]
                P["rounds"] += 1
                st["rounds"] += 1
                tmp = args.refine_state + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(st, f, indent=1)
                os.replace(tmp, args.refine_state)
                print(line + (f" -> ACCEPT {accepted}" if accepted else "")
                      + f"  ({time.time() - t0:.0f}s, {st['games']} games)", flush=True)
    finally:
        pool.close()
        pool.join()


# ---------------------------------------------------------------- league (advanced computers against each other)
LEAGUE_STATE = os.path.join(L.RESULTS_DIR, "evolve_league.json")
FORCE: dict = {}                # league --force: genes every child gets (e.g. adaptive=1)
LEAGUE_OPPONENTS = (("personality", 0.3), ("elite", 0.35), ("cunning", 0.1), ("ruthless", 0.1),
                    ("archetype", 0.05), ("original", 0.1))
# the fixed benchmark: the same planets and tables every time (paired over the whole run)
BENCH_TABLES = (("cunning", "p:champion", "p:broker"), ("cunning:ruthless", "p:baron", "p:crystal"),
                ("p:lucky", "p:homestead", "p:trader"), ("p:shark", "p:dynamo", "cunning"),
                ("original", "original", "original"))
BENCH_FIRST_SEED = 160000
BENCH_SETS = {
    1: BENCH_TABLES,
    # (set 2, the adaptive champion's: the league's winners and the cunning computer at most tables)
    2: (("p:contender", "p:powerlord", "cunning"), ("p:champion", "cunning:ruthless", "p:broker"),
        ("p:contender", "p:baron", "p:lucky"), ("p:powerlord", "p:homestead", "cunning"),
        ("original", "original", "original")),
}


def wild(genes: dict, rng: random.Random) -> tuple[dict, str]:
    """Bigger variance: a fresh random genome, a heavy mutation, or an extreme style."""
    r = rng.random()
    if r < 0.35:
        return G.random_genome(rng), "wild: random"
    if r < 0.7:
        return G.mutate(genes, rng, rate=0.5, scale=0.35), "wild: heavy mutation"
    g = dict(genes)
    good = rng.choice(("food", "energy", "smithore", "crystite"))
    for k in ("pref_food", "pref_energy", "pref_smithore", "pref_crystite"):
        g[k] = rng.uniform(0.4, 1.0)
    g["pref_" + good] = rng.uniform(1.8, 2.5)
    for k in G.SWITCHES + ("bid_wait",):
        if rng.random() < 0.3:
            g[k] = 0.0 if g.get(k, 0) > 0.5 else 1.0
    g["species"] = rng.choice(G.SPECIES_CHOICES)
    return G.clip(g), f"wild: {good} specialist"


def bench_tasks(spec: dict, seeds: int, difficulty: str) -> list:
    tasks = []
    for i, opps in enumerate(BENCH_TABLES):
        for s in range(seeds):
            tasks += table_tasks(spec, list(opps), BENCH_FIRST_SEED + i * 1000 + s, difficulty)
    return tasks


def league(args) -> None:
    """Population training among the advanced computers: every generation
    ``--batch`` children (some wild) and the least-played elites play the same
    ``--tables`` tables (opponents drawn from the named personalities, the
    archive's elites and hall of fame, the cunning computer at both levels, a
    few archetypes and original tables as a floor), each in all four seats.
    MAP-Elites cells keep the styles apart. Every ``--bench-every``
    generations the best of the hall play a fixed benchmark (the same planets
    and tables all run long); when the benchmark has not improved for
    ``--stall`` checks, an exploiter phase starts: for ``--exploit-gens``
    generations the benchmark leader sits at every table (counter-strategies
    pay), with a burst of wild genomes."""
    global OPPONENTS, FORCE, BENCH_TABLES
    FORCE = {k: float(v) for k, v in (x.split("=") for x in args.force.split(","))} if args.force else {}
    BENCH_TABLES = BENCH_SETS[args.bench_set]
    ai_duel.low_priority()
    archive = Archive(args.state)
    archive.restyle()
    extra = archive.__dict__.setdefault("league", {"bench": {}, "best_bench": None, "stall": 0, "exploit": 0,
                                                    "leader": None, "log": []})
    if os.path.exists(args.state):
        with open(args.state) as f:
            extra.update(json.load(f).get("league", {}))
    rng = random.Random(args.seed + archive.generation * 7919)
    games_file = args.state.replace(".json", "") + ".games.jsonl"
    import multiprocessing as mp
    pool = mp.get_context("spawn").Pool(min(L.MAX_WORKERS, args.workers), initializer=L._worker_init)
    deadline = time.time() + args.minutes * 60
    base_mix = tuple((k, float(w)) for k, w in (x.split(":") for x in args.opponents.split(","))) \
        if args.opponents else LEAGUE_OPPONENTS

    def save():
        archive.save()
        with open(args.state) as f:
            data = json.load(f)
        data["league"] = extra
        with open(args.state + ".tmp", "w") as f:
            json.dump(data, f, indent=1)
        os.replace(args.state + ".tmp", args.state)

    def play(tasks):
        records = list(pool.imap_unordered(L._play_task, tasks, chunksize=1))
        with open(games_file, "a") as f:
            for r in records:
                f.write(json.dumps(r, separators=(",", ":")) + "\n")
        good = [r for r in records if "error" not in r]
        bad = [r for r in records if "error" in r]
        if bad:
            print("  error:", bad[0].get("error"), bad[0].get("trace", "")[-400:], flush=True)
        archive.games += len(good)
        return good

    def bench():
        pool_e = {e["id"]: e for e in archive.hall[:12] + archive.elites()}
        ranked = sorted((e for e in pool_e.values() if e["games"] >= args.min_games),
                        key=lambda e: -(e["fitness"] - 0.6 / max(1, e["games"]) ** 0.5))
        todo = [e for e in ranked if e["id"] not in extra["bench"]][:args.bench_top]
        if todo:
            tasks = []
            for e in todo:
                tasks += bench_tasks({"label": e["id"], "genes": e["genes"]}, args.bench_seeds, args.difficulty)
            good = play(tasks)
            for e in todo:
                mine = [r for r in good if e["id"] in r["entrants"]]
                orig = [r for r in mine if r["entrants"].count("original") == 3]
                st = seat_stats(mine, e["id"])
                extra["bench"][e["id"]] = {"fitness": round(fitness(st), 4), "win": round(st["win"], 4),
                                           "margin": round(st["margin"], 4), "games": st["games"],
                                           "floor_win": round(seat_stats(orig, e["id"])["win"], 4) if orig else None,
                                           "genes": e["genes"], "style": e["style"], "gen": archive.generation}
        best = max(extra["bench"].items(), key=lambda kv: kv[1]["fitness"]) if extra["bench"] else None
        improved = best is not None and (extra["best_bench"] is None
                                         or best[1]["fitness"] > extra["best_bench"][1] + args.bench_gain)
        if improved:
            extra["best_bench"] = [best[0], best[1]["fitness"]]
            extra["stall"] = 0
        else:
            extra["stall"] += 1
        extra["leader"] = extra["best_bench"][0] if extra["best_bench"] else None
        extra["log"].append([archive.generation, archive.games, extra["best_bench"], extra["stall"],
                             [(e["id"], extra["bench"][e["id"]]["fitness"]) for e in todo]])
        print("  bench: " + " ".join(f"{e['id']} {extra['bench'][e['id']]['fitness']:+.2f} "
                                     f"(win {extra['bench'][e['id']]['win'] * 100:.0f}%, floor "
                                     f"{(extra['bench'][e['id']]['floor_win'] or 0) * 100:.0f}%)" for e in todo)
              + f" | best {extra['best_bench']} stall {extra['stall']}", flush=True)
        if extra["stall"] >= args.stall and extra["exploit"] <= 0:
            extra["exploit"] = args.exploit_gens
            extra["stall"] = 0
            print(f"  stalled: exploiter phase for {args.exploit_gens} generations against "
                  f"{extra['leader']}, wild genomes injected", flush=True)

    try:
        if not archive.cells:
            starts = args.start.split(",") if args.start else list(STRONG) + ["careful"]
            seeds = []
            for a in starts:
                path = a if a.endswith(".json") else os.path.join(G.PERSONALITIES_DIR, a + ".json")
                seeds.append((a, G.load(path)["genes"]))
            seeds += [wild(G.defaults(), rng) [::-1] for _ in range(args.batch)]
            first = [{"id": archive.new_id(), "genes": G.clip({**g, **FORCE}), "origin": str(o)} for o, g in seeds]
        else:
            first = None
        while time.time() < deadline:
            exploit = extra["exploit"] > 0 and extra["leader"] in extra["bench"]
            if first is not None:
                candidates, reeval, first = first, [], None
            else:
                candidates = []
                n_wild = round(args.batch * (args.wild * (3 if exploit else 1)))
                for i in range(args.batch):
                    parent = pick_parent(archive, rng)
                    genes, origin = parent["genes"], f"mutant of {parent['id']}"
                    if i < n_wild:
                        genes, origin = wild(genes, rng)
                    else:
                        if rng.random() < 0.3 and len(archive.cells) > 1:
                            other = rng.choice(archive.elites())
                            genes = G.crossover(genes, other["genes"], rng)
                            origin = f"cross {parent['id']} x {other['id']}"
                        genes = G.mutate(genes, rng, rate=rng.choice((0.1, 0.2, 0.35)),
                                         scale=rng.choice((0.06, 0.12, 0.25, 0.35)))
                    if FORCE:
                        genes = G.clip({**genes, **FORCE})
                    candidates.append({"id": archive.new_id(), "genes": genes, "origin": origin})
                top = sorted({e["id"]: e for e in archive.elites() + archive.hall[:10]}.values(),
                             key=lambda e: -e["fitness"])[:max(8, 2 * args.reeval)]
                reeval = [{"id": e["id"], "genes": e["genes"], "origin": e.get("origin", "")}
                          for e in sorted(top, key=lambda e: e["games"]) if e["games"] < args.max_games][:args.reeval]
            # the generation's tables: the same opponents and planets for every genome
            OPPONENTS = base_mix
            tables = []
            for _ in range(args.tables):
                opps = opponents(archive, rng, "")
                if exploit:
                    lead = extra["bench"][extra["leader"]]
                    opps[0] = {"label": extra["leader"], "genes": lead["genes"]}
                archive.seed_counter += 1
                tables.append((opps, archive.seed_counter))
            batch = candidates + reeval
            tasks = []
            for c in batch:
                spec = {"label": c["id"], "genes": c["genes"]}
                for opps, seed in tables:
                    opps = [o for o in opps]
                    if any(isinstance(o, dict) and o["label"] == c["id"] for o in opps):
                        opps = [("p:champion" if isinstance(o, dict) and o["label"] == c["id"] else o) for o in opps]
                    tasks += table_tasks(spec, opps, seed, args.difficulty)
            t0 = time.time()
            good = play(tasks)
            placed = 0
            for c in batch:
                mine = [r for r in good if r["entrants"].count(c["id"]) == 1 and
                        any(r["entrants"][p] == c["id"] for p in range(4))]
                mine = [r for r in mine if r["seed"] in {s for _o, s in tables}]
                if not mine:
                    continue
                stats = seat_stats(mine, c["id"])
                old = next((e for e in list(archive.cells.values()) + archive.hall if e["id"] == c["id"]), None)
                entry = merge(old, stats, c["genes"], c["id"], c.get("origin", ""))
                if old is not None:
                    for k, e in list(archive.cells.items()):
                        if e["id"] == c["id"]:
                            del archive.cells[k]
                    archive.hall = [h for h in archive.hall if h["id"] != c["id"]]
                placed += archive.offer(entry)
            archive.generation += 1
            if exploit:
                extra["exploit"] -= 1
            best = archive.hall[0] if archive.hall else None
            archive.history.append([archive.generation, archive.games, len(archive.cells),
                                    best["id"] if best else None, best["fitness"] if best else None])
            print(f"gen {archive.generation:4d}{' [exploit ' + extra['leader'] + ']' if exploit else ''}: "
                  f"{len(good)} games in {time.time() - t0:.0f}s ({len(good) / max(1e-9, time.time() - t0):.1f}/s), "
                  f"{placed} placed, {len(archive.cells)} cells, best {best['id']} {best['fitness']:+.2f} "
                  f"over {best['games']} games [{best['style']}] ({best.get('origin', '')[:40]})", flush=True)
            if archive.generation % args.bench_every == 0:
                bench()
            save()
    finally:
        pool.close()
        pool.join()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refine", default="", help="personality ids (comma separated): improve each against three "
                    "original computers, keeping its style (see refine())")
    ap.add_argument("--refine-state", default=REFINE_STATE)
    ap.add_argument("--league", action="store_true", help="population training among the advanced computers "
                    "(see league())")
    ap.add_argument("--tables", type=int, default=3, help="league: tables per generation (x4 seats)")
    ap.add_argument("--wild", type=float, default=0.2, help="league: share of wild children")
    ap.add_argument("--bench-every", type=int, default=4)
    ap.add_argument("--bench-top", type=int, default=3)
    ap.add_argument("--bench-seeds", type=int, default=6, help="league: seeds per benchmark table (x4 seats)")
    ap.add_argument("--bench-gain", type=float, default=0.15)
    ap.add_argument("--stall", type=int, default=4, help="league: benchmarks without a gain before an exploiter phase")
    ap.add_argument("--exploit-gens", type=int, default=8)
    ap.add_argument("--force", default="", help="league: genes every genome gets, e.g. adaptive=1")
    ap.add_argument("--bench-set", type=int, default=1, choices=(1, 2), help="league: the benchmark's tables")
    ap.add_argument("--refine-first-seed", type=int, default=200000)
    ap.add_argument("--screen", type=int, default=8, help="refine: seeds (x4 seats) of the screen")
    ap.add_argument("--confirm", type=int, default=32, help="refine: fresh seeds (x4 seats) of the confirmation")
    ap.add_argument("--finalists", type=int, default=2)
    ap.add_argument("--z", type=float, default=1.64, help="refine: a mutant's lead in the confirmation, in s.e.")
    ap.add_argument("--style-tol", type=float, default=0.2, help="refine: most a mutant's M.U.L.E. mix (F/E/S/C "
                    "shares, sum of the differences) may move from the incumbent's")
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--difficulty", default="standard")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--reeval", type=int, default=3)
    ap.add_argument("--max-games", type=int, default=64, help="stop re-playing an elite after this many games")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--export", type=int, default=0)
    ap.add_argument("--min-games", type=int, default=16)
    ap.add_argument("--slow", action="store_true", help="the core's auction classes (frame by frame)")
    ap.add_argument("--engine", choices=("c", "python"), default=ai_duel.ENGINE, help="who runs the fast auctions: c (default; mule_game/sim/c_engine, the same games) or python")
    ap.add_argument("--start", default="", help="personalities the first generation starts from "
                    "(comma separated ids or genome file paths, or 'all'; default the archetypes)")
    ap.add_argument("--paired", action="store_true", help="every genome of a generation on the same seed")
    ap.add_argument("--gauntlet", type=float, default=0.0,
                    help="share of tables against three original players (else opponents drawn as usual)")
    ap.add_argument("--opponents", default="", help="the opponent mix, e.g. personality:0.4,elite:0.3,"
                    "cunning:0.1,ruthless:0.1,original:0.1 (kinds: original, elite, cunning, ruthless, "
                    "personality, archetype; default original:0.45,elite:0.35,cunning:0.1,archetype:0.1)")
    ap.add_argument("--win-weight", type=float, default=2.0, help="fitness = margin ($1000s) + this x (win - 1/4)")
    from mule_game.sim.approx import hybrid
    hybrid.add_arguments(ap)
    args = ap.parse_args(argv)
    global WIN_WEIGHT, GAUNTLET_SHARE, SPECIES_STYLE, SIM, REBASE
    SIM = args.sim
    REBASE = hybrid.Rebase(args.sim, args.rebase_every, args.rebase_top)
    WIN_WEIGHT, GAUNTLET_SHARE = args.win_weight, args.gauntlet
    if args.opponents:
        global OPPONENTS
        OPPONENTS = tuple((k, float(w)) for k, w in (x.split(":") for x in args.opponents.split(",")))
    SPECIES_STYLE = args.difficulty == "tournament"
    if args.state == DEFAULT_STATE and args.difficulty != "standard":
        args.state = os.path.join(L.RESULTS_DIR, f"evolve_{args.difficulty}.json")
    ai_duel.use_engine(args.engine)
    if args.slow:
        ai_duel.use_slow_auctions()
    os.makedirs(L.RESULTS_DIR, exist_ok=True)
    if args.league:
        if args.state == DEFAULT_STATE or args.state.endswith("evolve_tournament.json"):
            args.state = LEAGUE_STATE
        league(args)
    elif args.refine:
        refine(args)
    elif args.show:
        show(args)
    elif args.export:
        export(args)
    else:
        evolve(args)


if __name__ == "__main__":
    main()
