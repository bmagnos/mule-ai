"""The species pager: the species screen shows one character at a time,
twice its size, instead of the original's 3x3 grid; Left/Right page
through them (species added by other mods too) and A or B takes the one
shown.

Runs that replay the original's recorded input need the original's grid,
so they run without this mod (``App(classic_species_screen=True)`` keeps it
off whatever else is chosen).
"""
from __future__ import annotations

from mule_game.modding import ModSetup

from .scene import PagerSpeciesPickScene


def setup(mod: ModSetup) -> None:
    mod.replace_scene("species_pick", PagerSpeciesPickScene)
