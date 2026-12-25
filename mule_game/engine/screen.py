"""The picture: a 256x240 NES-style screen built from 8x8 tiles and sprites.

The game looks like the original because it is drawn the same way: a
background grid of tiles (two screens wide, for the scrolling town), 8
four-colour palettes from the NES colour set, and sprites on top. The tile
art, pictures, text font and palettes come from the asset files.

THIS FILE IS THE CONTRACT. Scenes call only these methods. The engine agent
implements them (and may add methods; it must not change these signatures
without updating every caller).

Coordinates: background positions are tile columns/rows (0..63 x 0..29; 32..63
is the second screen); sprite positions are pixels.

How a frame is built (the same rules as the NES picture chip, so frames match
the original pixel for pixel):

* Background pixel value 0 is transparent: the backdrop colour (palette
  entry 0, shared by all palettes) shows there.
* Sprites are drawn in the order ``sprite()`` was called: the FIRST sprite
  added is in front. A ``behind`` sprite is hidden by non-transparent
  background pixels (and still hides the sprites added after it).
* At most 64 sprites, and 8 per scanline, like the NES. Set
  ``sprite_limits = False`` to turn both limits off.
* The screen keeps what was drawn: background, palettes and sprites stay
  until changed (sprites until ``clear_sprites``/``clear``).

Beyond the NES, for a mod's bigger colony (``big_colony``): the picture may
be bigger than 256x240 (``resize``: the map of a bigger planet, an auction
board with more traders), and there are four more background palettes and
four more sprite palettes (for players 5-8; see ``set_palette``). With
neither used, the picture is the NES's.

Full-colour images (not NES art, e.g. the Ness mod's character) are a
separate layer: registered once with ``register_image_set`` and then drawn
with ``image()``, or with ``metasprite()`` under the set's name. They are
painted over the finished NES picture (a ``behind`` image hides behind
non-transparent background pixels), so the NES picture itself is unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .. import assets, config

COLS, ROWS = 64, 30               # background grid: two screens side by side
SCREEN_COLS, SCREEN_ROWS = 32, 30   # the NES picture, in tiles
# Palette memory: the NES's 32 entries (16 background, 16 sprite), then (mods)
# four more background palettes and four more sprite palettes.
PALETTE_ENTRIES = 64
EXTRA_BACKGROUND, EXTRA_SPRITE = 32, 48
# The palette memory entry of each background pixel value (area palette << 2 | pixel):
# area palettes 0-3 are the NES's, 4-7 the extra ones.
_BACKGROUND_ENTRY = np.array([v if v < 16 else EXTRA_BACKGROUND + v - 16 for v in range(32)], np.intp)

# The NES colour set (2C02 as Mesen shows it by default), 0xRRGGBB. Copied from
# mule-python's mule/hw/ppu.py, whose frames match Mesen's pixel for pixel.
NES_COLORS = [
    0x666666, 0x002A88, 0x1412A7, 0x3B00A4, 0x5C007E, 0x6E0040, 0x6C0600, 0x561D00,
    0x333500, 0x0B4800, 0x005200, 0x004F08, 0x00404D, 0x000000, 0x000000, 0x000000,
    0xADADAD, 0x155FD9, 0x4240FF, 0x7527FE, 0xA01ACC, 0xB71E7B, 0xB53120, 0x994E00,
    0x6B6D00, 0x388700, 0x0C9300, 0x008F32, 0x007C8D, 0x000000, 0x000000, 0x000000,
    0xFFFEFF, 0x64B0FF, 0x9290FF, 0xC676FF, 0xF36AFF, 0xFE6ECC, 0xFE8170, 0xEA9E22,
    0xBCBE00, 0x88D800, 0x5CE430, 0x45E082, 0x48CDDE, 0x4F4F4F, 0x000000, 0x000000,
    0xFFFEFF, 0xC0DFFF, 0xD3D2FF, 0xE8C8FF, 0xFBC2FF, 0xFEC4EA, 0xFECCC5, 0xF7D8A5,
    0xE4E594, 0xCFEF96, 0xBDF4AB, 0xB3F3CC, 0xB5EBF2, 0xB8B8B8, 0x000000, 0x000000,
]
NES_RGB = np.array([[(c >> 16) & 255, (c >> 8) & 255, c & 255] for c in NES_COLORS], np.uint8)
BLACK = 0x0F

FONT_FIRST = 0x20                 # text tile = character code - $20 (space is tile 0)
LINE_BREAK = "^"
MAX_SPRITES, SPRITES_PER_LINE = 64, 8


@dataclass(frozen=True, eq=False)
class ImageFrame:
    """One frame of a full-colour image set: RGBA pixels (h, w, 4), drawn
    ``dx`` pixels right of the object's x. ``mirror`` is the frame shown
    instead when the object is flipped (None: these pixels, mirrored)."""
    pixels: np.ndarray
    dx: int = 0
    mirror: int | None = None


IMAGE_SETS: dict[str, list[ImageFrame]] = {}


def register_image_set(name: str, frames: list[ImageFrame]) -> None:
    """Make a set of full-colour frames drawable under ``name`` (with
    ``Screen.image``, or ``Screen.metasprite`` as if it were a metasprite)."""
    IMAGE_SETS[name] = list(frames)


def char_tile(ch: str) -> int:
    """The font tile of one character (ASCII $20-$5F; lower case is shown as
    upper case, as the game has no lower-case letters)."""
    code = ord(ch.upper())
    if not FONT_FIRST <= code <= 0x5F:
        raise ValueError(f"character {ch!r} is not in the game's font")
    return code - FONT_FIRST


class Screen:
    WIDTH, HEIGHT = 256, 240

    def __init__(self):
        self.sprite_limits = True
        self._bg_sheet = np.zeros((256, 8, 8), np.uint8)
        self._spr_sheet = np.zeros((256, 8, 8), np.uint8)
        self.background_sheet: str | None = None
        self.sprite_sheet: str | None = None
        self.tiles = np.zeros((ROWS, COLS), np.uint8)            # tile per cell
        self.areas = np.zeros((ROWS // 2, COLS // 2), np.uint8)  # palette per 2x2 area
        self.colors = np.full(PALETTE_ENTRIES, BLACK, np.uint8)  # palette memory
        self.fade_level = 0
        self.visible = True
        self.scroll_x = self.scroll_y = 0
        self.sprites: list[tuple] = []
        self.images: list[tuple] = []     # full-colour images (see ``image``)
        self._bg_cache = None
        self._bg_builds = 0               # background pictures built (the frame cache's key)
        self._frame_cache = None

    # --- size (beyond the NES) --------------------------------------------
    def resize(self, cols: int = SCREEN_COLS, rows: int = SCREEN_ROWS) -> None:
        """Make the picture ``cols`` x ``rows`` tiles (at least the NES's
        32 x 30; rows even). The NES's size is the default and what every
        screen of the original uses; a mod's bigger map or auction board is
        bigger. The background grid is at least two screens wide (64 columns)
        and as tall as the picture. A new size clears everything; a bigger
        picture has no sprite limits (the NES's 64 sprites, 8 a line)."""
        cols, rows = max(SCREEN_COLS, cols), max(SCREEN_ROWS, rows + rows % 2)
        if (cols * 8, rows * 8) == (self.WIDTH, self.HEIGHT):
            return
        self.WIDTH, self.HEIGHT = cols * 8, rows * 8
        grid_cols = max(COLS, cols + cols % 2)
        self.tiles = np.zeros((rows, grid_cols), np.uint8)
        self.areas = np.zeros((rows // 2, grid_cols // 2), np.uint8)
        self.sprite_limits = (cols, rows) == (SCREEN_COLS, SCREEN_ROWS)
        self.scroll_x = self.scroll_y = 0
        self.sprites.clear()
        self.images.clear()
        self._bg_cache = None
        self._frame_cache = None

    @property
    def size_in_tiles(self) -> tuple[int, int]:
        return self.WIDTH // 8, self.HEIGHT // 8

    def _grid(self) -> tuple[int, int]:
        """The background grid's (rows, columns)."""
        return self.tiles.shape

    # --- tile sets -------------------------------------------------------
    def load_background_tiles(self, sheet: str) -> None:
        """Use a tile sheet from assets/graphics for the background,
        e.g. "bg_town_and_store", "bg_map_terrain", "bg_auction"."""
        self._bg_sheet = _padded(assets.graphics(sheet))
        self.background_sheet = sheet
        self._bg_cache = None

    def background_tile(self, index: int) -> np.ndarray:
        """The 8 x 8 pixels (colour numbers 0-3) of a background tile."""
        return self._bg_sheet[index & 0xFF].copy()

    def set_background_tile(self, index: int, pixels) -> None:
        """(Mods) replace a background tile's 8 x 8 pixels (0-3) until the
        next ``load_background_tiles`` (e.g. a mod building's sign)."""
        self._bg_sheet = self._bg_sheet.copy()
        self._bg_sheet[index & 0xFF] = np.asarray(pixels, np.uint8)
        self._bg_cache = None

    def set_background_grid(self, tiles, areas) -> None:
        """(Mods) a background grid of another width (a longer town street):
        ``tiles`` (rows, columns), ``areas`` (rows / 2, columns / 2). The
        picture's size stays; scrolling wraps round the grid."""
        self.tiles = np.ascontiguousarray(tiles, np.uint8)
        self.areas = np.ascontiguousarray(areas, np.uint8)
        self._bg_cache = None

    def load_sprite_tiles(self, sheet: str) -> None:
        """Use a tile sheet for sprites, e.g. "sprites_characters"."""
        self._spr_sheet = _padded(assets.graphics(sheet))
        self.sprite_sheet = sheet

    # --- colours ---------------------------------------------------------
    def set_palette(self, index: int, colors: list[int]) -> None:
        """Set palette 0..3 (background) or 4..7 (sprites) to four NES colour
        numbers (0x00..0x3F). Beyond the NES (mods): 8..11 are four more
        background palettes (area palettes 4-7) and 12..15 four more sprite
        palettes (``sprite(palette=12..15)``)."""
        self.set_colors(index * 4, colors)

    def set_colors(self, first: int, colors) -> None:
        """Write NES colours to palette memory from entry ``first`` (0-31) on,
        like the original's palette loads. Entry 0 is the backdrop; entries
        16/20/24/28 are the same memory as 0/4/8/12 (as on the NES), so
        writing entry 16 changes the backdrop too."""
        for k, c in enumerate(colors):
            if first >= EXTRA_BACKGROUND:           # (the extra palettes: no mirrors)
                self.colors[EXTRA_BACKGROUND + (first - EXTRA_BACKGROUND + k) % 32] = c & 0x3F
                continue
            e = (first + k) & 31
            if e & 0x13 == 0x10:
                e &= 0x0F
            self.colors[e] = c & 0x3F

    def set_palettes(self, name: str) -> None:
        """Load a named palette set from config/palettes.toml."""
        ps = config.palette(name)
        self.set_colors(ps.first, ps.colors)

    def palette(self, index: int) -> list[int]:
        """The four colours of palette 0..7 as set (pixel value 0 always shows
        the backdrop, entry 0)."""
        out = []
        for k in range(4):
            e = index * 4 + k
            if e < EXTRA_BACKGROUND and e & 0x13 == 0x10:
                e &= 0x0F
            out.append(int(self.colors[e]))
        return out

    def fade(self, level: int) -> None:
        """Darken the whole picture (0 = normal ... 4 = black), as the original
        does when screens change.

        Note: the original itself cuts between screens; it switches the
        picture off (only the backdrop colour shows, see ``visible``) while
        it loads the next one. A fade step here takes $10 off every colour
        number (one brightness row of the NES colour set); below the darkest
        row a colour becomes black, so level 4 is all black."""
        self.fade_level = max(0, min(4, level))

    # --- background ------------------------------------------------------
    def clear(self, tile: int = 0) -> None:
        """Fill the whole background with one tile and remove all sprites."""
        self.tiles[:] = tile
        self.areas[:] = 0
        self.sprites.clear()
        self.images.clear()
        self._bg_cache = None

    def put_tile(self, col: int, row: int, tile: int, palette: int | None = None) -> None:
        rows, cols = self.tiles.shape
        col, row = col % cols, row % rows
        self.tiles[row, col] = tile & 0xFF
        if palette is not None:
            self.areas[row >> 1, col >> 1] = palette & 7
        self._bg_cache = None

    def tile_at(self, col: int, row: int) -> int:
        rows, cols = self.tiles.shape
        return int(self.tiles[row % rows, col % cols])

    def fill(self, col: int, row: int, width: int, height: int, tile: int = 0,
             palette: int | None = None) -> None:
        """Fill a rectangle of cells with one tile."""
        for r in range(row, row + height):
            for c in range(col, col + width):
                self.put_tile(c, r, tile, palette)

    def set_area_palette(self, col: int, row: int, palette: int) -> None:
        """Set the palette of the 2x2-tile block containing (col, row): 0-3
        (4-7: the extra background palettes of a mod, ``set_palette(8-11)``)."""
        rows, cols = self.tiles.shape
        self.areas[(row % rows) >> 1, (col % cols) >> 1] = palette & 7
        self._bg_cache = None

    def area_palette(self, col: int, row: int) -> int:
        rows, cols = self.tiles.shape
        return int(self.areas[(row % rows) >> 1, (col % cols) >> 1])

    def text(self, col: int, row: int, text: str, palette: int | None = None) -> None:
        """Write text in the game's font. '^' starts a new line.

        A new line goes one row down, back to ``col`` (the original's message
        printer always goes back to column 2, and starts its messages there).
        ``{XX}`` writes the raw byte XX, as in config/text.toml. Text running past
        column 63 wraps to column 0 of the same row. ``palette`` (0-3), if
        given, is set for every 2x2 area the text touches."""
        c, r = col, row
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == LINE_BREAK:
                c, r = col, r + 1
                i += 1
                continue
            if ch == "{" and i + 3 < len(text) and text[i + 3] == "}":
                tile = int(text[i + 1:i + 3], 16) - FONT_FIRST
                i += 4
            else:
                tile = char_tile(ch)
                i += 1
            self.put_tile(c, r, tile, palette)
            c += 1

    def number(self, col: int, row: int, value: int, digits: int = 3) -> None:
        """Write a number right-aligned in ``digits`` places, leading zeros
        blank (too long: its last digits; a negative one - a mod's overdraft -
        keeps its minus sign)."""
        value = int(value)
        s = str(value)[-digits:] if value >= 0 else "-" + str(-value)[-(digits - 1):]
        self.text(col, row, s.rjust(digits))

    def picture(self, name: str, col: int, row: int) -> None:
        """Draw a picture from assets/graphics/pictures (e.g. "pic_store_crates").

        (col, row) is the picture's TOP-LEFT cell. (The original passes the
        bottom row instead: top row = bottom row - height + 1.) The picture's
        palette is set for every 2x2 area it touches."""
        pic = assets.picture(name)
        for r in range(pic.height):
            for c in range(pic.width):
                self.put_tile(col + c, row + r, int(pic.tiles[r, c]), pic.palette)

    def full_screen(self, name: str, second_screen: bool = False) -> None:
        """Draw a whole stored screen layout, e.g. "screen_title",
        "screen_town_shops_left", "screen_status_summary"."""
        s = assets.stored_screen(name)
        c0 = 32 if second_screen else 0
        h = s.tiles.shape[0]
        self.tiles[:h, c0:c0 + 32] = s.tiles
        self.areas[:h // 2, c0 // 2:c0 // 2 + 16] = s.area_palettes
        self._bg_cache = None

    def scroll(self, x: int, y: int = 0) -> None:
        """Show the background from pixel (x, y) on: x 0..511 (256 = the second
        screen), y 0..239, wrapping around."""
        rows, cols = self.tiles.shape
        self.scroll_x, self.scroll_y = x % (cols * 8), y % (rows * 8)

    # --- whole-state helpers --------------------------------------------
    def snapshot(self):
        """Everything shown (background, palettes, sprites, scroll, tile sets),
        to put back later with ``restore`` (e.g. after a pop-up)."""
        return (self.tiles.copy(), self.areas.copy(), self.colors.copy(), list(self.sprites),
                self.scroll_x, self.scroll_y, self.fade_level, self.visible,
                self._bg_sheet, self._spr_sheet, self.background_sheet, self.sprite_sheet,
                list(self.images), (self.WIDTH, self.HEIGHT, self.sprite_limits))

    def restore(self, snap) -> None:
        (t, a, c, s, self.scroll_x, self.scroll_y, self.fade_level, self.visible,
         self._bg_sheet, self._spr_sheet, self.background_sheet, self.sprite_sheet, im, size) = snap
        if (self.WIDTH, self.HEIGHT) != size[:2]:
            self.WIDTH, self.HEIGHT, self.sprite_limits = size
            self.tiles, self.areas = t.copy(), a.copy()
        self.tiles[:], self.areas[:], self.colors[:] = t, a, c
        self.sprites = list(s)
        self.images = list(im)
        self._bg_cache = None

    # --- sprites ---------------------------------------------------------
    def clear_sprites(self) -> None:
        self.sprites.clear()
        self.images.clear()

    def sprite(self, x: int, y: int, tile: int, palette: int = 0,
               flip_x: bool = False, flip_y: bool = False, behind: bool = False) -> None:
        """Add one 8x8 sprite for this frame (cleared by clear_sprites).

        (x, y) is the sprite's top-left pixel on screen. Sprites added first
        are in front. ``tile`` indexes the loaded sprite sheet; ``palette`` is
        the sprite palette 0-3 (palettes 4-7 of set_palette; 4-7 also work);
        12-15 are a mod's four extra sprite palettes (``sprite_palette``)."""
        self.sprites.append((int(x), int(y), int(tile), sprite_palette_slot(palette),
                             bool(flip_x), bool(flip_y), bool(behind)))

    def metasprite(self, name: str, frame: int, x: int, y: int, palette: int | None = None,
                   flip_x: bool = False, flip_y: bool = False, behind: bool | None = None) -> None:
        """Draw a multi-tile character/object (a player, a M.U.L.E., a ship...)
        from assets/graphics/metasprites.json.

        ``name`` is a graphics region ("gfx_map_walk"), ``frame`` its n-th
        stored frame (see assets.metasprite / assets.metasprite_at).
        Positioned like the original's objects: x = left edge, y = BOTTOM
        pixel row (the object stands on row y). ``palette`` (0-3) overrides
        the stored palettes; flip_x / flip_y mirror the whole object, as the
        original's object flags do. Like the original, cells that would be
        off the left or right edge or above the top are left out.

        A ``name`` registered with ``register_image_set`` is drawn as a
        full-colour image instead (see ``image``; ``palette`` then colours
        the marker under it)."""
        if name in IMAGE_SETS:
            self.image(name, frame, x, y, flip_x=flip_x, behind=bool(behind), marker=palette)
            return
        ms = assets.metasprite(name)[frame]
        rows_px = ms.rows * 8
        for cell in ms.cells:
            dx = (ms.cols - 1) * 8 - cell.dx if flip_x else cell.dx
            dy = (rows_px - 8 - cell.dy) if flip_y else cell.dy
            sx, sy = x + dx, y - rows_px + 1 + dy
            if not 0 <= sx < self.WIDTH or sy < 1:
                continue
            self.sprite(sx, sy, cell.tile, cell.palette if palette is None else palette,
                        cell.flip_x ^ flip_x, cell.flip_y ^ flip_y,
                        cell.behind if behind is None else behind)

    def image(self, name: str, frame: int, x: int, y: int, flip_x: bool = False,
              behind: bool = False, marker: int | None = None, scale: int = 1) -> None:
        """Add a full-colour image frame for this frame (cleared with the
        sprites), placed like ``metasprite``: x = left edge, y = bottom pixel
        row. Images are painted over the NES picture in the order added (the
        first one in front). ``marker``, a sprite palette 0-3, underlines the
        image's feet in that palette's colour 2 (the player's colour, so a
        full-colour character still shows whose it is). ``scale`` enlarges
        it (nearest neighbour, the bottom-left corner staying put)."""
        self.images.append(("image", name, int(frame), int(x), int(y), bool(flip_x), bool(behind),
                            None if marker is None else sprite_palette_slot(marker), max(1, int(scale))))

    def scaled_metasprite(self, name: str, frame: int, x: int, y: int, scale: int,
                          palette: int | None = None, flip_x: bool = False) -> None:
        """A metasprite (or registered image set) drawn ``scale`` times larger
        on the image layer, in the current sprite tiles and colours. Placed
        like ``metasprite`` (x = left edge, y = bottom row) at the enlarged
        size. Not limited by the NES sprite rules."""
        if name in IMAGE_SETS:
            self.image(name, frame, x, y, flip_x=flip_x, marker=palette, scale=scale)
            return
        self.images.append(("nes", name, int(frame), int(x), int(y), bool(flip_x), False,
                            None if palette is None else sprite_palette_slot(palette), max(1, int(scale))))

    # --- output ----------------------------------------------------------
    def render_indices(self) -> np.ndarray:
        """The finished frame as a (240, 256) array of NES colour numbers."""
        colors = self._shown_colors()
        if not self.visible:
            return np.full((self.HEIGHT, self.WIDTH), colors[0], np.uint8)
        view = self._background_view()                       # palette<<2 | pixel
        out = colors[_BACKGROUND_ENTRY][view]
        if self.sprites:
            self._draw_sprites(out, view, colors)
        return out

    def render(self):
        """The finished frame as a 240x256x3 uint8 RGB array (read-only: the
        same array comes back while nothing on screen changes)."""
        # (the background by its build count, not its id(): a rebuilt picture
        # may get the id of the one it replaced, and the old frame came back)
        self._background()
        key = (self._bg_builds, self.colors.tobytes(), tuple(self.sprites), self.scroll_x,
               self.scroll_y, self.fade_level, self.visible, id(self._spr_sheet), self.sprite_limits,
               tuple(self.images))
        if self._frame_cache is not None and self._frame_cache[0] == key:
            return self._frame_cache[1]
        rgb = np.take(NES_RGB, self.render_indices(), axis=0)
        if self.images and self.visible:
            self._draw_images(rgb)
        rgb.flags.writeable = False
        self._frame_cache = (key, rgb)
        return rgb

    # --- internals -------------------------------------------------------
    def _shown_colors(self) -> np.ndarray:
        """Palette memory as the picture uses it (32 entries), faded."""
        c = self.colors.astype(np.int16)
        c[16:32:4] = c[0:16:4]                   # mirrored entries
        c[EXTRA_BACKGROUND::4] = c[0]            # (the extra palettes' colour 0: the backdrop)
        if self.fade_level:
            c = c - 0x10 * self.fade_level
            c[c < 0] = BLACK
        return c.astype(np.uint8)

    def _background(self) -> np.ndarray:
        if self._bg_cache is None:
            rows, cols = self.tiles.shape
            px = self._bg_sheet[self.tiles]                            # (30, 64, 8, 8)
            group = np.repeat(np.repeat(self.areas, 2, 0), 2, 1)       # (30, 64)
            img = np.where(px != 0, px | (group[:, :, None, None] << 2), 0).astype(np.uint8)
            self._bg_cache = np.ascontiguousarray(img.transpose(0, 2, 1, 3)).reshape(rows * 8, cols * 8)
            self._bg_builds += 1
        return self._bg_cache

    def _draw_sprites(self, out, bgview, colors) -> None:
        """Paint the sprites back to front. Where a sprite pixel is opaque it
        covers the sprites behind it; a ``behind`` sprite's pixel then shows
        the background instead wherever the background is not transparent
        (the NES rule: the front-most sprite pixel decides, then priority)."""
        H, W = self.HEIGHT, self.WIDTH
        sprites = self.sprites[:MAX_SPRITES] if self.sprite_limits else self.sprites
        sheet = self._spr_sheet
        on_line = [0] * H                        # sprites seen on each scanline
        visible = []                             # (rows, cols, pixels, sprite), front first
        for sp in sprites:
            x, y, tile, pal, fx, fy, bh = sp
            if y >= H or y <= -8 or x >= W or x <= -8:
                continue
            r0, r1 = max(0, y), min(H, y + 8)
            c0, c1 = max(0, x), min(W, x + 8)
            px = sheet[tile % len(sheet)]
            if fx:
                px = px[:, ::-1]
            if fy:
                px = px[::-1, :]
            px = px[r0 - y:r1 - y, c0 - x:c1 - x]
            if self.sprite_limits:
                dropped = [r - r0 for r in range(r0, r1) if on_line[r] >= SPRITES_PER_LINE]
                for r in range(r0, r1):
                    on_line[r] += 1
                if dropped:
                    px = px.copy()
                    px[dropped] = 0
            visible.append((r0, r1, c0, c1, px, pal, bh))
        for r0, r1, c0, c1, px, pal, bh in reversed(visible):
            opaque = px != 0
            target = out[r0:r1, c0:c1]
            target[opaque] = colors[_sprite_entry(pal) + px[opaque]]
            if bh:
                bg = bgview[r0:r1, c0:c1]
                cover = opaque & (bg != 0)
                target[cover] = colors[_BACKGROUND_ENTRY[bg[cover]]]


    def _draw_images(self, rgb: np.ndarray) -> None:
        """Paint the full-colour images over the finished picture, back to
        front. Pixels with alpha below 128 are transparent."""
        H, W = self.HEIGHT, self.WIDTH
        colors = self._shown_colors()
        bg = None
        for kind, name, frame, x, y, flip, behind, marker, scale in reversed(self.images):
            if kind == "nes":
                px, dx = self._metasprite_rgba(name, frame, marker, colors), 0
                marker = None
            else:
                frames = IMAGE_SETS[name]
                f = frames[frame]
                if flip and f.mirror is not None:
                    f = frames[f.mirror]
                    flip = False
                px, dx = f.pixels, f.dx
            if flip:
                px = px[:, ::-1]
            if scale > 1:
                px = np.repeat(np.repeat(px, scale, axis=0), scale, axis=1)
            h, w = px.shape[:2]
            left, top = x + dx * scale, y - h + 1
            if marker is not None:
                for k in range(scale):
                    self._draw_marker(rgb, left, y + 1 + k, w, NES_RGB[colors[_sprite_entry(marker) + 2]])
            r0, r1, c0, c1 = max(0, top), min(H, top + h), max(0, left), min(W, left + w)
            if r0 >= r1 or c0 >= c1:
                continue
            part = px[r0 - top:r1 - top, c0 - left:c1 - left]
            opaque = part[:, :, 3] >= 128
            if behind:
                if bg is None:
                    bg = self._background_view()
                opaque = opaque & (bg[r0:r1, c0:c1] == 0)
            target = rgb[r0:r1, c0:c1]
            target[opaque] = part[:, :, :3][opaque]

    def _metasprite_rgba(self, name: str, frame: int, palette: int | None, colors) -> np.ndarray:
        """A metasprite as an RGBA picture, coloured as the sprite layer would
        colour it now (cell flips and palettes as stored, or ``palette``)."""
        ms = assets.metasprite(name)[frame]
        out = np.zeros((ms.rows * 8, ms.cols * 8, 4), np.uint8)
        sheet = self._spr_sheet
        for cell in reversed(ms.cells):      # (the first cell is in front)
            px = sheet[cell.tile % len(sheet)]
            if cell.flip_x:
                px = px[:, ::-1]
            if cell.flip_y:
                px = px[::-1, :]
            pal = cell.palette if palette is None else palette
            rgb = NES_RGB[colors[_sprite_entry(pal) + px]]
            target = out[cell.dy:cell.dy + 8, cell.dx:cell.dx + 8]
            opaque = px != 0
            target[:, :, :3][opaque] = rgb[opaque]
            target[:, :, 3][opaque] = 255
        return out

    def _draw_marker(self, rgb, left: int, row: int, width: int, color) -> None:
        """A one-pixel line in ``color`` under an image (inset by 2 pixels)."""
        if not 0 <= row < self.HEIGHT:
            return
        c0, c1 = max(0, left + 2), min(self.WIDTH, left + width - 2)
        if c0 < c1:
            rgb[row, c0:c1] = color

    def _background_view(self) -> np.ndarray:
        """The background as shown (scrolled, wrapping round the grid)."""
        bg = self._background()
        H, W = bg.shape
        if self.scroll_y == 0 and self.scroll_x + self.WIDTH <= W and self.HEIGHT == H:
            return bg[:, self.scroll_x:self.scroll_x + self.WIDTH]
        xs = (self.scroll_x + np.arange(self.WIDTH)) % W
        ys = (self.scroll_y + np.arange(self.HEIGHT)) % H
        return bg[ys[:, None], xs[None, :]]


def sprite_palette_slot(palette: int) -> int:
    """A sprite's palette as kept: 0-3 the NES's (``palette`` 0-3 or 4-7), 4-7
    a mod's extra sprite palettes (``palette`` 12-15, ``set_palette(12-15)``)."""
    return 4 + (palette & 3) if palette >= 12 else palette & 3


def _sprite_entry(slot: int) -> int:
    """The palette memory entry of a kept sprite palette's colour 0."""
    return 16 + slot * 4 if slot < 4 else EXTRA_SPRITE + (slot - 4) * 4


def player_sprite_palette(color: int) -> int:
    """The sprite palette number of a player colour: the original's four are
    sprite palettes 0-3; players 5-8 (a mod) the extra palettes 12-15."""
    return color if color < 4 else 12 + (color - 4)


def _padded(sheet: np.ndarray) -> np.ndarray:
    """A tile sheet with at least 256 tiles (missing tiles blank)."""
    if len(sheet) >= 256:
        return sheet
    out = np.zeros((256, 8, 8), np.uint8)
    out[:len(sheet)] = sheet
    return out
