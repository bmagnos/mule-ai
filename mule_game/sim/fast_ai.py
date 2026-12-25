"""The original computer players' valuations (world/ai.py), written for speed.

The development turns and the land grant spend most of their time in
``ai.forecast_values`` (the price forecast: a simulated production of every
plot and a few simulated price updates) and in valuing plots
(``plot_good_value`` / ``best_good_for_plot``, through
``production.plot_output``). Here they are the same arithmetic on plain
lists, with what cannot change worked out once:

* the forecast's simulated production has no random spread and no energy
  shortage, so every simulated round produces the same: it is worked out
  once (the core runs it every round; the plots' ``production`` ends the
  same) and the M.U.L.E. counts and production (``colony.holdings()``,
  with its crystite reveal) once;
* the simulated price updates on local numbers (the players' food and
  energy are 0 during the forecast, so the supply sums are plain sums),
  drawing the same random numbers in the same order;
* a player's extra points for food and energy are worked out once per
  valuation, not once per plot and good.

``installed()`` puts them in place of the core's functions for the time of a
game (``sim.play_colony`` with ``fast=True``); they give exactly what the
core's give (``tools/check_fastsim.py``). With a mod that changes M.U.L.E.
output, the forecast's crystite price or the M.U.L.E. price (an ``adjust``
hook) they call the core's functions instead.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager

from .. import modding
from ..world import ai, production, store as S
from ..world.model import Good
from ..world.turn import distance_to_town

F, E, SM, C = Good.FOOD, Good.ENERGY, Good.SMITHORE, Good.CRYSTITE
_GOOD = (F, E, SM, C)
# adjust hooks that change what is worked out here
_ADJUSTED = ("plot_output", "plot_production", "max_output", "crystite_forecast", "mule_price")

_core = {name: getattr(ai, name) for name in
         ("forecast_values", "best_mule_move", "score_land", "land_auction_values")}


def _plain() -> bool:
    """No mod adjusts what the fast functions work out."""
    adjusters = modding._active.adjusters
    return not adjusters or not any(name in adjusters for name in _ADJUSTED)


def _map(colony):
    """The plots in number order, each plot's neighbours (indexes) and distance to
    town - fixed for a game (kept on the colony)."""
    m = getattr(colony, "_sim_map", None)
    if m is None or m[0] is not colony.plots:
        plots = colony.all_plots()
        neigh = tuple(tuple(n.index for n in colony.neighbours(pl)) for pl in plots)
        dist = tuple(distance_to_town(pl) for pl in plots)
        m = (colony.plots, plots, neigh, dist)
        colony._sim_map = m
    return m


def _holdings(plots, n: int):
    """colony.holdings() as lists: mules[good][player], produced[good][player],
    mule_total[player]; reveals the crystite under crystite M.U.L.E.s as it does."""
    mules = [[0] * n for _ in range(4)]
    produced = [[0] * n for _ in range(4)]
    total = [0] * n
    for pl in plots:
        owner = pl.owner
        if owner is None:
            continue
        f = pl.outfit
        if f is None:
            continue
        p = owner.number
        total[p] += 1
        mules[f][p] += 1
        produced[f][p] += pl.production
        if f is C:
            pl.crystite_survey = pl.crystite
            pl.crystite_guess = False
    return mules, produced, total


# ---------------------------------------------------------------- the price forecast
def _forecast(colony, rounds: int):
    """ai.forecast_values; also returns the holdings after it (as lists)."""
    _, plots, neigh, _dist = _map(colony)
    players = colony.players
    n = len(players)
    store = colony.store
    price, floor = store.price, store.price_floor
    saved_round = colony.round
    saved = (price[F], price[E], price[SM])
    saved_goods = [(pl.goods[F], pl.goods[E]) for pl in players]
    floor[F] = floor[E] = S.SIMULATION_FLOOR

    supply_e = store.stock[E]
    for pl in reversed(players):
        supply_e = (supply_e + pl.goods[E]) & 0xFF
    supply_f = store.stock[F]
    for pl in reversed(players):
        supply_f = (supply_f + pl.goods[F]) & 0xFF
    supply_s = S.smithore_supply(colony)
    for pl in players:
        pl.goods[F] = pl.goods[E] = 0

    # production.produce(colony, simulated=True): the same every simulated round
    mules = _holdings(plots, n)[0]
    cap = production.max_output()
    for i in range(len(plots) - 1, -1, -1):
        pl = plots[i]
        owner, f = pl.owner, pl.outfit
        if owner is None or f is None:
            pl.production = 0
            continue
        units = (mules[f][owner.number] // 3 + (pl.crystite if f is C else pl.base_yield[f])) & 0xFF
        for j in neigh[i]:
            near = plots[j]
            if near.owner is owner and near.outfit is f:
                units = (units + 1) & 0xFF
                break
        pl.production = 0 if units & 0x80 else (units if units < cap else cap)
    mules, produced, total = _holdings(plots, n)

    # _simulated_prices: food and energy supply (the players hold none now)
    made_f = sum(produced[F])
    made_e = sum(produced[E])
    users = [mules[F][p] + mules[SM][p] + mules[C][p] for p in range(n)]
    energy_demand = (sum(users) + 4) & 0xFF
    price_cap = S.price_cap()
    byte_cap = S.byte_price_cap()
    floor_f, floor_e = floor[F], floor[E]
    need = colony.food_need
    goods_need = colony.goods_need
    rng = colony.rng
    low_ratio, high_ratio = S.SMITHORE_RATIO_RANGE
    smithore_demand = 5

    def sd(old, supply, demand):
        ratio = (((demand & 0xFF) * 8) // (supply if supply > 1 else 1)) & 0xFF
        scaled = ((old * ratio) & 0xFFFF) >> 4
        scaled = (scaled + (scaled >> 1)) & 0xFFFF
        return ((old >> 2) + scaled) & 0xFFFF

    def capped(p, low, cap):
        if cap and p >= cap:
            p = cap
        return p if p > low else low

    def update(rnd):
        nonlocal supply_f, supply_e, supply_s
        food_demand = ((need + (1 if rnd % 4 == 0 else 0)) * 4) & 0xFF
        supply_f = min(0xFF, supply_f + made_f)
        price[F] = capped(sd(price[F], supply_f, food_demand), floor_f, price_cap)
        for p in range(n - 1, -1, -1):
            goods_need[p] = users[p]
        supply_e = min(0xFF, supply_e + made_e)
        price[E] = capped(sd(price[E], supply_e, energy_demand), floor_e, price_cap)
        # update_smithore_and_crystite_price, spread width 0
        ratio = (((smithore_demand & 0xFF) * 8) // (supply_s if supply_s > 1 else 1)) & 0xFF
        ratio = min(max(ratio, low_ratio), high_ratio)
        old = price[SM]
        scaled = ((old * ratio) & 0xFFFF) >> 4
        scaled = (scaled + (scaled >> 1)) & 0xFFFF
        p = capped(((old >> 2) + scaled) & 0xFFFF, S.SMITHORE_RATIO_FLOOR, byte_cap)
        p = min(p, 0xFF)                                    # smithore_price_moved(p, 0)
        floor[SM] = S.SMITHORE_FLOOR
        price[SM] = capped(p, S.SMITHORE_FLOOR, byte_cap)
        price[C] = S.CRYSTITE_PRICE_BASE + rng.below(S.CRYSTITE_PRICE_RANGE)
        supply_f = max(0, supply_f - food_demand)
        supply_e = max(0, supply_e - energy_demand)
        supply_s = max(0, supply_s - smithore_demand)

    rnd = saved_round
    update(rnd)
    price[F], price[E], price[SM] = saved
    sums = [0, 0, 0]
    for _ in range(rounds):
        update(rnd)
        sums[0] = (sums[0] + price[F]) & 0xFFFF
        sums[1] = (sums[1] + price[E]) & 0xFFFF
        sums[2] = (sums[2] + price[SM]) & 0xFFFF
        rnd += 1

    price[C] = (saved_round * 4 + 100) & 0xFF
    cap = price_cap or ai.AI_PRICE_LIMIT
    limit = min(cap, ai.AI_PRICE_LIMIT)
    values = [min(s // rounds, limit) >> 3 for s in sums] + [min(price[C], limit) >> 3]
    price[F], price[E], price[SM] = saved
    for pl, (food, energy) in zip(players, saved_goods):
        pl.goods[F], pl.goods[E] = food, energy
    floor[F], floor[E] = S.FOOD_FLOOR, S.ENERGY_FLOOR
    colony.computer_turn["values"] = list(values)
    return values, mules, produced, total


def _kernels():
    """c_engine/kernels.py while a C-engine game runs (ai.c), else None."""
    kernels = sys.modules.get("mule_game.sim.c_engine.kernels")
    return kernels if kernels is not None and kernels.active is not None else None


def forecast_values(colony, rounds: int) -> list[int]:
    """ai.forecast_values."""
    if not _plain():
        return _core["forecast_values"](colony, rounds)
    kernels = _kernels()
    if kernels is not None:
        found = kernels.ai_forecast(colony, rounds, sys.modules[__name__])
        if found is not None:
            return found
    return _forecast(colony, rounds)[0]


# ---------------------------------------------------------------- valuing plots
def _points(colony, p: int, values, mules, produced, total) -> list[int]:
    """Points per unit of each good for player p: ``values`` with
    plot_good_value's extra points for food and energy."""
    points = list(values)
    if colony.round != 1:
        owner = colony.players[p]
        marks = colony.shortage_marks
        users = mules[F][p] + mules[SM][p] + mules[C][p]
        have = (owner.goods[F] + produced[F][p]) & 0xFF
        if have < colony.food_need:
            points[F] = (points[F] + 9 + 1) & 0xFF
            if F in marks:
                points[F] = (points[F] + 4) & 0xFF
        elif mules[F][p] == 0:
            points[F] = (points[F] + 1 + 11) & 0xFF
        have = (owner.goods[E] + 1 + produced[E][p]) & 0xFF
        energy_mules = mules[E][p]
        if have < users:
            points[E] = (points[E] + 9 + 2) & 0xFF
            if E in marks:
                points[E] = (points[E] + 4) & 0xFF
        elif energy_mules == 0 or (total[p] >> 2) > energy_mules:
            points[E] = (points[E] + 2 + 11) & 0xFF
    return points


def _worth(pl, i: int, good: int, owner, p: int, points, mules, plots, neigh, estimate: int) -> int:
    """plot_good_value (with production.plot_output) for good number ``good``."""
    if good == 3:
        base = (pl.crystite_survey & 0x0F) if estimate else pl.crystite
    else:
        base = pl.base_yield[_GOOD[good]]
    m = mules[good][p]
    if estimate:
        count = m + 1
        units = (count // 3 + base) & 0xFF
        if count % 3 == 0:
            units = (units + m) & 0xFF
    else:
        units = (m // 3 + base) & 0xFF
    bonus = 0
    for j in neigh[i]:
        near = plots[j]
        if near.owner is owner:
            if estimate == 2:
                bonus += 2
            if near.outfit == good:
                bonus += 1
    if bonus > estimate + 1:
        bonus = estimate + 1
    units = (units + bonus) & 0xFF
    worth = (units if units < 8 else 8) * points[good]
    return 0xFF if worth > 0xFF else worth


def _best_good(colony, pl, i: int, owner, p: int, points, mules, plots, neigh, estimate: int):
    """best_good_for_plot: (points, good number)."""
    top = 3 if colony.level == 2 else 2
    if pl.is_river or pl.is_town:
        top = 1
    best, best_good = 0, top
    for good in range(top, -1, -1):
        worth = _worth(pl, i, good, owner, p, points, mules, plots, neigh, estimate)
        if worth >= best:
            best, best_good = worth, good
    return best, best_good


# ---------------------------------------------------------------- the land grant and land auctions
def score_land(colony) -> dict[int, list[int]]:
    """ai.score_land."""
    if not _plain():
        return _core["score_land"](colony)
    kernels = _kernels()
    if kernels is not None:
        found = kernels.ai_score_land(colony, sys.modules[__name__])
        if found is not None:
            return found
    values = _forecast(colony, 3)[0]
    _, plots, neigh, dist = colony._sim_map
    mules, produced, total = _holdings(plots, len(colony.players))      # (colony.holdings())
    scores: dict[int, list[int]] = {}
    count = len(plots)
    for player in reversed(colony.players):
        p = player.number
        own_values = list(values)
        if colony.round == 1:
            favourite = colony.rng.below(4)
            if favourite != 3:
                own_values[favourite] = ai.FAVOURITE_GOOD_POINTS
        points = _points(colony, p, own_values, mules, produced, total)
        row = [0] * count
        for i in range(count - 1, -1, -1):
            pl = plots[i]
            if pl.owner is None and not pl.is_town:
                worth = _best_good(colony, pl, i, player, p, points, mules, plots, neigh, 2)[0]
                d = worth - dist[i]
                row[i] = d if d > 0 else 0
        scores[p] = row
    colony.land_scores = scores
    return scores


def land_auction_values(colony, plot) -> list[int]:
    """ai.land_auction_values."""
    if not _plain():
        return _core["land_auction_values"](colony, plot)
    _, plots, neigh, _dist = _map(colony)
    mules = _holdings(plots, len(colony.players))[0]                    # (colony.holdings())
    last = colony.computer_turn.get("values", [0, 0, 0, 0])
    values = list(ai.FIRST_ROUND_VALUES) + [last[3]]
    colony.computer_turn["values"] = values
    worth = [0] * len(colony.players)
    i = plot.index
    for player in reversed(colony.players):
        # (valued as in round 1: no extra points for food and energy)
        points = _best_good(colony, plot, i, player, player.number, values, mules, plots, neigh, 2)[0]
        points = (points + colony.rng.below(4)) & 0xFF
        worth[player.number] = (points * 8 * ((colony.last_round - colony.round) & 0xFF)) & 0xFFFF
    return worth


# ---------------------------------------------------------------- the development turn
def best_mule_move(colony, player, done):
    """ai.best_mule_move."""
    strategy = modding.computer_strategy(colony, player)
    if strategy is not None:
        choice = strategy.mule_move(colony, player, done)
        if choice is not None:
            return None if choice == strategy.PASS else choice
    if not _plain():
        return _core["best_mule_move"](colony, player, done)
    kernels = _kernels()
    if kernels is not None:
        found, choice = kernels.ai_best_mule_move(colony, player, done, sys.modules[__name__])
        if found:
            return choice
    store = colony.store
    values = _forecast(colony, 2)[0]
    _, plots, neigh, _dist = colony._sim_map
    mules, produced, total = _holdings(plots, len(colony.players))      # (colony.holdings())
    p = player.number
    points = _points(colony, p, values, mules, produced, total)
    estimate = 0                    # the first plot looked at is valued as production
    best_gain, choice = 0, None
    skip = done[:4]
    for i in range(len(plots) - 1, -1, -1):
        pl = plots[i]
        if pl.owner is not player or pl in skip:
            continue
        money = player.money
        outfit = pl.outfit
        if outfit is None:
            if store.mules == 0:
                continue
            money -= S.mule_price(colony, player)
            if money < 0:
                continue
            current = 0
        else:
            current = _worth(pl, i, outfit, player, p, points, mules, plots, neigh, estimate)
        estimate = 1
        worth, good = _best_good(colony, pl, i, player, p, points, mules, plots, neigh, 1)
        if outfit is not None and outfit == good:
            continue
        gain = worth - current
        if gain < ai.MIN_GAIN or gain < best_gain:
            continue
        good = _GOOD[good]
        if money - store.outfit_price[good] < 0:
            continue
        best_gain, choice = gain, (pl, good)
    return choice


@contextmanager
def installed():
    """The fast functions in place of world/ai.py's for the time of a game."""
    saved = {name: getattr(ai, name) for name in _core}
    ai.forecast_values = forecast_values
    ai.best_mule_move = best_mule_move
    ai.score_land = score_land
    ai.land_auction_values = land_auction_values
    try:
        yield
    finally:
        for name, fn in saved.items():
            setattr(ai, name, fn)
