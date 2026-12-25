"""Big colony: up to 8 players, and a choice of planets (with a preview).

``players`` seats (4-8; default 6): the humans take the first seats as in the
original, the rest are computer players (the original computer, or a
personality or cunning computer when those mods are on). Players 5-8 play in
yellow, cyan, orange and purple.

``map``: one of the preset maps (``world.maps.presets``: every map file in
mule_game/config/maps/ and in a mod's ``maps/`` folder - drop a file there
to add one; the mods screen shows a preview of each, scenes/map_preview.py):
ORIGINAL (the NES's 9 x 5, exactly its maps), LARGE 13 x 7 and HUGE 17 x 9
(the original's generator at that size: the river down the middle column
with the town in its middle, a mountain for every four or so columns on
each side of the river in each row, 3 crystite peaks for every 45 plots),
MOUNTAINS (twice the mountains, mostly three-peaked, more crystite), TWO
RIVERS (a second river valley), IRATA VALLEY and DELTA (hand-made; DELTA
has three rivers). A bigger map is shown at the original's plot size, so
the map screens are bigger than the NES's 256 x 240 (the window scales
them to fit); the auction board gets a lane for each extra trader and the
status summary a second column.

Everything else is the core's rules, generalised for any number of players
and any map (``ModSetup.seat_players`` / ``use_map``): with 4 players on the
9 x 5 map the game is exactly the original. (Another map mod - a hand-made
map such as ``irata_valley`` - loaded after this one replaces its map.)
"""
from __future__ import annotations

from mule_game.modding import ModSetup
from mule_game.world import maps


def setup(mod: ModSetup) -> None:
    mod.seat_players(mod.settings["players"])
    mod.use_map(maps.preset(mod.settings["map"]))
