"""Production: what each M.U.L.E. makes, energy shortages, and what players use up
and lose before each goods auction.

How much a M.U.L.E. makes (the original's formula)
--------------------------------------------------
    the plot's base output for the good
  + 1 for every 3 M.U.L.E.s of that good the owner has (the learning curve)
  + 1 if any of the four neighbouring plots (left, up, down, right) is the owner's
    and works the same good (economies of scale; at most +1)
  then a random spread (none on Beginner, half width on Standard, full width on
  Tournament), limited to 0..8 units (rules.toml production.max_output).

A M.U.L.E. other than an energy M.U.L.E. needs one unit of energy. A player who
has fewer energy units than such M.U.L.E.s gets that many of them, picked at
random, switched off for the round (they produce nothing).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

from .model import Colony, Good, Holdings, Plot
from .. import config, modding

SPOILED_STOCKPILE = config.rules()["production"]["spoiled_stockpile"]  # 50: smithore and crystite above this are lost


class Estimate:
    """Who is asking for a plot's output: the real production, or a computer
    player weighing a plot (it counts one more M.U.L.E. of the good, and when
    choosing land it also values the owner's own neighbouring plots)."""
    PRODUCTION = 0
    AI_OUTFIT = 1
    AI_LAND = 2


def plot_output(colony: Colony, holdings: Holdings, plot: Plot, good: Good, owner_number: int,
                estimate: int = Estimate.PRODUCTION) -> int:
    """Units one M.U.L.E. of `good` on `plot` makes for player `owner_number`, before
    the random spread (see the module docstring). Computer players' estimates add
    1 to the M.U.L.E. count; when that count is a multiple of 3 they add the number
    of M.U.L.E.s again; for land they also count +2 for each own neighbour, with the
    neighbour bonus capped at estimate+1 instead of 1. Crystite estimates use what
    the colony knows about the plot rather than the hidden level."""
    if good is Good.CRYSTITE and estimate != Estimate.PRODUCTION:
        base = plot.crystite_survey & 0x0F
    else:
        base = plot.output_per_mule(good)
    count = holdings.mules[good][owner_number] + (1 if estimate else 0)
    learning, remainder = divmod(count, 3)
    units = (learning + base) & 0xFF
    if remainder == 0 and estimate:
        units = (units + holdings.mules[good][owner_number]) & 0xFF
    bonus = 0
    for near in colony.neighbours(plot):
        if near.owner is not None and near.owner.number == owner_number:
            if estimate == Estimate.AI_LAND:
                bonus += 2
            if near.outfit is good:
                bonus += 1
    bonus = min(bonus, estimate + 1)
    units = (units + bonus) & 0xFF
    return modding.adjusted("plot_output", units, colony, plot, good, owner_number, estimate)


def max_output() -> int:
    """The most one M.U.L.E. makes in a round: 8 (rules.toml, read when used
    so a mod can change it)."""
    return config.rules()["production"]["max_output"]


def clamp_output(units: int, colony: Colony | None = None, plot: Plot | None = None) -> int:
    """A spread result read as a signed byte, limited to 0..8. Given the plot,
    a mod may change the units (a building on it) and the limit first."""
    if units & 0x80:
        return 0
    if colony is None:
        return min(units, max_output())
    units = modding.adjusted("plot_production", units, colony, plot)
    return min(units, modding.adjusted("max_output", max_output(), colony, plot))


@dataclass
class ProductionReport:
    """What the last production made. `output[plot index]` is the units of each
    working plot; `switched_off` lists, per player number, the plots an energy
    shortage stopped."""
    output: dict[int, int] = field(default_factory=dict)
    switched_off: dict[int, list[Plot]] = field(default_factory=dict)
    largest: int = 0


def produce(colony: Colony, simulated: bool = False) -> ProductionReport:
    """Every plot with a M.U.L.E. produces (plot.production). In a simulation (the
    computer players' price forecasts) there is no random spread and no energy
    shortage."""
    holdings = colony.holdings()
    width = 0 if simulated else colony.level
    report = ProductionReport()
    for plot in reversed(colony.all_plots()):
        plot.production = 0
        if plot.owner is None or plot.outfit is None:
            continue
        units = plot_output(colony, holdings, plot, plot.outfit, plot.owner.number)
        units = clamp_output(colony.rng.spread(units, width), colony, plot)
        plot.production = units
        report.output[plot.index] = units
        report.largest = max(report.largest, units)
    if simulated:
        return report
    for player in reversed(colony.players):
        missing = holdings.energy_users(player) - player.goods[Good.ENERGY]
        if missing > 0:
            report.switched_off[player.number] = switch_off_mules(colony, player, missing)
    for plots in report.switched_off.values():
        for plot in plots:
            plot.production = 0
            report.output[plot.index] = 0
    return report


def switch_off_mules(colony: Colony, player, count: int) -> list[Plot]:
    """Energy shortage: `count` of the player's working non-energy M.U.L.E.s stop.
    Each one is found by drawing a random plot and looking from there towards
    plot 0 (wrapping to 44) for the next of the player's plots that qualifies."""
    off: list[Plot] = []
    plot_count = colony.plot_count
    for _ in range(count):
        index = colony.rng.below(plot_count)
        while True:
            plot = colony.plot(index)
            if (plot.owner is player and plot.outfit is not None and plot.outfit is not Good.ENERGY
                    and plot not in off):
                off.append(plot)
                break
            index = plot_count - 1 if index == 0 else index - 1
    return off


def run_production(colony: Colony) -> ProductionReport:
    """The production phase after all development turns."""
    return produce(colony, simulated=False)


def reveal_steps(colony: Colony) -> Iterator[tuple[Plot, int, int]]:
    """The production display: units appear on the map one at a time, on random
    plots, in the original's order. Yields (plot, units shown now, frames to wait
    before the next one). Draws its random numbers from colony.rng like the original
    (nothing happens in round 0)."""
    if colony.round == 0:
        return
    plot_count = colony.plot_count
    shown = [0] * plot_count

    def unfinished(i: int) -> bool:
        plot = colony.plot(i)
        return plot.outfit is not None and shown[i] < plot.production

    first = True
    while first or any(unfinished(i) for i in range(plot_count)):
        first = False
        while True:
            index = colony.rng.below(plot_count)
            if unfinished(index):
                break
            if not any(unfinished(i) for i in range(plot_count)):
                index = None
                break
        if index is None:
            return
        shown[index] += 1
        yield colony.plot(index), shown[index], (colony.rng.next_byte() & 0x0F) + 1


# --------------------------------------------------------------------------- before an auction
@dataclass
class GoodsChange:
    """One player's stock of a good through the steps shown before its auction:
    previous amount, usage, spoilage, production, and what is left (the surplus line)."""
    player: int
    previous: int
    after_usage: int
    after_spoilage: int
    after_production: int


def food_need(colony: Colony) -> int:
    """Food each player must keep for the next round."""
    return colony.food_need


def energy_need(colony: Colony, player) -> int:
    """Energy a player must keep: one per non-energy M.U.L.E., plus one."""
    return colony.holdings().energy_users(player) + 1


def goods_before_auction(colony: Colony, good: Good) -> list[GoodsChange]:
    """What happens to every player's stock of `good` before its auction.

    Food: each player eats the colony's food need, then half of what is left spoils.
    Energy: each player uses one unit per non-energy M.U.L.E., then a quarter of what
    is left spoils. Smithore and crystite: anything above 50 units is lost. Then
    the good's production of the round is added (at most 255 units)."""
    holdings = colony.holdings()
    changes = []
    for player in colony.players:
        have = player.goods[good]
        previous = have
        if good is Good.FOOD:
            have = max(0, have - colony.food_need)
            after_usage = have
            have -= have >> 1
        elif good is Good.ENERGY:
            have = max(0, have - holdings.energy_users(player))
            after_usage = have
            have -= have >> 2
        else:
            after_usage = have
            if have > SPOILED_STOCKPILE:
                have = SPOILED_STOCKPILE
        after_spoilage = have
        have = min(0xFF, have + holdings.produced[good][player.number])
        player.goods[good] = have
        changes.append(GoodsChange(player.number, previous, after_usage, after_spoilage, have))
    return changes


def raise_food_need(colony: Colony) -> None:
    """At the food auction of rounds 4 and 8 (every 4th round before the last), the
    colony's food need goes up by one. The goods auction (world/auction.py, the
    sim's fast and C auctions) already does this itself: only call it where the
    food auction is modelled by goods_before_auction alone (tests, check tools)."""
    if colony.round < colony.last_round and colony.round % 4 == 0:
        colony.food_need += 1
