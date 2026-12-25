"""Ness: a bonus ninth playable character, not in the original game.

He is drawn in full colour from his own sprite sheet (sprites.py; a thin
line under his feet in the player's colour shows whose he is) and plays
like the ordinary species, starting with $1000. He has no recording of his
name, so nothing is said where the game speaks a species' name. On the
original's species grid, Start points at him (he stands right of the grid);
with the species pager he is the last page.
"""
from __future__ import annotations

from mule_game.modding import ModSetup, ModSpecies

from . import sprites


class Ness(ModSpecies):
    name = "NESS"
    # in the style of the original's descriptions (5 lines of 32 columns)
    description = (
        "     FROM THE PLANET EARTH.    ",
        "     NESS NEVER GOES ANYWHERE  ",
        "     WITHOUT HIS CAP, HIS BAT  ",
        "     AND HIS BACKPACK.         ",
        "                               ",
    )
    speech = None

    def pose(self, direction, step):
        return sprites.STREET, sprites.pose_frame(direction, step >> 1), direction == 3

    def street_graphic(self, direction, moving, frame_count):
        return sprites.street_graphic(direction, moving, frame_count)

    def map_standing(self, sideways):
        return sprites.map_standing(sideways)

    def map_walking(self, sideways, step):
        return sprites.map_walking(sideways, step)


NESS = Ness()


def setup(mod: ModSetup) -> None:
    sprites.register()
    mod.add_species(NESS)
