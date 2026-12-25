"""The planet map as the round screens show it, and a base class for them.

The map is 9 x 5 plots of 3 x 4 tiles. A plot's tiles start two columns in
from the left edge; its bottom tile row is 9 + 4 * row. The river runs down
the middle column, the town sits in its middle, and each map row has two
mountain plots. Owned plots get a border and a small sprite in the owner's
colour showing the M.U.L.E. installed there; production is shown as marks
inside the plot.

Moving things on the map (the grant cursor, the transport ship, the meteorite)
are "map objects": a sprite graphic from assets/graphics/metasprites.json
placed at a pixel position. As in the original, an object's position is its
left edge and its bottom line.

A bigger planet (``colony.shape``, the ``big_colony`` mod) is drawn the same
way, every plot at the original's size, on a bigger picture (``MapLayout``:
3 tiles more for each column, 4 for each row); the river pieces repeat down
the middle column (after the original's eight pieces, pieces that join on).
A map with more rivers (``shape.river_columns``) draws
each down its column, each with another of the three river shapes.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .. import config, modding
from ..engine.input import Button
from ..engine.scene import Scene
from ..engine.screen import ImageFrame, player_sprite_palette, register_image_set
from ..world.model import ORIGINAL_MAP, MapShape
from .world_calls import TOWN_PLOT

# Message lines: the top one (two rows) for news, the bottom one for titles.
TOP_MESSAGE_ROW, TOP_MESSAGE_COLUMN = 3, 2
BOTTOM_MESSAGE_ROW, BOTTOM_MESSAGE_COLUMN = 27, 8
BLANK_LINE = " " * 30

RIVER_COLUMN_TILE = 14

# The map's colours: grey ground, black borders; sprite palettes are the four
# player colours (blue, green, magenta, red).
MAP_PALETTES = [
    [0x10, 0x0F, 0x01, 0x38], [0x10, 0x0F, 0x00, 0x38],
    [0x10, 0x0F, 0x01, 0x38], [0x10, 0x0F, 0x00, 0x38],
    [0x10, 0x0F, 0x28, 0x21], [0x10, 0x0F, 0x11, 0x2A],
    [0x10, 0x0F, 0x06, 0x24], [0x10, 0x0F, 0x00, 0x26],
]

# The river's eight 3x4 pieces from the top of the screen down, for each of
# the three river shapes a planet can have; and the same pieces with a plot
# border, used when someone owns a river plot.
RIVER_PICTURES = [
    ["pic_map_river_piece_2", "pic_map_river_piece_3", "pic_map_river_piece_1", "pic_map_river_piece_2",
     "pic_map_river_straight", "pic_map_river_piece_3", "pic_map_river_piece_1", "pic_map_river_piece_1"],
    ["pic_map_river_straight", "pic_map_river_piece_4", "pic_map_river_piece_2", "pic_map_river_straight",
     "pic_map_river_piece_3", "pic_map_river_piece_1", "pic_map_river_piece_2", "pic_map_river_piece_3"],
    ["pic_map_river_piece_1", "pic_map_river_piece_2", "pic_map_river_piece_3", "pic_map_river_piece_1",
     "pic_map_river_piece_2", "pic_map_river_piece_4", "pic_map_river_piece_2", "pic_map_river_straight"],
]
OWNED_RIVER_PICTURES = [
    ["pic_map_river_owned_piece_1", "pic_map_river_owned_piece_3", "pic_map_river_owned_piece_2", "pic_map_river_owned_piece_1",
     "pic_map_river_owned_straight", "pic_map_river_owned_piece_3", "pic_map_river_owned_piece_2", "pic_map_river_owned_piece_2"],
    ["pic_map_river_owned_straight", "pic_map_river_owned_piece_4", "pic_map_river_owned_piece_1", "pic_map_river_owned_straight",
     "pic_map_river_owned_piece_3", "pic_map_river_owned_piece_2", "pic_map_river_owned_piece_1", "pic_map_river_owned_piece_3"],
    ["pic_map_river_owned_piece_2", "pic_map_river_owned_piece_1", "pic_map_river_owned_piece_3", "pic_map_river_owned_piece_2",
     "pic_map_river_owned_piece_1", "pic_map_river_owned_piece_4", "pic_map_river_owned_piece_1", "pic_map_river_owned_straight"],
]
# Five mountain drawings, plain and with an owner's border.
MOUNTAIN_PICTURES = ["pic_map_mountain_1", "pic_map_mountain_2", "pic_map_mountain_3",
                     "pic_map_mountain_4", "pic_map_mountain_5"]
OWNED_MOUNTAIN_PICTURES = ["pic_map_mountain_owned_1", "pic_map_mountain_owned_2", "pic_map_mountain_owned_3",
                           "pic_map_mountain_owned_4", "pic_map_mountain_owned_5"]
OWNED_PLAIN_PICTURE = "pic_plot_owner_blank"
TOWN_PICTURE = "pic_map_town"

# Production marks: up to 8 per plot, drawn as tiles at fixed spots inside the
# plot (offsets from the plot's bottom-left tile). Each tile shows one or two
# marks, so a new mark redraws the tile it shares. The tile numbers depend on
# the drawing under them: plains, each mountain drawing, each river piece.
MARKS_ROOM = 8
MARK_SPOTS = [(0, 0), (1, 0), (2, 0), (0, -1), (2, -1), (0, -2), (2, -2), (0, -3), (1, -3), (2, -3)]
MARK_TILES_PLAINS = [159, 160, 93, 158, 89, 158, 89, 85, 167, 87]
MARK_TILES_MOUNTAIN = [
    [159, 160, 93, 158, 89, 156, 157, 153, 154, 155],
    [164, 165, 166, 158, 89, 158, 89, 161, 162, 163],
    [159, 160, 93, 158, 89, 168, 169, 85, 167, 87],
    [173, 174, 175, 156, 157, 158, 89, 170, 171, 172],
    [159, 160, 93, 178, 179, 176, 177, 85, 167, 87],
]
_RIVER_A = [184, 185, 93, 183, 89, 182, 89, 181, 167, 87]
_RIVER_B = [190, 160, 93, 189, 89, 158, 89, 85, 86, 87]
_RIVER_C = [91, 92, 93, 88, 89, 188, 89, 186, 187, 87]
_RIVER_D = [159, 180, 93, 158, 89, 158, 89, 85, 86, 87]
_RIVER_E = [91, 92, 93, 90, 89, 88, 89, 85, 86, 87]
MARK_TILES_RIVER = [   # per river shape, per river piece (top of screen down)
    [_RIVER_A, _RIVER_B, _RIVER_C, _RIVER_A, _RIVER_D, _RIVER_B, _RIVER_C, _RIVER_C],
    [_RIVER_D, _RIVER_E, _RIVER_A, _RIVER_D, _RIVER_B, _RIVER_C, _RIVER_A, _RIVER_B],
    [_RIVER_C, _RIVER_A, _RIVER_B, _RIVER_C, _RIVER_A, _RIVER_E, _RIVER_A, _RIVER_D],
]

# (Mods) A building's picture stands over the bottom of its plot, hiding marks
# and the bottom-row number, so such a plot also gets its units as a label
# across the top: frame n of this image set is the number n (0-99).
COUNT_LABELS = "plot_count_label"
COUNT_DIGITS = [     # 5 x 7, one string of rows per digit
    ".###. #...# #...# #...# #...# #...# .###.", "..#.. .##.. ..#.. ..#.. ..#.. ..#.. .###.",
    ".###. #...# ....# ..##. .#... #.... #####", "####. ....# ....# .###. ....# ....# ####.",
    "...#. ..##. .#.#. #..#. ##### ...#. ...#.", "##### #.... ####. ....# ....# #...# .###.",
    ".###. #.... #.... ####. #...# #...# .###.", "##### ....# ...#. ..#.. .#... .#... .#...",
    ".###. #...# #...# .###. #...# #...# .###.", ".###. #...# #...# .#### ....# ....# .###.",
]


def _count_label(number: int) -> ImageFrame:
    text = str(number)
    px = np.zeros((9, 6 * len(text) + 1, 4), np.uint8)
    px[:, :, 3] = 255                                   # a black box
    for k, digit in enumerate(text):
        for y, line in enumerate(COUNT_DIGITS[int(digit)].split()):
            for x, dot in enumerate(line):
                if dot == "#":
                    px[1 + y, 6 * k + 1 + x, :3] = (252, 224, 168)
    return ImageFrame(px)


register_image_set(COUNT_LABELS, [_count_label(n) for n in range(100)])


@dataclass(frozen=True)
class MapLayout:
    """Where a map of ``shape`` sits on the screen. Plots are 3 x 4 tiles from
    column 2, row 6 (``plot_tile_position``); the original's 9 x 5 map fills
    the NES's 32 x 30 tiles, a bigger map a bigger picture. Pixel positions
    tied to the town (where a walker leaves it, the ship lands, ...) move by
    ``town_offset`` from the original's."""
    shape: MapShape = ORIGINAL_MAP

    @property
    def screen_tiles(self) -> tuple[int, int]:
        """The picture: (32, 30) for the original's map."""
        return max(32, 3 * self.shape.columns + 4), 4 * self.shape.rows + 10

    @property
    def width(self) -> int:
        return self.screen_tiles[0] * 8

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        """Where a walker may stand (x from, x to, y from, y to): the
        original's (0x10, 0xE8, 0x30, 0xD0)."""
        return 0x10, (2 + 3 * self.shape.columns) * 8, 0x30, (6 + 4 * self.shape.rows) * 8

    @property
    def town_offset(self) -> tuple[int, int]:
        """How far the town plot is from where the original's is, in pixels."""
        x, y = plot_pixel_position(self.shape.town_column, self.shape.town_row)
        ox, oy = plot_pixel_position(ORIGINAL_MAP.town_column, ORIGINAL_MAP.town_row)
        return x - ox, y - oy

    @property
    def bottom_message_row(self) -> int:
        """27 in the original."""
        return 4 * self.shape.rows + 7

    @property
    def river_tile_column(self) -> int:
        """14 in the original."""
        return 3 * self.shape.river_column + 2

    @property
    def river_tile_columns(self) -> tuple[int, ...]:
        """Every river's tile column (the main river's first)."""
        return tuple(3 * column + 2 for column in self.shape.river_columns)

    @property
    def river_pieces(self) -> int:
        """River pictures down the middle column (the original's 8, from the
        top of the screen to its bottom)."""
        return self.shape.rows + 3


def map_layout(colony) -> MapLayout:
    return MapLayout(colony.shape if colony is not None else ORIGINAL_MAP)


def plot_tile_position(column: int, row: int) -> tuple[int, int]:
    """The plot's bottom-left tile (column, row) on the screen."""
    return column * 3 + 2, row * 4 + 9


def plot_pixel_position(column: int, row: int) -> tuple[int, int]:
    """The plot's left edge and the top of its bottom tile row, in pixels."""
    col, bottom = plot_tile_position(column, row)
    return col * 8, bottom * 8


def plot_object_position(column: int, row: int) -> tuple[int, int]:
    """Where a map object covering the plot is placed (left, bottom line)."""
    col, bottom = plot_tile_position(column, row)
    return col * 8, bottom * 8 + 7


def all_plots(colony):
    """Every plot in the original's order: row by row, left to right."""
    return colony.all_plots()


def plot_number(plot) -> int:
    return plot.index


def is_town(plot) -> bool:
    return plot.is_town


def mountain_drawing(plot) -> int | None:
    """Which of the five mountain drawings stands on this plot, if any
    (a world field: chosen at random with the map)."""
    return plot.mountain_picture


def river_shape(colony, column: int | None = None) -> int:
    """Which of the three river shapes this planet has (the river down
    ``column``: a map's second river has the next shape, and so on)."""
    rivers = colony.shape.river_columns
    k = rivers.index(column) if column in rivers else 0
    return (colony.map_variant + k) % len(RIVER_PICTURES)


def river_piece(shape: int, piece: int) -> tuple[int, int]:
    """Which picture (river shape, piece) is the ``piece``-th from the top of
    a river of ``shape``: the shape's eight, then (a bigger map) the first
    shape's pieces from one that joins on, round and round (its last piece
    joins its first)."""
    if piece < len(RIVER_PICTURES[shape]):
        return shape, piece
    first = RIVER_PICTURES[0]
    last = RIVER_PICTURES[shape][-1]
    start = next(k for k in range(1, len(first)) if first[k - 1] == last)
    return 0, (start + piece - len(RIVER_PICTURES[shape])) % len(first)


def river_of(colony, plot) -> tuple[int, int] | None:
    """The river picture (shape, piece) on the plot, None if no river runs down
    its column."""
    if plot.column not in colony.shape.river_columns:
        return None
    return river_piece(river_shape(colony, plot.column), plot.row + 2)


@dataclass
class MapObject:
    """A sprite graphic on the map: ``graphic`` names a region of
    assets/graphics/metasprites.json, ``frame`` the graphic within it."""
    graphic: str
    frame: int
    x: int
    y: int
    palette: int | None = None          # None = the graphic's own palettes
    visible: bool = True


class MapScene(Scene):
    """A screen showing the planet map: draws it, writes the message lines,
    shows plot owners and production marks, and moves map objects."""

    def __init__(self, app):
        super().__init__(app)
        self.objects: dict[str, MapObject] = {}
        self.marks_shown: dict[tuple[int, int], int] = {}
        self.count_labels: dict[tuple[int, int], int] = {}     # (mods) plots with buildings
        self.hidden_markers: set[tuple[int, int]] = set()
        self.busy_left = 0              # frames the original is still busy for (see update)

    #: True when the scene says itself which frames are lag frames (the
    #: original's frame counter stands still: see App.ticks): those it is
    #: busy() for, and the recordings it plays. Else the picture being off
    #: or a recording playing decides.
    counts_lag_frames = False

    def update(self) -> None:
        super().update()
        if self.busy_left > 0:
            self.busy_left -= 1
            self.lagging = True
        else:
            self.lagging = False if self.counts_lag_frames else None

    @property
    def layout(self) -> MapLayout:
        """Where the map is on the screen (the original's, or a bigger planet's)."""
        return map_layout(self.colony)

    def screen_tiles(self) -> tuple[int, int]:
        """The NES's 32 x 30; a mod's bigger planet a bigger picture."""
        return self.layout.screen_tiles

    def busy(self, frames: int) -> None:
        """The original is busy (its tasks don't run) for ``frames`` frames,
        this one included."""
        self.busy_left = frames

    # --- drawing the map ----------------------------------------------
    def draw_map(self) -> None:
        screen, colony = self.screen, self.colony
        screen.resize(*self.screen_tiles())      # (the same size but between a mod's land auctions)
        screen.clear()
        screen.load_background_tiles("bg_map_terrain")
        screen.load_sprite_tiles("sprites_map_objects")
        for index, colors in enumerate(MAP_PALETTES):
            screen.set_palette(index, colors)
        if len(colony.players) > 4:          # (a mod's players 5-8: the extra sprite palettes)
            for index, colors in enumerate(config.load("palettes")["more_player_map_colors"]):
                screen.set_palette(12 + index, colors)
        for column in colony.shape.river_columns:
            shape = river_shape(colony, column)
            for piece in range(self.layout.river_pieces):
                which, k = river_piece(shape, piece)
                self._picture(RIVER_PICTURES[which][k], 3 * column + 2, 1 + 4 * piece)
        for plot in all_plots(colony):
            drawing = mountain_drawing(plot)
            if drawing is not None:
                col, bottom = plot_tile_position(plot.column, plot.row)
                self._picture(MOUNTAIN_PICTURES[drawing], col, bottom)
        for plot in all_plots(colony):
            if plot.owner is not None:
                self.draw_plot_owner(plot)
        col, bottom = plot_tile_position(colony.shape.town_column, colony.shape.town_row)
        self._picture(TOWN_PICTURE, col, bottom)
        self.marks_shown.clear()
        self.count_labels.clear()

    def _picture(self, name: str, col: int, bottom_row: int) -> None:
        """Pictures on the map are placed by their bottom row (3x4 tiles)."""
        self.screen.picture(name, col, bottom_row - 3)

    def draw_plot_owner(self, plot) -> None:
        """Draw the owner's border around the plot (its colour comes from
        the M.U.L.E. marker sprite drawn every frame)."""
        col, bottom = plot_tile_position(plot.column, plot.row)
        drawing = mountain_drawing(plot)
        if drawing is not None:
            name = OWNED_MOUNTAIN_PICTURES[drawing]
        elif river_of(self.colony, plot) is not None:
            which, k = river_of(self.colony, plot)
            name = OWNED_RIVER_PICTURES[which][k]
        else:
            name = OWNED_PLAIN_PICTURE
        self._picture(name, col, bottom)

    def redraw_plot(self, plot) -> None:
        """Draw one plot afresh (after a meteorite or a M.U.L.E. leaving)."""
        col, bottom = plot_tile_position(plot.column, plot.row)
        if plot.owner is not None:
            self.draw_plot_owner(plot)
        elif mountain_drawing(plot) is not None:
            self._picture(MOUNTAIN_PICTURES[mountain_drawing(plot)], col, bottom)
        elif river_of(self.colony, plot) is not None:
            which, k = river_of(self.colony, plot)
            self._picture(RIVER_PICTURES[which][k], col, bottom)
        else:
            self._picture("pic_plot_marks_blank", col, bottom)
        self.marks_shown.pop((plot.column, plot.row), None)
        self.count_labels.pop((plot.column, plot.row), None)

    # --- production marks ---------------------------------------------
    def _mark_tiles(self, plot) -> list[int]:
        drawing = mountain_drawing(plot)
        if drawing is not None:
            return MARK_TILES_MOUNTAIN[drawing]
        river = river_of(self.colony, plot)
        if river is not None:
            return MARK_TILES_RIVER[river[0]][river[1]]
        return MARK_TILES_PLAINS

    def draw_mark(self, plot, count: int) -> None:
        """Show ``count`` production marks on the plot (adds the newest one;
        marks share tiles in pairs, so the tiles below it are redrawn).
        A plot has room for 8 (the original's most output); a mod's bigger
        output (9-99) shows all 8 marks and the number across the plot's
        bottom row. A plot with a building (its picture covers the bottom)
        shows the number at its top instead, from the first unit on."""
        where = (plot.column, plot.row)
        building = modding.building(plot.building)
        if building is not None and building.image is not None:
            self.count_labels[where] = min(count, 99)
        before = self.marks_shown.get(where, 0)
        self.marks_shown[where] = min(count, MARKS_ROOM)
        col, bottom = plot_tile_position(plot.column, plot.row)
        if count <= MARKS_ROOM:
            self._draw_marks(plot, count, col, bottom)
            return
        if before < MARKS_ROOM:
            self._draw_marks(plot, MARKS_ROOM, col, bottom)
        if where in self.count_labels:
            return
        digits = f"{min(count, 99):>2}"
        if col in self.layout.river_tile_columns:     # (the digits either side of the river)
            self.screen.text(col, bottom, digits[0])
            self.screen.text(col + 2, bottom, digits[1])
        else:
            self.screen.text(col + 1, bottom, digits)

    def _draw_marks(self, plot, count: int, col: int, bottom: int) -> None:
        tiles = self._mark_tiles(plot)
        n = count
        for step in range(1, 5):
            threshold = 8 - 2 * step
            if threshold < n:
                spot = n - 1
                n = threshold
                if spot >= 5:
                    spot += 2
                dx, dy = MARK_SPOTS[spot]
                if spot in (3, 4) and col % 2 == 1:
                    spot += 2
                    dy -= 1
                self.screen.put_tile(col + dx, bottom + dy, tiles[spot])

    # --- messages ------------------------------------------------------
    def top_message(self, text: str) -> None:
        screen = self.screen
        screen.text(TOP_MESSAGE_COLUMN, TOP_MESSAGE_ROW, BLANK_LINE)
        screen.text(TOP_MESSAGE_COLUMN, TOP_MESSAGE_ROW + 1, BLANK_LINE)
        screen.text(TOP_MESSAGE_COLUMN, TOP_MESSAGE_ROW, text)

    def bottom_message(self, text: str) -> None:
        row = self.layout.bottom_message_row
        self.screen.text(2, row, BLANK_LINE)
        self.screen.text(BOTTOM_MESSAGE_COLUMN, row, text)

    # --- script helpers -------------------------------------------------
    def fade_in(self):
        """The original blanks the picture while it builds a screen and
        shows it again three frames later."""
        self.screen.visible = False
        yield from self.wait(3)
        self.screen.visible = True

    def play_sample(self, name: str, frames: int | None = None):
        """Play a recorded sound. The original stood still while one played
        (the processor was busy making the sound), so the scene waits as long;
        ``frames`` overrides the length where the original's was measured."""
        self.audio.play_effect(name)
        frames = self.audio.frames_of(name) if frames is None else frames
        self.busy(frames)
        yield from self.wait(frames)

    #: True while the scene waits in a loop where the original reads the
    #: controllers through its pausing input routine (Select pauses then).
    reading_buttons = False

    @property
    def select_pauses(self) -> bool:
        return self.reading_buttons

    def wait_or_button(self, frames: int):
        """Wait ``frames`` frames or until a human player presses A or B (the
        original reads only the humans' controllers). Select pauses here."""
        humans = [i for i, p in enumerate(self.colony.players) if not p.is_computer]
        self.reading_buttons = True
        try:
            for _ in range(frames):
                yield
                if any(self.pads.pressed(p, b) for p in humans for b in (Button.A, Button.B)):
                    return
        finally:
            self.reading_buttons = False

    # --- per-frame sprites ----------------------------------------------
    def draw(self) -> None:
        screen = self.screen
        screen.clear_sprites()
        colony = self.colony
        if colony is not None and colony.plots:
            for plot in all_plots(colony):
                if plot.owner is not None and (plot.column, plot.row) not in self.hidden_markers:
                    self._draw_owner_marker(plot)
        for obj in self.objects.values():
            if obj.visible:
                screen.metasprite(obj.graphic, obj.frame, obj.x, obj.y, obj.palette)
        self.draw_buildings()
        self.draw_count_labels()

    def draw_count_labels(self) -> None:
        for (column, row), count in self.count_labels.items():
            col, bottom = plot_tile_position(column, row)
            width = 6 * len(str(count)) + 1
            self.screen.image(COUNT_LABELS, count, col * 8 + (24 - width) // 2, (bottom - 3) * 8 + 9)

    def draw_buildings(self) -> None:
        """(Mods) The buildings on plots, drawn over the map each frame."""
        if self.colony is None or not modding.buildings():
            return
        for plot in all_plots(self.colony):
            building = modding.building(plot.building)
            if building is not None and building.image is not None:
                x, bottom = plot_object_position(plot.column, plot.row)
                dx, dy = building.offset
                self.screen.image(building.image, 0, x + dx, bottom + dy)

    def _draw_owner_marker(self, plot) -> None:
        """The small sprite in the owner's colour at the plot's top-right,
        showing what its M.U.L.E. makes (blank when there is none)."""
        col, bottom = plot_tile_position(plot.column, plot.row)
        top = bottom - 1 - (1 if col % 2 == 0 else 0)
        tile = 0 if plot.outfit is None else int(plot.outfit) + 1
        self.screen.sprite((col + 1) * 8, top * 8 + 1, tile, palette=player_sprite_palette(int(plot.owner.color)))
