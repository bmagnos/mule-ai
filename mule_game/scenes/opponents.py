"""The opponent screen (not in the original game): when a mod offers kinds
of computer opponent (``modding.ModSetup.offer_opponents``: the cunning
computer, the personalities and RANDOM), the player chooses what plays each
computer seat, after the last human has picked a colour and species (the
computer seats are the colours left) and before the first round.

Drawn like the game's own menus (the menu screen, font and arrow): one line
per computer seat, its colour and its opponent; below, the one the arrow
points at: name, strength (stars from the league's measured win rates, see
mods/ai_personalities/opponents.py) or a note, the species it plays as (in
the seat's colour, standing beside them) and, below, what it does (its whole
description, wrapped to the screen: up to DESCRIPTION_LINES lines).

* Up/Down: the seat (then ALL, then PLAY); Left/Right (or A): its opponent,
  going round ORIGINAL, CUNNING, each personality, RANDOM (what the active
  mods offer). ALL sets every seat at once.
* Start, or A on PLAY: the game starts with these opponents.

A mod's bigger colony (big_colony: up to 7 computer seats) lists the seats
a line apart, each with its colour's swatch (players 5-8: the extra sprite
palettes); the pointed opponent shows the same way.

The choice is the colony's (``modding.set_opponents``; the mods' strategies
ask ``modding.opponent_choice``) and is remembered for the next game (the
``[opponents]`` table of ``modding.SETTINGS_FILE``) - unless the mods'
settings for that seat have changed since: then the settings' value is the
starting one. With no such mod on, or no computer seat, there is no screen
and the game starts exactly as in the original (``opponent_screen`` gives
None); headless runs never show it (``App.choose_opponents``).
"""
from __future__ import annotations

import textwrap
from dataclasses import replace

from .. import modding
from ..engine.input import Button
from ..engine.scene import Scene
from ..world.model import Species
from ..engine.screen import player_sprite_palette
from .setup import SetupState, assign_computer_players, character_frame, create_colony, player_square_colors

ORIGINAL = modding.Opponent(modding.ORIGINAL_OPPONENT, "Original",
                            "The original game's computer player.", stars=3, order=0)

# layout (columns and rows of 8x8 tiles)
HEADER = (5, 2, "CHOOSE YOUR OPPONENTS")
WATCH_HEADER = (6, 2, "CHOOSE THE COMPUTERS")   # (a mod's 0 PLAYERS: nobody to oppose)
FIRST_ROW = 5
SWATCH_COLUMN, LABEL_COLUMN, VALUE_COLUMN = 4, 6, 14     # (VALUE_WIDTH: 17, the longest name)
VALUE_WIDTH = 32 - VALUE_COLUMN - 1
ARROW = ("gfx_title_screen", 0)       # the menus' arrow cursor
ARROW_X = SWATCH_COLUMN * 8 - 20
SWATCH_TILE = 67                      # a solid tile (the colour screen's square is 3x3 of them)
ALL, PLAY = "ALL", "PLAY"
# the opponent pointed at, from detail_row (an odd row, two or more below
# PLAY): its name; on the next row its stars (or note) and its species, with
# the species standing beside them; its description from 3 rows below the
# name down to LAST_DESCRIPTION_ROW (at least DESCRIPTION_LINES lines). (Each
# colour covers a 2x2 tile area: the name, the stars and the description each
# keep to their own pair of rows.)
DETAIL_ROW = 15
DETAIL_COLUMN = 8
SPECIES_COLUMN = 21                   # (the stars' row, after the 5 stars or a note)
FIGURE_X = 3 * 8
LAST_DESCRIPTION_ROW, DESCRIPTION_COLUMN, DESCRIPTION_WIDTH = 26, 2, 28
DESCRIPTION_LINES = 7                 # (the fewest: 6-8 computer seats)
HELP = ((1, 28, "LEFT/RIGHT: CHANGE START: PLAY"),)
MAX_STARS = 5
REPEAT_DELAY, REPEAT_INTERVAL = 20, 6

# background palettes: white, green (a seat's choice), grey, yellow (as the mods screen)
BACKDROP = 0x01
PALETTES = {0: [BACKDROP, 0x30, 0x30, 0x30], 1: [BACKDROP, 0x2A, 0x2A, 0x2A],
            2: [BACKDROP, 0x10, 0x10, 0x10], 3: [BACKDROP, 0x28, 0x28, 0x28]}
WHITE, GREEN, GREY, YELLOW = 0, 1, 2, 3


def computer_colours(state: SetupState) -> list[str]:
    """The computer seats' colours, in seat order: those the humans left, as
    ``setup.assign_computer_players`` will give them (asked on a copy)."""
    trial = replace(state, colors=list(state.colors), species=list(state.species))
    assign_computer_players(trial)
    return [trial.colors[p].name.lower() for p in range(trial.humans, len(trial.colors))
            if trial.colors[p] is not None]


def opponent_screen(app, state: SetupState):
    """This screen, or None: no mod offers opponents, no computer seat, or a
    headless run (unless ``app.choose_opponents``)."""
    if not getattr(app, "choose_opponents", not getattr(app, "headless", False)):
        return None
    if not modding.opponent_options() or not computer_colours(state):
        return None
    return OpponentScene(app, state)


class OpponentScene(Scene):
    def __init__(self, app, state: SetupState, settings_path: str | None = None):
        super().__init__(app)
        self.state = state
        self.settings_path = settings_path or getattr(app, "mods_settings_path", modding.SETTINGS_FILE)
        self.options = [ORIGINAL, *modding.opponent_options()]
        self.by_id = {o.id: o for o in self.options}
        self.colours = computer_colours(state)
        self.defaults = {c: modding.default_opponent(c) for c in self.colours}
        remembered = modding.load_opponents(self.defaults, self.settings_path) if self.settings_path else self.defaults
        self.choice = {c: remembered[c] if remembered[c] in self.by_id else
                       (self.defaults[c] if self.defaults[c] in self.by_id else ORIGINAL.id)
                       for c in self.colours}
        self.all_choice: str | None = None    # what ALL was last set to
        self.cursor = 0
        self.step = 2 if len(self.colours) <= 4 else 1
        self.held_frames: dict[Button, int] = {}
        self.done = False

    @property
    def items(self) -> list[str]:
        return [*self.colours, ALL, PLAY]

    def row(self, k: int) -> int:
        if k < len(self.colours):
            return FIRST_ROW + self.step * k
        last = FIRST_ROW + self.step * (len(self.colours) - 1)
        gap = 1 if len(self.colours) > 7 else 2     # (8 computers, 0 PLAYERS: ALL and PLAY closer)
        return last + gap * (k - len(self.colours) + 1)

    @property
    def detail_row(self) -> int:
        """The pointed opponent's name row: an odd row (its own colour
        areas), DETAIL_ROW or two or more rows below PLAY."""
        return max(DETAIL_ROW, (self.row(len(self.items) - 1) + 2) | 1)

    # --- the screen
    def enter(self) -> None:
        s = self.screen
        s.load_background_tiles("bg_font_and_summary")
        s.load_sprite_tiles("sprites_characters")
        s.full_screen("screen_blank_menu")
        s.set_palettes("menu")            # (the arrow; sprite palettes 0-3: the players' colours)
        for k, colors in PALETTES.items():
            s.set_palette(k, colors)
        for colour in self.colours:       # (a mod's players 5-8: the extra sprite palettes)
            number = _colour_number(colour)
            if number >= 12:
                s.set_palette(number, player_square_colors(number - 12 + 4))
        s.scroll(0, 0)
        s.visible = True
        self.show()

    def show(self) -> None:
        s = self.screen
        s.fill(0, 0, 32, 30, 0)
        s.text(*(WATCH_HEADER if self.state.humans == 0 else HEADER), palette=YELLOW)
        for k, item in enumerate(self.items):
            row = self.row(k)
            if item == PLAY:
                s.text(LABEL_COLUMN, row, PLAY, palette=YELLOW)
            elif item == ALL:
                s.text(LABEL_COLUMN, row, ALL, palette=WHITE)
                if self.all_choice is not None:
                    s.text(VALUE_COLUMN, row, self.label(self.all_choice), palette=GREEN)
            else:
                s.text(LABEL_COLUMN, row, item.upper(), palette=WHITE)   # (its colour: draw())
                s.text(VALUE_COLUMN, row, self.label(self.choice[item]), palette=GREEN)
        for col, row, text in HELP:
            s.text(col, row, text, palette=GREY)
        self.show_detail()

    def label(self, opponent_id: str) -> str:
        return safe(self.by_id[opponent_id].name)[:VALUE_WIDTH]

    def pointed(self) -> modding.Opponent | None:
        item = self.items[self.cursor]
        if item == PLAY:
            return None
        if item == ALL:
            return self.by_id.get(self.all_choice) if self.all_choice else None
        return self.by_id[self.choice[item]]

    def show_detail(self) -> None:
        s = self.screen
        o = self.pointed()
        top = self.detail_row
        if o is None:
            n = len(self.colours)
            text = ("SET EVERY COMPUTER AT ONCE." if self.items[self.cursor] == ALL
                    else f"WATCH {n} COMPUTERS PLAY EACH OTHER." if self.state.humans == 0
                    else f"PLAY AGAINST {n} COMPUTER{'S' if n > 1 else ''}.")
            self.show_description(text, top + 1)
            return
        s.text(DETAIL_COLUMN, top, safe(o.name)[:32 - DETAIL_COLUMN], palette=YELLOW)
        if o.note:
            s.text(DETAIL_COLUMN, top + 1, safe(o.note)[:SPECIES_COLUMN - 1 - DETAIL_COLUMN], palette=GREY)
        elif o.stars:
            for i in range(MAX_STARS):    # (each star in its own 2x2 colour area)
                s.text(DETAIL_COLUMN + 2 * i, top + 1, "*", palette=YELLOW if i < o.stars else GREY)
        species = "SPECIES ?" if o.species == "?" else species_of(o).name
        s.text(SPECIES_COLUMN, top + 1, species, palette=GREY)
        self.show_description(o.description, top + 3)

    def show_description(self, text: str, row: int) -> None:
        lines = max(1, LAST_DESCRIPTION_ROW - row + 1)
        for i, line in enumerate(wrap(text)[:lines]):
            self.screen.text(DESCRIPTION_COLUMN, row + i, line, palette=WHITE)

    def draw(self) -> None:
        s = self.screen
        s.clear_sprites()
        s.metasprite(*ARROW, ARROW_X, 8 * self.row(self.cursor) + 8)
        for k, colour in enumerate(self.colours):     # each seat's colour
            s.sprite(SWATCH_COLUMN * 8, 8 * self.row(k), SWATCH_TILE, _colour_number(colour))
        item = self.items[self.cursor]
        o = self.pointed()
        if o is None or o.species == "?":
            return
        palette = _colour_number(item if item in self.colours else self.colours[0])
        # the species stands facing us, stepping in place now and then
        step = (self.app.frame >> 3) & 7 if (self.app.frame >> 6) & 1 else 0
        name, frame, mirrored = character_frame(int(species_of(o)), 0, step)
        feet = self.detail_row + 3
        s.metasprite(name, frame, FIGURE_X, 8 * feet - 1, palette, flip_x=mirrored)

    # --- input
    def update(self) -> None:
        if self.done:
            return
        pads = self.pads
        item = self.items[self.cursor]
        if pads.pressed(0, Button.START) or (item == PLAY and pads.pressed(0, Button.A)):
            self.finish()
            return
        move = self.repeat(Button.DOWN) - self.repeat(Button.UP)
        if move:
            self.cursor = (self.cursor + move) % len(self.items)
            self.show()
            return
        change = self.repeat(Button.RIGHT) - self.repeat(Button.LEFT)
        if not change and pads.pressed(0, Button.A):
            change = 1
        if not change or item == PLAY:
            return
        if item == ALL:
            start = self.all_choice or self.choice[self.colours[0]]
            self.all_choice = self.moved(start, change)
            for c in self.colours:
                self.choice[c] = self.all_choice
        else:
            self.choice[item] = self.moved(self.choice[item], change)
            self.all_choice = None
        self.show()

    def moved(self, opponent_id: str, change: int) -> str:
        ids = [o.id for o in self.options]
        i = ids.index(opponent_id) if opponent_id in ids else 0
        return ids[(i + change) % len(ids)]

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
        if self.settings_path:
            try:
                modding.save_opponents(self.choice, self.defaults, self.settings_path)
            except OSError:
                pass                      # (a read-only folder: just not remembered)
        self.screen.visible = False
        self.screen.clear_sprites()
        app = self.app
        app.colony = create_colony(self.state)
        modding.set_opponents(app.colony, self.choice)
        from .rounds import start_game
        start_game(app)


def species_of(o: modding.Opponent) -> Species:
    """The species an opponent plays as (Mechtron, as the original's computers, unless it says)."""
    if not o.species or o.species == "?":
        return Species.MECHTRON
    try:
        return Species[o.species.upper()]
    except KeyError:
        return Species.MECHTRON


def _colour_number(colour: str) -> int:
    """The sprite palette of a seat's colour (players 5-8: the extra ones, 12-15)."""
    from ..world.model import PlayerColor
    return player_sprite_palette(int(PlayerColor[colour.upper()]))


def safe(text: str) -> str:
    """Upper case, only characters the game's font has."""
    return "".join(ch if 0x20 <= ord(ch.upper()) <= 0x5F and ch != "^" else " " for ch in text.upper())


def wrap(text: str, width: int = DESCRIPTION_WIDTH) -> list[str]:
    return textwrap.wrap(safe(text), width)
