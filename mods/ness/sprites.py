"""Ness's graphics: unlike the eight species, whose NES art is coloured by
the player's palette, Ness is drawn in full colour from his own sprite sheet
(graphics/ness_sheet.png in this mod: 16x24 cells, 8 columns x 2 rows):

    row 0: 0-2 facing the camera, 3-5 facing away, 6 holding something up
    row 1: 0-2 walking left, 3-5 walking right

His frames are registered as full-colour image sets (engine.screen), so the
scenes draw him with the same ``(name, frame)`` graphics and
``Screen.metasprite`` calls as everybody else:

    STREET   his own 16x24 frames: town street, auction, status, species screen
    MAP      the same frames scaled down to the size of the map's 8x8 figures

Facing left he uses his walking-left frames; flipped (facing right) he uses
his walking-right frames rather than mirrored pixels.
"""
from __future__ import annotations

import os

import numpy as np
from PIL import Image

from mule_game.engine.screen import ImageFrame, register_image_set

SHEET = os.path.join(os.path.dirname(os.path.abspath(__file__)), "graphics", "ness_sheet.png")
CELL_W, CELL_H = 16, 24

STREET = "ness_street"
MAP = "ness_map"

# Frame numbers in both sets.
FRONT, BACK, CHEER, LEFT, RIGHT = (0, 1, 2), (3, 4, 5), 6, (7, 8, 9), (10, 11, 12)
_CELLS = [(0, 0), (0, 1), (0, 2), (0, 3), (0, 4), (0, 5), (0, 6),
          (1, 0), (1, 1), (1, 2), (1, 3), (1, 4), (1, 5)]

# Walking: four poses per cycle (the eight-pose animations of the others show
# each of these for two of their poses).
FRONT_WALK = (FRONT[0], FRONT[1], FRONT[0], FRONT[2])
BACK_WALK = (BACK[0], BACK[1], BACK[0], BACK[2])
LEFT_WALK = (LEFT[0], LEFT[1], LEFT[2], LEFT[1])

MAP_SCALE_HEIGHT = 12        # his height on the map (the others' figures are 8x8)
MAP_SLOT_WIDTH = 8           # the map figures' width: he is centred on it


def _cells() -> list[np.ndarray]:
    sheet = np.asarray(Image.open(SHEET).convert("RGBA"), np.uint8)
    out = []
    for row, col in _CELLS:
        cell = sheet[row * CELL_H:(row + 1) * CELL_H, col * CELL_W:(col + 1) * CELL_W]
        rows = np.nonzero(cell[:, :, 3].any(axis=1))[0]
        out.append(cell[:rows.max() + 1] if len(rows) else cell)   # feet on the bottom row
    return out


def _shrink(pixels: np.ndarray, height: int) -> np.ndarray:
    """Nearest-neighbour scale to ``height`` rows, keeping the proportions."""
    h, w = pixels.shape[:2]
    width = max(1, round(w * height / h))
    ys = (np.arange(height) * h / height + h / height / 2).astype(int).clip(0, h - 1)
    xs = (np.arange(width) * w / width + w / width / 2).astype(int).clip(0, w - 1)
    return np.ascontiguousarray(pixels[ys[:, None], xs[None, :]])


def _frames(cells: list[np.ndarray], dx_for) -> list[ImageFrame]:
    mirror = {LEFT[k]: RIGHT[k] for k in range(3)} | {RIGHT[k]: LEFT[k] for k in range(3)}
    return [ImageFrame(c, dx_for(c), mirror.get(i)) for i, c in enumerate(cells)]


def register() -> None:
    cells = _cells()
    register_image_set(STREET, _frames(cells, lambda c: (CELL_W - c.shape[1]) // 2))
    small = [_shrink(c, MAP_SCALE_HEIGHT) for c in cells]
    register_image_set(MAP, _frames(small, lambda c: (MAP_SLOT_WIDTH - c.shape[1]) // 2))


# ----------------------------------------------------------------- graphics
def street_graphic(direction: int, moving: bool, frame_count: int) -> tuple[str, int, bool]:
    """As town_sprites.street_graphic: ``direction`` 0 down, 1 left, 2 up,
    3 right (flipped, which shows his walking-right frames)."""
    pose = (frame_count >> 3) & 3 if moving else 0
    return STREET, pose_frame(direction, pose), direction == 3


def pose_frame(direction: int, pose: int) -> int:
    """His frame facing ``direction`` (0 down, 1 left, 2 up, 3 right drawn as
    left flipped) at walking pose 0-3 (0 = standing)."""
    walk = (FRONT_WALK, LEFT_WALK, BACK_WALK, LEFT_WALK)[direction & 3]
    return walk[pose & 3]


def map_standing(sideways: bool) -> tuple[str, int]:
    return MAP, LEFT[0] if sideways else FRONT[0]


def map_walking(sideways: bool, step: int) -> tuple[str, int]:
    return MAP, (LEFT_WALK if sideways else FRONT_WALK)[step & 3]
