"""Golden wampus: each time the wampus hides on a mountain (at the start of
a turn and whenever it moves), it is golden with a chance of 1 in
``chance`` (default 10). The golden wampus is drawn in gold and pays
``reward`` (default $1000) instead of the round's $100-400.

Whether it is golden is drawn from the mod's own random numbers, not the
game's, so everything else happens as it would without the mod.
"""
from __future__ import annotations

import random

import numpy as np

from mule_game import assets
from mule_game.engine.screen import NES_RGB, ImageFrame, register_image_set
from mule_game.modding import ModSetup

GRAPHIC = ("golden_wampus", 0)
WAMPUS_SHEET, WAMPUS_TILE = "sprites_map_objects", 243      # the wampus (gfx_wampus)
# NES colours: lit top edge, body, shaded bottom edge
HIGHLIGHT, GOLD, SHADE = 0x38, 0x28, 0x17


def golden_pixels() -> np.ndarray:
    """The wampus's 8x8 sprite as RGBA in gold: its top edge lit, its bottom
    edge shaded."""
    tile = assets.graphics(WAMPUS_SHEET)[WAMPUS_TILE]
    solid = tile != 0
    out = np.zeros((8, 8, 4), np.uint8)
    for y in range(8):
        for x in range(8):
            if not solid[y, x]:
                continue
            if y == 0 or not solid[y - 1, x]:
                color = HIGHLIGHT
            elif y == 7 or not solid[y + 1, x]:
                color = SHADE
            else:
                color = GOLD
            out[y, x, :3] = NES_RGB[color]
            out[y, x, 3] = 255
    return out


class GoldenWampus:
    def __init__(self, reward: int, chance: int, rng: random.Random | None = None):
        self.reward = reward
        self.chance = chance
        self.rng = rng or random.Random()
        self.golden = False

    # --- the adjust functions (see modding.ADJUSTABLE)
    def wampus_spot(self, spot, colony):
        self.golden = self.rng.randrange(self.chance) == 0
        return spot

    def wampus_graphic(self, graphic, colony):
        return GRAPHIC if self.golden else graphic

    def wampus_reward(self, reward, colony, player):
        return self.reward if self.golden else reward


def setup(mod: ModSetup) -> None:
    register_image_set(GRAPHIC[0], [ImageFrame(golden_pixels())])
    wampus = GoldenWampus(mod.settings["reward"], mod.settings["chance"])
    for name in ("wampus_spot", "wampus_graphic", "wampus_reward"):
        mod.adjust(name, getattr(wampus, name))
