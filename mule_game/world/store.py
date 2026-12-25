"""The colony store: its prices, M.U.L.E.s built from smithore, and what a player
can do at the store's counters in town (buy, return and outfit M.U.L.E.s).

Goods themselves are bought and sold only in the auctions (world/auction.py);
the store's `price` of a good is what those auctions scale the store's own buy
and sell prices from.

Prices move with supply and demand (the original's formula): with
    ratio = demand * 8 // supply          (supply at least 1)
the new price is a quarter of the old price plus 3/32 of old price * ratio,
so a ratio of 8 (supply = demand) keeps the price. Prices stay at most 250 and
at least the good's floor (smithore and crystite prices are one byte in the
auctions, so a mod raising the cap leaves them at most 255).
"""
from __future__ import annotations

from enum import IntEnum

from .model import Colony, Good, Holdings
from .. import config, modding

BYTE_PRICE_LIMIT = 0xFF         # smithore and crystite prices are one byte
FOOD_FLOOR, ENERGY_FLOOR = 30, 25
SIMULATION_FLOOR = 10           # food/energy floor while the computer players forecast
SMITHORE_RATIO_FLOOR = 50       # floor while the supply-and-demand step runs
SMITHORE_FLOOR = 20
SMITHORE_RATIO_RANGE = (2, 24)
CRYSTITE_PRICE_BASE, CRYSTITE_PRICE_RANGE = 50, 100
MULE_CAPACITY = config.rules()["store"]["mule_capacity"]
SMITHORE_PER_MULE = 2
BEGINNER_DEVELOPMENT_MULES = 25


# --------------------------------------------------------------------------- prices
def price_cap() -> int:
    """The most a store price may be: 250 (rules.toml store.price_cap, read
    when used so a mod can change it; 0 = no cap)."""
    return config.rules()["store"]["price_cap"]


def supply_and_demand_price(price: int, supply: int, demand: int, ratio_range=None) -> int:
    """The new price from the old one (16-bit arithmetic as the original), before the
    cap and floor. `ratio_range` limits the ratio (smithore: 2..24)."""
    ratio = ((((demand & 0xFF) * 8) // max(supply, 1)) & 0xFF)     # the original keeps one byte
    if ratio_range is not None:
        low, high = ratio_range
        ratio = min(max(ratio, low), high)
    scaled = ((price * ratio) & 0xFFFF) >> 4
    scaled = (scaled + (scaled >> 1)) & 0xFFFF
    return ((price >> 2) + scaled) & 0xFFFF


def capped_price(price: int, floor: int, cap: int | None = None) -> int:
    """At most the cap (250; ``cap`` if given, 0 = none), at least the floor."""
    cap = price_cap() if cap is None else cap
    if cap and price >= cap:
        price = cap
    return max(price, floor)


def byte_price_cap() -> int:
    """The cap for the one-byte smithore price: 250, at most 255 whatever a mod sets."""
    cap = price_cap()
    return min(cap, BYTE_PRICE_LIMIT) if cap else BYTE_PRICE_LIMIT


def food_supply(colony: Colony, holdings: Holdings, start: int) -> int:
    """Food on offer: `start` (the store's stock) + half of each player's food above
    the need + all food produced this round (at most 255)."""
    supply = start
    for player in reversed(colony.players):
        spare = max(0, player.goods[Good.FOOD] - colony.food_need)
        supply = min(0xFF, supply + (spare >> 1) + holdings.produced[Good.FOOD][player.number])
    return supply


def food_demand(colony: Colony) -> int:
    """Food wanted: four players' food need (counting next round's rise on rounds
    divisible by 4)."""
    need = colony.food_need + (1 if colony.round % 4 == 0 else 0)
    return colony.per_seat(need * 4) & 0xFF


def energy_supply_and_demand(colony: Colony, holdings: Holdings, start: int) -> tuple[int, int]:
    """Energy on offer: `start` + three quarters of each player's energy above what
    their M.U.L.E.s use + all energy produced (at most 255). Wanted: every
    player's non-energy M.U.L.E.s, plus 4."""
    supply, demand = start, 0
    for player in reversed(colony.players):
        users = holdings.energy_users(player)
        colony.goods_need[player.number] = users    # 6:97F6: the auctions' need table keeps this
        demand += users
        spare = max(0, player.goods[Good.ENERGY] - users)
        supply = min(0xFF, supply + spare - (spare >> 2) + holdings.produced[Good.ENERGY][player.number])
    return supply, (demand + colony.per_seat(4)) & 0xFF


def mules_wanted(colony: Colony) -> int:
    """How many M.U.L.E.s the colony will want: the free plots (counting at most 4)
    plus the owned plots without a M.U.L.E., at most 8. Draws the random free plot
    the original draws here."""
    from .planet import random_free_plot
    random_free_plot(colony)
    wanted = min(len(colony.free_plots()), colony.per_seat(4))
    wanted += sum(1 for p in colony.all_plots() if p.owner is not None and p.outfit is None)
    return min(wanted, colony.per_seat(8))


def smithore_supply(colony: Colony) -> int:
    """Smithore on offer: half the store's smithore plus its M.U.L.E.s."""
    return ((colony.store.stock[Good.SMITHORE] >> 1) + colony.store.mules) & 0xFF


def update_food_price(colony: Colony, holdings: Holdings, supply_start: int) -> int:
    """New store price of food; returns the supply used (for the forecasts)."""
    store = colony.store
    supply = food_supply(colony, holdings, supply_start)
    price = supply_and_demand_price(store.price[Good.FOOD], supply, food_demand(colony))
    store.price[Good.FOOD] = capped_price(price, store.price_floor[Good.FOOD])
    return supply


def update_energy_price(colony: Colony, holdings: Holdings, supply_start: int) -> tuple[int, int]:
    store = colony.store
    supply, demand = energy_supply_and_demand(colony, holdings, supply_start)
    price = supply_and_demand_price(store.price[Good.ENERGY], supply, demand)
    store.price[Good.ENERGY] = capped_price(price, store.price_floor[Good.ENERGY])
    return supply, demand


def update_smithore_and_crystite_price(colony: Colony, supply: int, demand: int, spread_width: int) -> None:
    """Smithore follows supply and demand (ratio kept within 2..24, floor 50 for that
    step), then moves by 7 times a random spread (Standard and Tournament only; a
    fall below 0 leaves the price as it was), then floor 20, cap 250. Crystite
    gets a new random price of 50..149."""
    store = colony.store
    cap = byte_price_cap()
    price = supply_and_demand_price(store.price[Good.SMITHORE], supply, demand, SMITHORE_RATIO_RANGE)
    price = capped_price(price, SMITHORE_RATIO_FLOOR, cap)
    change = (colony.rng.spread(0, spread_width) * 7) & 0xFF
    price = smithore_price_moved(price, change)
    store.price_floor[Good.SMITHORE] = SMITHORE_FLOOR       # stays 20 from now on
    store.price[Good.SMITHORE] = capped_price(price, SMITHORE_FLOOR, cap)
    store.price[Good.CRYSTITE] = CRYSTITE_PRICE_BASE + colony.rng.below(CRYSTITE_PRICE_RANGE)


def smithore_price_moved(price: int, change: int) -> int:
    """The smithore price moved by the random change (a signed byte), in 8 bits as the
    original (6:9C05). A rise past 255 gives 255. A fall below 0 can not happen (the
    price is at least 50 here and the change at most 7 x 6), but the original would
    then add the price once more (and give 255 if that passes 255); kept as it is."""
    total = price + change
    if change & 0x80:
        if total > 0xFF:            # carry: the fall stayed above 0
            return total & 0xFF
        total += price
    return min(total, 0xFF)


def smithore_spread_width(colony: Colony) -> int:
    """The smithore price's random spread: none on Beginner, full on Standard and
    Tournament."""
    return 0 if colony.level == 0 else 2


def update_store_prices(colony: Colony) -> None:
    """After production and the round event: the store sets new prices for food,
    energy, smithore and crystite from the players' stocks, production and needs."""
    holdings = colony.holdings()
    store = colony.store
    update_food_price(colony, holdings, store.stock[Good.FOOD])
    update_energy_price(colony, holdings, store.stock[Good.ENERGY])
    supply = smithore_supply(colony)
    demand = mules_wanted(colony)
    update_smithore_and_crystite_price(colony, supply, demand, smithore_spread_width(colony))
    store.price[Good.CRYSTITE] = modding.adjusted("crystite_price", store.price[Good.CRYSTITE], colony)


def settle_production(colony: Colony) -> None:
    """After production and the round event: count what everyone made and set the
    store's new prices. (The units reach the players' stocks at each good's auction,
    see production.goods_before_auction.)"""
    update_store_prices(colony)


# --------------------------------------------------------------------------- M.U.L.E.s
def mule_price_from_smithore(smithore_price: int) -> int:
    """A M.U.L.E. costs 10 x (smithore price // 5)."""
    return (smithore_price // 5) * 10


def build_mules(colony: Colony) -> int:
    """End of a round: the store turns smithore into M.U.L.E.s, 2 units each, up to
    14 M.U.L.E.s in stock (with more than 14 already it uses all its smithore), and
    sets the M.U.L.E. price from the smithore price. Returns how many were built."""
    store = colony.store
    pairs = store.stock[Good.SMITHORE] >> 1
    built = 0
    if pairs:
        room = (colony.per_seat(MULE_CAPACITY) - store.mules) & 0xFF
        if room:
            built = min(room, pairs)
            store.stock[Good.SMITHORE] -= built * SMITHORE_PER_MULE
            store.mules += built
    store.mule_price = mule_price_from_smithore(store.price[Good.SMITHORE])
    return built


def prepare_development(colony: Colony) -> None:
    """On Beginner the store starts each development phase with 25 M.U.L.E.s and no
    smithore."""
    if colony.level == 0:
        colony.store.stock[Good.SMITHORE] = 0
        colony.store.mules = colony.per_seat(BEGINNER_DEVELOPMENT_MULES)


class StoreError(IntEnum):
    """Why the store refuses (the messages are the original's)."""
    NEED_A_MULE = 1             # "NEED A MULE"      - outfitting without a M.U.L.E.
    NO_MULES_ALLOWED = 2        # "NO MULES ALLOWED" - land or assay office with a M.U.L.E.
    NOT_ENOUGH_MONEY = 3        # "NOT ENOUGH MONEY"
    NO_MULES_LEFT = 4           # "NO MULES LEFT"


STORE_ERROR_TEXT = {
    StoreError.NEED_A_MULE: "NEED A MULE",
    StoreError.NO_MULES_ALLOWED: "NO MULES ALLOWED",
    StoreError.NOT_ENOUGH_MONEY: "NOT ENOUGH MONEY",
    StoreError.NO_MULES_LEFT: "NO MULES LEFT",
}


def mule_price(colony: Colony, player) -> int:
    """What ``player`` pays for a M.U.L.E. (the store's price; a mod may
    change it for some players)."""
    return modding.adjusted("mule_price", colony.store.mule_price, colony, player)


def spendable_money(colony: Colony, player) -> int:
    """What ``player`` may spend: their money, plus the credit a mod gives
    (``credit``: how far below $0 they may go; the original: none)."""
    return player.money + modding.adjusted("credit", 0, colony, player)


def buy_mule(colony: Colony, player) -> StoreError | None:
    """At the corral: pay the M.U.L.E. price and lead a bare M.U.L.E. away.
    (Leading one already, the same counter takes it back: see return_mule.)"""
    store = colony.store
    price = mule_price(colony, player)
    if spendable_money(colony, player) < price:
        return StoreError.NOT_ENOUGH_MONEY
    if store.mules == 0:
        return StoreError.NO_MULES_LEFT
    store.mules -= 1
    player.money -= price
    player.leading_mule = True
    player.has_mule = None
    return None


def return_mule(colony: Colony, player) -> None:
    """Back at the corral with a M.U.L.E.: the store takes it back and refunds the
    current M.U.L.E. price (not the outfit)."""
    store = colony.store
    store.mules += 1
    player.money += mule_price(colony, player)
    player.leading_mule = False
    player.has_mule = None


def outfit_mule(colony: Colony, player, good: Good) -> StoreError | None:
    """At an outfitter: pay the outfit price and set the led M.U.L.E. for `good`
    (an outfitted M.U.L.E. can be outfitted again, paying again)."""
    if not player.leading_mule:
        return StoreError.NEED_A_MULE
    price = colony.store.outfit_price[good]
    if spendable_money(colony, player) < price:
        return StoreError.NOT_ENOUGH_MONEY
    player.money -= price
    player.has_mule = good
    return None


def require_no_mule(player) -> StoreError | None:
    """The land and assay offices and the pub do not let M.U.L.E.s in."""
    return StoreError.NO_MULES_ALLOWED if player.leading_mule else None
