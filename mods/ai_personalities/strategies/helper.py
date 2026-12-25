"""``HelperStrategy``: a computer player that plays for the colony as a whole,
not for its own win - the highest colony total and rating, the fewest
shortages and shortened turns, the most M.U.L.E.s for everybody.

It is the genome strategy (``GenomeStrategy``, every gene of genome.py
trainable) with colony-minded tactics on top, each driven by a gene of
``SPACE`` below (``tools/evolve_colony.py --objective help`` trains them on
the colony total, not on its own score):

* **Produce what the colony lacks** (``colony_weight``): before each install
  it forecasts the colony's food, energy and M.U.L.E. balance (everybody's
  stocks, M.U.L.E.s and need, the store's stock) and raises its taste for
  the goods the colony will be short of.
* **Feed the store's M.U.L.E. factory** (``ore_to_store``): sells its
  smithore to the store at its bid while the store has fewer than
  ``mule_target`` M.U.L.E.s (2 units make one).
* **Share the surplus** (``share_surplus``): food and energy above its own
  safety stock go at the store's bid at once, to whoever is short (no
  squeeze); with ``fair`` it never corners a market, speculates or bluffs at
  the land auctions (no price wars that drain the others).
* **Fill the land** (``fill_empty``): a M.U.L.E. on every empty plot before
  any re-outfit, so no plot it owns stands idle.
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass

from mule_game.world import store as store_rules
from mule_game.world.model import Good

from . import genome as G
from .strategy import GenomeStrategy, Plan, shortfall, store_lines


@dataclass(frozen=True)
class Gene:
    low: float
    high: float
    default: float
    kind: type = float
    help: str = ""


SPACE: dict[str, Gene] = {
    "colony_weight": Gene(0, 3, 1.0, float, "x the colony's shortage of a good added to its taste for it"),
    "ore_to_store": Gene(0, 1, 1, float, "(>0.5) sells smithore to the store while it is short of M.U.L.E.s"),
    "mule_target": Gene(0, 14, 8, int, "store M.U.L.E.s below which it feeds the store smithore"),
    "share_surplus": Gene(0, 1, 1, float, "(>0.5) food/energy surplus sold at the store's bid at once"),
    "fair": Gene(0, 1, 1, float, "(>0.5) no corners, squeezes, speculation or land bluffs"),
    "fill_empty": Gene(0, 1, 1, float, "(>0.5) a M.U.L.E. on every empty plot before re-outfits"),
}
HELPER_SWITCHES = ("ore_to_store", "share_surplus", "fair", "fill_empty")
TACTICS: dict[str, dict] = {
    "colony_needs": {"colony_weight": 0},
    "feed_store": {"ore_to_store": 0},
    "share_surplus": {"share_surplus": 0},
    "fair_play": {"fair": 0},
    "fill_land": {"fill_empty": 0},
}


def clip(genes: dict) -> dict:
    """Helper genes and genome genes together (one flat dict)."""
    out = G.clip(genes)
    for key, gene in SPACE.items():
        value = min(gene.high, max(gene.low, float(genes.get(key, gene.default))))
        out[key] = int(round(value)) if gene.kind is int else round(value, 4)
    return out


def defaults() -> dict:
    return clip({})


def mutate(genes: dict, rng: random.Random, rate: float = 0.2, scale: float = 0.15) -> dict:
    out = G.mutate({k: v for k, v in genes.items() if k in G.SPACE}, rng, rate, scale)
    for key, gene in SPACE.items():
        value = genes.get(key, gene.default)
        if rng.random() < rate:
            if key in HELPER_SWITCHES and rng.random() < 0.5:
                value = 0.0 if value > 0.5 else 1.0
            else:
                value = value + rng.gauss(0, scale * (gene.high - gene.low))
        out[key] = value
    return clip(out)


def crossover(a: dict, b: dict, rng: random.Random) -> dict:
    base = G.crossover(a, b, rng)
    for key in SPACE:
        base[key] = (a if rng.random() < 0.5 else b).get(key, SPACE[key].default)
    return clip(base)


def load(path: str) -> dict:
    with open(path) as f:
        data = json.load(f)
    data["genes"] = clip(data.get("genes", {}))
    data.setdefault("name", os.path.splitext(os.path.basename(path))[0])
    return data


def colony_balance(colony) -> dict[Good, float]:
    """How short the colony will be of food, energy and M.U.L.E.s next round
    (0 = enough, 1 = none at all): everybody's stocks after eating and
    spoilage, the store's stock and last round's output against the need."""
    holdings = colony.holdings()
    n = len(colony.players)
    food_made = sum(holdings.produced[Good.FOOD][p] for p in range(n))
    energy_made = sum(holdings.produced[Good.ENERGY][p] for p in range(n))
    food_need = 4 * colony.food_need
    food_have = colony.store.stock[Good.FOOD] + food_made + sum(
        max(0, pl.goods[Good.FOOD] - colony.food_need) // 2 for pl in colony.players)
    users = sum(holdings.energy_users(pl) for pl in colony.players) + n
    energy_have = colony.store.stock[Good.ENERGY] + energy_made + sum(
        max(0, pl.goods[Good.ENERGY] - holdings.energy_users(pl)) * 3 // 4 for pl in colony.players)
    wanted = sum(1 for p in colony.all_plots() if p.owner is not None and p.outfit is None) + 2
    mules = colony.store.mules + colony.store.stock[Good.SMITHORE] // 2
    return {
        Good.FOOD: max(0.0, (food_need - food_have) / max(1, food_need)),
        Good.ENERGY: max(0.0, (users - energy_have) / max(1, users)),
        Good.SMITHORE: max(0.0, (wanted - mules) / max(1, wanted)),
    }


class HelperStrategy(GenomeStrategy):
    """See the module docstring."""

    kind = "helper"

    def __init__(self, genes: dict | None = None, seed: int = 0, variability: float = 0.0, name: str = "Helper"):
        h = clip(genes or {})
        super().__init__({k: v for k, v in h.items() if k in G.SPACE}, seed=seed, variability=variability,
                         name=name)
        self.h = {k: h[k] for k in SPACE}
        # its trades are its tactics: it walks on the auction board exactly as
        # its plan says (no temperament, mods/smart_ai/motion.py) - with the
        # temperament's dawdling it was trained without, it did about a third
        # (spoiler) / half (helper) less to the colony (docs/AI_LEAGUE.md)
        self.liveliness = -1
        self.g = dict(self.g)
        if self.h["fair"] > 0.5:
            self.g.update(land_bluff=0.0, corner=0.0, spec_budget=0.0, squeeze_premium=0, deny_share=0.0,
                          ore_starve=0.0)
        if self.h["fill_empty"] > 0.5:
            self.g["fill_first"] = 1.0
        self.base_prefs = {k: self.g[k] for k in ("pref_food", "pref_energy", "pref_smithore")}

    def mule_move(self, colony, player, done):
        weight = self.h["colony_weight"]
        if weight > 0:
            short = colony_balance(colony)
            self.g["pref_food"] = self.base_prefs["pref_food"] * (1 + weight * short[Good.FOOD])
            self.g["pref_energy"] = self.base_prefs["pref_energy"] * (1 + weight * short[Good.ENERGY])
            self.g["pref_smithore"] = self.base_prefs["pref_smithore"] * (1 + weight * short[Good.SMITHORE])
        try:
            return super().mule_move(colony, player, done)
        finally:
            self.g.update(self.base_prefs)

    def _plan(self, auction, p: int) -> Plan:
        h = self.h
        colony = auction.colony
        good = Good(auction.good)
        last = colony.round >= colony.last_round
        plan = super()._plan(auction, p)
        if last:
            return plan
        have = auction._goods(p)
        bid, _ask = store_lines(auction)
        if good is Good.SMITHORE and h["ore_to_store"] > 0.5 and colony.store.mules < h["mule_target"] and have:
            return Plan(True, have, have, reservation=bid)
        if good in (Good.FOOD, Good.ENERGY) and h["share_surplus"] > 0.5 and plan.sell and plan.units:
            others_short = any(shortfall(auction, r) for r in range(auction.n) if r != p)
            store_units = 0 if others_short else plan.units
            return Plan(True, plan.units, store_units, reservation=bid, mode="trade")
        return plan

    def _sell(self, auction, p, plan, state, traded, f):
        if self.h["share_surplus"] > 0.5 and plan.mode == "trade" and plan.reservation <= auction.store_bid + 1:
            f = 0.0         # straight to its floor (no waiting for a better price)
        return super()._sell(auction, p, plan, state, traded, f)


def strategy_from_file(path: str, seed: int = 0, variability: float = 0.0) -> HelperStrategy:
    data = load(path)
    return HelperStrategy(data["genes"], seed=seed, variability=variability, name=data.get("name", "Helper"))
