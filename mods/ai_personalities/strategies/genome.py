"""A computer personality's genome: the numbers that drive every big decision
of a ``GenomeStrategy`` (see strategy.py).

``SPACE`` lists every gene with its range, its default (a sensible, careful
player) and what it does. A genome is a plain dict {gene: value}; genes it
leaves out take their defaults, values outside the range are clipped, so old
genome files keep working when genes are added.

Genome files (personalities/*.json) hold

    {"name": "Energy Baron", "description": "...", "genes": {...}, "stats": {...}}
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Gene:
    low: float
    high: float
    default: float
    kind: type = float          # int genes are rounded
    group: str = ""
    help: str = ""


SPACE: dict[str, Gene] = {
    # ------------------------------------------------ production (development)
    "pref_food": Gene(0.4, 2.5, 1.0, float, "production", "taste for food M.U.L.E.s (x value)"),
    "pref_energy": Gene(0.4, 2.5, 1.0, float, "production", "taste for energy M.U.L.E.s"),
    "pref_smithore": Gene(0.4, 2.5, 1.0, float, "production", "taste for smithore M.U.L.E.s"),
    "pref_crystite": Gene(0.4, 2.5, 1.0, float, "production", "taste for crystite M.U.L.E.s"),
    "food_safety": Gene(0, 4, 1, int, "production", "food units wanted above the need"),
    "energy_safety": Gene(0, 4, 1, int, "production", "energy units wanted above its M.U.L.E.s' use"),
    "short_food_premium": Gene(0, 200, 20, int, "production", "$ a missing food unit costs beyond its price"),
    "short_energy_premium": Gene(0, 300, 35, int, "production", "$ a missing energy unit costs beyond its price"),
    "surplus_keep": Gene(0.2, 1.0, 0.6, float, "production", "share of a surplus food/energy unit's price it counts"),
    "surplus_cap": Gene(30, 250, 60, int, "production", "a surplus unit counts at most this $"),
    "learning_weight": Gene(0.0, 2.0, 1.0, float, "production", "weight of the learning curve (3 of a good: +1 each)"),
    "neighbour_weight": Gene(0.0, 2.0, 1.0, float, "production", "weight of the +1 for an own neighbour of the same good"),
    "crystite_guess": Gene(0.3, 1.0, 0.67, float, "production", "how much a guessed crystite level is trusted"),
    "crystite_insight": Gene(0.0, 1.0, 0.0, float, "production", "(>0.5) crystite read from every map still "
                             "possible given the assays (mods/smart_ai/crystite.py) instead of the survey"),
    "carry_exact": Gene(0.0, 1.0, 0.0, float, "production", "(>0.5) food/energy carried to the next auction "
                        "counted exactly (less the need, then spoilage) instead of half / three quarters"),
    "fill_first": Gene(0.0, 1.0, 0.0, float, "production", "(>0.5) a M.U.L.E. on an empty plot before any "
                       "re-outfit (a turn has time for about 3 installs)"),
    "max_mules": Gene(2, 24, 24, int, "production", "the most M.U.L.E.s it runs"),
    "mule_min_gain": Gene(0, 200, 25, int, "production", "$ a new M.U.L.E. must gain over the game"),
    "reoutfit_margin": Gene(0, 250, 60, int, "production", "$ a re-outfit must gain beyond its cost"),
    "dev_cash_keep": Gene(0, 500, 40, int, "production", "money kept after buying a M.U.L.E."),
    "installs_per_turn": Gene(1, 6, 6, int, "production", "the most installs a turn (then the pub: time left pays)"),
    "horizon": Gene(0.4, 1.2, 1.0, float, "production", "x rounds left a M.U.L.E. is counted for"),
    # ------------------------------------------------ land
    "walk_penalty": Gene(0, 20, 6, int, "land", "$ per step from town when picking land"),
    "land_share": Gene(0.2, 1.6, 0.85, float, "land", "share of a plot's forecast earnings it bids"),
    "land_margin": Gene(0, 250, 20, int, "land", "pays up to $500 less this for the land itself"),
    "land_reserve": Gene(0, 700, 130, int, "land", "money kept after a land purchase (beyond a M.U.L.E.)"),
    "land_bluff": Gene(0.0, 1.0, 0.0, float, "land", "walks a richer rival up to this share of its limit"),
    "cluster_bonus": Gene(0, 120, 0, int, "land", "$ a plot is worth more for each own plot next to it "
                          "(room for the neighbour bonus)"),
    "room_bonus": Gene(0, 200, 0, int, "land", "$ a plot is worth more when its best good is one it already "
                       "runs (towards 3, 6, 9 of a good: the learning curve)"),
    "deny_share": Gene(0.0, 1.0, 0.0, float, "land", "land grant: counts this share of what the plot is "
                       "worth to the best rival (a plot taken is one they don't get)"),
    "unmuled_reserve": Gene(0.0, 1.0, 0.0, float, "land", "(>0.5) buys land only with money left for a "
                            "M.U.L.E. on every empty plot it has"),
    # ------------------------------------------------ market (goods auctions)
    "cash_target": Gene(0, 1500, 500, int, "market", "money it likes to hold after the auctions"),
    "mineral_markup": Gene(0, 30, 6, int, "market", "sells minerals to players at least this above the store"),
    "mineral_sell_ratio": Gene(0.6, 1.3, 0.95, float, "market", "sells to the store from this share of the hold value"),
    "spec_edge": Gene(0, 40, 12, int, "market", "speculation: buys at least this below the hold value"),
    "spec_budget": Gene(0.0, 1.0, 0.3, float, "market", "speculation: share of spare cash it may use"),
    "smithore_outlook": Gene(40, 140, 55, int, "market", "the smithore price it expects in the long run"),
    "pirate_aversion": Gene(0.0, 3.0, 1.0, float, "market", "x the pirates' risk when holding the stolen good"),
    "corner": Gene(0.0, 0.8, 0.3, float, "market", "market corner: share of money it may spend buying the store out"),
    "squeeze_premium": Gene(0, 90, 35, int, "market", "shortage squeeze: $ above the start price it asks"),
    "sell_patience": Gene(0.3, 3.0, 2.0, float, "market", "a seller's price comes down as clock^this"),
    "buy_patience": Gene(0.2, 3.0, 0.5, float, "market", "a buyer's price goes up as (1-clock)^this"),
    "ore_starve": Gene(0.0, 1.0, 0.0, float, "market", "keeps smithore from a store short of M.U.L.E.s (>0.5: on)"),
    "food_sell_deep": Gene(0, 3, 0, int, "market", "sells food down to this many below the need (rich in time)"),
    # ------------------------------------------------ style
    "noise": Gene(0.0, 0.6, 0.0, float, "style", "erratic: random spread on every valuation"),
    "species": Gene(0, 7, 0, int, "style", "species it plays as (world.model.Species: 0 Mechtron as the "
                    "original's computers, 5 Flapper: +$600 except on Tournament, luck while leading, "
                    "7 Humanoid: -$400 except on Tournament)"),
    # (last, so the older genomes' random draws stay as they were)
    "bid_wait": Gene(0.0, 1.0, 0.0, float, "market", "(>0.5) bids climbing for its food/energy: holds back "
                     "and sells late (mods/smart_ai/goods_auction.py BidWatch)"),
    # (league training, 2026-12: new tactics; 0 = off, the old behaviour)
    "land_late": Gene(-1.0, 1.0, 0.0, float, "land", "land-auction timing: the land share x (1 + this x "
                      "(round - 6.5) / 5.5) - above 0 bids more late, below 0 more early"),
    "leader_deny": Gene(0.0, 1.0, 0.0, float, "land", "land grant: counts this share of what the plot is "
                        "worth (above $500) to the leader (highest score so far) - deny the leader"),
    # (the adaptive champion, 2026-12: development by the cunning computer's whole-farm planner,
    #  mods/smart_ai/planner.py - each turn it re-plans which good every plot should make from the
    #  forecast prices, the colony's shortages, its crystite estimates and the learning curve, and
    #  re-outfits M.U.L.E.s when that pays; these genes are the planner's knobs)
    "adaptive": Gene(0.0, 1.0, 0.0, float, "adaptive", "(>0.5) M.U.L.E.s placed and re-outfitted by the "
                     "whole-farm planner (mods/smart_ai/planner.py) instead of one at a time"),
    "plan_switch": Gene(0, 300, 40, int, "adaptive", "planner: $ a re-outfit must gain beyond its cost"),
    "plan_short_energy": Gene(50, 450, 250, int, "adaptive", "planner: $ a missing energy unit costs"),
    "plan_short_food": Gene(0, 300, 100, int, "adaptive", "planner: $ a missing food unit costs"),
    "plan_food_safety": Gene(0, 5, 2, int, "adaptive", "planner: food units planned above the need"),
    "plan_energy_safety": Gene(0, 5, 2, int, "adaptive", "planner: energy units planned above the use"),
    "plan_smithore_now": Gene(0.0, 1.0, 0.5, float, "adaptive", "planner: smithore valued at this share of "
                              "today's price (the rest its long-run price)"),
    "plan_keep": Gene(0, 300, 40, int, "adaptive", "planner: money kept after a M.U.L.E. for the auctions"),
}

GENES = tuple(SPACE)


def defaults() -> dict:
    return {k: g.default for k, g in SPACE.items()}


def clip(genes: dict) -> dict:
    """Every gene in range (missing ones at their default, unknown ones dropped)."""
    out = {}
    for key, gene in SPACE.items():
        value = genes.get(key, gene.default)
        value = min(gene.high, max(gene.low, float(value)))
        out[key] = int(round(value)) if gene.kind is int else round(value, 4)
    return out


def random_genome(rng: random.Random) -> dict:
    return clip({k: rng.uniform(g.low, g.high) for k, g in SPACE.items()})


SPECIES_CHOICES = (0, 5, 7)          # the species that differ: Mechtron, Flapper, Humanoid
SWITCHES = ("crystite_insight", "carry_exact", "fill_first", "unmuled_reserve", "ore_starve", "adaptive")


def mutate(genes: dict, rng: random.Random, rate: float = 0.25, scale: float = 0.15) -> dict:
    """Each gene moves with chance `rate` by a normal step of `scale` x its range
    (the species jumps to another species, an on/off switch flips)."""
    out = dict(genes)
    moved = False
    for key, gene in SPACE.items():
        if rng.random() < rate:
            if key == "species":
                out[key] = rng.choice(SPECIES_CHOICES)
            elif key in SWITCHES and rng.random() < 0.5:
                out[key] = 0.0 if out.get(key, gene.default) > 0.5 else 1.0
            else:
                out[key] = out.get(key, gene.default) + rng.gauss(0, scale * (gene.high - gene.low))
            moved = True
    if not moved:
        key = rng.choice(GENES)
        gene = SPACE[key]
        out[key] = out.get(key, gene.default) + rng.gauss(0, scale * (gene.high - gene.low))
    return clip(out)


def crossover(a: dict, b: dict, rng: random.Random) -> dict:
    """Gene groups taken whole from one parent or the other."""
    groups = {g.group for g in SPACE.values()}
    pick = {group: rng.random() < 0.5 for group in groups}
    return clip({k: (a if pick[g.group] else b).get(k, g.default) for k, g in SPACE.items()})


def distance(a: dict, b: dict) -> float:
    """Normalised distance between two genomes (0..1 per gene, root mean square)."""
    total = 0.0
    for key, gene in SPACE.items():
        span = gene.high - gene.low or 1
        total += ((a.get(key, gene.default) - b.get(key, gene.default)) / span) ** 2
    return (total / len(SPACE)) ** 0.5


# ---------------------------------------------------------------- files
PERSONALITIES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "personalities")


def load(path: str) -> dict:
    """A personality file: {"name", "description", "genes" (clipped), ...}."""
    with open(path) as f:
        data = json.load(f)
    data["genes"] = clip(data.get("genes", {}))
    data.setdefault("name", os.path.splitext(os.path.basename(path))[0])
    data.setdefault("description", "")
    return data


def save(path: str, name: str, genes: dict, description: str = "", **extra) -> None:
    data = {"name": name, "description": description, "genes": clip(genes)}
    data.update(extra)
    with open(path, "w") as f:
        json.dump(data, f, indent=2, sort_keys=False)
        f.write("\n")


def personalities(folder: str = PERSONALITIES_DIR) -> dict[str, dict]:
    """Every personality file in the folder, by id (the file name)."""
    out = {}
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if name.endswith(".json"):
                try:
                    out[name[:-5]] = load(os.path.join(folder, name))
                except (ValueError, AttributeError, TypeError) as err:   # not a personality file
                    print(f"note: skipping {name} in the personalities folder ({err})")
    return out
