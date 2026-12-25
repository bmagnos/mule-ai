"""Which sprite graphic the development turn shows, following the original's
animation tables (config/animation.toml): the player and the M.U.L.E.
walking on the map and in town, the outfit sign above a M.U.L.E., the
wampus, the clock bar.

A graphic is (region name, frame) as engine.screen.Screen.metasprite takes
it.
"""
from __future__ import annotations

from .. import config, modding
from ..world.model import Good, Species

Graphic = tuple[str, int]
MULE_SPRITE = 8            # the M.U.L.E.'s entry in the town animation table


def _species_name(species: int) -> str:
    return Species(species).name.lower()


# ----------------------------------------------------------------- the map
_MAP = config.animation()["map"]          # per species, and the M.U.L.E.


def map_standing(species: int, sideways: bool) -> Graphic:
    """A player standing on the map (drawn flipped when facing right)."""
    added = modding.mod_species(species)
    if added is not None:
        return added.map_standing(sideways)
    frames = _MAP[_species_name(species)]
    return frames["graphic"], frames["standing_sideways" if sideways else "standing_updown"]


def map_walking(species: int, sideways: bool, step: int) -> Graphic:
    """Walking frame ``step`` (0-3) up/down or sideways."""
    added = modding.mod_species(species)
    if added is not None:
        return added.map_walking(sideways, step)
    frames = _MAP[_species_name(species)]
    return frames["graphic"], frames["walking_sideways" if sideways else "walking_updown"][step]


def mule_standing(sideways: bool) -> Graphic:
    """The M.U.L.E. on the map (faces right; flipped when facing left)."""
    return ("gfx_map_walk", 0) if sideways else ("gfx_map_walk_b", 0)


def mule_walking(sideways: bool, step: int) -> Graphic:
    mule = _MAP["mule"]
    if sideways:
        return mule["sideways_graphic"], mule["walking_sideways"][step]
    return mule["updown_graphic"], mule["walking_updown"][step]


WAMPUS: Graphic = ("gfx_wampus", 0)
FLAG: Graphic = ("gfx_claim_flag", 0)
CORRAL_CURSOR: Graphic = ("gfx_title_screen", 0)


# ----------------------------------------------------------------- the town
_TOWN = config.animation()["town"]
_FACINGS = ("down", "left", "up")
_SPRITE_NAMES = [s.name.lower() for s in Species] + ["mule"]   # MULE_SPRITE = 8


def walking_frame(sprite: int, facing: int, step: int) -> Graphic:
    """Step ``step`` (0-7) of character ``sprite`` (a species number, or
    MULE_SPRITE) walking in town facing ``facing``: 0 down, 1 left, 2 up."""
    frames = _TOWN[_SPRITE_NAMES[sprite]]
    return frames["graphic"], frames[_FACINGS[facing]][step]


def street_graphic(sprite: int, direction: int, moving: bool, frame_count: int) -> tuple[str, int, bool]:
    """(name, frame, flip) of a character in town: ``direction`` 0 down,
    1 left, 2 up, 3 right (= left, flipped). Moving characters step through
    8 frames, one every 4 frames of the clock."""
    flip = direction == 3
    facing = 1 if flip else direction & 3
    frame = (frame_count >> 2) & 7 if moving else 0
    name, index = walking_frame(sprite, facing, frame)
    return name, index, flip


def player_street_graphic(species: int, direction: int, moving: bool,
                          frame_count: int) -> tuple[str, int, bool]:
    """``street_graphic`` of a player's species (a mod's species has its own
    frames; the original's sprite numbers are their species numbers)."""
    added = modding.mod_species(species)
    if added is not None:
        return added.street_graphic(direction, moving, frame_count)
    return street_graphic(int(species), direction, moving, frame_count)


def outfit_sign(good: Good) -> Graphic:
    """The sign over a M.U.L.E. in town showing what it is outfitted for."""
    signs = _TOWN["outfit_signs"]
    return signs["graphic"], signs["frames"][int(good)]


# ----------------------------------------------------------------- the clock
# (tile, attribute) by the pixels the top tile shows
TOWN_CLOCK_TILES = [tuple(t) for t in config.animation()["clock"]["town_tiles"]]
MAP_CLOCK_TILES = [tuple(t) for t in config.animation()["clock"]["map_tiles"]]
TOWN_CLOCK_POSITION = (0xE8, 0x50)        # left edge, bottom line
MAP_CLOCK_POSITION = (0xE8, 0x68)


def draw_clock(screen, height: int, on_map: bool, x: int | None = None) -> None:
    """The clock: a bar ``height`` pixels tall (the time left), its top tile
    cut to the odd pixels, standing on a fixed line at the screen's right
    (``x``: elsewhere, the right edge of a mod's bigger map)."""
    if height <= 0:
        return
    tiles = MAP_CLOCK_TILES if on_map else TOWN_CLOCK_TILES
    x0, bottom = MAP_CLOCK_POSITION if on_map else TOWN_CLOCK_POSITION
    x = x0 if x is None else x
    rows = (height + 7) // 8
    top = bottom - rows * 8 + 1
    for row in range(rows):
        tile, attr = tiles[height & 7] if row == 0 else tiles[0]
        screen.sprite(x, top + row * 8, ((attr & 0x0C) << 6) | tile, attr & 3,
                      flip_x=bool(attr & 0x40), flip_y=bool(attr & 0x80), behind=bool(attr & 0x20))


def draw(screen, graphic: Graphic, x: int, y: int, flip_x: bool = False, behind: bool | None = None,
         palette: int | None = None) -> None:
    name, frame = graphic
    screen.metasprite(name, frame, x, y, palette=palette, flip_x=flip_x, behind=behind)
