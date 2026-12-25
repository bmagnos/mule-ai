"""The town: a street of shops the player walks along during their
development turn.

The street is two screens wide and scrolls. From left to right: the four
outfitters (crystite, smithore, energy, food), the M.U.L.E. corral, the pub,
the land office and the assay office. Walking up into a door opens it:

* Corral: buy a M.U.L.E. (or give back the one you lead); it then follows you.
* Outfitters (only with a M.U.L.E. in tow): pay to outfit it for that good.
* Pub (not with a M.U.L.E.): gambling ends the turn (paid on the map).
* Land office / assay office (not with a M.U.L.E.): the first visit asks you
  to mark a plot (or take a soil sample) on the map and come back; coming
  back puts the plot up for sale / tells its crystite.

(Mods) a mod's building (``modding.ModTownDoor``, e.g. colony_stock's BANK)
stands in the row like the others, after the one it names: the street is a
building longer (the buildings after it one further right, every scroll
range 64 pixels longer), the building's facade a copy of its neighbour's
with the mod's sign. Walking up into its door runs the mod's visit. With no
mods the street is the original's.

Leaving at either end goes out onto the map (not with a M.U.L.E. that isn't
outfitted). The clock bar at the right shrinks one pixel a second; when it
is gone the turn is over. It stands still during pop-ups (the original
pauses all other tasks) and while a recording plays (the whole game stops).

``TownScene(app, state, on_exit)`` is started by DevelopmentTurnScene with
the turn's TurnState; it calls ``on_exit()`` after it has written back the
time left and how the player left. The development turn itself is
re-exported here as ``DevelopmentTurnScene``.
"""
from __future__ import annotations

from typing import Callable, Iterator

import numpy as np

from .. import modding
from ..engine.input import Button
from ..engine.scene import Scene
from ..world import store as world_store
from ..world.model import Good
from . import town_sprites as gfx
from .town_world import (
    CORRAL_BLANK, CORRAL_BUY, CORRAL_EXIT, CORRAL_MONEY, CORRAL_RETURN,
    CRYSTITE_FOUND_STORE, CRYSTITE_LEVELS_STORE, LAND_WILL_BE_SOLD, OUTFIT_NAMES,
    TO_OUTFIT_MULE_FOR, TOWN_SECOND, MAX_TIMER_BAR, Errand, Msg, TownExit, TurnState,
    MULE_BOUGHT, MULE_OUTFITTED, MULE_RETURNED, NOT_ENOUGH_MONEY, SHOP_DOOR_CLOSE, SHOP_DOOR_OPEN,
    assay, outfit_price, play_effect, put_up_for_sale, store_message,
)

# --- the street ----------------------------------------------------------
# Scroll range of the street by difficulty (Beginner, Standard, Tournament):
# the harder the game, the longer the walk.
SCROLL_RANGE = [(0x40, 0x80), (0x40, 0xC8), (0x00, 0xFF)]
START_LEFT, START_RIGHT, START_Y = 0x10, 0xE8, 0xC8
STREET_TOP = 0xA2          # walking up from here enters the shop in front of you
STREET_BOTTOM = 0xF0
SCREEN_MIDDLE = 0x78       # the street scrolls while the player is past this
RIGHT_EDGE = 0xF0
MULE_TOP = 0xA0            # the M.U.L.E. never walks higher up the street than this

DOWN, LEFT, UP, RIGHT = 0, 1, 2, 3
DOOR_OPEN_WAIT = 0x3C      # frames the player stands in an opening/closing door
DOOR_FRAME_WAIT = 0x0E
DOOR_ROW = 14              # top row of the door pictures
POPUP_TIME = 0xB4          # pop-ups stay 3 seconds (or until a button)
SHORT_POPUP_TIME = 0x78
CORRAL_INPUT_WAIT = 0x0C
# Frames the picture is off while the original builds a screen.
# (a text pop-up takes 1; the corral, with its M.U.L.E. pictures, 5)
TOWN_LOAD_FRAMES, CORRAL_LOAD_FRAMES, TEXT_POPUP_LOAD_FRAMES, STREET_LOAD_FRAMES = 16, 5, 1, 6

# Shops by street position ((x + scroll) / 2), with their door column.
OUTFITTERS = [   # only open to a player leading a M.U.L.E.
    (0x08, 0x18, Good.CRYSTITE, 0x02),
    (0x28, 0x38, Good.SMITHORE, 0x0A),
    (0x48, 0x58, Good.ENERGY, 0x12),
    (0x68, 0x78, Good.FOOD, 0x1A),
]
CORRAL, PUB, LAND_OFFICE, ASSAY_OFFICE = "corral", "pub", "land office", "assay office"
BUILDINGS = [
    (0x88, 0x98, CORRAL, 0x22),
    (0xA8, 0xB8, PUB, 0x2A),
    (0xC8, 0xD8, LAND_OFFICE, 0x32),
    (0xE8, 0xF8, ASSAY_OFFICE, 0x3A),
]
# (mods) a mod's building goes in after the one it names: one building is
# 0x20 street positions, 8 tile columns, 64 pixels of scroll.
BUILDING_POSITIONS, BUILDING_COLUMNS, BUILDING_PIXELS = 0x20, 8, 0x40
SIGN_ROWS, SIGN_COLUMNS = (11, 12), (1, 8)     # the sign's cells in a building's 8 columns
DOOR_IN_BUILDING = 2                           # a door's column in its building
SIGN_PLATE = 0x67                              # a blank cell of a sign
SIGN_TILE_FIRST = 0xD0                         # free cells of the town's tile sheet for mods' signs


def street_buildings(doors=None) -> tuple[list, list]:
    """(buildings as in BUILDINGS, [(tile column, door) of each mod building])
    with the mods' buildings put in (``modding.town_doors``)."""
    buildings = list(BUILDINGS)
    added = []
    for door in (modding.town_doors() if doors is None else doors):
        names = [b[2] if not isinstance(b[2], modding.ModTownDoor) else b[2].name for b in buildings]
        at = names.index(door.after) + 1 if door.after in names else len(buildings)
        lo = buildings[at - 1][0] + BUILDING_POSITIONS if at else BUILDINGS[0][0]
        column = buildings[at - 1][3] + BUILDING_COLUMNS if at else BUILDINGS[0][3]
        moved = [(a + BUILDING_POSITIONS, b + BUILDING_POSITIONS, name, col + BUILDING_COLUMNS)
                 for a, b, name, col in buildings[at:]]
        buildings = buildings[:at] + [(lo, lo + 0x10, door, column)] + moved
        added = [(c + BUILDING_COLUMNS if c >= column else c, d) for c, d in added] + [(column, door)]
    return buildings, sorted(added, key=lambda cd: cd[0])


DOOR_OPENING = ["pic_shop_door_frame_1", "pic_shop_door_frame_2", "pic_shop_door_frame_3"]
DOOR_CLOSING = ["pic_shop_door_frame_2", "pic_shop_door_frame_1", "pic_shop_door_frame_0"]

PLAYER_PALETTES = ["town_player_blue", "town_player_green",
                   "town_player_magenta", "town_player_red",
                   # (players 5-8 of a mod's bigger colony)
                   "town_player_yellow", "town_player_cyan",
                   "town_player_orange", "town_player_purple"]
POPUP_PALETTE = "shop_popup"
CORRAL_PALETTE = "corral"

# The corral shows the M.U.L.E.s for sale in rows of nine.
CORRAL_MULE_COLUMNS = range(2, 0x1D, 3)
CORRAL_MULE_BOTTOM_ROWS = (6, 11, 16, 21)
CORRAL_CURSOR_X, CORRAL_BUY_Y, CORRAL_EXIT_Y = 0x40, 0xD0, 0xE0


# (Mods) the signs' lettering: the small 5-pixel font of the original's
# signs (M.U.L.E. CORRAL, PUB, LAND OFFICE, ASSAY OFFICE and the outfitters':
# copied from the town's tile sheet; H, J, K, Q, V, W, X, Z drawn to match).
SIGN_FONT = {
    "A": (".###.", "#...#", "#####", "#...#", "#...#"),
    "B": ("####.", "#...#", "####.", "#...#", "####."),
    "C": (".###.", "#...#", "#....", "#...#", ".###."),
    "D": ("####.", "#...#", "#...#", "#...#", "####."),
    "E": ("####", "#...", "###.", "#...", "####"),
    "F": ("####", "#...", "###.", "#...", "#..."),
    "G": (".####", "#....", "#..##", "#...#", ".####"),
    "H": ("#...#", "#...#", "#####", "#...#", "#...#"),
    "I": ("###", ".#.", ".#.", ".#.", "###"),
    "J": ("....#", "....#", "....#", "#...#", ".###."),
    "K": ("#...#", "#..#.", "###..", "#..#.", "#...#"),
    "L": ("#...", "#...", "#...", "#...", "####"),
    "M": ("#...#", "##.##", "#.#.#", "#...#", "#...#"),
    "N": ("#...#", "##..#", "#.#.#", "#..##", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", ".###."),
    "P": ("####.", "#...#", "####.", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "####.", "#..#.", "#...#"),
    "S": (".####", "#....", ".###.", "....#", "####."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#.#.#", "##.##", "#...#"),
    "X": ("#...#", ".#.#.", "..#..", ".#.#.", "#...#"),
    "Y": ("#...#", ".#.#.", "..#..", "..#..", "..#.."),
    "Z": ("#####", "...#.", "..#..", ".#...", "#####"),
    ".": (".", ".", ".", ".", "#"),
    " ": ("..", "..", "..", "..", ".."),
}
SIGN_PIXELS = 8 * (SIGN_COLUMNS[1] - SIGN_COLUMNS[0])   # the plate's width
SIGN_LINE_TOPS = (2, 8 + 2)                            # pixel rows of a two-line sign's lines (from row 11)
SIGN_ONE_LINE_TOP = 6                                  # ... of a one-line sign's (as the pub's)


def sign_line(text: str):
    """(Mods) a line of a sign in the signs' font: a 5 x SIGN_PIXELS bitmap
    (1 ink), centred (letters a pixel apart; unknown characters left out)."""
    glyphs = [SIGN_FONT[ch] for ch in text.upper() if ch in SIGN_FONT]
    rows = ["." .join(g[r] for g in glyphs) for r in range(5)] if glyphs else [""] * 5
    width = min(SIGN_PIXELS, len(rows[0]))
    left = (SIGN_PIXELS - width + 1) // 2
    out = np.zeros((5, SIGN_PIXELS), dtype=np.uint8)
    for r, row in enumerate(rows):
        out[r, left:left + width] = [ch == "#" for ch in row[:width]]
    return out


def sign_tiles(sign) -> np.ndarray:
    """(Mods) the sign's plate (rows 11-12, SIGN_COLUMNS) with ``sign`` (one
    or two lines) lettered like the original's: 16 x SIGN_PIXELS colour
    indices (3 the white plate, 0 the ink)."""
    plate = np.full((16, SIGN_PIXELS), 3, dtype=np.uint8)
    lines = [line for line in (tuple(sign) + ("", ""))[:2]]
    if lines[1].strip() and lines[0].strip():
        tops = SIGN_LINE_TOPS
    else:
        lines, tops = [lines[0].strip() or lines[1].strip()], (SIGN_ONE_LINE_TOP,)
    for line, top in zip(lines, tops):
        ink = sign_line(line.strip())
        plate[top:top + 5][ink == 1] = 0
    return plate


def print_text(screen, col: int, row: int, text: str) -> None:
    """Print like the original: after a '^' the text goes on at column 2."""
    for k, line in enumerate(text.split("^")):
        screen.text(col if k == 0 else 2, row + k, line)


class TownScene(Scene):
    select_pauses = True        # the original reads the pads through its pausing input routine
    select_resume_buttons = tuple(Button)   # (read_pad_pausable: any new press, directions too)
    reads_pads_itself = True    # not while a recording plays (read_buttons)
    def __init__(self, app, state: TurnState, on_exit: Callable[[], None]):
        super().__init__(app)
        self.state = state
        self.on_exit = on_exit
        colony = app.colony
        self.player = state.player
        self.pad = self.player.number
        self.scroll_min, self.scroll_max = SCROLL_RANGE[colony.level]
        # (mods) their buildings in the row: the street that much longer
        self.buildings, self.mod_buildings = street_buildings()
        self.scroll_max += BUILDING_PIXELS * len(self.mod_buildings)
        # what the town knows of the turn
        self.town_time = max(state.turn_time, 0) >> 1
        self.leading = state.leading_mule
        self.event = (int(state.outfit) + 1 if state.outfit is not None else 0) if self.leading \
            else (int(state.errand) if state.errand else 0)
        has_mark = state.marked_plot is not None
        self.land_sale_ready = has_mark and state.errand is Errand.LAND_SALE
        self.assay_ready = has_mark and state.errand is Errand.ASSAY
        # the player on the street
        if state.town_exit is TownExit.RIGHT:
            self.scroll, self.x, self.direction = self.scroll_max, START_RIGHT, LEFT
        else:
            self.scroll, self.x, self.direction = self.scroll_min, START_LEFT, RIGHT
        self.y = START_Y
        self.moving = False
        self.helpers: list[Iterator] = []      # door animations, run after the player each frame
        self.clock = self._clock()
        self.frozen = 0                        # frames the clock stands still for a recording
        self.sprites_shown = True
        self.dark_frames = self.busy_frames = 0
        self.clock_paused = False
        self.clock_skip = 0
        self.lost_ticks = 0             # ticks still to lose once the busy work is done
        self.was_walking = False
        self.corral_cursor_y: int | None = None
        self.in_place = False           # (for a mod's pace) at a door, in a shop or a pop-up
        self.clock_frames = 0           # frames of the town second counted so far

        self.done = False

    # ------------------------------------------------------------ screen
    def enter(self) -> None:
        self.draw_street(screen_off=TOWN_LOAD_FRAMES)
        # Built before this scene's first frame, so its busy frames start a
        # frame early here; the original's counter stands still for all of
        # the dark frames but the last.
        self.lost_ticks += 1

    def draw_street(self, screen_off: int = STREET_LOAD_FRAMES) -> None:
        """Build the street screen. Like the original, the picture is off
        for a few frames while it is built."""
        s = self.screen
        s.clear()
        s.load_background_tiles("bg_town_and_store")
        s.load_sprite_tiles("sprites_characters")
        s.full_screen("screen_town_shops_left")
        s.full_screen("screen_town_shops_right", second_screen=True)
        s.set_palettes("store_background")
        s.set_palettes("store_sprites")
        s.set_palettes(PLAYER_PALETTES[int(self.player.color)])
        if self.mod_buildings:                  # (mods) their buildings in the row
            self.build_mod_buildings()
        s.scroll(self.scroll)
        self.sprites_shown = True
        self.screen_off(screen_off)

    def screen_off(self, frames: int) -> None:
        """The picture is off for ``frames`` frames; the game itself is busy
        (nothing runs) for all but the last of them."""
        self.screen.visible = frames <= 0
        self.dark_frames = frames
        self.busy_frames = frames - 1

    def draw(self) -> None:
        s = self.screen
        s.clear_sprites()
        if self.corral_cursor_y is not None:
            gfx.draw(s, gfx.CORRAL_CURSOR, CORRAL_CURSOR_X, self.corral_cursor_y)
        if not self.sprites_shown:          # pop-ups show only the clock (and the cursor)
            gfx.draw_clock(s, self.town_time, on_map=False)
            return
        frame = self.app.frame
        name, index, flip = gfx.player_street_graphic(self.player.species, self.direction, self.moving, frame)
        gfx.draw(s, (name, index), self.x, self.y, flip_x=flip)
        if self.leading:
            mx, my = self.mule_position()
            name, index, flip = gfx.street_graphic(gfx.MULE_SPRITE, self.direction, self.moving, frame)
            gfx.draw(s, (name, index), mx, my, flip_x=flip)
            if 1 <= self.event <= 4:
                sx = mx + (16 if self.direction & 1 else 0)
                gfx.draw(s, gfx.outfit_sign(Good(self.event - 1)), sx, my - 0x19,
                         behind=self.direction == UP)
        gfx.draw_clock(s, self.town_time, on_map=False)

    def mule_position(self) -> tuple[int, int]:
        """The M.U.L.E. walks behind the player: next to them, on whichever
        side they came from."""
        x, y = self.x + 8, self.y - 8
        if self.direction == LEFT:
            x -= 8
        elif self.direction == UP:
            y += 16
        elif self.direction == RIGHT:
            x -= 40
        return x, max(y, MULE_TOP)

    # ------------------------------------------------------------ frames
    def update(self) -> None:
        self._update()
        # The original starts its busy work (building a screen, playing a
        # recording) in its main loop, so the frame interrupt that ends this
        # frame finds it busy and its frame counter stands still, as for
        # every frame until the work is done.
        self.lagging = self.busy_frames > 0 or self.frozen > 0
        if not self.lagging and self.lost_ticks:
            self.lost_ticks -= 1
            self.lagging = True

    def _update(self) -> None:
        if self.dark_frames > 0:        # the picture is off while a screen is built
            self.dark_frames -= 1
            if self.dark_frames == 0:
                self.screen.visible = True
        if self.busy_frames > 0:        # ... and the original is too busy to run anything
            self.busy_frames -= 1
            return
        if self.done:
            return
        if self.frozen:                 # a recording plays: everything stands still
            self.frozen -= 1
            return
        super().update()
        if self.done:
            return
        for helper in list(self.helpers):
            if next(helper, StopIteration) is StopIteration:
                self.helpers.remove(helper)
        if self.clock_skip:
            self.clock_skip -= 1
            self.lost_ticks += 1            # the original's counter loses one too
        elif not (self.clock_paused and not self.sprites_shown):
            next(self.clock, None)
        if self.sprites_shown:
            self.screen.scroll(self.scroll)

    @property
    def pace_phase(self) -> str | None:
        """(For a mod's pace) "walk" while the player walks the street (not at
        a door, in a shop, the corral or a pop-up)."""
        return None if self.in_place or self.done else "walk"

    def _clock(self) -> Iterator[None]:
        """The town clock: one unit of town time a second; when it runs out
        the player is put back on the map (where time has run out)."""
        while True:
            if self.town_time == 0:
                self.exit_town(self.state.town_exit)
                return
            self.town_time = min(self.town_time, MAX_TIMER_BAR)
            while self.clock_frames < TOWN_SECOND:     # (a frame each, but for a mod's turn_clock)
                yield
                self.clock_frames += self.state.clock_steps(self.colony, self)
            self.clock_frames -= TOWN_SECOND
            self.town_time -= 1
            if self.town_time == 0:
                self.exit_town(self.state.town_exit)
                return

    def script(self) -> Iterator[None]:
        while True:
            yield
            yield from self.walk_one_frame()

    def read_buttons(self) -> int:
        """Look at the controller, as the original's read_joypad does
        (``Pads.read``): A/B count as pressed when they were not down at the
        previous look (not the previous frame: no look is taken while a
        recording plays)."""
        return self.pads.read(self.pad) & (Button.A | Button.B)

    def walk_one_frame(self) -> Iterator[None]:
        held = lambda b: self.pads.held(self.pad, b)    # noqa: E731
        self.read_buttons()                              # (the street looks every frame)
        self.was_walking, self.moving = self.moving, False
        if held(Button.RIGHT):
            self.direction, self.moving = RIGHT, True
            if self.x < SCREEN_MIDDLE or self.scroll >= self.scroll_max:
                if self.x >= RIGHT_EDGE:
                    yield from self.walk_out(TownExit.RIGHT)
                    return
                self.x += 1
            else:
                self.scroll += 1
        elif held(Button.LEFT):
            self.direction, self.moving = LEFT, True
            if self.x < SCREEN_MIDDLE and self.scroll > self.scroll_min:
                self.scroll -= 1
            elif self.x == 0:
                yield from self.walk_out(TownExit.LEFT)
                return
            else:
                self.x -= 1
        if held(Button.UP):
            self.direction, self.moving = UP, True
            if self.y < STREET_TOP:
                if self.shop_in_front() is not None:     # (after this frame's step sideways)
                    self.in_place = True
                    yield from self.try_door()
                    self.in_place = False
                return
            self.y -= 1
        elif held(Button.DOWN):
            self.direction, self.moving = DOWN, True
            if self.y < STREET_BOTTOM:
                self.y += 1

    # ------------------------------------------------------------ leaving
    def walk_out(self, side: TownExit) -> Iterator[None]:
        if self.leading and self.event == 0:
            self.in_place = True
            yield from self.error_popup(Msg.MUST_OUTFIT_MULE)
            self.in_place = False
            return
        self.exit_town(side)

    def exit_town(self, side: TownExit) -> None:
        """Back to the map: write the turn's state back and hand over."""
        st = self.state
        st.town_exit = side
        st.turn_time = self.town_time << 1
        st.leading_mule = self.leading
        if self.leading:
            st.outfit = Good(self.event - 1) if 1 <= self.event <= 4 else None
            st.errand = None
        else:
            st.outfit = None
            st.errand = Errand(self.event) if self.event in (5, 6) else None
            if self.land_sale_ready:
                st.errand = Errand.LAND_SALE
            if self.assay_ready:
                st.errand = Errand.ASSAY
        st.sync_player()
        if self.mod_buildings:                  # (mods) the original grid for the screens after
            rows, cols = self.original_grid
            self.screen.set_background_grid(np.zeros((rows, cols), np.uint8),
                                            np.zeros((rows // 2, cols // 2), np.uint8))
        st.note(self.app.frame, "leave town", exit=side.name, time=st.turn_time)
        self.done = True
        self.on_exit()

    # ------------------------------------------------------------ doors
    def street_position(self) -> int:
        return (self.x + self.scroll) >> 1

    def shop_in_front(self):
        """(shop, door column) in front of the player, or None. Outfitters
        only open to a player with a M.U.L.E."""
        pos = self.street_position()
        if self.leading:
            for lo, hi, good, door in OUTFITTERS:
                if lo <= pos < hi:
                    return good, door
        for lo, hi, building, door in self.buildings:
            if lo <= pos < hi:
                return building, door
        return None

    def build_mod_buildings(self) -> None:
        """(Mods) the street with the mods' buildings put in: the grid a
        building wider for each, the buildings after it moved right, its
        facade a copy of the one before with the mod's sign."""
        s = self.screen
        if not hasattr(self, "original_grid"):
            self.original_grid = s.tiles.shape
        rows, cols = self.original_grid               # (the street as drawn, before a widening)
        tiles, areas = s.tiles[:, :cols].copy(), s.areas[:, :cols // 2].copy()
        free = SIGN_TILE_FIRST
        glyphs: dict[bytes, int] = {}
        for door_column, door in self.mod_buildings:
            column = door_column - DOOR_IN_BUILDING          # (the building's first column)
            block = tiles[:, column - BUILDING_COLUMNS:column].copy()
            block_areas = areas[:, (column - BUILDING_COLUMNS) // 2:column // 2].copy()
            first, last = SIGN_COLUMNS
            plate = sign_tiles(door.sign)
            for k, row in enumerate(SIGN_ROWS):
                for j in range(last - first):
                    cell = np.ascontiguousarray(plate[8 * k:8 * k + 8, 8 * j:8 * j + 8])
                    if not cell.any() or (cell == 3).all():
                        block[row, first + j] = SIGN_PLATE
                        continue
                    key = cell.tobytes()
                    if key not in glyphs:
                        glyphs[key] = free
                        s.set_background_tile(free, cell)
                        free += 1
                    block[row, first + j] = glyphs[key]
            tiles = np.concatenate([tiles[:, :column], block, tiles[:, column:]], axis=1)
            areas = np.concatenate([areas[:, :column // 2], block_areas, areas[:, column // 2:]], axis=1)
        s.set_background_grid(tiles, areas)

    def try_door(self) -> Iterator[None]:
        shop, door = self.shop_in_front()
        if isinstance(shop, Good):
            yield from self.outfitter(shop, door)
        elif isinstance(shop, modding.ModTownDoor):         # (mods) a mod's building
            if self.leading and not shop.allows_mule:
                yield from self.error_popup(Msg.NO_MULES_ALLOWED)
                return
            yield from shop.visit(self, door)
        else:
            yield from {CORRAL: self.corral, PUB: self.pub, LAND_OFFICE: self.land_office,
                        ASSAY_OFFICE: self.assay_office}[shop](door)

    def open_door(self, door: int) -> Iterator[None]:
        walked_in, self.moving = self.was_walking, False
        self.helpers.append(self._door_pictures(door, DOOR_OPENING, sound_after=False))
        # Measured: walking straight into a door costs the clock one more
        # frame than stepping up to it from standing (cause not found). The
        # original's frame counter loses that tick too: right after the
        # recording, or a frame later, depending on where in its frame the
        # recording ends (here: right after).
        self.clock_skip = 1 if walked_in else 0
        yield from self.recording(SHOP_DOOR_OPEN)
        yield from self.wait(DOOR_OPEN_WAIT)

    def close_door(self, door: int) -> Iterator[None]:
        self.helpers.append(self._door_pictures(door, DOOR_CLOSING, sound_after=True))
        self.y += 4
        self.direction, self.moving = DOWN, False
        yield from self.wait(DOOR_OPEN_WAIT)

    def _door_pictures(self, door: int, pictures: list[str], sound_after: bool) -> Iterator[None]:
        yield from self.wait(4)
        for k, name in enumerate(pictures):
            if k:
                yield from self.wait(DOOR_FRAME_WAIT)
            self.screen.picture(name, door, DOOR_ROW)
        if sound_after:
            yield
            self.sound(SHOP_DOOR_CLOSE)

    def recording(self, name: str) -> Iterator[None]:
        """Play a recording from the script: what comes after it happens once
        it has finished (the original plays it in a busy loop)."""
        self.sound(name)
        yield

    def sound(self, name: str) -> int:
        """Play a recording. The original plays it in a busy loop: no task
        runs (no timers, no clock, no animation) until it has finished."""
        frames = play_effect(self.app, name)
        self.frozen += frames
        return frames

    # ------------------------------------------------------------ pop-ups
    def popup_screen(self, screen_off: int = TEXT_POPUP_LOAD_FRAMES, pause_clock: bool = True) -> None:
        """Clear the screen for a pop-up. Text pop-ups pause every other task
        (the clock too); the corral's screen does not."""
        self.clock_paused = pause_clock
        self.sprites_shown = False
        s = self.screen
        s.clear()
        self.screen_off(screen_off)
        s.set_palettes(POPUP_PALETTE)
        s.scroll(0)

    def wait_popup(self, frames: int) -> Iterator[None]:
        """A pop-up stays ``frames`` frames or until A or B."""
        for _ in range(frames):
            yield
            if self.read_buttons():
                break
        self.draw_street()

    def error_popup(self, number: int) -> Iterator[None]:
        self.popup_screen()
        self.print_store_error(8, 15, number)
        if number == Msg.NOT_ENOUGH_MONEY:
            yield from self.wait(4)
            self.sound(NOT_ENOUGH_MONEY)          # (the pop-up's first look is the frame after it)
            yield from self.wait_popup(SHORT_POPUP_TIME)
        else:
            yield from self.wait_popup(POPUP_TIME)

    def print_store_error(self, col: int, row: int, number: int) -> None:
        text = store_message(number)
        if number == Msg.MARK_PLOT_TO_SELL:
            text += "L"
        self.screen.text(col, row, text)
        if number in (Msg.MARK_PLOT_TO_SELL, Msg.GET_SOIL_SAMPLE):
            self.screen.text(8, row + 1, store_message(Msg.THEN_COME_BACK))

    # ------------------------------------------------------------ shops
    def outfitter(self, good: Good, door: int) -> Iterator[None]:
        price = outfit_price(self.colony, good)
        if world_store.spendable_money(self.colony, self.player) < price:
            yield from self.error_popup(Msg.NOT_ENOUGH_MONEY)
            return
        yield from self.open_door(door)
        self.popup_screen()
        self.screen.text(5, 15, f"${price}{TO_OUTFIT_MULE_FOR}")
        self.screen.text(8, 16, OUTFIT_NAMES[good])
        self.player.money -= price
        self.assay_ready = self.land_sale_ready = False
        self.state.note(self.app.frame, "outfit", good=good.name, price=price)
        yield from self.wait(4)
        self.sound(MULE_OUTFITTED)          # (the pop-up's first look is the frame after it)
        yield from self.wait_popup(SHORT_POPUP_TIME)
        self.event = int(good) + 1
        yield from self.close_door(door)

    def pub(self, door: int) -> Iterator[None]:
        if self.leading:
            yield from self.error_popup(Msg.NO_MULES_ALLOWED)
            return
        yield from self.open_door(door)
        self.exit_town(TownExit.PUB)

    def land_office(self, door: int) -> Iterator[None]:
        if self.leading:
            yield from self.error_popup(Msg.NO_MULES_ALLOWED)
            return
        st = self.state
        if self.land_sale_ready:
            if st.marked_plot is None:
                yield from self.error_popup(Msg.NO_PLOT_MARKED)
                return
            yield from self.open_door(door)
            put_up_for_sale(self.colony, st.marked_plot)
            st.note(self.app.frame, "for sale", plot=st.marked_plot.index)
            self.popup_screen()
            print_text(self.screen, 7, 15, LAND_WILL_BE_SOLD)
            yield from self.wait_popup(POPUP_TIME)
            st.marked_plot, st.marked_this_trip = None, False
            self.event, self.land_sale_ready = 0, False
        else:
            yield from self.open_door(door)
            self.land_sale_ready = True
            self.popup_screen()
            self.print_store_error(8, 15, Msg.MARK_PLOT_TO_SELL)
            yield from self.wait_popup(POPUP_TIME)
        yield from self.close_door(door)

    def assay_office(self, door: int) -> Iterator[None]:
        if self.leading:
            yield from self.error_popup(Msg.NO_MULES_ALLOWED)
            return
        st = self.state
        if self.assay_ready:
            if st.marked_plot is None:
                yield from self.error_popup(Msg.NEED_SOIL_SAMPLE)
                return
            yield from self.open_door(door)
            level = assay(st.marked_plot)
            st.note(self.app.frame, "assay", plot=st.marked_plot.index, level=level)
            self.popup_screen()
            self.screen.text(12, 15, CRYSTITE_LEVELS_STORE[level])
            self.screen.text(5, 16, CRYSTITE_FOUND_STORE)
            yield from self.wait_popup(POPUP_TIME)
            st.marked_plot, st.marked_this_trip = None, False
            self.event, self.assay_ready = 0, False
        else:
            yield from self.open_door(door)
            self.assay_ready = True
            self.popup_screen()
            self.print_store_error(8, 15, Msg.GET_SOIL_SAMPLE)
            yield from self.wait_popup(POPUP_TIME)
        yield from self.close_door(door)

    # ------------------------------------------------------------ the corral
    def corral(self, door: int) -> Iterator[None]:
        yield from self.open_door(door)
        self.popup_screen(CORRAL_LOAD_FRAMES, pause_clock=False)
        s = self.screen
        s.set_palettes(CORRAL_PALETTE)
        self.draw_corral_mules()
        s.text(11, 25, CORRAL_RETURN if self.leading else CORRAL_BUY)
        s.text(11, 27, CORRAL_EXIT)
        self.print_corral_money()
        self.corral_cursor_y = CORRAL_BUY_Y
        pads, pad = self.pads, self.pad
        while True:
            yield from self.wait(CORRAL_INPUT_WAIT)
            while True:              # one look at the controller every frame
                chosen = self.read_buttons() != 0
                moved = (pads.held(pad, Button.UP) or pads.held(pad, Button.DOWN)
                         or pads.pressed(pad, Button.SELECT))
                if chosen or moved:
                    break
                yield
            if not chosen:
                self.corral_cursor_y = CORRAL_EXIT_Y if self.corral_cursor_y == CORRAL_BUY_Y else CORRAL_BUY_Y
                continue
            if self.corral_cursor_y == CORRAL_EXIT_Y:
                break
            returning = self.leading
            error = self.corral_trade()
            if error is None:
                yield from self.recording(MULE_RETURNED if returning else MULE_BOUGHT)
                break
            s.text(2, 23, CORRAL_BLANK)
            s.text(2, 23, store_message(error))
            yield from self.wait(SHORT_POPUP_TIME)
            self.print_corral_money()
        self.corral_cursor_y = None
        self.draw_street()
        yield from self.close_door(door)

    def corral_trade(self) -> int | None:
        """Buy a M.U.L.E. (or give back the one in tow, for the full price).
        Returns an error message number, or None."""
        self.event = 0
        self.player.leading_mule = self.leading
        if self.leading:
            price = world_store.mule_price(self.colony, self.player)
            world_store.return_mule(self.colony, self.player)
            self.leading = False
            self.state.note(self.app.frame, "return mule", price=price)
            return None
        error = world_store.buy_mule(self.colony, self.player)
        if error is not None:
            return int(error)
        self.leading = True
        self.state.note(self.app.frame, "buy mule", price=world_store.mule_price(self.colony, self.player))
        return None

    def draw_corral_mules(self) -> None:
        left = self.colony.store.mules
        for bottom in CORRAL_MULE_BOTTOM_ROWS:
            for col in CORRAL_MULE_COLUMNS:
                if left <= 0:
                    return
                self.screen.picture("pic_mule_standing", col, bottom - 4)
                left -= 1

    def print_corral_money(self) -> None:
        s = self.screen
        s.text(2, 23, CORRAL_MONEY)
        s.text(8, 23, str(self.player.money))
        s.text(0x1A, 23, str(world_store.mule_price(self.colony, self.player)))


def __getattr__(name):
    if name == "DevelopmentTurnScene":         # the entry point lives in development.py
        from .development import DevelopmentTurnScene
        return DevelopmentTurnScene
    raise AttributeError(name)
