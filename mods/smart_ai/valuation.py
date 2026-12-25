"""What things are worth to a smart computer player, in dollars of final score.

The score is money + land ($500 a plot + the outfit of every energy, smithore
and crystite M.U.L.E.) + goods ($35 a M.U.L.E. + goods held x the store's
price). So a plot bought for less than $500 already pays, an outfit for
energy, smithore or crystite costs nothing in score (it is counted back as
land), and a new M.U.L.E. costs its price less $35. What remains is what the
M.U.L.E.s make, and that is what these functions estimate.

Nothing here draws the game's random numbers.
"""
from __future__ import annotations

import sys

from mule_game import modding
from mule_game.world import production
from mule_game.world.memo import colony_memo, outfits
from mule_game.world.model import Colony, Good, Holdings, Plot
from mule_game.world.production import Estimate
from mule_game.world.scoring import LAND_SCORE_OUTFITS, LAND_VALUE

MOD_ID = "smart_ai"
DEFAULT_CRYSTITE_PRICE = 100        # the original's 50 + random 0..99, on average
SHORT_FOOD_PREMIUM = 100           # a missing unit of food costs turn time (installs lost)
SHORT_ENERGY_PREMIUM = 250          # a missing unit of energy switches a M.U.L.E. off
SURPLUS_FOOD_KEEP = 0.55            # surplus food: half spoils, the rest sells at the store's bid
SURPLUS_ENERGY_KEEP = 0.75          # surplus energy: a quarter spoils
SURPLUS_PRICE_LIMIT = 45            # a surplus floods the market: counted at most this a unit
LEARNING_WEIGHT = 1.0               # weight of the learning curve's gain to the other M.U.L.E.s
FORECAST_SURPLUS = True             # surplus food/energy at the store's forecast price (market.py)
SURPLUS_FORECAST_CAP = 150          # ... a shortage price does not last: at most this a unit


def memory(colony: Colony) -> dict:
    """What the smart players remember between rounds (crystite prices seen)."""
    return colony.mod_state.setdefault(MOD_ID, {"crystite_seen": []})


def expected_price(colony: Colony, good: Good) -> int:
    """The price a unit of `good` should fetch: the store's price now; crystite
    (a new random price every round) the average of the prices seen so far."""
    if good is Good.CRYSTITE:
        seen = memory(colony)["crystite_seen"]
        return sum(seen) // len(seen) if seen else DEFAULT_CRYSTITE_PRICE
    return colony.store.price[good]


def rounds_left(colony: Colony) -> int:
    """Productions still to come, this round's included."""
    return max(0, colony.last_round - colony.round + 1)


def can_mine(colony: Colony, plot: Plot, good: Good) -> bool:
    """The goods the original lets a computer put on a plot: crystite only on
    Tournament, only food and energy on the river."""
    if plot.is_town:
        return False
    if plot.is_river and good not in (Good.FOOD, Good.ENERGY):
        return False
    return good is not Good.CRYSTITE or colony.level == 2


CRYSTITE_POSTERIOR = True          # crystite: the level expected from every map still possible (crystite.py)


def clamp(units, colony: Colony, plot: Plot):
    """production.clamp_output, also for an expected (fractional) output."""
    if isinstance(units, float):
        whole = production.clamp_output(int(units), colony, plot)
        return whole + (units - int(units) if whole == int(units) else 0.0)
    return production.clamp_output(units, colony, plot)


def crystite_base(colony: Colony, plot: Plot) -> float:
    """The crystite a M.U.L.E. on the plot should find: the level expected from
    what the colony knows (crystite.py), or (``CRYSTITE_POSTERIOR`` off) the
    survey, a guess counted at 2/3."""
    if CRYSTITE_POSTERIOR:
        from . import crystite
        return crystite.expected_level(colony, plot)
    base = plot.crystite_survey & 0x0F
    return (base * 2) // 3 if plot.crystite_guess else base


def expected_units(colony: Colony, holdings: Holdings, plot: Plot, good: Good, p: int) -> int:
    """Units a M.U.L.E. of `good` on `plot` should make for player `p`: the plot's
    base, the learning curve (counting this M.U.L.E.), +1 if an own neighbour
    works the same good, the mods' changes, at most the output cap. Crystite:
    what the colony knows of the plot (a guess counts 2/3)."""
    if good is Good.CRYSTITE:
        base = crystite_base(colony, plot)
    else:
        base = plot.output_per_mule(good)
    if base == 0:
        return 0
    count = holdings.mules[good][p] + (0 if plot.outfit is good and plot.owner is not None
                                       and plot.owner.number == p else 1)
    units = base + count // 3
    for n in colony.neighbours(plot):
        if n.outfit is good and n is not plot and n.owner is not None and n.owner.number == p:
            units += 1
            break
    if modding._active.adjusters.get("plot_output"):
        units = modding.adjusted("plot_output", units, colony, plot, good, p, Estimate.AI_OUTFIT)
    return clamp(units, colony, plot)


CARRY_EXACT = True                  # carry-over: what is left after eating / use, then spoilage


def carried_over(colony: Colony, player, holdings: Holdings | None = None) -> tuple[int, int]:
    """Food and energy the player still has at the next auction from what it
    holds now (production.goods_before_auction): food less the colony's need,
    half of the rest spoils; energy less one a working M.U.L.E., a quarter of
    the rest spoils. (``CARRY_EXACT`` off: the old rough rule, half the food
    and three quarters of the energy.)"""
    food, energy = player.goods[Good.FOOD], player.goods[Good.ENERGY]
    if not CARRY_EXACT:
        return food // 2, energy * 3 // 4
    holdings = holdings or colony.holdings()
    spare_food = max(0, food - colony.food_need)
    spare_energy = max(0, energy - holdings.energy_users(player))
    return spare_food - (spare_food >> 1), spare_energy - (spare_energy >> 2)


class Needs:
    """A player's food and energy balance for the next round, from the M.U.L.E.s
    it has (expected output) and what it holds after spoilage."""

    def __init__(self, colony: Colony, holdings: Holdings, player):
        p = player.number
        self.food_made = self.energy_made = 0
        self.users = 0
        for plot in player.plots:
            if plot.outfit is None:
                continue
            units = expected_units(colony, holdings, plot, plot.outfit, p)
            if plot.outfit is Good.FOOD:
                self.food_made += units
            elif plot.outfit is Good.ENERGY:
                self.energy_made += units
            if plot.outfit is not Good.ENERGY:
                self.users += 1
        self.food_need = colony.food_need
        self.food_held, self.energy_held = carried_over(colony, player, holdings)

    def food_short(self) -> int:
        return max(0, self.food_need - self.food_made - self.food_held)

    def energy_short(self, extra_users: int = 0) -> int:
        return max(0, self.users + extra_users + 1 - self.energy_made - self.energy_held)


def _needs(colony: Colony, holdings: Holdings, player) -> Needs:
    """``Needs(colony, holdings, player)``, memoised (world/memo.py) by
    everything it depends on (read-only: shared by the callers)."""
    memo = colony_memo(colony)
    if memo is None:
        return Needs(colony, holdings, player)
    p = player.number
    goods, mules = player.goods, holdings.mules
    key = ("smart_needs", p, colony.food_need, goods[Good.FOOD], goods[Good.ENERGY], mules[Good.FOOD][p],
           mules[Good.ENERGY][p], holdings.energy_users(player), CARRY_EXACT, outfits(colony))
    found = memo.get(key)
    if found is None:
        found = memo[key] = Needs(colony, holdings, player)
    return found


def surplus_price(price: int) -> int:
    """What a unit of food or energy beyond the player's needs fetches: the
    store's bid, but a high price does not last once more is made."""
    return max(0, min(price - 15, SURPLUS_PRICE_LIMIT))


def surplus_unit_price(colony: Colony, good: Good, units: int) -> float:
    """What a unit of food or energy beyond the player's needs fetches: the store's
    bid at the price the store will set after this production, with every
    player's M.U.L.E.s and stocks counted and these `units` more on the market
    (market.forecast_price); the old rule (``surplus_price``) without the forecast."""
    if not FORECAST_SURPLUS:
        return surplus_price(colony.store.price[good])
    from . import market
    return max(0, min(market.forecast_price(colony, good, int(units)) - 15, SURPLUS_FORECAST_CAP))


def unit_values(colony: Colony, good: Good, short: int, units: int) -> float:
    """Dollars `units` more units of `good` are worth to a player `short` units
    short of it: the missing ones save buying at the store and a shortage, the
    rest sell (food and energy less what spoils)."""
    price = expected_price(colony, good)
    if good is Good.FOOD:
        filled = min(short, units)
        return filled * (price + SHORT_FOOD_PREMIUM) + (units - filled) * surplus_unit_price(colony, good, units - filled) * SURPLUS_FOOD_KEEP
    if good is Good.ENERGY:
        filled = min(short, units)
        return filled * (price + SHORT_ENERGY_PREMIUM) + (units - filled) * surplus_unit_price(colony, good, units - filled) * SURPLUS_ENERGY_KEEP
    if good is Good.CRYSTITE:
        return units * crystite_unit_worth(colony)
    return units * price


CRYSTITE_HOLD_WORTH = False        # crystite mined counted at what holding it to the best moment is worth
CRYSTITE_WORTH_SHARE = 1.0         # ... times this


def crystite_unit_worth(colony: Colony) -> float:
    """What a unit of crystite mined is worth: its average price, or (with
    ``CRYSTITE_HOLD_WORTH``) what it fetches sold at the best moment, the
    pirates counted (market.mineral_hold_value: the price is drawn afresh
    every round, so waiting for a high one pays)."""
    price = expected_price(colony, Good.CRYSTITE)
    if not CRYSTITE_HOLD_WORTH:
        return price * CRYSTITE_WORTH_SHARE
    from . import market
    return max(price, market.mineral_hold_value(colony, Good.CRYSTITE)) * CRYSTITE_WORTH_SHARE


def learning_spillover(colony: Colony, holdings: Holdings, plot: Plot, good: Good, p: int) -> float:
    """The learning curve: every 3rd M.U.L.E. of a good makes each of the
    player's M.U.L.E.s of that good one unit more. Spread out, one more M.U.L.E.
    adds a third of a unit to each of the others."""
    if production.plot_output is None or plot.output_per_mule(good) == 0 and good is not Good.CRYSTITE:
        return 0.0
    others = holdings.mules[good][p] - (1 if plot.outfit is good and plot.owner is not None
                                        and plot.owner.number == p else 0)
    return max(0, others) / 3 * LEARNING_WEIGHT


def mule_value_per_round(colony: Colony, holdings: Holdings, needs: Needs, plot: Plot, good: Good,
                         player, replacing: Good | None = None) -> float:
    """What a M.U.L.E. of `good` on `plot` earns the player in a round, less the
    energy it uses. `replacing`: the outfit it would replace on the plot (its
    output no longer counts towards the needs)."""
    kernels = sys.modules.get("mule_game.sim.c_engine.kernels")       # (a C-engine game: genome.c)
    if kernels is not None and kernels.active is not None:
        found = kernels.smart_mule_value(colony, holdings, needs, plot, good, player, replacing,
                                         sys.modules[__name__])
        if found is not None:
            return found
    if not can_mine(colony, plot, good):
        return 0.0
    units = expected_units(colony, holdings, plot, good, player.number) + learning_spillover(
        colony, holdings, plot, good, player.number)
    food_short, energy_short = needs.food_short(), needs.energy_short()
    if replacing is Good.FOOD:
        food_short += expected_units(colony, holdings, plot, Good.FOOD, player.number)
    elif replacing is Good.ENERGY:
        energy_short += expected_units(colony, holdings, plot, Good.ENERGY, player.number)
    value = unit_values(colony, good, food_short if good is Good.FOOD else energy_short, units)
    if good is not Good.ENERGY and replacing in (None, Good.ENERGY):
        # one more M.U.L.E. using energy
        energy_price = expected_price(colony, Good.ENERGY)
        value -= energy_price + (SHORT_ENERGY_PREMIUM if needs.energy_short(1) else 0)
    return value


def best_use(colony: Colony, holdings: Holdings, needs: Needs, plot: Plot, player) -> tuple[float, Good | None]:
    """The best good for a plot of the player's and its value a round."""
    best, best_good = 0.0, None
    for good in (Good.CRYSTITE, Good.SMITHORE, Good.ENERGY, Good.FOOD):
        value = mule_value_per_round(colony, holdings, needs, plot, good, player)
        if value > best:
            best, best_good = value, good
    return best, best_good


def land_score_of_outfit(colony: Colony, good: Good | None) -> int:
    return colony.store.outfit_price[good] if good in LAND_SCORE_OUTFITS else 0


def plot_worth(colony: Colony, player, plot: Plot, holdings: Holdings | None = None) -> float:
    """What owning `plot` is worth to the player in final score: $500 of land,
    plus what a M.U.L.E. there would earn over the rounds left (from next round
    if it can't pay a M.U.L.E. now), less the M.U.L.E.'s cost in score."""
    holdings = holdings or colony.holdings()
    needs = _needs(colony, holdings, player)
    kernels = sys.modules.get("mule_game.sim.c_engine.kernels")       # (a C-engine game: genome.c)
    if kernels is not None and kernels.active is not None:
        found = kernels.smart_plot_worth(colony, player, plot, holdings, needs, sys.modules[__name__])
        if found is not None:
            return found
    saved = plot.owner
    plot.owner = player                     # (valued as if it were the player's)
    try:
        per_round, good = best_use(colony, holdings, needs, plot, player)
    finally:
        plot.owner = saved
    left = rounds_left(colony)
    if good is None or left == 0:
        return float(LAND_VALUE)
    mule_cost = max(0, colony.store.mule_price - colony.store.mule_value)
    return LAND_VALUE + max(0.0, per_round * left - mule_cost)


# ---------------------------------------------------------------- land layout
CLUSTER_PLAN = True                 # land choice: value the neighbour bonus a plot brings (cluster_worth)
CLUSTER_UNMULED_SHARE = 0.6         # an own plot without a M.U.L.E. gets the good its land suits this often
CLUSTER_ROOM_SHARE = 0.3            # a free neighbour of the same land ends up ours this often
CLUSTER_KEEP = 0.5                 # the block still works one good this often later (1.0 measured weaker)
CLUSTER_GOODS = (Good.CRYSTITE, Good.SMITHORE, Good.ENERGY, Good.FOOD)


def bonus_unit_worth(colony: Colony, good: Good) -> float:
    """What one more unit a round of `good` is worth when it comes from the
    neighbour bonus: minerals at their price, food and energy at what a
    surplus unit fetches (the plots for the needs are planned anyway)."""
    if good is Good.CRYSTITE:
        return crystite_unit_worth(colony)
    if good is Good.SMITHORE:
        return float(expected_price(colony, good))
    keep = SURPLUS_FOOD_KEEP if good is Good.FOOD else SURPLUS_ENERGY_KEEP
    return surplus_unit_price(colony, good, 1) * keep


def suited_good(colony: Colony, plot: Plot, cache: dict | None = None) -> Good | None:
    """The good the plot's land makes most of (the dearest of equals): what an
    own plot without a M.U.L.E., or a free one, would most likely work."""
    key = ("suited", plot.index)
    if cache is not None and key in cache:
        return cache[key]
    best, choice = 0.0, None
    for good in CLUSTER_GOODS:
        if not can_mine(colony, plot, good):
            continue
        base = crystite_base(colony, plot) if good is Good.CRYSTITE else plot.output_per_mule(good)
        if base > best:
            best, choice = base, good
    if cache is not None:
        cache[key] = choice
    return choice


def cluster_gain(colony: Colony, player, plot: Plot, good: Good, left: float, worth: float,
                 cache: dict | None = None) -> float:
    """The neighbour bonus a M.U.L.E. of `good` on `plot` brings that the
    plot's own output (expected_units) does not count, in $ over the `left`
    rounds (`worth`: one unit of `good` a round): (1) each own neighbour
    working `good` without a same-good neighbour yet gains a unit a round;
    (2) an own neighbour without a M.U.L.E. whose land suits `good`: once it
    works it, both gain (counted at ``CLUSTER_UNMULED_SHARE``); (3) room to grow: a free neighbour of land
    that suits `good` may become ours (``CLUSTER_ROOM_SHARE``, from next
    round): this plot gains if it has no bonus yet, and the new plot gains."""
    if left <= 0:
        return 0.0
    p = player.number
    unit = worth * left
    later = worth * max(0.0, left - 1)
    mine = lambda q: q.owner is not None and q.owner.number == p and q is not plot   # noqa: E731
    neighbours = colony.neighbours(plot)
    has_bonus = any(mine(n) and n.outfit is good for n in neighbours)
    gain = 0.0
    for n in neighbours:
        if mine(n) and n.outfit is good:
            if not any(mine(m) and m.outfit is good for m in colony.neighbours(n) if m is not n):
                gain += unit                                    # (1)
    for n in neighbours:
        if mine(n) and n.outfit is None and not n.is_town and suited_good(colony, n, cache) is good:
            gain += CLUSTER_UNMULED_SHARE * unit * (1 if has_bonus else 2)      # (2)
            has_bonus = True
    room = 0
    for n in neighbours:
        if n.is_free and room < 2 and suited_good(colony, n, cache) is good:
            room += 1
            gain += CLUSTER_ROOM_SHARE * later * ((1 if has_bonus else 2) if room == 1 else 1) * 0.5 ** (room - 1)
    return gain


def cluster_worth(colony: Colony, player, plot: Plot, holdings: Holdings | None = None,
                  cache: dict | None = None) -> float:
    """What the plot adds to the player's land layout on top of ``plot_worth``:
    ``cluster_gain`` x ``CLUSTER_KEEP`` (the plan changes: re-outfits break
    blocks), for the good it would work best, or for another good whose block
    pays more than the output given up over the rounds left."""
    if not CLUSTER_PLAN or plot.is_town:
        return 0.0
    left = rounds_left(colony)
    if left <= 0:
        return 0.0
    holdings = holdings or colony.holdings()
    needs = _needs(colony, holdings, player)
    saved = plot.owner
    plot.owner = player
    try:
        values = {good: mule_value_per_round(colony, holdings, needs, plot, good, player)
                  for good in CLUSTER_GOODS}
    finally:
        plot.owner = saved
    best = max(values.values())
    if best <= 0:
        return 0.0
    out = 0.0
    for good, value in values.items():
        if value <= 0 or not can_mine(colony, plot, good):
            continue
        gain = CLUSTER_KEEP * cluster_gain(colony, player, plot, good, left, bonus_unit_worth(colony, good), cache)
        out = max(out, gain - (best - value) * left)
    return out
