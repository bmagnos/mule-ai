"""Loading the original game's data from ``mule_game/data/rom/assets`` by name.

Everything is read once and cached. The asset files describe each piece of
data as a named *region* (see ``assets/manifest.json``); the functions here
turn regions into ready-to-use Python objects:

    graphics("bg_town_and_store")      tile sheet -> (tiles, 8, 8) array of pixel values 0-3
    picture("pic_store_crates")        Picture: tile grid + palette
    stored_screen("screen_title")      StoredScreen: 30x32 tiles + 15x16 area palettes
    metasprite("gfx_map_walk")         list of Metasprite frames
    metasprite_at(0xF7AA)              (name, frame) of the metasprite stored at an address
    table("pic_store_crates")          the raw bytes of a region stored as bytes
    region("pic_store_crates")         the region's dict (name, bytes, view, ...)
    song("title_theme")                the song's JSON document
    sample("speech_color_blue")        Sample: rate + 4-bit levels

Region names are the ones in the asset JSON files. The original's numbers
and text (rules, palettes, which sprite frames animate what, messages) are
not here but in mule_game/config (see config/__init__.py).
"""
from __future__ import annotations

import json
import os
import wave
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

ASSET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "rom", "assets")
TILES_PER_ROW = 16          # tile sheets are drawn 16 tiles per row


# ---------------------------------------------------------------- regions
def _read_json(rel: str) -> dict:
    with open(os.path.join(ASSET_DIR, rel), encoding="utf-8") as f:
        return json.load(f)


@lru_cache(maxsize=None)
def _index() -> dict[str, tuple[str, dict]]:
    """name -> (asset file, region) for every region of every asset file."""
    out: dict[str, tuple[str, dict]] = {}
    for rel in _read_json("manifest.json")["files"]:
        for reg in _read_json(rel)["regions"]:
            out[reg["name"]] = (rel, reg)
    return out


def region(name: str) -> dict:
    """The region called ``name`` (any asset file), as stored in its JSON."""
    try:
        return _index()[name][1]
    except KeyError:
        raise KeyError(f"no asset region called {name!r}") from None


def region_names(prefix: str = "") -> list[str]:
    return [n for n in _index() if n.startswith(prefix)]


def _hex(rows) -> bytes:
    if isinstance(rows, str):
        rows = [rows]
    return bytes.fromhex(" ".join(rows))


def table(name: str) -> bytes:
    """The bytes of a region stored as hex rows (pictures, screens, gfx)."""
    reg = region(name)
    if "bytes" not in reg:
        raise ValueError(f"region {name!r} is not stored as bytes")
    return _hex(reg["bytes"])


def _address(reg: dict) -> int:
    return int(reg["address"].lstrip("$"), 16)


# ---------------------------------------------------------------- the game's run-length coding
def rle_unpack(data: bytes, length: int) -> bytes:
    """A control byte n of $01-$7F repeats the next byte n times, $81-$FF copies
    the next n & $7F bytes, $00 and $80 do nothing. Stops after ``length`` bytes."""
    out = bytearray()
    i = 0
    while len(out) < length:
        c = data[i]
        i += 1
        if c in (0x00, 0x80):
            continue
        if c < 0x80:
            out += bytes([data[i]]) * c
            i += 1
        else:
            out += data[i:i + (c & 0x7F)]
            i += c & 0x7F
    return bytes(out[:length])


# ---------------------------------------------------------------- tile sheets
@lru_cache(maxsize=None)
def graphics(name: str) -> np.ndarray:
    """A tile sheet as a read-only (tiles, 8, 8) uint8 array of pixel values 0-3."""
    from PIL import Image
    reg = region(name)
    png = reg.get("chr_png") or reg.get("rle_png")
    if png is None:
        raise ValueError(f"region {name!r} is not a tile sheet")
    count = reg["tiles"] if "tiles" in reg else reg["length"] // 16
    pix = np.asarray(Image.open(os.path.join(ASSET_DIR, "graphics", png)), np.uint8)
    rows = pix.shape[0] // 8
    sheet = pix.reshape(rows, 8, TILES_PER_ROW, 8).transpose(0, 2, 1, 3).reshape(-1, 8, 8)
    tiles = np.ascontiguousarray(sheet[:count])
    tiles.flags.writeable = False
    return tiles


# ---------------------------------------------------------------- pictures
@dataclass(frozen=True)
class Picture:
    """A rectangle of background tiles, all in one palette."""
    name: str
    palette: int                 # background palette 0-3
    tiles: np.ndarray            # (rows, cols) tile numbers

    @property
    def width(self) -> int:
        return self.tiles.shape[1]

    @property
    def height(self) -> int:
        return self.tiles.shape[0]


@lru_cache(maxsize=None)
def picture(name: str) -> Picture:
    data = table(name)
    cols, rows = (data[0] + 7) // 8, (data[1] + 7) // 8
    grid = np.frombuffer(data[3:3 + cols * rows], np.uint8).reshape(rows, cols)
    return Picture(name, data[2] & 3, grid)


# ---------------------------------------------------------------- stored screens
@dataclass(frozen=True)
class StoredScreen:
    """A whole screen: 30 rows x 32 columns of tiles and the palette of each
    2x2-tile area (15 x 16 areas)."""
    name: str
    tiles: np.ndarray            # (30, 32) uint8
    area_palettes: np.ndarray    # (15, 16) uint8, 0-3


def attributes_to_areas(attr: bytes) -> np.ndarray:
    """64 NES attribute bytes -> (15, 16) palette per 2x2-tile area. Each byte
    covers 4x4 tiles: bits 0-1 top left, 2-3 top right, 4-5 bottom left, 6-7
    bottom right."""
    a = np.frombuffer(bytes(attr), np.uint8).reshape(8, 8)
    areas = np.zeros((16, 16), np.uint8)
    areas[0::2, 0::2] = a & 3
    areas[0::2, 1::2] = (a >> 2) & 3
    areas[1::2, 0::2] = (a >> 4) & 3
    areas[1::2, 1::2] = (a >> 6) & 3
    return areas[:15]


@lru_cache(maxsize=None)
def stored_screen(name: str) -> StoredScreen:
    raw = rle_unpack(table(name), 1024)
    tiles = np.frombuffer(raw[:960], np.uint8).reshape(30, 32)
    return StoredScreen(name, tiles, attributes_to_areas(raw[960:]))


# ---------------------------------------------------------------- metasprites
@dataclass(frozen=True)
class SpriteCell:
    dx: int                      # pixels from the metasprite's left edge
    dy: int                      # pixels from its top edge
    tile: int                    # tile in the sprite sheet (0-1023)
    palette: int                 # sprite palette 0-3
    flip_x: bool
    flip_y: bool
    behind: bool


@dataclass(frozen=True)
class Metasprite:
    """One frame of a multi-tile object: ``width`` x ``height`` pixels made of
    8x8 cells (empty cells left out)."""
    address: int
    width: int
    height: int
    cols: int
    rows: int
    cells: tuple[SpriteCell, ...] = field(default=())


def _parse_metasprites(data: bytes, base: int) -> list[Metasprite]:
    """Consecutive object graphics: width px, height px, then (tile, attribute)
    per 8x8 cell row by row. In the attribute, bits 0-1 are the palette, $10
    marks an empty cell, bits 2-3 select which 256-tile part of the sprite sheet
    the tile is in, $20/$40/$80 are behind/flip x/flip y."""
    out = []
    i = 0
    while i + 2 <= len(data):
        w, h = data[i], data[i + 1]
        cols, rows = (w + 7) // 8, (h + 7) // 8
        n = cols * rows
        if w == 0 or h == 0 or i + 2 + 2 * n > len(data):
            break
        cells = []
        for k in range(n):
            tile, attr = data[i + 2 + 2 * k], data[i + 3 + 2 * k]
            if attr & 0x10:
                continue
            cells.append(SpriteCell((k % cols) * 8, (k // cols) * 8,
                                    ((attr & 0x0C) << 6) | tile, attr & 3,
                                    bool(attr & 0x40), bool(attr & 0x80), bool(attr & 0x20)))
        out.append(Metasprite(base + i, w, h, cols, rows, tuple(cells)))
        i += 2 + 2 * n
    return out


METASPRITE_FILE = "graphics/metasprites.json"


@lru_cache(maxsize=None)
def metasprite(name: str) -> tuple[Metasprite, ...]:
    """The frames stored in a sprite graphics region of
    graphics/metasprites.json (e.g. "gfx_map_walk", "gfx_title_screen")."""
    reg = region(name)
    return tuple(_parse_metasprites(_hex(reg["bytes"]), _address(reg)))


def metasprite_bytes(name: str, frame: int) -> bytes:
    """The stored bytes of one frame: width, height, then (tile, attribute)
    per cell, empty cells included."""
    reg = region(name)
    ms = metasprite(name)[frame]
    start = ms.address - _address(reg)
    return _hex(reg["bytes"])[start:start + 2 + 2 * ms.cols * ms.rows]


@lru_cache(maxsize=None)
def _metasprite_addresses() -> dict[int, tuple[str, int]]:
    out = {}
    for reg in _read_json(METASPRITE_FILE)["regions"]:
        for k, m in enumerate(metasprite(reg["name"])):
            out[m.address] = (reg["name"], k)
    return out


def metasprite_at(address: int) -> tuple[str, int]:
    """(name, frame) of the metasprite the original stores at ``address`` (for
    following the original's pointer tables, which hold addresses)."""
    try:
        return _metasprite_addresses()[address]
    except KeyError:
        raise KeyError(f"no metasprite frame starts at ${address:04X}") from None


# ---------------------------------------------------------------- music and sound
@lru_cache(maxsize=None)
def song(name: str) -> dict:
    """A song's JSON document (assets/music/<name>.json)."""
    return _read_json(f"music/{name}.json")


@dataclass(frozen=True)
class Sample:
    rate: int                    # samples per second (about 5000)
    levels: np.ndarray           # 4-bit levels 0-15


@lru_cache(maxsize=None)
def sample(name: str) -> Sample:
    """A digitized speech/sound sample from assets/sound/<name>.wav."""
    with wave.open(os.path.join(ASSET_DIR, "sound", f"{name}.wav"), "rb") as w:
        rate = w.getframerate()
        frames = np.frombuffer(w.readframes(w.getnframes()), np.uint8)
    levels = ((frames.astype(np.int32) + 8) // 17).astype(np.uint8)
    levels.flags.writeable = False
    return Sample(rate, levels)
