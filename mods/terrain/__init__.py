"""Terrain matters: a mountain plot's smithore depends on its number of
peaks, as in the original computer versions (the NES gives every plot 1).

Settings: smithore from a 1-peak mountain (``smithore_min``, default 2) and
from a 3-peak one (``smithore_max``, default 4); a 2-peak mountain gives the
middle (rounded down). ``computer_yields`` also takes the computer versions'
other land: mountains make food 1 and energy 1, the river no smithore.

All of it is a change of rules.toml ``production.base_yield``, which is read
when a planet is made.
"""
from __future__ import annotations

from mule_game.modding import ModSetup

PLAINS = {"food": 2, "energy": 3, "smithore": 1}
RIVER = {"food": 4, "energy": 2, "smithore": 1}
COMPUTER_MOUNTAIN = {"food": 1, "energy": 1}
COMPUTER_RIVER = {"smithore": 0}


def smithore_by_peaks(low: int, high: int) -> dict[int, int]:
    """Smithore for 1, 2 and 3 peaks (low, the middle, high)."""
    low, high = min(low, high), max(low, high)
    return {1: low, 2: (low + high) // 2, 3: high}


def base_yields(settings: dict) -> dict:
    """The production.base_yield values for these settings."""
    smithore = smithore_by_peaks(settings["smithore_min"], settings["smithore_max"])
    mountain = dict(PLAINS)
    river = dict(RIVER)
    if settings["computer_yields"]:
        mountain.update(COMPUTER_MOUNTAIN)
        river.update(COMPUTER_RIVER)
    yields = {f"mountain_{peaks}": dict(mountain, smithore=units) for peaks, units in smithore.items()}
    yields["river"] = river
    return yields


def setup(mod: ModSetup) -> None:
    mod.override_config("rules", {"production": {"base_yield": base_yields(mod.settings)}})
