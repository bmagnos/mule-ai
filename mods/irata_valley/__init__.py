"""Irata Valley: an example of a hand-made map (``maps/irata_valley.toml``,
read with ``world.maps.load_map``). Copy this folder, draw your own map in
the TOML file (the format is in mule_game/world/maps.py) and turn the mod on.

A map file in a mod's ``maps/`` folder is also one of the preset maps the
``big_colony`` mod's MAP setting offers (with this mod on or off). Works
with any number of players (with ``big_colony`` on, whichever of the two is
loaded later decides the map: this one, by folder name).
"""
from __future__ import annotations

from mule_game.modding import ModSetup
from mule_game.world import maps


def setup(mod: ModSetup) -> None:
    mod.use_map(maps.load_map(mod.path("maps/irata_valley.toml")))
