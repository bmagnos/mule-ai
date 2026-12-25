"""The computer players' decisions outside the auctions, as the original makes them.

How a computer player values things
-----------------------------------
It forecasts the store's prices: it runs the next rounds' production and price
changes in its head (no random spread, everyone's food and energy put on the
market) and averages the prices. A unit of a good is then worth price // 8
"points" (prices above 250 count as 250). A plot's worth for a good is its
expected output (at most 8) times the points, with extra points for food or
energy the player is short of. Distances to the town count against land.

Land grant: before the cursor starts, each computer player scores every free
plot (best good's worth minus distance to town; plots in the lower two rows lose
1 or 2 more) and targets the best one, ties broken at random. In round 1 each
player also favours one random good (its points become 32).

Development turn: while it has time (35 or more), the computer player looks at
its plots and installs or re-outfits the M.U.L.E. that gains the most points (at
least 2), buying a M.U.L.E. if the plot has none and it can pay. On Tournament it
then has soil samples taken. Then it goes to the pub.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

from . import production
from .. import modding
from .model import Colony, Good, Holdings, Plot
from .planet import random_free_plot, spread_crystite
from .production import Estimate, plot_output
from .store import (ENERGY_FLOOR, FOOD_FLOOR, SIMULATION_FLOOR, food_demand, mule_price,
                    price_cap, smithore_supply, update_energy_price, update_food_price,
                    update_smithore_and_crystite_price)
from .turn import ASSAY_ERRAND, INSTALL_ERRAND, TurnClock, distance_to_town, walk_cost
from .events import gamble
from . import wampus

FAVOURITE_GOOD_POINTS = 32
FIRST_ROUND_VALUES = (3, 2, 6)            # food, energy, smithore points the land auction assumes
MIN_GAIN = 2
# Price forecasts are kept as price // 8 in a byte; a mod lifting the store's
# 250 cap still leaves the computers' view at most this.
AI_PRICE_LIMIT = 0x7FF
MIN_TIME_TO_INSTALL = 0x23
MIN_TIME_TO_ASSAY = 0x16
ROW_PENALTY_FROM = (27, 36)               # plots from these numbers on lose 1, then 2 more points


def row_penalty_from(colony: Colony) -> tuple[int, int]:
    """ROW_PENALTY_FROM: the first plots of the last two rows (on a mod's map too)."""
    columns, rows = colony.shape.columns, colony.shape.rows
    return (rows - 2) * columns, (rows - 1) * columns
START_WAIT, INSTALL_WAIT, ASSAY_WAIT = 20, 100, 200


# --------------------------------------------------------------------------- price forecast
def forecast_values(colony: Colony, rounds: int) -> list[int]:
    """Points per unit of food, energy, smithore and crystite, from a forecast of the
    store's prices over the next `rounds` rounds (see the module docstring).

    Like the original, the forecast leaves every plot's `production` at the last
    simulated round's output and draws one random number per simulated price
    update (the store's random crystite price)."""
    store = colony.store
    saved_round = colony.round
    saved_prices = {g: store.price[g] for g in (Good.FOOD, Good.ENERGY, Good.SMITHORE)}
    saved_goods = [(p.goods[Good.FOOD], p.goods[Good.ENERGY]) for p in colony.players]
    store.price_floor[Good.FOOD] = store.price_floor[Good.ENERGY] = SIMULATION_FLOOR

    supply = [store.stock[Good.FOOD], store.stock[Good.ENERGY], smithore_supply(colony)]
    for player in reversed(colony.players):
        supply[1] = (supply[1] + player.goods[Good.ENERGY]) & 0xFF
    for player in reversed(colony.players):
        supply[0] = (supply[0] + player.goods[Good.FOOD]) & 0xFF
    for player in colony.players:
        player.goods[Good.FOOD] = player.goods[Good.ENERGY] = 0

    production.produce(colony, simulated=True)
    _simulated_prices(colony, supply)
    for good, price in saved_prices.items():
        store.price[good] = price
    sums = [0, 0, 0]
    left = rounds
    while True:
        _simulated_prices(colony, supply)
        for i, good in enumerate((Good.FOOD, Good.ENERGY, Good.SMITHORE)):
            sums[i] = (sums[i] + store.price[good]) & 0xFFFF
        colony.round += 1
        left -= 1
        if left == 0:
            break
        production.produce(colony, simulated=True)

    averages = [s // rounds for s in sums]
    colony.round = saved_round
    store.price[Good.CRYSTITE] = modding.adjusted("crystite_forecast", (saved_round * 4 + 100) & 0xFF, colony)
    cap = price_cap() or AI_PRICE_LIMIT
    values = [min(price, cap, AI_PRICE_LIMIT) >> 3 for price in averages + [store.price[Good.CRYSTITE]]]
    for good, price in saved_prices.items():
        store.price[good] = price
    for player, (food, energy) in zip(colony.players, saved_goods):
        player.goods[Good.FOOD], player.goods[Good.ENERGY] = food, energy
    store.price_floor[Good.FOOD], store.price_floor[Good.ENERGY] = FOOD_FLOOR, ENERGY_FLOOR
    colony.computer_turn["values"] = list(values)
    return values


def _simulated_prices(colony: Colony, supply: list[int]) -> None:
    """One simulated price update: the market's supply carries over, less what the
    colony uses (food 4 x need, energy users + 4, 5 M.U.L.E.s' worth of smithore)."""
    holdings = colony.holdings()
    supply[0] = update_food_price(colony, holdings, supply[0])
    supply[1], energy_demand = update_energy_price(colony, holdings, supply[1])
    update_smithore_and_crystite_price(colony, supply[2], 5, 0)
    demand = [food_demand(colony), energy_demand, 5]
    for i in range(3):
        supply[i] = max(0, supply[i] - demand[i])


# --------------------------------------------------------------------------- valuing plots
def plot_good_value(colony: Colony, holdings: Holdings, plot: Plot, good: Good, player: int,
                    values: list[int], estimate: int) -> int:
    """Points a M.U.L.E. of `good` on `plot` is worth to computer player `player`:
    expected units (at most 8) x points per unit (at most 255).

    After round 1 food and energy get extra points: +9 + (1 food, 2 energy), +4 more
    if the last status screen announced a colony shortage of it, when the player will
    not have enough of it (food: stock + production below the need; energy: stock +
    production + 1 below its M.U.L.E.s' use); +11 + (1 or 2) when it has enough but
    no M.U.L.E. making it (energy: also when it has fewer energy M.U.L.E.s than a
    quarter of all its M.U.L.E.s)."""
    units = plot_output(colony, holdings, plot, good, player, estimate)
    users = holdings.mules[Good.FOOD][player] + holdings.mules[Good.SMITHORE][player] + \
        holdings.mules[Good.CRYSTITE][player]
    points = values[good]
    number = int(good) + 1
    owner = colony.players[player]
    if colony.round != 1 and good in (Good.FOOD, Good.ENERGY):
        short = enough_without_mule = False
        if good is Good.FOOD:
            have = (owner.goods[Good.FOOD] + holdings.produced[Good.FOOD][player]) & 0xFF
            if have < colony.food_need:
                short = True
            elif holdings.mules[Good.FOOD][player] == 0:
                enough_without_mule = True
        else:
            have = (owner.goods[Good.ENERGY] + 1 + holdings.produced[Good.ENERGY][player]) & 0xFF
            energy_mules = holdings.mules[Good.ENERGY][player]
            if have < users:
                short = True
            elif energy_mules == 0 or (holdings.mule_total[player] >> 2) > energy_mules:
                enough_without_mule = True
        if short:
            points = (points + 9 + number) & 0xFF
            if good in colony.shortage_marks:
                points = (points + 4) & 0xFF
        elif enough_without_mule:
            points = (points + number + 11) & 0xFF
    worth = min(units, 8) * points
    return 0xFF if worth > 0xFF else worth


def best_good_for_plot(colony: Colony, holdings: Holdings, plot: Plot, player: int,
                       values: list[int], estimate: int) -> tuple[int, Good]:
    """The best good for a plot and its points. Crystite only counts on Tournament;
    on the river only food and energy. On a tie the cheaper good wins."""
    top = Good.CRYSTITE if colony.level == 2 else Good.SMITHORE
    if plot.is_river or plot.is_town:
        top = Good.ENERGY
    best, best_good = 0, top
    for good in sorted((g for g in Good if g <= top), reverse=True):
        worth = plot_good_value(colony, holdings, plot, good, player, values, estimate)
        if worth >= best:
            best, best_good = worth, good
    return best, best_good


# --------------------------------------------------------------------------- the land grant
def score_land(colony: Colony) -> dict[int, list[int]]:
    """Every player's score for every plot before the land grant (0 for land that is
    owned and for the town). Stored in colony.land_scores for pick_best_plot."""
    values = forecast_values(colony, 3)
    holdings = colony.holdings()
    scores: dict[int, list[int]] = {}
    for player in reversed(colony.players):
        p = player.number
        own_values = list(values)
        if colony.round == 1:
            favourite = colony.rng.below(4)
            if favourite != 3:
                own_values[favourite] = FAVOURITE_GOOD_POINTS
        row = [0] * colony.plot_count
        for plot in reversed(colony.all_plots()):
            if plot.is_free:
                worth, _good = best_good_for_plot(colony, holdings, plot, p, own_values, Estimate.AI_LAND)
                row[plot.index] = max(0, worth - distance_to_town(plot))
        scores[p] = row
    colony.land_scores = scores
    return scores


def best_plot_index(colony: Colony, player: int, start: int) -> int:
    """The plot (number `start`..44) with the player's best land score; plots from 27
    on lose 1 point and from 36 on 2 (counted only for plots after `start`). On a tie
    a random byte with its top two bits set moves the choice to the later plot."""
    scores = colony.land_scores[player]
    penalty = best = choice = 0
    penalty_from = row_penalty_from(colony)
    for index in range(start, colony.plot_count):
        score = max(0, scores[index] - penalty)
        if score == best:
            colony.ai_random = colony.rng.next_byte()     # (kept: the auctions use it)
            if (colony.ai_random & 0xC0) == 0xC0:
                best, choice = score, index
        elif score > best:
            best, choice = score, index
        if index + 1 in penalty_from:
            penalty += 1
    return choice


def is_original_colony(colony: Colony) -> bool:
    """Four seats on the original's map: everything exactly as the original."""
    return len(colony.players) <= 4 and colony.shape.is_original


def free_target(colony: Colony, player: int, plot: Plot | None, start: int) -> Plot | None:
    """(A mod's bigger colony) the plot itself if it is free and at or after
    plot ``start``, else the free plot from there with the player's best land
    score (the nearest to town on a tie): on a big crowded map every land
    score left can be 0 and the original's pick (any plot on a tie) may then
    be an owned plot or the town, and the computer would get none. The
    original (4 seats, its map) keeps its own pick, whatever it is."""
    if is_original_colony(colony) or (plot is not None and plot.is_free and plot.index >= start):
        return plot
    scores = colony.land_scores.get(player) or [0] * colony.plot_count
    free = [p for p in colony.all_plots()[start:] if p.is_free]
    if not free:
        return plot
    return max(free, key=lambda p: (scores[p.index], -distance_to_town(p), -p.index))


def land_grant_targets(colony: Colony) -> dict[int, Plot | None]:
    """Before the land grant: the plot each computer player wants (by player number;
    humans are not in the dict). When at least 4 plots (one a player) are free, a computer player
    ranked above another that wants the same plot gives way and picks again."""
    score_land(colony)
    targets: dict[int, int] = {}
    for player in reversed(colony.players):
        if player.is_computer:
            targets[player.number] = best_plot_index(colony, player.number, 0)
    random_free_plot(colony)
    seats = len(colony.players)                   # (4; a mod's bigger colony more)
    if len(colony.free_plots()) >= seats:
        order = colony.turn_order
        rank = seats - 2
        while rank >= 0:
            p = order[rank]
            later = [targets.get(q) for q in order[rank + 1:]]
            if p in targets and targets[p] in later:
                colony.land_scores[p][targets[p]] = 0
                targets[p] = best_plot_index(colony, p, 0)
                rank = seats - 2
                continue
            rank -= 1
    chosen = {p: colony.plot(i) for p, i in targets.items()}
    for p in chosen:                              # (mods) a computer with its own strategy
        strategy = modding.computer_strategy(colony, colony.players[p])
        if strategy is not None:
            plot = strategy.land_grant_plot(colony, colony.players[p], colony.plot(0))
            if plot is not None:
                chosen[p] = plot
        chosen[p] = free_target(colony, p, chosen[p], 0)     # (a bigger colony: a free plot)
    return chosen


def pick_best_plot(colony: Colony, player: int, from_plot: Plot) -> Plot | None:
    """During the land grant, once the cursor has passed a computer player's target:
    its best plot at or after `from_plot`."""
    strategy = modding.computer_strategy(colony, colony.players[player])     # (mods)
    if strategy is not None:
        plot = strategy.land_grant_plot(colony, colony.players[player], from_plot)
        if plot is not None:
            return free_target(colony, player, plot, from_plot.index)
    plot = colony.plot(best_plot_index(colony, player, from_plot.index))
    return free_target(colony, player, plot, from_plot.index)     # (a bigger colony: a free plot)


def land_auction_values(colony: Colony, plot: Plot) -> list[int]:
    """What each player thinks `plot` is worth at a land auction (the computer
    traders' limits; index = player number, worked out for players 3..0):
    8 x (the plot's points with first-round values - food 3, energy 2, smithore 6 -
    plus random 0..3) x rounds left. Crystite keeps the points of the last forecast.
    Like the original, those first-round values stay as the forecast values."""
    holdings = colony.holdings()
    last = colony.computer_turn.get("values", [0, 0, 0, 0])
    values = list(FIRST_ROUND_VALUES) + [last[3]]
    colony.computer_turn["values"] = values
    worth = [0] * len(colony.players)
    for player in reversed(colony.players):
        saved_round = colony.round
        colony.round = 1
        points, _good = best_good_for_plot(colony, holdings, plot, player.number, values, Estimate.AI_LAND)
        colony.round = saved_round
        points = (points + colony.rng.below(4)) & 0xFF
        worth[player.number] = (points * 8 * ((colony.last_round - colony.round) & 0xFF)) & 0xFFFF
    return worth


# --------------------------------------------------------------------------- development turn
@dataclass
class DevelopmentAction:
    """One thing a computer player does on its development turn, already applied to
    the world: "install" (a M.U.L.E. outfitted for `outfit` put on `plot`, bought
    first if the plot had none) or "assay" (soil sample of `plot`; its crystite is
    now known). `time_cost` is the turn time it costs (walking there and back);
    charge it after the wait for an assay, before the wait for an install, like the
    original."""
    kind: str
    plot: Plot
    outfit: Good | None = None
    time_cost: int = 0
    bought_mule: bool = False
    cost: int = 0                   # a building's price ("build", mods only)
    from_plot: Plot | None = None   # "move" (mods only): where the M.U.L.E. came from
    refund: int = 0                 # "sell" (mods only): what the corral paid back


def _strategy_mule_errand(colony: Colony, player, choice) -> DevelopmentAction | None:
    """(Mods) a strategy's ``mule_move`` of the kinds the original's computers
    never make, as a human makes them; applied to the world. None (the
    turn's M.U.L.E. moves are over, as PASS) if the move cannot be made.

    * ``(MOVE, from_plot, to_plot, good)``: pick up the M.U.L.E. of
      ``from_plot``, outfit it for ``good`` on the way (None: keep its
      outfit; paid at the outfitter's price), install it on ``to_plot`` -
      swapping with the one there, which goes back to ``from_plot``. Both
      plots its own; no mining M.U.L.E. on the river. Two trips' time.
    * ``(SELL, plot)``: take the M.U.L.E. of ``plot`` back to the corral (the
      store takes it back at the M.U.L.E. price; the outfit is lost)."""
    from .store import spendable_money
    kind = choice[0]
    store = colony.store
    if kind == modding.ComputerStrategy.SELL and len(choice) == 2:
        plot = choice[1]
        if plot is None or plot.owner is not player or plot.outfit is None:
            return None
        refund = mule_price(colony, player)
        plot.outfit = None
        store.mules += 1
        player.money += refund
        return DevelopmentAction("sell", plot, None, walk_cost(plot, INSTALL_ERRAND), refund=refund)
    if kind != modding.ComputerStrategy.MOVE or len(choice) != 4:
        return None
    src, dst, good = choice[1], choice[2], choice[3]
    if src is None or dst is None or src is dst or src.owner is not player or dst.owner is not player \
            or src.outfit is None:
        return None
    led = src.outfit if good is None else Good(good)
    back = dst.outfit
    if (led >= Good.SMITHORE and dst.is_river) or (back is not None and back >= Good.SMITHORE and src.is_river):
        return None
    cost = 0
    if good is not None:
        cost = store.outfit_price[led]
        if spendable_money(colony, player) < cost:
            return None
        player.money -= cost
    src.outfit, dst.outfit = back, led
    return DevelopmentAction("move", dst, led, walk_cost(src, INSTALL_ERRAND) + walk_cost(dst, INSTALL_ERRAND),
                             cost=cost, from_plot=src)


@dataclass
class _TurnMemory:
    """What a computer player remembers during one development turn."""
    key: tuple
    done: list = field(default_factory=list)        # plots outfitted this turn
    phase: str = "install"                           # then "assay" (Tournament), then "done"
    known_threes: int | None = None
    after_build: str = "done"                        # (mods) the phase after "build"
    after_sale: str = "done"                         # (mods) the phase after "sale"
    spread_pending: bool = False


def _memory(colony: Colony, player) -> _TurnMemory:
    key = (colony.round, player.number, id(colony))
    memory = colony.computer_turn.get("memory")
    if memory is None or memory.key != key or colony.computer_turn.get("fresh"):
        memory = _TurnMemory(key)
        colony.computer_turn["memory"] = memory
        colony.computer_turn["fresh"] = False
    return memory


def start_computer_turn(colony: Colony, player) -> None:
    """Call when a computer player's development turn begins (forgets what it did on
    an earlier turn)."""
    colony.computer_turn["fresh"] = True
    _memory(colony, player)


def weighs_mules(colony: Colony, player, turn_time: int) -> bool:
    """Is the computer player's next move (next_development_action) one that weighs
    up installing a M.U.L.E. (forecasting the prices)?"""
    return _memory(colony, player).phase == "install" and turn_time >= MIN_TIME_TO_INSTALL


def next_development_action(colony: Colony, player, turn_time: int) -> DevelopmentAction | None:
    """The computer player's next move on its development turn, applied to the world,
    or None when it is done (it then goes to the pub, or its time has run out).

    With 35 or more time left it installs or re-outfits the M.U.L.E. that gains it
    the most (see best_mule_move). After that, on Tournament only, with 22 or more
    time left and fewer than 3 plots known to hold high crystite, it has soil
    samples taken (see best_assay_plot). Call start_computer_turn first."""
    memory = _memory(colony, player)
    store = colony.store
    if memory.spread_pending:
        spread_crystite(colony)
        memory.spread_pending = False
    if memory.phase == "install":
        if turn_time >= MIN_TIME_TO_INSTALL:
            choice = best_mule_move(colony, player, memory.done)
            if choice is not None and isinstance(choice[0], str):      # (mods) MOVE / SELL
                action = _strategy_mule_errand(colony, player, choice)
                if action is not None:
                    memory.done.extend(p for p in (action.from_plot, action.plot) if p is not None)
                    return action
                choice = None
            if choice is not None:
                plot, good = choice
                memory.done.append(plot)
                bought = plot.outfit is None
                if bought:
                    player.money -= mule_price(colony, player)
                    store.mules -= 1
                player.money -= store.outfit_price[good]
                plot.outfit = good
                return DevelopmentAction("install", plot, good, walk_cost(plot, INSTALL_ERRAND), bought)
        strategy = modding.computer_strategy(colony, player)
        memory.phase = "assay" if colony.level == 2 or modding.strategy_flag(
            strategy, "assay_every_level") else "done"
        memory.known_threes = sum(1 for p in colony.all_plots()
                                  if not p.crystite_guess and p.crystite_survey == 3)
        if modding.buildings():
            memory.phase, memory.after_build = "build", memory.phase
        if modding.overrides(strategy, "land_sale_plot"):      # (mods) the land office
            memory.phase, memory.after_sale = "sale", memory.phase
    if memory.phase == "sale":                  # (mods only) plots put up for sale
        if turn_time >= MIN_TIME_TO_ASSAY:
            strategy = modding.computer_strategy(colony, player)
            plot = strategy.land_sale_plot(colony, player)
            if plot is not None and plot != strategy.PASS and plot.owner is player \
                    and plot not in colony.land_for_sale:
                colony.land_for_sale.append(plot)
                return DevelopmentAction("land_sale", plot, None, walk_cost(plot, ASSAY_ERRAND))
        memory.phase = memory.after_sale
    if memory.phase == "build":                 # (mods only) one building a turn
        memory.phase = memory.after_build
        if turn_time >= MIN_TIME_TO_INSTALL:
            for building in modding.buildings():
                plot = building.computer_choice(colony, player)
                if plot is not None and plot.owner is player and plot.building is None:
                    cost = building.price(colony, player)
                    player.money -= cost
                    plot.building = building.id
                    return DevelopmentAction("build", plot, plot.outfit, walk_cost(plot, INSTALL_ERRAND),
                                             cost=cost)
    if memory.phase == "assay":
        strategy = modding.computer_strategy(colony, player)        # (mods) its own samples
        own = strategy.assay_plot(colony, player) if strategy is not None else None
        if own is not None:
            plot = None if own == strategy.PASS else own
            if plot is not None and turn_time >= MIN_TIME_TO_ASSAY:
                assay(colony, plot)
                memory.spread_pending = True
                return DevelopmentAction("assay", plot, None, walk_cost(plot, ASSAY_ERRAND))
        elif colony.level == 2 and memory.known_threes < 3 and turn_time >= MIN_TIME_TO_ASSAY:
            plot = best_assay_plot(colony, player)
            if plot is not None:
                assay(colony, plot)
                memory.spread_pending = True
                return DevelopmentAction("assay", plot, None, walk_cost(plot, ASSAY_ERRAND))
        memory.phase = "done"
    return None


@dataclass
class InstallMule:
    """The computer player puts a M.U.L.E. outfitted for `good` on `plot`."""
    plot: Plot
    good: Good
    bought_mule: bool


@dataclass
class BuildOnPlot:
    """(Mods) The computer player puts a building on `plot` for `cost`."""
    plot: Plot
    building: str
    cost: int


@dataclass
class MoveMule:
    """(Mods) The computer player led the M.U.L.E. of `from_plot` to `plot`
    (outfitted for `good`; `cost` paid for a new outfit); the one there, if
    any, went to `from_plot`."""
    from_plot: Plot
    plot: Plot
    good: Good
    cost: int


@dataclass
class SellMule:
    """(Mods) The computer player took the M.U.L.E. of `plot` back to the
    corral for `refund`."""
    plot: Plot
    refund: int


@dataclass
class LandForSale:
    """(Mods) The computer player put `plot` up for sale at the land office
    (auctioned before the colony's plots)."""
    plot: Plot


@dataclass
class AssayPlot:
    """The computer player has the soil of `plot` sampled (Tournament)."""
    plot: Plot


@dataclass
class Gamble:
    winnings: int


@dataclass
class TimeUp:
    """The turn ended with no time left ("TIME HAS RUN OUT")."""


def mule_errand_step(action: DevelopmentAction):
    """The MoveMule / SellMule / LandForSale step of a "move" / "sell" /
    "land_sale" action (mods only)."""
    if action.kind == "move":
        return MoveMule(action.from_plot, action.plot, action.outfit, action.cost)
    if action.kind == "land_sale":
        return LandForSale(action.plot)
    return SellMule(action.plot, action.refund)


def development_turn(colony: Colony, player, clock: TurnClock) -> Iterator[object | None]:
    """A computer player's whole development turn, one item per frame: None for a
    frame of waiting (the clock ticks), an InstallMule or AssayPlot on the frame it
    happens, and finally Gamble or TimeUp. Frame by frame like the original, so it
    draws the same random numbers at the same moments (scenes may use it directly,
    or call next_development_action themselves)."""
    start_computer_turn(colony, player)
    for _ in range(START_WAIT):
        clock.tick()
        yield None
    while True:
        action = next_development_action(colony, player, clock.time)
        if action is None:
            break
        if action.kind == "install":
            clock.charge(action.time_cost)
            yield InstallMule(action.plot, action.outfit, action.bought_mule)
            wait = INSTALL_WAIT
        elif action.kind == "build":
            clock.charge(action.time_cost)
            yield BuildOnPlot(action.plot, action.plot.building, action.cost)
            wait = INSTALL_WAIT
        elif action.kind in ("move", "sell", "land_sale"):          # (mods)
            clock.charge(action.time_cost)
            yield mule_errand_step(action)
            wait = INSTALL_WAIT
        else:
            yield AssayPlot(action.plot)
            wait = ASSAY_WAIT
        for _ in range(wait):
            clock.tick()
            yield None
        if action.kind == "assay":
            clock.charge(action.time_cost)
    hunt = wampus.start_hunt(colony, player)                # (mods) the wampus
    while hunt is not None and clock.time > 0:
        step = hunt.step(clock.time)
        if step.over:
            break
        clock.charge(step.charge)
        clock.tick()
        yield None if step.reward is None else wampus.WampusCaught(step.mountain, step.reward)
    if clock.time < 0:
        yield TimeUp()
        return
    yield Gamble(gamble(colony, player, clock.time))


def best_mule_move(colony: Colony, player, done: list[Plot]) -> tuple[Plot, Good] | None:
    """The M.U.L.E. to install or re-outfit next: the player's plot where the best
    good gains the most points over what is there now (at least 2; on a tie the
    lower-numbered plot), and which the player can pay for (a new M.U.L.E. if the
    plot has none, then the outfit). The first four plots done this turn are not
    looked at again (the original remembers only four)."""
    strategy = modding.computer_strategy(colony, player)        # (mods) its own choice
    if strategy is not None:
        choice = strategy.mule_move(colony, player, done)
        if choice is not None:
            return None if choice == strategy.PASS else choice
    store = colony.store
    values = forecast_values(colony, 2)
    holdings = colony.holdings()
    estimate = Estimate.PRODUCTION      # the first plot looked at is valued as production
    best_gain, choice = 0, None
    p = player.number
    for plot in reversed(colony.all_plots()):
        if plot.owner is not player or plot in done[:4]:
            continue
        money = player.money
        if plot.outfit is None:
            if store.mules == 0:
                continue
            money -= mule_price(colony, player)
            if money < 0:
                continue
            current = 0
        else:
            current = plot_good_value(colony, holdings, plot, plot.outfit, p, values, estimate)
        estimate = Estimate.AI_OUTFIT
        worth, good = best_good_for_plot(colony, holdings, plot, p, values, Estimate.AI_OUTFIT)
        if plot.outfit is good:
            continue
        gain = worth - current
        if gain < MIN_GAIN or gain < best_gain:
            continue
        if money - store.outfit_price[good] < 0:
            continue
        best_gain, choice = gain, (plot, good)
    return choice


def best_assay_plot(colony: Colony, player) -> Plot | None:
    """Tournament: the plot a computer player has sampled next: among its own plots,
    else among unowned ones (never the river), the plot whose crystite is only
    guessed at, with the highest guess. On a tie the later-found (lower-numbered)
    plot wins if a random byte is below $20."""
    for own in (True, False):
        target = _best_guess_plot(colony, player, own)
        if target is not None:
            return target
    return None


def _best_guess_plot(colony: Colony, player, own: bool) -> Plot | None:
    best_key, target = 0, None
    for plot in reversed(colony.all_plots()):
        if own and plot.owner is not player:
            continue
        if not own and plot.owner is not None:
            continue
        if plot.is_river or plot.is_town or not plot.crystite_guess:
            continue
        key = 0x80 | (plot.crystite_survey & 0x0F)
        if key < best_key:
            continue
        if key == best_key and colony.rng.next_byte() >= 0x20:
            continue
        best_key, target = key, plot
    return target


def assay(colony: Colony, plot: Plot) -> int:
    """The assay office's soil sample: the plot's crystite level becomes known
    (0 none, 1 low, 2 medium, 3 or more high). Returns the level."""
    plot.crystite_survey, plot.crystite_guess = plot.crystite, False
    return plot.crystite
