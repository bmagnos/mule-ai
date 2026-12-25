"""Previews of a planet map (not in the original game), for the mods screen's
map choice (scenes/mods_screen.py):

* ``map_picture`` - the map as the round screens draw it (the original's plot
  pictures: rivers, mountains, the town; no owners, no crystite), cut to its
  plots;
* ``miniature`` - that picture made ``factor`` times smaller, keeping the
  pictures' lines (in each block of pixels the first that is not bare ground
  wins);
* ``plot_chart`` - a compact chart, one coloured block for each plot: plains,
  river, mountains darker the more peaks, the town.

A generated map is shown as the game of ``maps.PREVIEW_SEED`` would make it,
so it looks the same at every look. Pictures are kept per map
(``preview_image``), registered as full-colour image sets for ``Screen.image``.
"""
from __future__ import annotations

import numpy as np

from ..engine.screen import NES_RGB, ImageFrame, Screen, register_image_set
from ..world import maps
from ..world.model import Colony, Difficulty, Terrain
from .map_view import MapScene, plot_tile_position

# plot_chart's colours (NES colour numbers)
CHART_COLORS = {Terrain.PLAINS: 0x10, Terrain.RIVER: 0x21, Terrain.TOWN: 0x28,
                Terrain.MOUNTAIN_1: 0x27, Terrain.MOUNTAIN_2: 0x17, Terrain.MOUNTAIN_3: 0x07}
CHART_GRID = 0x00                  # the lines between plots
FRAME_COLOR = 0x30                 # a frame round a preview


class _Viewer:
    """Just enough of an App for a MapScene to draw a map on its own screen."""

    def __init__(self, colony):
        self.screen = Screen()
        self.colony = colony


def preview_colony(planet_map: maps.PlanetMap, seed: int = maps.PREVIEW_SEED) -> Colony:
    """A colony with no players on the map's planet (as game ``seed`` makes it)."""
    colony = Colony(Difficulty.STANDARD, [], shape=planet_map.shape, planet_map=planet_map)
    colony.plots, colony.map_variant = planet_map.preview(seed)
    return colony


def map_picture(planet_map: maps.PlanetMap, seed: int = maps.PREVIEW_SEED) -> np.ndarray:
    """The map's plots as the round screens draw them: (32 x rows, 24 x columns, 3) RGB."""
    viewer = _Viewer(preview_colony(planet_map, seed))
    scene = MapScene(viewer)
    scene.draw_map()
    rgb = np.asarray(viewer.screen.render())
    shape = planet_map.shape
    left, bottom = plot_tile_position(0, 0)
    x0, y0 = left * 8, (bottom - 3) * 8
    return rgb[y0:y0 + 32 * shape.rows, x0:x0 + 24 * shape.columns].copy()


def miniature(rgb: np.ndarray, factor: int) -> np.ndarray:
    """``rgb`` ``factor`` times smaller, as RGBA: each block of factor x factor
    pixels shows its first pixel (row by row) that is not the commonest colour
    (the bare ground), else the ground - so the pictures' thin lines stay."""
    if factor <= 1:
        return _opaque(rgb)
    h, w = rgb.shape[0] // factor, rgb.shape[1] // factor
    blocks = rgb[:h * factor, :w * factor].reshape(h, factor, w, factor, 3).transpose(0, 2, 1, 3, 4)
    blocks = blocks.reshape(h, w, factor * factor, 3)
    flat = rgb.reshape(-1, 3)
    colours, counts = np.unique(flat, axis=0, return_counts=True)
    ground = colours[counts.argmax()]
    special = np.any(blocks != ground, axis=3)                      # (h, w, factor²)
    first = np.where(special.any(axis=2), special.argmax(axis=2), 0)
    out = np.take_along_axis(blocks, first[:, :, None, None], axis=2)[:, :, 0]
    return _opaque(out)


def plot_chart(planet_map: maps.PlanetMap, cell: int, seed: int = maps.PREVIEW_SEED) -> np.ndarray:
    """One ``cell`` x ``cell`` block for each plot (a grid line between them), RGBA."""
    shape = planet_map.shape
    plots, _variant = planet_map.preview(seed)
    out = np.zeros((shape.rows * cell + 1, shape.columns * cell + 1, 3), np.uint8)
    out[:, :] = NES_RGB[CHART_GRID]
    for line in plots:
        for plot in line:
            y, x = plot.row * cell + 1, plot.column * cell + 1
            out[y:y + cell - 1, x:x + cell - 1] = NES_RGB[CHART_COLORS.get(plot.terrain, 0x10)]
    return _opaque(out)


def framed(rgba: np.ndarray, color: int = FRAME_COLOR) -> np.ndarray:
    """The picture with a one-pixel frame round it."""
    h, w = rgba.shape[:2]
    out = np.zeros((h + 2, w + 2, 4), np.uint8)
    out[:, :, :3] = NES_RGB[color]
    out[:, :, 3] = 255
    out[1:-1, 1:-1] = rgba
    return out


def _opaque(rgb: np.ndarray) -> np.ndarray:
    out = np.empty(rgb.shape[:2] + (4,), np.uint8)
    out[:, :, :3] = rgb
    out[:, :, 3] = 255
    return out


_images: dict[tuple, tuple[str, int, int]] = {}


def preview_image(planet_map: maps.PlanetMap, kind: str = "picture", size: int = 2) -> tuple[str, int, int]:
    """The map's preview as a registered image set (for ``Screen.image``):
    (name, width, height). ``kind`` "picture": the map's picture ``size``
    times smaller; "chart": ``plot_chart`` with ``size``-pixel plots. Each is
    made once per map."""
    key = (planet_map.id or planet_map.name, planet_map.shape, kind, size)
    found = _images.get(key)
    if found is None:
        if kind == "chart":
            pixels = framed(plot_chart(planet_map, size))
        else:
            pixels = framed(miniature(map_picture(planet_map), size))
        name = f"map_preview_{len(_images)}"
        register_image_set(name, [ImageFrame(pixels)])
        found = _images[key] = (name, pixels.shape[1], pixels.shape[0])
    return found
