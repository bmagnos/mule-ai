"""Setting up a game: number of players, difficulty, and each human player's
colour and species, then the hand-over to the first round.

The screens, in the order the original shows them:

    PlayerCountScene   "1 PLAYER" .. "4 PLAYERS", then "PRESS ALL PLAYER BUTTONS"
                       (15 seconds, else back to the title)
    DifficultyScene    BEGINNER / STANDARD / TOURNAMENT
    ColorPickScene     a coloured square cycles through the free colours;
                       the first human to press a button takes that colour
    SpeciesPickScene   the eight species stand in a 3x3 grid; that human
                       points at one with the joystick (it walks in the
                       centre, with its description) and presses a button;
                       the game says "<colour> <species>". (A mod can add
                       species, or replace this screen: mule_game/modding.py.)

ColorPickScene and SpeciesPickScene repeat for every human. Then the computer
players get the remaining colours, the Colony is created and the first round
starts (``scenes.rounds.start_game``).

A mod's bigger colony (``modding.colony_players``, ``planet_map``: big_colony)
seats 5-8 players: the menu offers up to that many humans (one controller
each), the colours are the first that many (yellow, cyan, orange, purple
after the original's four) and the seats after the humans are computers.

A mod's 0 PLAYERS (``modding.zero_players``: watch_computers) is then the
menu's only choice: no controller check, no colour or species screens; after the
difficulty every seat is a computer and the game plays itself
(``App.watching``, from ``rounds.start_game``).

Timing follows the original frame by frame (60 frames = one second). Two
habits of the original matter for that:

* Menus look at the controller only every 5 frames. A button counts as pressed
  if it was up the last time the game looked (``Pads.read``, through
  ``ControllerSampler``); joystick directions count while held, so holding
  Down keeps moving the cursor.
* What a frame decides shows on screen one frame later (the original prepares
  the next picture during the current one). Sprites therefore appear one frame
  after they are placed (``SetupScene.draw``), and menu texts are printed one
  frame after the button press. Only blanking the screen (when a new screen is
  loaded) is immediate; a blanked screen shows just the backdrop colour.
"""
from __future__ import annotations

import math
import os
import wave
from dataclasses import dataclass, field, replace
from typing import Iterator

from .. import modding
from ..engine.input import Button
from ..engine.scene import Scene
from ..engine.screen import IMAGE_SETS, player_sprite_palette
from ..world import maps
from ..world.model import ORIGINAL_PLAYERS, Colony, Difficulty, Player, PlayerColor, Species

ASSET_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "rom", "assets")

A_OR_B = Button.A | Button.B
DIRECTIONS = Button.UP | Button.DOWN | Button.LEFT | Button.RIGHT

# ---------------------------------------------------------------- timings (frames)
MENU_INPUT_INTERVAL = 5          # menus look at the controller every 5 frames
PRESS_ALL_SECONDS = 15           # "PRESS ALL PLAYER BUTTONS" countdown, in 60-frame seconds
LOAD_MENU_FRAMES = 8             # title -> player menu: blank while the font loads
LOAD_TITLE_FRAMES = 14           # timeout -> title: blank while the logo loads
LOAD_COLOR_SCREEN_FRAMES = 3     # blank before the colour screen
LOAD_SPECIES_SCREEN_FRAMES = 6   # blank before the species screen
FIRST_COLOR_CHANGE = 90          # the colour square first changes after 1.5 s ...
COLOR_CHANGE_INTERVAL = 60       # ... then every second
SPECIES_STILL_FRAMES = 45        # a newly picked species stands still this long
WALK_STEP_FRAMES = 4             # then walks: a new pose every 4 frames,
WALK_STEPS_PER_DIRECTION = 16    # 16 poses facing each of the 4 directions
PAUSE_AFTER_SPEECH = 5           # frames of silence after each spoken word
SPEECH_FRAMES_PER_SAMPLE = 1 / 82  # the voice plays at about 82 samples a frame

# ---------------------------------------------------------------- layout
MENU_COLUMN_X = 0x3C             # the arrow cursor's x
MENU_FIRST_Y = 0x48              # its y at the first item; items are 0x20 apart
MENU_FIRST_ROW = 8               # the first item's row
MENU_ITEM_SPACING = 0x20
COLOR_SQUARE_XY = (0x74, 0x78)

# The species screen: a 3x3 grid around the centre.
SPECIES_CENTER_XY = (0x78, 0x50)

# The species screen is a 3x3 grid around the centre. Each joystick direction
# (the Up/Down/Left/Right bits combined) selects the species in that direction.
_R, _L, _D, _U = int(Button.RIGHT), int(Button.LEFT), int(Button.DOWN), int(Button.UP)
SPECIES_BY_DIRECTION: dict[int, Species] = {
    _U | _L: Species.MECHTRON, _U: Species.GOLLUMER, _U | _R: Species.PACKER,
    _L: Species.BONZOID, _R: Species.SPHEROID,
    _D | _L: Species.FLAPPER, _D: Species.LEGGITE, _D | _R: Species.HUMANOID,
}
# Species added by mods have no direction left: Start points at them (one
# after the other); the first stands right of the grid.
MOD_SPECIES_BUTTON = Button.START
SPECIES_ICON_XY: dict[Species, tuple[int, int]] = {
    Species.MECHTRON: (0x40, 0x30), Species.GOLLUMER: (0x78, 0x30), Species.PACKER: (0xB0, 0x30),
    Species.BONZOID: (0x40, 0x50), Species.SPHEROID: (0xB0, 0x50),
    Species.FLAPPER: (0x40, 0x70), Species.LEGGITE: (0x78, 0x70), Species.HUMANOID: (0xB0, 0x70),
}
MOD_SPECIES_ICON_XY = (0xD8, 0x50)
MOD_SPECIES_HINT = (26, 11, "START")  # (column, row, text) under its icon
# The icons' object slots 1-8 (the centre figure is slot 0; a mod's species is 9).
ICON_DRAW_ORDER = (Species.SPHEROID, Species.BONZOID, Species.LEGGITE, Species.HUMANOID,
                   Species.FLAPPER, Species.GOLLUMER, Species.PACKER, Species.MECHTRON)
# Species name column (row 17); the description is 5 lines from row 18.
SPECIES_NAME_COLUMN = {
    Species.SPHEROID: 12, Species.BONZOID: 13, Species.LEGGITE: 13, Species.HUMANOID: 12,
    Species.FLAPPER: 13, Species.GOLLUMER: 12, Species.PACKER: 13, Species.MECHTRON: 12,
}
# Order of the descriptions in the text asset, five lines each.
DESCRIPTION_ORDER = (Species.SPHEROID, Species.BONZOID, Species.LEGGITE, Species.HUMANOID,
                     Species.FLAPPER, Species.GOLLUMER, Species.PACKER, Species.MECHTRON)
DESCRIPTION_TEXT = "species_descriptions"

COLOR_PALETTES = {color: f"species_screen_{color.name.lower()}" for color in PlayerColor}
MENU_PALETTE = "menu"
COLOR_SCREEN_PALETTE = "pick_color_species"
COMPUTER_SPECIES = Species.MECHTRON    # computer players are always Mechtrons
MULE_SPRITE_SET = 8                    # the title's walking M.U.L.E.


def player_square_colors(color: int) -> list[int]:
    """The colour screen's sprite palette for a mod's player colour 5-8 (as the
    original's: dark blue, black, the colour, its pale shade)."""
    from .. import config
    c = config.player_color(color)
    return [0x01, 0x0F, c, min(c + 0x10, 0x30) if c < 0x30 else c]


# ---------------------------------------------------------------- shared state
@dataclass
class SetupState:
    """What the setup screens have decided so far, handed from screen to screen."""
    rng: object = None                         # the original's generator (world.rng)
    clock: int = 0                             # the original's animation clock (see SetupScene)
    humans: int = 1
    difficulty: Difficulty = Difficulty.BEGINNER
    colors: list[PlayerColor | None] = field(default_factory=lambda: [None] * 4)
    species: list[Species | None] = field(default_factory=lambda: [None] * 4)
    # (a mod's bigger colony: more seats, another map; the original's 4 and None: its planet)
    seats: int = ORIGINAL_PLAYERS
    planet_map: object = None
    art: "SpriteArtMemory" = field(default_factory=lambda: SpriteArtMemory())
    objects: dict = field(default_factory=dict)   # sprites wanted (SetupScene)
    shown: list = field(default_factory=list)     # sprites in the picture now

    def free_colors(self) -> list[PlayerColor]:
        return [c for c in PlayerColor if c < self.seats and c not in self.colors]

    def humans_chosen(self) -> int:
        return sum(c is not None for c in self.colors[:self.humans])


class ControllerSampler:
    """The original's way of reading a controller: only when the game looks
    (``Pads.read``: directions while held; A, B, Select and Start only if
    they were up the previous time the game looked at that controller)."""

    def __init__(self, pads, state: SetupState):
        self.pads = pads
        self.state = state

    def look(self, player: int) -> int:
        return self.pads.read(player)


def speech_frames(name: str) -> int:
    """How long the original freezes while it speaks a word (frames)."""
    path = os.path.join(ASSET_DIR, "sound", name + ".wav")
    try:
        with wave.open(path) as w:
            return math.ceil(w.getnframes() * SPEECH_FRAMES_PER_SAMPLE)
    except (OSError, wave.Error):
        return 0


def pointed_species(buttons: int, shown=None):
    """The species the joystick points at, if any. With species added by
    mods, Start points at the first of them, or the one after ``shown``."""
    pointed = SPECIES_BY_DIRECTION.get(buttons & DIRECTIONS)
    added = modding.extra_species()
    if pointed is None and added and buttons & MOD_SPECIES_BUTTON:
        k = added.index(shown) + 1 if shown in added else 0
        return added[k % len(added)]
    return pointed


def species_name_column(species) -> int:
    """Column of the species name on the species screen (row 17)."""
    return SPECIES_NAME_COLUMN.get(species, (33 - len(species.name)) // 2)


def character_frame(sprite_set: int, direction: int, step: int) -> tuple[str, int, bool]:
    """(metasprite name, frame, mirrored) of a character's walking pose.

    Directions 0-2 are stored; direction 3 is direction 1 mirrored. ``step``
    is the walking pose 0-7. The poses come from the original's animation
    table (config/animation.toml, [town.*])."""
    from .town_sprites import walking_frame
    mirrored = direction == 3
    if mirrored:
        direction = 1
    name, frame = walking_frame(sprite_set, direction, step)
    return name, frame, mirrored


def description_lines(species) -> list[str]:
    """The 5 lines below a species' name on the species screen."""
    from .. import config
    added = modding.mod_species(species)
    if added is not None:
        return list(added.description)
    lines = config.text(DESCRIPTION_TEXT)
    k = DESCRIPTION_ORDER.index(species)
    return lines[5 * k:5 * k + 5]


# ---------------------------------------------------------------- base scene
@dataclass
class ObjectSprite:
    """A sprite object on a setup screen: a metasprite at a place."""
    name: str
    frame: int
    x: int
    y: int
    palette: int | None = None
    mirrored: bool = False
    slot: int = 0       # drawing order: higher slots are drawn (and get their art) first


class SpriteArtMemory:
    """The original's sprite art memory, which decides when characters can
    appear.

    The sprite sheet is 176 groups of 4 tiles, but the picture chip holds
    only 64 groups at a time (after a reset: the first 64). A character whose
    art is not all there yet cannot take that pose; a sprite cell whose group
    is missing is not drawn. Missing groups are copied in when asked for,
    replacing groups not asked for lately (each group gets a second chance),
    and while the picture is on only two groups fit into a frame."""

    GROUPS = 177
    HELD = 64
    PER_FRAME = 2

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.held = set(range(self.HELD))
        self.lately_used: set[int] = set()
        self.search = 0
        self.copied_this_frame = 0
        self.picture_on = True

    def start_frame(self, picture_on: bool) -> None:
        self.copied_this_frame = 0
        self.picture_on = picture_on

    def fetch(self, group: int) -> bool:
        """Make ``group`` available; False if it has to wait for a later frame."""
        if group in self.held:
            self.lately_used.add(group)
            return True
        if self.picture_on:
            if self.copied_this_frame >= self.PER_FRAME:
                return False
            self.copied_this_frame += 1
        g = self.search
        while True:
            g = g + 1 if g + 1 < self.GROUPS else 0
            if g not in self.held:
                continue
            if g in self.lately_used:
                self.lately_used.discard(g)
                continue
            break
        self.held.discard(g)
        self.search = g
        self.held.add(group)
        self.lately_used.add(group)
        return True

    def take_pose(self, name: str, frame: int) -> bool:
        """Fetch all the art of a pose (last cell first); True if it is all there."""
        for tile, attr in reversed(raw_cells(name, frame)):
            if not self.fetch(art_group(tile, attr)):
                return False
        return True


def art_group(tile: int, attr: int) -> int:
    return (attr & 0x0C) << 4 | tile >> 2


def raw_cells(name: str, frame: int) -> list[tuple[int, int]]:
    """(tile byte, attribute byte) of every cell of a pose, empty ones too."""
    from .. import assets
    ms = assets.metasprite(name)[frame]
    data = assets.metasprite_bytes(name, frame)
    return [(data[2 + 2 * k], data[3 + 2 * k]) for k in range(ms.cols * ms.rows)]


class SetupScene(Scene):
    """Common behaviour of the title and setup screens.

    ``state.objects`` are the sprites the screens want shown. They stay when
    one setup screen hands over to the next, and reach the picture one frame
    after they are placed, as in the original.

    ``state.clock`` is the original's animation clock: it counts frames,
    except while the original is busy (loading a screen, speaking). Walking
    poses come from it, so walkers step in time with the original."""

    reads_pads_itself = True                 # only when the original looks (ControllerSampler)

    def __init__(self, app, state: SetupState):
        super().__init__(app)
        self.state = state
        self.busy = False
        self.turned_off = False              # blank() was called this frame
        self.loading = False                 # the original has the picture off
        self.frames = 0                      # updates of this scene so far
        self.controller = ControllerSampler(app.pads, state)

    @property
    def objects(self) -> dict[str, "ObjectSprite"]:
        return self.state.objects

    def update(self) -> None:
        self.frames += 1
        self.state.art.start_frame(picture_on=not self.loading)
        self.turned_off = False
        self.wipe_only = False
        super().update()
        # The clock counts the frames the original is not busy in, as they
        # end: the frame it turns the picture off in does not count.
        # (Its frame counter, app.ticks, stops on the same frames, except on
        # a quick wipe, where the original turns the picture off but its
        # tasks still run.)
        self.lagging = self.busy or (self.turned_off and not self.wipe_only)
        if not (self.busy or self.turned_off):
            self.state.clock = (self.state.clock + 1) & 0xFF

    def draw(self) -> None:
        self.screen.clear_sprites()
        for whole, args in self.state.shown:
            if whole:                        # every cell's art is there
                o = args
                if o.mirrored:
                    self.screen.metasprite(o.name, o.frame, o.x, o.y, o.palette, flip_x=True)
                else:
                    self.screen.metasprite(o.name, o.frame, o.x, o.y, o.palette)
            else:
                self.screen.sprite(*args)
        self.state.shown = self.build_sprites()

    def build_sprites(self) -> list[tuple]:
        """The sprite cells for the next frame, highest slot first. Cells off
        the screen are left out, and so are cells whose art cannot be
        fetched this frame."""
        from .. import assets
        art = self.state.art
        out = []
        for o in sorted(self.objects.values(), key=lambda o: -o.slot):
            if o.name in IMAGE_SETS:         # full colour (a mod's): no NES art to fetch
                out.append((True, replace(o)))
                continue
            ms = assets.metasprite(o.name)[o.frame]
            rows_px = ms.rows * 8
            raw = [c for c in raw_cells(o.name, o.frame) if not c[1] & 0x10]
            cells = []
            for cell, (tile, attr) in zip(ms.cells, raw):
                dx = (ms.cols - 1) * 8 - cell.dx if o.mirrored else cell.dx
                sx, sy = o.x + dx, o.y - rows_px + 1 + cell.dy
                if not 0 <= sx <= 255 or sy < 1:
                    continue
                if not art.fetch(art_group(tile, attr)):
                    continue
                cells.append((sx, sy, cell.tile, cell.palette if o.palette is None else o.palette,
                              cell.flip_x ^ o.mirrored, cell.flip_y, cell.behind))
            if len(cells) == len(ms.cells):
                out.append((True, replace(o)))
            else:
                out.extend((False, c) for c in cells)
        return out

    # helpers for scripts
    def blank(self) -> None:
        """Show only the backdrop colour: the original turns the picture off
        while it loads a new screen. Its sprites go too."""
        self.screen.visible = False
        self.turned_off = True
        self.screen.clear_sprites()
        self.state.objects.clear()
        self.state.shown = []

    def stay_blank(self, frames: int, last_frame=None) -> Iterator[None]:
        """Keep the screen blank for ``frames`` frames (this one included),
        the original busy loading. ``last_frame()`` runs on the last of them:
        sprites placed there show together with the new screen."""
        self.blank()
        self.busy = self.loading = True
        self.state.art.picture_on = False
        for i in range(frames):
            if i == frames - 1:
                self.busy = self.loading = False
                if last_frame is not None:
                    last_frame()
            yield

    def place_character(self, key: str, sprite_set: int, direction: int, step: int,
                        x: int, y: int, palette: int | None = None, slot: int = 0) -> None:
        """Give the object ``key`` a pose. If the pose's art is not all in
        memory yet, it keeps its old pose (or stays unseen) for now."""
        name, frame, mirrored = character_frame(sprite_set, direction, step)
        old = self.objects.get(key)
        if self.state.art.take_pose(name, frame):
            self.objects[key] = ObjectSprite(name, frame, x, y, palette, mirrored, slot)
        elif old is not None:
            old.x, old.y, old.palette = x, y, palette

    def place_species(self, key: str, species: Species, direction: int, step: int,
                      x: int, y: int, palette: int | None = None, slot: int = 0) -> None:
        """``place_character`` for a species (a mod's species has its own
        frames; the original's sprite sets are their numbers)."""
        added = modding.mod_species(species)
        if added is not None:
            name, frame, mirrored = added.pose(direction, step)
            self.objects[key] = ObjectSprite(name, frame, x, y, palette, mirrored, slot)
            return
        self.place_character(key, int(species), direction, step, x, y, palette, slot)


    def walking_pose(self) -> int:
        """The pose (0-7) a walking character has now: a new one every 4 frames."""
        return (self.state.clock >> 2) & 7

    def show_menu_screen(self, palettes: str) -> None:
        self.screen.load_background_tiles("bg_font_and_summary")
        self.screen.load_sprite_tiles("sprites_characters")
        self.screen.full_screen("screen_blank_menu")
        self.screen.set_palettes(palettes)
        self.screen.visible = True


# ---------------------------------------------------------------- menus
class MenuScene(SetupScene):
    """A vertical menu with the arrow cursor. The original looks at controller
    1 every 5 frames: Down (before Up) and Up move the cursor, wrapping at the
    ends, while held; A or B chooses."""

    ITEMS: tuple[str, ...] = ()
    CHOOSE = A_OR_B                     # the buttons that choose
    item_rows = 4                       # rows from one item to the next
    cursor_spacing = MENU_ITEM_SPACING  # (pixels: the same)
    first_row = MENU_FIRST_ROW          # the first item's row

    def __init__(self, app, state: SetupState):
        super().__init__(app, state)
        self.cursor = 0

    def draw_items(self) -> None:
        for i, item in enumerate(self.ITEMS):
            self.screen.text(10, self.first_row + self.item_rows * i, item)

    def place_cursor(self) -> None:
        first_y = MENU_FIRST_Y + 8 * (self.first_row - MENU_FIRST_ROW)
        self.objects["cursor"] = ObjectSprite("gfx_title_screen", 0, MENU_COLUMN_X,
                                              first_y + self.cursor_spacing * self.cursor)

    def choose(self, first_look_in: int) -> Iterator[None]:
        """Run the menu until A or B (that frame's update returns); the choice
        is left in ``self.cursor``. The first look is ``first_look_in`` frames
        from now, later ones every 5 frames."""
        last = len(self.ITEMS) - 1
        yield from self.wait(first_look_in)
        while True:
            buttons = self.controller.look(0)
            if buttons & Button.DOWN:
                self.cursor = 0 if self.cursor == last else self.cursor + 1
            elif buttons & Button.UP:
                self.cursor = last if self.cursor == 0 else self.cursor - 1
            elif buttons & self.CHOOSE:
                return
            self.place_cursor()
            yield from self.wait(MENU_INPUT_INTERVAL)


class PlayerCountScene(MenuScene):
    """How many humans play (1-4). Then every human must press A or B within
    15 seconds (to show that their controller works), else the game goes back
    to the title screen."""

    ITEMS = ("1 PLAYER", "2 PLAYERS", "3 PLAYERS", "4 PLAYERS")

    def __init__(self, app, state: SetupState):
        super().__init__(app, state)
        # (a mod's bigger colony: up to one human a seat, the items closer together)
        state.seats = modding.colony_players()
        chosen = modding.planet_map()
        state.planet_map = None if chosen is maps.ORIGINAL else chosen      # (None: the original)
        if state.seats > len(self.ITEMS):
            self.ITEMS = tuple(f"{n} PLAYER{'S' if n > 1 else ''}" for n in range(1, state.seats + 1))
            self.item_rows, self.cursor_spacing = 2, MENU_ITEM_SPACING // 2
        # (a mod's 0 PLAYERS, watching the computers: the only choice)
        self.first_human_item = 1
        if modding.zero_players() is not None:
            self.ITEMS = ("0 PLAYERS",)
            self.first_human_item = 0
            self.item_rows, self.cursor_spacing = 4, MENU_ITEM_SPACING

    def script(self):
        # The title blanked the screen on the frame of the button press.
        yield from self.stay_blank(LOAD_MENU_FRAMES - 1, last_frame=self.place_cursor)
        self.show_menu_screen(MENU_PALETTE)
        self.draw_items()
        yield from self.choose(first_look_in=MENU_INPUT_INTERVAL - 1)
        self.state.humans = self.cursor + self.first_human_item
        yield
        if self.state.humans:
            self.screen.text(4, 23, "PRESS ALL PLAYER BUTTONS")
            everyone = yield from self.wait_for_all_players()
        else:
            everyone = True                  # (no controller to try)
        if everyone:
            self.blank()                     # one blank frame while the menu is wiped
            self.wipe_only = True            # (the original's frame counter keeps counting)
            self.cursor = 0
            self.place_cursor()
            self.app.switch_to(DifficultyScene(self.app, self.state))
        else:
            self.blank()
            from .title import TitleScene
            self.app.switch_to(TitleScene(self.app, self.state, blank_frames=LOAD_TITLE_FRAMES - 1))

    def wait_for_all_players(self) -> Iterator[None]:
        """True once every human has pressed A or B (on that frame's update);
        False after 15 seconds."""
        pressed = [False] * self.state.humans
        self.select_pauses = True        # read through the original's pausing input routine
        for frame in range(1, PRESS_ALL_SECONDS * 60 + 1):
            if frame == PRESS_ALL_SECONDS * 60:
                return False
            for p in range(self.state.humans):
                if self.controller.look(p) & A_OR_B:
                    pressed[p] = True
            if all(pressed):
                self.select_pauses = False
                return True
            yield
        self.select_pauses = False
        return False


class DifficultyScene(MenuScene):
    ITEMS = ("BEGINNER", "STANDARD", "TOURNAMENT")
    CHOICES = (Difficulty.BEGINNER, Difficulty.STANDARD, Difficulty.TOURNAMENT)

    def script(self):
        # First frame: the player menu is wiped and the difficulties written.
        self.screen.full_screen("screen_blank_menu")
        self.draw_items()
        self.screen.visible = True
        yield from self.choose(first_look_in=MENU_INPUT_INTERVAL - 1)
        self.state.difficulty = self.CHOICES[self.cursor]
        self.state.colors = [None] * self.state.seats
        self.state.species = [None] * self.state.seats
        self.blank()
        if self.state.humans == 0:          # (a mod's 0 PLAYERS: no colour or species to pick)
            yield from self.stay_blank(LOAD_COLOR_SCREEN_FRAMES)
            start_first_round(self.app, self.state)
            return
        self.app.switch_to(ColorPickScene(self.app, self.state, blank_frames=LOAD_COLOR_SCREEN_FRAMES - 1))


# ---------------------------------------------------------------- colour and species
class ColorPickScene(SetupScene):
    """A square in a free colour, changing to the next free colour every
    second (the first time after 1.5 s). The first human without a colour who
    presses A or B takes it, then picks a species."""

    def __init__(self, app, state: SetupState, blank_frames: int = LOAD_COLOR_SCREEN_FRAMES):
        super().__init__(app, state)
        self.blank_frames = blank_frames
        self.color: PlayerColor | None = None

    def next_free_color(self) -> None:
        free = self.state.free_colors()
        later = [c for c in free if self.color is None or c > self.color]
        self.color = (later or free)[0]
        self.objects["square"] = ObjectSprite("gfx_title_cursor", 0, *COLOR_SQUARE_XY,
                                              player_sprite_palette(int(self.color)))

    def script(self):
        yield from self.stay_blank(self.blank_frames, last_frame=self.next_free_color)
        self.show_menu_screen(COLOR_SCREEN_PALETTE)
        for color in PlayerColor:            # (a mod's players 5-8: the extra sprite palettes)
            if ORIGINAL_PLAYERS <= color < self.state.seats:
                self.screen.set_palette(player_sprite_palette(color), player_square_colors(color))
        self.screen.text(7, 18, "PRESS YOUR BUTTON")
        self.screen.text(11, 20, "TO SELECT")
        timer = FIRST_COLOR_CHANGE
        self.select_pauses = True        # read through the original's pausing input routine
        while True:
            timer -= 1
            player = self.player_who_pressed()
            if player is not None and self.state.colors[player] is None:
                break
            if player is None and timer <= 0:
                self.next_free_color()
                timer = COLOR_CHANGE_INTERVAL
            yield
        self.state.colors[player] = self.color
        self.select_pauses = False
        self.blank()
        self.app.switch_to(species_pick_scene(self.app, self.state, player))

    def player_who_pressed(self) -> int | None:
        """The human who pressed A or B now. If several touch their controllers
        at once, the original takes the first one touching anything, starting
        its search at a player that depends on the clock."""
        seen = [self.controller.look(p) for p in range(self.state.humans)]
        if not any(b & A_OR_B for b in seen):
            return None
        if self.state.humans == 1:
            return 0
        start = self.state.clock & 3
        order = [(start + i) % 4 for i in range(4)]
        order += list(range(4, self.state.humans))      # (a mod's humans 5-8 after them)
        order = [p if p < self.state.humans else 0 for p in order]
        return next((p for p in order if seen[p]), None)


class SpeciesPickScene(SetupScene):
    """The species screen, as the original's: one human chooses a species
    with the joystick and confirms with A or B. (Species added by mods:
    Start points at them, the first standing right of the grid. A mod may
    replace the whole screen: ``species_pick_scene``.)

    The eight species stand in grey around the centre; the one the joystick
    points at leaves its place and stands in the centre in the player's
    colour, its name and description below. (Each time, the original turns
    the picture off for two frames while it writes the description.) It
    stands still for 3/4 s, then walks facing each way in turn for about a
    second each, then stands again. While it walks the original looks at the
    joystick only between poses, every 4 frames."""

    def __init__(self, app, state: SetupState, player: int):
        super().__init__(app, state)
        self.player = player
        self.color = state.colors[player]
        self.species = None                 # a Species (or a mod's species) once shown
        self.icons_up = False

    def script(self):
        # The colour screen blanked on the frame of the press; 3 more blank
        # frames, then the original looks at the joystick and brings the
        # screen up (with the species pointed at, if any).
        yield from self.stay_blank(LOAD_SPECIES_SCREEN_FRAMES - 3, last_frame=self.icons_appear)
        buttons = self.look()
        yield from self.bring_up(pointed_species(buttons, self.species))
        self.select_pauses = True        # its loops read through the pausing input routine
        yield from self.choose_species()
        self.select_pauses = False
        yield from self.announce()
        self.finish()

    # --- the screen
    def bring_up(self, species: Species | None) -> Iterator[None]:
        """Blank for this frame and the next, then the screen with ``species``
        in the centre. Returns during the frame the screen is visible.

        The original writes the description with the picture off and gives
        the centre figure its pose then, when art can be copied freely; the
        writing then leaves no room to copy art for the icons until the
        screen is back."""
        self.species = species
        self.screen.visible = False
        art = self.state.art
        art.picture_on = False
        if species is not None:
            self.stand_still()
        art.picture_on = True
        art.copied_this_frame = SpriteArtMemory.PER_FRAME
        self.place_icons()
        yield
        self.busy = True                     # (the clock misses this frame)
        art.copied_this_frame = SpriteArtMemory.PER_FRAME
        self.place_icons()
        yield
        self.busy = False
        self.show_screen()

    def icons_appear(self) -> None:
        """The icons first ask for their art on the last loading frame, when
        there is room to copy one group."""
        self.icons_up = True
        self.state.art.start_frame(picture_on=True)
        self.state.art.copied_this_frame = SpriteArtMemory.PER_FRAME - 1
        self.place_icons()

    def show_screen(self) -> None:
        self.show_menu_screen(COLOR_PALETTES[self.color])
        if self.species is None:
            self.screen.text(8, 16, "PICK YOUR SPECIES")
            self.screen.text(6, 18, "USE YOUR JOYSTICK TO")
            self.screen.text(7, 19, "MOVE YOUR COLOR TO")
            self.screen.text(6, 20, "THE SPECIES YOU MOST")
            self.screen.text(12, 21, "RESEMBLE.")
        else:
            self.screen.text(species_name_column(self.species), 17, self.species.name)
            for i, line in enumerate(description_lines(self.species)):
                self.screen.text(0, 18 + i, line)
        if modding.extra_species():
            self.screen.text(*MOD_SPECIES_HINT)
        self.screen.text(8, 26, "PRESS YOUR BUTTON")
        self.screen.text(12, 27, "TO SELECT")

    def end_frame(self) -> Iterator[None]:
        """Finish this frame: each icon not pointed at asks for its art again
        (the original's icons do this every frame), so icons appear as their
        art arrives."""
        self.place_icons()
        yield

    def wait_frames(self, frames: int) -> Iterator[None]:
        for _ in range(frames):
            yield from self.end_frame()

    def place_icons(self) -> None:
        """The grey icons. The one pointed at turns yellow and stops asking
        for art: if it had none yet, it stays unseen until the player points
        elsewhere."""
        if not self.icons_up:
            return
        icons = [(s, SPECIES_ICON_XY[s]) for s in ICON_DRAW_ORDER]
        added = modding.extra_species()
        if added:              # a mod's species: the one Start points at next
            start = pointed_species(int(MOD_SPECIES_BUTTON), self.species)
            for other in added:
                if other is not start:
                    self.objects.pop(f"icon_{other.name}", None)
            icons.append((start, MOD_SPECIES_ICON_XY))
        for slot, (s, xy) in enumerate(icons, start=1):
            key = f"icon_{s.name}"
            if s is self.species:
                if key in self.objects:
                    self.objects[key].palette = 1
            else:
                self.place_species(key, s, 0, 0, *xy, palette=0, slot=slot)

    def stand_still(self) -> None:
        self.place_species("center", self.species, 0, 0, *SPECIES_CENTER_XY, palette=3)

    # --- choosing
    def look(self) -> int:
        """This player's buttons. The original reads every human's controller
        here, not only the choosing player's."""
        return self.pads.poll(range(self.state.humans))[self.player]

    def choose_species(self) -> Iterator[None]:
        """Returns on the frame A or B takes the shown species."""
        while True:
            if self.species is not None:              # just shown: still, then walking
                yield from self.wait_frames(SPECIES_STILL_FRAMES - 1)
                pointed, take = yield from self.walking_demo()
                if take:
                    return
                if pointed is not None:
                    yield from self.bring_up(pointed)
                    continue
            while True:                               # looking every frame
                yield from self.end_frame()
                buttons = self.look()
                if buttons & A_OR_B and self.species is not None:
                    return
                pointed = pointed_species(buttons, self.species)
                if pointed is not None:
                    yield from self.bring_up(pointed)
                    break

    def walking_demo(self) -> Iterator[None]:
        """Returns (species now pointed at or None, whether A/B was pressed)."""
        for facing in range(4):
            for _ in range(WALK_STEPS_PER_DIRECTION):
                buttons = self.look()
                if buttons & A_OR_B:
                    return None, True
                pointed = pointed_species(buttons, self.species)
                if pointed is not None:
                    return pointed, False
                self.place_species("center", self.species, facing, self.walking_pose(),
                                   *SPECIES_CENTER_XY, palette=3)
                yield from self.wait_frames(WALK_STEP_FRAMES)
        buttons = self.look()
        if buttons & A_OR_B:
            return None, True
        self.stand_still()
        return pointed_species(buttons, self.species), False

    def announce(self) -> Iterator[None]:
        """The game says "<colour> <species>". The original does nothing else
        while it speaks: the picture freezes."""
        words = ("speech_00_title_intro",
                 f"speech_color_{self.color.name.lower()}" if self.color in PlayerColor.original() else "",
                 f"speech_species_{self.species.name.lower()}")
        added = modding.mod_species(self.species)
        if added is not None:               # (its own recording, if it has one)
            words = words[:2] + ((added.speech,) if added.speech else ())
        # The original plays each word in a busy loop from a task: its frame
        # counter (the clock) stands still while the word plays and runs on
        # through the pause after it. (Its lost tick sometimes comes one
        # frame late, after the pause's first frame, depending on where in
        # the frame the word ends; here it is always the word's last frame.)
        words = tuple(word for word in words if word)     # (no recording for colours 5-8)
        for k, word in enumerate(words):
            if self.audio is not None:
                self.audio.play_speech(word)
            self.busy = True
            yield from self.wait(speech_frames(word))
            self.busy = False
            yield from self.wait(PAUSE_AFTER_SPEECH)
        self.state.species[self.player] = self.species

    def finish(self) -> None:
        if self.state.humans_chosen() < self.state.humans:
            self.app.switch_to(ColorPickScene(self.app, self.state))
            return
        start_first_round(self.app, self.state)


# (the name of this screen before the species pager became a mod)
ClassicSpeciesPickScene = SpeciesPickScene


def species_pick_scene(app, state: SetupState, player: int) -> SpeciesPickScene:
    """The species screen: the original's grid, unless a mod replaces it
    (the species pager does)."""
    return modding.scene("species_pick", SpeciesPickScene)(app, state, player)


# ---------------------------------------------------------------- the hand-over
def assign_computer_players(state: SetupState) -> None:
    """Players after the humans are computer players: Mechtrons in the free
    colours, in colour order."""
    for p in range(state.humans, state.seats):
        state.colors[p] = state.free_colors()[0]
        state.species[p] = COMPUTER_SPECIES


def create_colony(state: SetupState) -> Colony:
    """The Colony for the chosen players and difficulty, with the random
    generator the title has been drawing from. The rules (world_calls.new_game,
    called by the round flow) then set up the planet, money and store."""
    assign_computer_players(state)
    players = [Player(color=state.colors[p], species=state.species[p], is_computer=p >= state.humans)
               for p in range(state.seats)]
    last_round = 6 if state.difficulty is Difficulty.BEGINNER else 12
    if state.planet_map is None:
        return Colony(difficulty=state.difficulty, players=players, last_round=last_round, rng=state.rng)
    return Colony(difficulty=state.difficulty, players=players, last_round=last_round, rng=state.rng,
                  shape=state.planet_map.shape, planet_map=state.planet_map)


def start_first_round(app, state: SetupState) -> None:
    from .opponents import opponent_screen   # (a mods' screen: never with no mods)
    chooser = opponent_screen(app, state)
    if chooser is not None:                  # it starts the game itself
        app.switch_to(chooser)
        return
    app.colony = create_colony(state)
    try:
        from .rounds import start_game
    except ImportError:
        app.switch_to(GameStartsPlaceholder(app))
        return
    start_game(app)


class GameStartsPlaceholder(Scene):
    """Shown until scenes/rounds.py exists."""

    def enter(self) -> None:
        self.screen.clear()
        self.screen.visible = True
        self.screen.text(8, 14, "THE GAME STARTS")
