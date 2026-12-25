"""Factories: a building a player buys and puts on one of their plots. It
multiplies what the plot's M.U.L.E. makes (x2 by default), after every other
bonus and the random spread; while the mod is on, one M.U.L.E. may make up
to 20 units a round (the original: 8).

Buying one: during your development turn, stand on your own plot on the map
and press Start (keyboard: P). The price (``cost``, default $300) is paid at
once; the factory stays with the plot (it works whenever a M.U.L.E. is
installed there) and counts its price in the owner's land on the status
screen. Computer players build one on the plot where it earns the most, when
it pays back well before the game ends and they keep money to spare.

Settings: ``cost``, ``multiplier`` (2-4), ``cap`` (the most units).
The default cost comes from tools/balance.py (see README, Mods).
"""
from __future__ import annotations

import numpy as np

from mule_game.engine.screen import ImageFrame, register_image_set
from mule_game.modding import ModBuilding, ModSetup
from mule_game.world import production
from mule_game.world.model import Good

MOD_ID = "factory"
IMAGE = "factory_building"
RESERVE = 200               # a computer player keeps this much after building
PAYBACK_MARGIN = 2          # ... and builds only if the factory pays back this many times over

# The picture, NES-like (14 x 13 pixels): k outline, r roof, b brick wall,
# y lit window, d door, c chimney, w smoke.
PICTURE = (
    "...........ww.",
    ".........www..",
    "..........w...",
    ".........kck..",
    ".........kck..",
    "..k...k..kck..",
    ".krk.krk.krck.",
    "krrrkrrrkrrrrk",
    "kbbbbbbbbbbbbk",
    "kbyybyybyybddk",
    "kbyybyybyybddk",
    "kbbbbbbbbbbddk",
    "kkkkkkkkkkkkkk",
)
COLOURS = {"k": (0, 0, 0), "r": (168, 16, 0), "b": (228, 92, 16), "y": (252, 224, 168),
           "d": (80, 48, 0), "c": (80, 80, 80), "w": (252, 252, 252)}


def picture() -> np.ndarray:
    h, w = len(PICTURE), len(PICTURE[0])
    px = np.zeros((h, w, 4), np.uint8)
    for y, line in enumerate(PICTURE):
        for x, ch in enumerate(line):
            if ch in COLOURS:
                px[y, x, :3] = COLOURS[ch]
                px[y, x, 3] = 255
    return px


class Factory(ModBuilding):
    id = MOD_ID
    name = "FACTORY"
    image = IMAGE
    offset = (1, -1)

    def __init__(self, cost: int, multiplier: int, cap: int):
        self.cost, self.multiplier, self.cap = cost, multiplier, cap

    def price(self, colony, player) -> int:
        return self.cost

    def computer_choice(self, colony, player):
        """The player's plot where a factory adds the most money over the rest
        of the game (extra units x the store's price now), if that is at least
        PAYBACK_MARGIN x its price and the player keeps RESERVE."""
        if player.money - self.cost < RESERVE:
            return None
        rounds_left = colony.last_round - colony.round + 1
        holdings = colony.holdings()
        best, choice = 0, None
        for plot in player.plots:
            if plot.outfit is None or plot.building is not None:
                continue
            units = production.plot_output(colony, holdings, plot, plot.outfit, player.number)
            extra = min(units * self.multiplier, self.cap) - min(units, self.cap)
            worth = extra * colony.store.price[plot.outfit] * rounds_left
            if worth > best:
                best, choice = worth, plot
        return choice if best >= PAYBACK_MARGIN * self.cost else None


def units_without_factory(colony, plot, units: int) -> int:
    """What the plot made this round before its factory (tools/balance.py)."""
    return colony.mod_state.get(MOD_ID, {}).get("plain", {}).get(plot.index, units)


def setup(mod: ModSetup) -> None:
    s = mod.settings
    factory = Factory(s["cost"], s["multiplier"], s["cap"])
    register_image_set(IMAGE, [ImageFrame(picture())])
    mod.add_building(factory)

    def plot_production(units: int, colony, plot) -> int:
        if plot is None or plot.building != MOD_ID:
            return units
        colony.mod_state.setdefault(MOD_ID, {}).setdefault("plain", {})[plot.index] = min(units, factory.cap)
        return units * factory.multiplier

    def max_output(units: int, colony, plot) -> int:
        return max(units, factory.cap)

    def land_score(land: int, colony, player) -> int:
        return land + factory.cost * sum(1 for p in player.plots if p.building == MOD_ID)

    mod.adjust("plot_production", plot_production)
    mod.adjust("max_output", max_output)
    mod.adjust("land_score", land_score)
