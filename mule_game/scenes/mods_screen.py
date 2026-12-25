"""The mods screen (not in the original game): in windowed play, after the
title, the player picks NORMAL PLAY or MODS (scenes/start_choice.py); MODS
opens this screen with the mods found in the repository's mods/ folder.

Two pages:

* the list: every mod with ON or OFF and, for the one the arrow points at,
  its description. Up/Down move the arrow (the list scrolls; "..." shows
  there is more above or below), A turns the mod on or off, Right opens the
  mod's page, B goes back to the NORMAL PLAY / MODS choice (without a way
  back, B turns the mod on or off too).
* a mod's page: the mod ON/OFF, then each of its settings
  (``modding.Setting``) with its value and, for the one pointed at, a line
  of help. Up/Down move, Left/Right (or A) change the value, B (or A on
  BACK) goes back to the list. A map setting (``type = "map"``: big_colony's
  MAP) shows a small chart of the map pointed at under the settings, and A
  on it opens
* the map page: the map's picture (scenes/map_preview.py, the generated
  maps as one game makes them), its name, size and description; Left/Right
  go through the maps, A or B goes back to the mod's page.

Start (or A on "PLAY") goes on (to the player menu) with the mods and
settings chosen. The choice is remembered for the next start
(``modding.SETTINGS_FILE``). With every mod off the game is the original.
"""
from __future__ import annotations

import textwrap
from typing import Callable

from .. import modding
from ..engine.input import Button
from ..engine.scene import Scene

# layout (columns and rows of 8x8 tiles)
HEADER = (8, 2, "CHOOSE YOUR MODS")
SUBHEADER = (3, 4, "ALL OFF: THE ORIGINAL GAME")
FIRST_ROW, ROW_STEP = 7, 2
VISIBLE_ITEMS = 6                     # list rows 7-17; more scroll
TITLE_COLUMN, STATUS_COLUMN = 6, 24
TITLE_WIDTH = STATUS_COLUMN - TITLE_COLUMN - 1
DESCRIPTION_ROW, DESCRIPTION_LINES = 20, 3
VERSION_ROW = 24
DESCRIPTION_COLUMN, DESCRIPTION_WIDTH = 3, 26
LIST_HELP = ((3, 26, "A: ON/OFF  RIGHT: SETTINGS"), (10, 28, "START: PLAY"))
LIST_HELP_WITH_BACK = ((3, 26, "A: ON/OFF  RIGHT: SETTINGS"), (6, 28, "B: BACK  START: PLAY"))
MORE = "..."                          # above / below a list that goes on
PLAY = "PLAY"

# a mod's page
PAGE_TITLE_ROW = 2
PAGE_DESCRIPTION_ROW = 4
PAGE_FIRST_ROW = 9
PAGE_VISIBLE_ITEMS = 6                # rows 9-19
LABEL_COLUMN, VALUE_COLUMN = 6, 21
LABEL_WIDTH = VALUE_COLUMN - LABEL_COLUMN - 1
VALUE_WIDTH = 32 - VALUE_COLUMN - 2
SETTING_HELP_ROW, SETTING_HELP_LINES = 22, 2
PAGE_HELP = ((3, 26, "LEFT/RIGHT: CHANGE  B: BACK"), (10, 28, "START: PLAY"))
MOD_ITEM, BACK = "MOD", "BACK"
MAP_HELP = "A: SEE THE MAP"
# the chart under a map setting (rows CHART_TOP-CHART_BOTTOM, if the page leaves them free)
CHART_TOP, CHART_BOTTOM, CHART_MAX_CELL = 17, 21, 6

# the map page
MAP_HEADER = (8, 2, "CHOOSE THE PLANET")
MAP_NAME_ROW, MAP_SIZE_ROW = 4, 5
MAP_TOP, MAP_BOTTOM = 7, 24            # the picture, centred in these rows (HUGE: 2 pixels more)
MAP_DESCRIPTION_ROW = 25               # two lines
MAP_PAGE_HELP = (4, 28, "LEFT/RIGHT: MAP  A/B: BACK")
MAP_FACTOR = 2                         # the picture half the round screens' size

# the opponent page (a setting with detail = "opponents": who plays the computers)
OPPONENT_HELP = "A: SEE EACH OPPONENT"
OPPONENT_HEADER = (7, 2, "COMPUTER OPPONENTS")
OPPONENT_NAME_ROW = 4
OPPONENT_COLUMN, OPPONENT_STARS_ROW, OPPONENT_SPECIES_ROW = 10, 8, 10
OPPONENT_FIGURE_X, OPPONENT_FIGURE_ROW = 4 * 8, 11
OPPONENT_DESCRIPTION_ROW, OPPONENT_LINES = 12, 10
OPPONENT_COUNT_ROW = 6
OPPONENT_NOTE_ROW = 24
OPPONENT_NOTE = ("EVERY COMPUTER STARTS AS THIS;", "PICK EACH ONE BEFORE THE GAME.")
OPPONENT_PAGE_HELP = (3, 28, "LEFT/RIGHT: CHANGE  A/B: BACK")
MAX_STARS = 5

ARROW = ("gfx_title_screen", 0)       # the menus' arrow cursor
ARROW_X = TITLE_COLUMN * 8 - 20
PAGE_ARROW_X = LABEL_COLUMN * 8 - 20
REPEAT_DELAY, REPEAT_INTERVAL = 20, 6  # holding a direction repeats after this, then this often

# Palettes (NES colours): white text, ON in green, OFF and the notes in
# grey, the header in yellow, on the menus' dark blue.
BACKDROP = 0x01
PALETTES = {0: [BACKDROP, 0x30, 0x30, 0x30], 1: [BACKDROP, 0x2A, 0x2A, 0x2A],
            2: [BACKDROP, 0x10, 0x10, 0x10], 3: [BACKDROP, 0x28, 0x28, 0x28]}
WHITE, GREEN, GREY, YELLOW = 0, 1, 2, 3


class ModsScene(Scene):
    """Choose the mods and their settings, then ``then()`` (the player menu)
    takes over; ``back()``, if given, is where B on the list goes.
    ``restart_clock``: the game starts after this screen as if just switched
    on (for a mods screen shown before the title)."""

    def __init__(self, app, then: Callable[[], Scene], mods: list[modding.ModInfo] | None = None,
                 chosen: list[str] | None = None, settings_path: str | None = modding.SETTINGS_FILE,
                 settings: dict[str, dict] | None = None, back: Callable[[], Scene] | None = None,
                 restart_clock: bool = True):
        super().__init__(app)
        self.then = then
        self.back = back
        self.restart_clock = restart_clock
        found = modding.discover() if mods is None else list(mods)
        self.mods = [m for m in found if not m.hidden]        # (hidden: tools and tests only)
        if chosen is None:
            chosen = modding.load_choice(settings_path) if settings_path else []
        if settings is None:
            settings = modding.load_settings(settings_path) if settings_path else {}
        # a remembered hidden mod turns on the one that took over its features
        chosen = list(chosen) + [m.replaced_by for m in found if m.hidden and m.id in chosen and m.replaced_by]
        self.on = {m.id: m.id in chosen for m in self.mods}
        # every mod's settings, on or off (kept for when it is turned on again);
        # hidden settings at their defaults (not seen here, so not kept)
        self.values = {m.id: m.settings_with(shown_settings(m, settings.get(m.id)))
                       for m in self.mods if m.settings}
        self.settings_path = settings_path
        self.cursor = 0
        self.top = 0                      # first list item shown (scrolling)
        self.page: modding.ModInfo | None = None   # the mod whose page is shown
        self.page_cursor = 0
        self.page_top = 0
        # the setting whose detail page is shown: a map setting's map page, an
        # opponent setting's opponent page
        self.detail_item: modding.Setting | None = None
        self.held_frames: dict[Button, int] = {}
        self.done = False

    @property
    def items(self) -> int:
        return len(self.mods) + 1         # the mods, then PLAY

    def chosen(self) -> list[str]:
        return [m.id for m in self.mods if self.on[m.id]]

    def chosen_settings(self) -> dict[str, dict]:
        """The settings of the mods that are on."""
        return {mod_id: dict(v) for mod_id, v in self.values.items() if self.on[mod_id]}

    # --- the screen
    def enter(self) -> None:
        s = self.screen
        s.load_background_tiles("bg_font_and_summary")
        s.load_sprite_tiles("sprites_characters")
        s.full_screen("screen_blank_menu")
        s.set_palettes("menu")            # (the arrow's sprite colours)
        for k, colors in PALETTES.items():
            s.set_palette(k, colors)
        s.scroll(0, 0)
        s.visible = True
        self.show()

    def show(self) -> None:
        """Write the page shown now."""
        self.screen.fill(0, 0, 32, 30, 0)
        if self.page is None:
            self.show_list()
        elif self.detail_item is not None and is_map(self.detail_item):
            self.show_map_page()
        elif self.detail_item is not None:
            self.show_opponent_page()
        else:
            self.show_page()

    def show_list(self) -> None:
        """The list of mods and the description of the one pointed at."""
        s = self.screen
        s.text(*HEADER, palette=YELLOW)
        s.text(*SUBHEADER, palette=GREY)
        for col, row, text in (LIST_HELP if self.back is None else LIST_HELP_WITH_BACK):
            s.text(col, row, text, palette=GREY)
        self.top = scrolled(self.cursor, self.top, VISIBLE_ITEMS)
        for k in range(self.top, min(self.items, self.top + VISIBLE_ITEMS)):
            row = FIRST_ROW + ROW_STEP * (k - self.top)
            if k == len(self.mods):
                s.text(TITLE_COLUMN, row, PLAY, palette=YELLOW)
                continue
            mod = self.mods[k]
            s.text(TITLE_COLUMN, row, mod.title.upper()[:TITLE_WIDTH], palette=WHITE)
            s.text(STATUS_COLUMN, row, "ON " if self.on[mod.id] else "OFF",
                   palette=GREEN if self.on[mod.id] else GREY)
        self.show_more(self.top, self.items, VISIBLE_ITEMS, FIRST_ROW, TITLE_COLUMN)
        if not self.mods:
            text = "NO MODS FOUND IN THE MODS FOLDER."
        elif self.cursor < len(self.mods):
            mod = self.mods[self.cursor]
            text = mod.description
            s.text(DESCRIPTION_COLUMN, VERSION_ROW, f"VERSION {mod.version}"[:DESCRIPTION_WIDTH], palette=GREY)
        else:
            on = len(self.chosen())
            text = f"PLAY WITH {on} MOD{'S' if on != 1 else ''} ON." if on else "PLAY THE ORIGINAL GAME."
        for i, line in enumerate(wrap(text)[:DESCRIPTION_LINES]):
            s.text(DESCRIPTION_COLUMN, DESCRIPTION_ROW + i, line, palette=WHITE)

    def page_items(self) -> list:
        """The rows of the mod's page: the mod on/off, its settings, BACK."""
        return [MOD_ITEM, *(s for s in self.page.settings if not s.hidden), BACK]

    def show_page(self) -> None:
        """A mod's page: on/off and its settings."""
        s, mod = self.screen, self.page
        title = mod.title.upper()[:28]
        s.text((32 - len(title)) // 2, PAGE_TITLE_ROW, title, palette=YELLOW)
        for i, line in enumerate(wrap(mod.description)[:DESCRIPTION_LINES]):
            s.text(DESCRIPTION_COLUMN, PAGE_DESCRIPTION_ROW + i, line, palette=WHITE)
        for col, row, text in PAGE_HELP:
            s.text(col, row, text, palette=GREY)
        on = self.on[mod.id]
        items = self.page_items()
        self.page_top = scrolled(self.page_cursor, self.page_top, PAGE_VISIBLE_ITEMS)
        for k in range(self.page_top, min(len(items), self.page_top + PAGE_VISIBLE_ITEMS)):
            row = PAGE_FIRST_ROW + ROW_STEP * (k - self.page_top)
            item = items[k]
            if item == BACK:
                s.text(LABEL_COLUMN, row, BACK, palette=YELLOW)
            elif item == MOD_ITEM:
                s.text(LABEL_COLUMN, row, MOD_ITEM, palette=WHITE)
                s.text(VALUE_COLUMN, row, "ON" if on else "OFF", palette=GREEN if on else GREY)
            else:
                s.text(LABEL_COLUMN, row, safe(item.label)[:LABEL_WIDTH], palette=WHITE)
                value = safe(item.show(self.values[mod.id][item.key]))[:VALUE_WIDTH]
                s.text(VALUE_COLUMN, row, value, palette=GREEN if on else GREY)
        self.show_more(self.page_top, len(items), PAGE_VISIBLE_ITEMS, PAGE_FIRST_ROW, LABEL_COLUMN)
        item = items[self.page_cursor]
        if item == MOD_ITEM:
            text = "PLAY WITH THIS MOD OR WITHOUT IT."
        elif item == BACK:
            text = "BACK TO THE LIST OF MODS."
        else:
            text = item.help or item.label
        lines = wrap(text)[:SETTING_HELP_LINES]
        if is_map(item):
            lines = lines[:SETTING_HELP_LINES - 1] + [MAP_HELP]
        elif has_detail(item):
            lines = lines[:SETTING_HELP_LINES - 1] + [OPPONENT_HELP]
        for i, line in enumerate(lines):
            s.text(DESCRIPTION_COLUMN, SETTING_HELP_ROW + i, line, palette=GREY)

    def map_pointed(self):
        """The map of the map setting pointed at (or shown), or None."""
        from ..world import maps
        item = self.detail_item
        if item is None and self.page is not None:
            items = self.page_items()
            item = items[self.page_cursor] if self.page_cursor < len(items) else None
        if not is_map(item):
            return None
        return maps.presets().get(self.values[self.page.id][item.key])

    def chart_room(self) -> bool:
        """Whether the page leaves the chart's rows free."""
        items = self.page_items()
        shown = min(len(items), PAGE_VISIBLE_ITEMS)
        return len(items) <= PAGE_VISIBLE_ITEMS and PAGE_FIRST_ROW + ROW_STEP * (shown - 1) < CHART_TOP - 1

    def show_map_page(self) -> None:
        """The map page: the map's name, size, picture and description."""
        s = self.screen
        s.text(*MAP_HEADER, palette=YELLOW)
        planet = self.map_pointed()
        if planet is not None:
            name = f"< {safe(planet.name)[:24]} >"
            s.text((32 - len(name)) // 2, MAP_NAME_ROW, name, palette=WHITE)
            size = safe(planet.size_text)
            s.text((32 - len(size)) // 2, MAP_SIZE_ROW, size, palette=WHITE)
            for i, line in enumerate(wrap(planet.description, 28)[:2]):
                s.text((32 - len(line)) // 2, MAP_DESCRIPTION_ROW + i, line, palette=WHITE)
        s.text(*MAP_PAGE_HELP, palette=GREY)

    def opponents(self) -> list[modding.Opponent]:
        """The opponents the shown mod describes (its ``catalogue()``)."""
        cache = self.__dict__.setdefault("_catalogues", {})
        if self.page.id not in cache:
            cache[self.page.id] = {o.id: o for o in modding.catalogue(self.page)}
        return cache[self.page.id]

    def opponent_pointed(self) -> modding.Opponent | None:
        item = self.detail_item
        if item is None:
            return None
        return self.opponents().get(self.values[self.page.id][item.key])

    def show_opponent_page(self) -> None:
        """The opponent page: the opponent the setting names - its name, strength
        (stars) or note, species and what it does; Left/Right go through them."""
        s = self.screen
        s.text(*OPPONENT_HEADER, palette=YELLOW)
        o = self.opponent_pointed()
        value = self.values[self.page.id][self.detail_item.key]
        options = list(self.detail_item.options)
        if o is None:
            text = f"< {safe(str(value))[:24]} >"
            s.text((32 - len(text)) // 2, OPPONENT_NAME_ROW, text, palette=WHITE)
        else:
            text = f"< {safe(o.name)[:24]} >"
            s.text((32 - len(text)) // 2, OPPONENT_NAME_ROW, text, palette=WHITE)
            if o.note:
                s.text(OPPONENT_COLUMN, OPPONENT_STARS_ROW, safe(o.note)[:32 - OPPONENT_COLUMN], palette=GREY)
            elif o.stars:
                for i in range(MAX_STARS):    # (each star in its own 2x2 colour area)
                    s.text(OPPONENT_COLUMN + 2 * i, OPPONENT_STARS_ROW, "*",
                           palette=YELLOW if i < o.stars else GREY)
            species = "?" if o.species == "?" else opponent_species(o).name
            s.text(OPPONENT_COLUMN, OPPONENT_SPECIES_ROW, f"SPECIES: {species}", palette=GREY)
            for i, line in enumerate(wrap(o.description, 28)[:OPPONENT_LINES]):
                s.text(2, OPPONENT_DESCRIPTION_ROW + i, line, palette=WHITE)
        if value in options:
            count = f"{options.index(value) + 1} OF {len(options)}"
            s.text((32 - len(count)) // 2, OPPONENT_COUNT_ROW, count, palette=GREY)
        for i, line in enumerate(OPPONENT_NOTE):
            s.text((32 - len(line)) // 2, OPPONENT_NOTE_ROW + i, line, palette=GREY)
        s.text(*OPPONENT_PAGE_HELP, palette=GREY)

    def show_more(self, top: int, count: int, visible: int, first_row: int, column: int) -> None:
        """"..." just above / below a list that goes on above / below."""
        if top > 0:
            self.screen.text(column, first_row - 2, MORE, palette=GREY)
        if top + visible < count:
            self.screen.text(column, first_row + ROW_STEP * visible - 1, MORE, palette=GREY)

    def draw(self) -> None:
        s = self.screen
        s.clear_sprites()
        if self.page is not None:
            self.draw_map_preview()
            if self.detail_item is not None:
                self.draw_opponent()
                return
        if self.page is None:
            y = 8 * (FIRST_ROW + ROW_STEP * (self.cursor - self.top)) + 8
            s.metasprite(*ARROW, ARROW_X, y)
        else:
            y = 8 * (PAGE_FIRST_ROW + ROW_STEP * (self.page_cursor - self.page_top)) + 8
            s.metasprite(*ARROW, PAGE_ARROW_X, y)

    def draw_opponent(self) -> None:
        """The opponent page's species, standing beside its name and stars."""
        o = self.opponent_pointed() if not is_map(self.detail_item) else None
        if o is None or o.species == "?":
            return
        from .setup import character_frame
        step = (self.app.frame >> 3) & 7 if (self.app.frame >> 6) & 1 else 0
        name, frame, mirrored = character_frame(int(opponent_species(o)), 0, step)
        self.screen.metasprite(name, frame, OPPONENT_FIGURE_X, 8 * OPPONENT_FIGURE_ROW - 1, 0, flip_x=mirrored)

    def draw_map_preview(self) -> None:
        """The map page's picture, or the chart under a map setting."""
        from .map_preview import preview_image
        planet = self.map_pointed()
        if planet is None:
            return
        if self.detail_item is not None:
            name, w, h = preview_image(planet, "picture", MAP_FACTOR)
            top, bottom = MAP_TOP * 8, MAP_BOTTOM * 8 + 7
        elif self.chart_room():
            top, bottom = CHART_TOP * 8, CHART_BOTTOM * 8 + 7
            shape = planet.shape
            cell = max(2, min(CHART_MAX_CELL, (bottom - top - 2) // shape.rows, 200 // shape.columns))
            name, w, h = preview_image(planet, "chart", cell)
        else:
            return
        y = bottom - max(0, (bottom - top + 1 - h) // 2)
        self.screen.image(name, 0, (256 - w) // 2, y)

    # --- input
    def update(self) -> None:
        if self.done:
            return
        if self.pads.pressed(0, Button.START):
            self.finish()
        elif self.page is None:
            self.update_list()
        elif self.detail_item is not None:
            self.update_map_page()
        else:
            self.update_page()

    def update_map_page(self) -> None:
        pads = self.pads
        if pads.pressed(0, Button.A) or pads.pressed(0, Button.B):
            self.detail_item = None
            self.show()
            return
        change = self.repeat(Button.RIGHT) - self.repeat(Button.LEFT)
        if change:
            values = self.values[self.page.id]
            values[self.detail_item.key] = self.detail_item.moved(values[self.detail_item.key], change)
            self.show()

    def update_list(self) -> None:
        pads = self.pads
        if pads.pressed(0, Button.A) and self.cursor == len(self.mods):
            self.finish()
            return
        move = self.repeat(Button.DOWN) - self.repeat(Button.UP)
        if move:
            self.cursor = (self.cursor + move) % self.items
            self.show()
        elif self.back is not None and pads.pressed(0, Button.B):
            self.leave_for(self.back())
        elif self.cursor < len(self.mods):
            mod = self.mods[self.cursor]
            if pads.pressed(0, Button.A) or pads.pressed(0, Button.B):
                self.on[mod.id] = not self.on[mod.id]
                self.show()
            elif pads.pressed(0, Button.RIGHT):
                self.page, self.page_cursor, self.page_top = mod, 0, 0
                self.show()

    def update_page(self) -> None:
        pads = self.pads
        items = self.page_items()
        item = items[self.page_cursor]
        if pads.pressed(0, Button.B) or (pads.pressed(0, Button.A) and item == BACK):
            self.page = None
            self.show()
            return
        move = self.repeat(Button.DOWN) - self.repeat(Button.UP)
        if move:
            self.page_cursor = (self.page_cursor + move) % len(items)
            self.show()
            return
        change = self.repeat(Button.RIGHT) - self.repeat(Button.LEFT)
        if not change and pads.pressed(0, Button.A):
            if has_detail(item):
                self.detail_item = item
                self.show()
                return
            change = 1
        if not change or item == BACK:
            return
        if item == MOD_ITEM:
            self.on[self.page.id] = not self.on[self.page.id]
        else:
            values = self.values[self.page.id]
            values[item.key] = item.moved(values[item.key], change)
        self.show()

    def repeat(self, button: Button) -> int:
        """1 when ``button`` is newly pressed, or held long enough to repeat."""
        pads = self.pads
        if pads.pressed(0, button):
            self.held_frames[button] = 0
            return 1
        if pads.held(0, button):
            held = self.held_frames[button] = self.held_frames.get(button, 0) + 1
            late = held - REPEAT_DELAY
            return 1 if late >= 0 and late % REPEAT_INTERVAL == 0 else 0
        return 0

    def finish(self) -> None:
        self.done = True
        chosen = self.chosen()
        if self.settings_path:
            try:
                modding.save_choice(chosen, self.settings_path, self.values)
            except OSError:
                pass                      # (a read-only folder: just not remembered)
        self.app.set_mods(chosen, self.chosen_settings())
        self.leave_for(self.then())

    def leave_for(self, scene: Scene) -> None:
        self.done = True
        self.screen.visible = False
        self.screen.clear_sprites()
        self.app.switch_to(scene)

    def leave(self) -> None:
        # The game proper starts now, as if just switched on: the original's
        # frame counter starts from 0.
        if self.restart_clock:
            self.app.frame = 0
            self.app.ticks = 0


def is_map(item) -> bool:
    """Whether a page item is a map setting."""
    return isinstance(item, modding.Setting) and item.type == "map"


def has_detail(item) -> bool:
    """Whether A on a page item opens a page of its own (a map setting's map
    page, an opponent setting's opponent page)."""
    return is_map(item) or (isinstance(item, modding.Setting) and item.detail == "opponents")


def opponent_species(o: modding.Opponent):
    """The species an opponent plays as (Mechtron unless it says)."""
    from ..world.model import Species
    try:
        return Species[o.species.upper()] if o.species and o.species != "?" else Species.MECHTRON
    except KeyError:
        return Species.MECHTRON


def shown_settings(mod: modding.ModInfo, values: dict | None) -> dict:
    """The remembered values of the mod's settings the screen shows (hidden
    and unknown ones left out: they start at their defaults)."""
    shown = {s.key for s in mod.settings if not s.hidden}
    return {k: v for k, v in (values or {}).items() if k in shown}


def scrolled(cursor: int, top: int, visible: int) -> int:
    """The first item shown so that item ``cursor`` is in sight."""
    if cursor < top:
        return cursor
    if cursor >= top + visible:
        return cursor - visible + 1
    return top


def safe(text: str) -> str:
    """Upper case, only characters the game's font has ('^' is its line break)."""
    return "".join(ch if 0x20 <= ord(ch.upper()) <= 0x5F and ch != "^" else " " for ch in text.upper())


def wrap(text: str, width: int = DESCRIPTION_WIDTH) -> list[str]:
    """Upper-case lines of at most ``width`` characters, only characters the
    game's font has."""
    return textwrap.wrap(safe(text), width)
