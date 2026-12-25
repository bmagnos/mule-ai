"""A player's development turn: its time limit and what walking costs.

Turn time is counted in the original's units: a full turn has 127; the clock
takes 2 units every 61 frames (one tick of 60 frames plus the reload frame), so
a full turn lasts about 65 seconds. Leaving town for a plot, a computer player
is charged walking time at once (see walk_cost).
"""
from __future__ import annotations

from dataclasses import dataclass

from .model import COLUMNS, Colony, Good, Plot

FULL_TURN = 0x75            # before the +10 every turn gets
TURN_BONUS = 0x0A
FRAMES_PER_TICK = 60
UNITS_PER_TICK = 2


def development_time(colony: Colony, player) -> int:
    """Time for the player's development turn: 117, cut in proportion when the
    player has less food than the colony's food need (117 * food // need, the
    "FOOD SHORTAGE DECREASES TIME" message), then +10."""
    time = FULL_TURN
    food = player.goods[Good.FOOD]
    if food < colony.food_need:
        time = (food * FULL_TURN) // colony.food_need
    return (time + TURN_BONUS) & 0xFF


def has_food_shortage(colony: Colony, player) -> bool:
    """Whether the turn starts with "FOOD SHORTAGE DECREASES TIME"."""
    return player.goods[Good.FOOD] < colony.food_need


@dataclass
class TurnClock:
    """The development turn's clock. Call tick() once per frame while it runs."""
    time: int
    frames_to_tick: int = FRAMES_PER_TICK

    def tick(self) -> None:
        """One frame. Every 61st frame the time drops by 2 while it is above 0 (from
        1 it goes to -1). Negative time means time has run out."""
        if self.frames_to_tick:
            self.frames_to_tick -= 1
            return
        self.frames_to_tick = FRAMES_PER_TICK
        if self.time > 0:
            self.time -= UNITS_PER_TICK

    @property
    def expired(self) -> bool:
        """Time has run out (0 or less)."""
        return self.time <= 0

    def charge(self, units: int) -> None:
        """Take `units` of time at once (walking); can make the time negative."""
        self.time -= units


def distance_to_town(plot: Plot) -> int:
    """Walking distance from the town to a plot as the computer players count it: the
    larger of the column distance and twice the row distance, +1 in the river
    column."""
    columns = abs(plot.column - plot.shape.town_column)
    rows = abs(plot.row - plot.shape.town_row) * 2
    distance = max(columns, rows)
    if columns == 0:
        distance += 1
    return distance


def walk_cost(plot: Plot, errand: int) -> int:
    """Time a computer player is charged for a trip to `plot`: 4 per step of distance
    plus the errand (25 to install a M.U.L.E., 10 to take a soil sample)."""
    return distance_to_town(plot) * 4 + errand


INSTALL_ERRAND = 25
ASSAY_ERRAND = 10


def plot_index(column: int, row: int) -> int:
    return row * COLUMNS + column
