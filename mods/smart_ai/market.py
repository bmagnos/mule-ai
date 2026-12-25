"""What the smart players know about the market: everyone's production, the
store's next prices, the pirates' odds, and when to sell a mineral.

All of it comes from what the game shows (the map's M.U.L.E.s, the status
screens' goods and money, the store's stock and prices, the events seen so
far) and the formulas the store uses (world/store.py). Nothing here draws
the game's random numbers or changes the colony.

* ``forecast_price(colony, good, extra)`` - the price the store will set for
  food or energy after this round's production (world/store.py
  ``update_food_price`` / ``update_energy_price``), from every player's
  M.U.L.E.s (expected output: the plot, the learning curve, the neighbour
  bonus), stocks and needs; ``extra`` units more made by us.
* ``colony_balance`` - units the colony will make of a good next round less
  what it uses (negative: a shortage everyone shares).
* ``no_pirates_odds(colony, rounds)`` - the chance no pirate ship comes in the
  next ``rounds`` round events. The round event is drawn from a pool holding
  each event as often as it may still happen (2 pirate ships a game, 20
  events in all, one a round, none in the last round), so the odds follow
  from the events seen.
* ``mineral_hold_value`` - what a unit of smithore or crystite kept now is
  worth at the end of the game, counting the pirates (they take every
  player's smithore on Beginner and Standard, crystite on Tournament) and
  the chances to sell it later. Crystite gets a new random price every
  round (50..149), so the best moment to sell is an optimal-stopping
  problem: hold while the price is below what waiting is worth.
"""
from __future__ import annotations

from math import comb

from mule_game.world import store as store_rules
from mule_game.world.memo import colony_memo, outfits
from mule_game.world.model import Colony, Good, RoundEvent

from . import valuation as v

CRYSTITE_LOW, CRYSTITE_HIGH = 50, 149          # the store's crystite price range
SMITHORE_LONG_RUN = 55                         # smithore settles about here (floor 50 +- 14)


def expected_made(colony: Colony, holdings, player, good: Good) -> int:
    """Units of `good` the player's M.U.L.E.s should make next production."""
    p = player.number
    return sum(v.expected_units(colony, holdings, plot, good, p)
               for plot in player.plots if plot.outfit is good)


def _supply_demand(colony: Colony, good: Good, extra: int) -> tuple[int, int]:
    supply, demand = _supply_and_demand(colony, good)
    return min(0xFF, supply + extra), demand


def _supply_and_demand(colony: Colony, good: Good) -> tuple[int, int]:
    """Food or energy on offer after this round's production and wanted;
    memoised (world/memo.py) by everything it depends on."""
    memo = colony_memo(colony) if good is Good.FOOD or good is Good.ENERGY else None
    if memo is None:
        return _work_out_supply_and_demand(colony, good)
    key = ("smart_supply", good, colony.round, colony.food_need, colony.store.stock[good],
           tuple(player.goods[good] for player in colony.players), outfits(colony))
    found = memo.get(key)
    if found is None:
        found = memo[key] = _work_out_supply_and_demand(colony, good)
    return found


def _work_out_supply_and_demand(colony: Colony, good: Good) -> tuple[int, int]:
    holdings = colony.holdings()
    store = colony.store
    supply = store.stock[good]
    if good is Good.FOOD:
        for player in colony.players:
            spare = max(0, player.goods[Good.FOOD] - colony.food_need)
            supply += (spare >> 1) + expected_made(colony, holdings, player, good)
        return supply, store_rules.food_demand(colony)
    demand = 4
    for player in colony.players:
        users = holdings.energy_users(player)
        demand += users
        spare = max(0, player.goods[Good.ENERGY] - users)
        supply += spare - (spare >> 2) + expected_made(colony, holdings, player, good)
    return supply, demand


def forecast_price(colony: Colony, good: Good, extra: int = 0) -> int:
    """The store's price of food or energy after this round's production."""
    supply, demand = _supply_demand(colony, good, extra)
    price = store_rules.supply_and_demand_price(colony.store.price[good], supply, demand)
    return store_rules.capped_price(price, colony.store.price_floor[good])


class PriceCurve:
    """The store's next food or energy price as a function of what this player
    makes: everyone else's supply and the demand worked out once, so the
    planner can try many farms quickly."""

    def __init__(self, colony: Colony, player, good: Good):
        holdings = colony.holdings()
        supply, self.demand = _supply_demand(colony, good, 0)
        self.others = supply - expected_made(colony, holdings, player, good)
        self.price = colony.store.price[good]
        self.floor = colony.store.price_floor[good]
        self._cache: dict[int, int] = {}

    def __call__(self, made: int) -> int:
        made = max(0, int(made))
        if made not in self._cache:
            supply = min(0xFF, max(0, self.others + made))
            price = store_rules.supply_and_demand_price(self.price, supply, self.demand)
            self._cache[made] = store_rules.capped_price(price, self.floor)
        return self._cache[made]


def colony_balance(colony: Colony, good: Good) -> int:
    supply, demand = _supply_demand(colony, good, 0)
    return supply - demand


def round_events_left(colony: Colony) -> int:
    """Round events still to come (after this round's production, none in the last round)."""
    return max(0, colony.last_round - colony.round)


def no_pirates_odds(colony: Colony, rounds: int) -> float:
    """The chance no pirate ship comes in the next `rounds` round events."""
    quota = colony.event_quota
    pool = sum(quota.values())
    pirates = quota.get(RoundEvent.PIRATE_SHIP, 0)
    rounds = min(rounds, pool)
    if pirates == 0 or rounds <= 0:
        return 1.0
    if pool == 0:
        return 1.0
    return comb(pool - pirates, rounds) / comb(pool, rounds)


def pirate_good(colony: Colony) -> Good:
    return Good.CRYSTITE if colony.level == 2 else Good.SMITHORE


def mineral_hold_value(colony: Colony, good: Good) -> float:
    """What a unit of `good` kept after this round's auction is worth: sold at the
    best later moment or scored at the end, the pirates counted."""
    later = max(0, colony.last_round - colony.round)          # auctions still to come
    if later == 0:
        return float(colony.store.price[good])                # scored at this price
    risk = 0.0
    events = round_events_left(colony)
    if pirate_good(colony) is good and events:
        risk = 1 - no_pirates_odds(colony, events) ** (1 / events)
    if good is Good.CRYSTITE:
        mean = v.expected_price(colony, Good.CRYSTITE)
        low, high = max(1, int(mean) - 50), int(mean) + 49
        prices = range(low, high + 1)
        value = sum(prices) / len(prices)                     # the last auction (or the score)
        for _ in range(later - 1):
            keep = value * (1 - risk)
            value = sum(max(x, keep) for x in prices) / len(prices)
        return value * (1 - risk)
    # smithore: drifts back to its long-run price
    price = colony.store.price[Good.SMITHORE]
    end = SMITHORE_LONG_RUN + (price - SMITHORE_LONG_RUN) * 0.5 ** later
    return end * no_pirates_odds(colony, min(events, later))
