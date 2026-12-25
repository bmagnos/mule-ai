"""What things are worth to a genome-driven computer player, in dollars of
final score, and what it knows of the market.

The score is money + land ($500 a plot + the outfit of every energy, smithore
and crystite M.U.L.E.) + goods ($35 a M.U.L.E. + goods held x the store's
price). A plot is worth its $500 plus what a M.U.L.E. there earns over the
rounds left; a M.U.L.E. is worth what it makes. The genes (genome.py) bend
every number: the taste for each good, the safety stocks, the premiums for
a shortage, the learning curve and neighbour bonus weights, the horizon.

Everything comes from what a player can see (the map's M.U.L.E.s, stocks,
the store's prices, the events so far); nothing here draws the game's random
numbers or changes the colony.
"""
from __future__ import annotations

import sys
from math import comb

from mule_game import modding
from mule_game.world import production
from mule_game.world import store as store_rules
from mule_game.world.memo import colony_memo, outfits
from mule_game.world.model import Colony, Good, Holdings, Plot, RoundEvent
from mule_game.world.production import Estimate
from mule_game.world.scoring import LAND_SCORE_OUTFITS, LAND_VALUE

MOD_ID = "ai_personalities"
DEFAULT_CRYSTITE_PRICE = 100        # 50 + random 0..99, on average
SMITHORE_LONG_RUN = 55
PREF = {Good.FOOD: "pref_food", Good.ENERGY: "pref_energy", Good.SMITHORE: "pref_smithore",
        Good.CRYSTITE: "pref_crystite"}
GOODS_BY_PRICE = (Good.CRYSTITE, Good.SMITHORE, Good.ENERGY, Good.FOOD)


def memory(colony: Colony) -> dict:
    """What the personalities remember between rounds (crystite prices seen)."""
    return colony.mod_state.setdefault(MOD_ID, {"crystite_seen": []})


def expected_price(colony: Colony, good: Good) -> int:
    if good is Good.CRYSTITE:
        seen = memory(colony)["crystite_seen"]
        return sum(seen) // len(seen) if seen else DEFAULT_CRYSTITE_PRICE
    return colony.store.price[good]


def rounds_left(colony: Colony) -> int:
    """Productions still to come, this round's included."""
    return max(0, colony.last_round - colony.round + 1)


def can_mine(colony: Colony, plot: Plot, good: Good) -> bool:
    if plot.is_town:
        return False
    if plot.is_river and good not in (Good.FOOD, Good.ENERGY):
        return False
    return good is not Good.CRYSTITE or colony.level == 2


def owned_by(plot: Plot, p: int) -> bool:
    return plot.owner is not None and plot.owner.number == p


def expected_units(colony: Colony, holdings: Holdings, plot: Plot, good: Good, p: int, g: dict) -> float:
    """Units a M.U.L.E. of `good` on `plot` should make for player `p`."""
    if good is Good.CRYSTITE:
        if g.get("crystite_insight", 0) > 0.5:
            # the level expected from every crystite map still possible (the
            # cunning computer's model, mods/smart_ai/crystite.py)
            from mods.smart_ai import crystite
            base = crystite.expected_level(colony, plot)
        else:
            base = plot.crystite_survey & 0x0F
            if plot.crystite_guess:
                base = base * g["crystite_guess"]
    else:
        base = plot.output_per_mule(good)
    if base <= 0:
        return 0.0
    here = plot.outfit is good and owned_by(plot, p)
    count = holdings.mules[good][p] + (0 if here else 1)
    units = base + count // 3
    for n in colony.neighbours(plot):
        if n.outfit is good and n is not plot and n.owner is not None and n.owner.number == p:
            units += g["neighbour_weight"]
            break
    if modding._active.adjusters.get("plot_output"):
        units = modding.adjusted("plot_output", units, colony, plot, good, p, Estimate.AI_OUTFIT)
    return float(min(units, production.max_output()))


class Needs:
    """A player's food and energy balance for the next round."""

    def __init__(self, colony: Colony, holdings: Holdings, player, g: dict):
        p = player.number
        self.food_made = self.energy_made = 0.0
        self.users = 0
        for plot in player.plots:
            if plot.outfit is None:
                continue
            units = expected_units(colony, holdings, plot, plot.outfit, p, g)
            if plot.outfit is Good.FOOD:
                self.food_made += units
            elif plot.outfit is Good.ENERGY:
                self.energy_made += units
            if plot.outfit is not Good.ENERGY:
                self.users += 1
        self.food_need = colony.food_need + g["food_safety"]
        food, energy = player.goods[Good.FOOD], player.goods[Good.ENERGY]
        if g.get("carry_exact", 0) > 0.5:
            # what is left at the next auction: after eating / use, then spoilage
            spare_food = max(0, food - colony.food_need)
            spare_energy = max(0, energy - holdings.energy_users(player))
            self.food_held = spare_food - (spare_food >> 1)
            self.energy_held = spare_energy - (spare_energy >> 2)
        else:
            self.food_held = food // 2
            self.energy_held = energy * 3 // 4
        self.energy_safety = g["energy_safety"]

    def food_short(self) -> float:
        return max(0.0, self.food_need - self.food_made - self.food_held)

    def energy_short(self, extra_users: int = 0) -> float:
        return max(0.0, self.users + extra_users + self.energy_safety - self.energy_made - self.energy_held)


# ---------------------------------------------------------------- the market
def expected_made(colony: Colony, holdings, player, good: Good, g: dict) -> float:
    p = player.number
    return sum(expected_units(colony, holdings, plot, good, p, g) for plot in player.plots if plot.outfit is good)


def forecast_price(colony: Colony, good: Good, g: dict, extra: int = 0) -> int:
    """The store's price of food or energy after this round's production."""
    store = colony.store
    supply, demand = _supply_demand(colony, good, g)
    supply = min(0xFF, int(supply) + extra)
    price = store_rules.supply_and_demand_price(store.price[good], supply, demand)
    return store_rules.capped_price(price, store.price_floor[good])


def _supply_demand(colony: Colony, good: Good, g: dict) -> tuple:
    """Food or energy on offer after this round's production (every player's
    expected output and spare stock, the store's stock) and wanted; memoised
    (world/memo.py) by everything it depends on."""
    memo = colony_memo(colony) if good is Good.FOOD or good is Good.ENERGY else None
    if memo is None:
        return _work_out_supply_demand(colony, good, g)
    key = ("genome_supply", good, g.get("neighbour_weight"), colony.round, colony.food_need,
           colony.store.stock[good], tuple(player.goods[good] for player in colony.players), outfits(colony))
    found = memo.get(key)
    if found is None:
        found = memo[key] = _work_out_supply_demand(colony, good, g)
    return found


def _work_out_supply_demand(colony: Colony, good: Good, g: dict) -> tuple:
    holdings = colony.holdings()
    store = colony.store
    supply = store.stock[good]
    if good is Good.FOOD:
        for player in colony.players:
            spare = max(0, player.goods[Good.FOOD] - colony.food_need)
            supply += (spare >> 1) + expected_made(colony, holdings, player, good, g)
        demand = store_rules.food_demand(colony)
    else:
        demand = 4
        for player in colony.players:
            users = holdings.energy_users(player)
            demand += users
            spare = max(0, player.goods[Good.ENERGY] - users)
            supply += spare - (spare >> 2) + expected_made(colony, holdings, player, good, g)
    return supply, demand


def no_pirates_odds(colony: Colony, rounds: int) -> float:
    """The chance no pirate ship comes in the next `rounds` round events (the
    event pool holds each event as often as it may still happen)."""
    quota = colony.event_quota
    pool = sum(quota.values())
    pirates = quota.get(RoundEvent.PIRATE_SHIP, 0)
    rounds = min(rounds, pool)
    if pirates == 0 or rounds <= 0 or pool == 0:
        return 1.0
    return comb(pool - pirates, rounds) / comb(pool, rounds)


def pirate_good(colony: Colony) -> Good:
    return Good.CRYSTITE if colony.level == 2 else Good.SMITHORE


def mineral_hold_value(colony: Colony, good: Good, g: dict) -> float:
    """What a unit of smithore or crystite kept after this auction is worth:
    sold at the best later moment or scored at the end, the pirates counted
    (x the pirate_aversion gene)."""
    later = max(0, colony.last_round - colony.round)
    if later == 0:
        return float(colony.store.price[good])
    events = max(0, colony.last_round - colony.round)
    aversion = g["pirate_aversion"]
    if good is Good.CRYSTITE:
        risk = 0.0
        if pirate_good(colony) is good and events:
            risk = min(0.95, (1 - no_pirates_odds(colony, events) ** (1 / events)) * aversion)
        mean = expected_price(colony, Good.CRYSTITE)
        prices = range(max(1, int(mean) - 50), int(mean) + 50)
        value = sum(prices) / len(prices)
        for _ in range(later - 1):
            keep = value * (1 - risk)
            value = sum(max(x, keep) for x in prices) / len(prices)
        return value * (1 - risk)
    price = colony.store.price[Good.SMITHORE]
    long_run = g.get("smithore_outlook", SMITHORE_LONG_RUN)
    end = long_run + (price - long_run) * 0.5 ** later
    safe = no_pirates_odds(colony, min(events, later)) if pirate_good(colony) is good else 1.0
    return end * safe ** aversion


# ---------------------------------------------------------------- M.U.L.E.s and land
def surplus_unit_price(colony: Colony, good: Good, units: float, g: dict) -> float:
    price = forecast_price(colony, good, g, int(units))
    return max(0.0, min(price - 15, g["surplus_cap"]))


def unit_values(colony: Colony, good: Good, short: float, units: float, g: dict) -> float:
    price = expected_price(colony, good)
    if good is Good.FOOD:
        filled = min(short, units)
        return filled * (price + g["short_food_premium"]) + (units - filled) * \
            surplus_unit_price(colony, good, units - filled, g) * g["surplus_keep"]
    if good is Good.ENERGY:
        filled = min(short, units)
        return filled * (price + g["short_energy_premium"]) + (units - filled) * \
            surplus_unit_price(colony, good, units - filled, g) * (g["surplus_keep"] + 0.15)
    return units * price


def mule_value_per_round(colony: Colony, holdings: Holdings, needs: Needs, plot: Plot, good: Good,
                         player, g: dict, replacing: Good | None = None) -> float:
    """What a M.U.L.E. of `good` on `plot` earns the player in a round (x its
    taste for the good), less the energy it uses."""
    kernels = sys.modules.get("mule_game.sim.c_engine.kernels")       # (a C-engine game: genome.c)
    if kernels is not None and kernels.active is not None:
        found = kernels.genome_mule_value(colony, holdings, needs, plot, good, player, g, replacing,
                                          sys.modules[__name__])
        if found is not None:
            return found
    if not can_mine(colony, plot, good):
        return 0.0
    p = player.number
    units = expected_units(colony, holdings, plot, good, p, g)
    if units <= 0:
        return 0.0
    if production.plot_output is not None:
        here = plot.outfit is good and owned_by(plot, p)
        others = holdings.mules[good][p] - (1 if here else 0)
        units += max(0, others) / 3 * g["learning_weight"]
    food_short, energy_short = needs.food_short(), needs.energy_short()
    if replacing is Good.FOOD:
        food_short += expected_units(colony, holdings, plot, Good.FOOD, p, g)
    elif replacing is Good.ENERGY:
        energy_short += expected_units(colony, holdings, plot, Good.ENERGY, p, g)
    value = unit_values(colony, good, food_short if good is Good.FOOD else energy_short, units, g)
    value *= g[PREF[good]]
    if good is not Good.ENERGY and replacing in (None, Good.ENERGY):
        value -= expected_price(colony, Good.ENERGY) + (g["short_energy_premium"] if needs.energy_short(1) else 0)
    return value


def best_use(colony: Colony, holdings: Holdings, needs: Needs, plot: Plot, player, g: dict) -> tuple[float, Good | None]:
    best, best_good = 0.0, None
    for good in GOODS_BY_PRICE:
        value = mule_value_per_round(colony, holdings, needs, plot, good, player, g)
        if value > best:
            best, best_good = value, good
    return best, best_good


def land_score_of_outfit(colony: Colony, good: Good | None) -> int:
    return colony.store.outfit_price[good] if good in LAND_SCORE_OUTFITS else 0


def plot_worth(colony: Colony, player, plot: Plot, g: dict, holdings: Holdings | None = None,
               needs: Needs | None = None) -> float:
    """What owning `plot` is worth to the player in final score: $500 of land
    plus what a M.U.L.E. there would earn over the rounds left, less the
    M.U.L.E.'s cost in score."""
    holdings = holdings or colony.holdings()
    needs = needs or Needs(colony, holdings, player, g)
    kernels = sys.modules.get("mule_game.sim.c_engine.kernels")       # (a C-engine game: genome.c)
    if kernels is not None and kernels.active is not None:
        found = kernels.genome_plot_worth(colony, player, plot, g, holdings, needs, sys.modules[__name__])
        if found is not None:
            return found
    saved = plot.owner
    plot.owner = player
    try:
        per_round, good = best_use(colony, holdings, needs, plot, player, g)
    finally:
        plot.owner = saved
    left = rounds_left(colony) * g["horizon"]
    if good is None or left <= 0:
        return float(LAND_VALUE)
    mule_cost = max(0, colony.store.mule_price - colony.store.mule_value)
    return LAND_VALUE + max(0.0, per_round * left - mule_cost) + layout_bonus(colony, holdings, player, plot,
                                                                              good, g)


def layout_bonus(colony: Colony, holdings: Holdings, player, plot: Plot, good: Good, g: dict) -> float:
    """The land layout genes: $ for own plots next to this one (``cluster_bonus``:
    room for the neighbour bonus) and for a plot whose best good it already
    runs (``room_bonus``: towards 3, 6, 9 of a good), fading in the last rounds."""
    cluster, room = g.get("cluster_bonus", 0), g.get("room_bonus", 0)
    if not cluster and not room:
        return 0.0
    p = player.number
    fade = min(1.0, rounds_left(colony) / 6)
    bonus = 0.0
    if cluster:
        bonus += cluster * min(3, sum(1 for n in colony.neighbours(plot) if owned_by(n, p)))
    if room:
        here = 1 if plot.outfit is good and owned_by(plot, p) else 0
        bonus += room * min(2, holdings.mules[good][p] - here) / 2
    return bonus * fade


CLUSTER_PLAN = True        # land choice: value the neighbour bonus a plot brings (cluster_worth)


def cluster_worth(colony: Colony, player, plot: Plot, g: dict, holdings: Holdings | None = None,
                  needs: Needs | None = None, cache: dict | None = None) -> float:
    """What the plot adds to the player's land layout on top of ``plot_worth``:
    the neighbour bonus it gives the own plots next to it and the room it
    has to grow a block of one good (the cunning computer's
    ``cluster_gain``, mods/smart_ai/valuation.py), for the good it would work
    best or another good whose block pays more than the output given up;
    a unit valued as the genome values that good (x ``neighbour_weight``)."""
    if not CLUSTER_PLAN or plot.is_town:
        return 0.0
    left = rounds_left(colony) * g["horizon"]
    if left <= 0:
        return 0.0
    from mods.smart_ai import valuation as sv
    holdings = holdings or colony.holdings()
    needs = needs or Needs(colony, holdings, player, g)
    saved = plot.owner
    plot.owner = player
    try:
        values = {good: mule_value_per_round(colony, holdings, needs, plot, good, player, g)
                  for good in GOODS_BY_PRICE}
    finally:
        plot.owner = saved
    best = max(values.values())
    if best <= 0:
        return 0.0
    out = 0.0
    for good, value in values.items():
        if value <= 0 or not can_mine(colony, plot, good):
            continue
        if good is Good.FOOD or good is Good.ENERGY:
            keep = g["surplus_keep"] + (0.15 if good is Good.ENERGY else 0.0)
            unit = surplus_unit_price(colony, good, 1, g) * keep
        else:
            unit = float(expected_price(colony, good))
        unit *= g[PREF[good]] * g["neighbour_weight"]
        gain = sv.CLUSTER_KEEP * sv.cluster_gain(colony, player, plot, good, left, unit, cache)
        out = max(out, gain - (best - value) * left)
    return out
