"""The status summary between rounds, and the end of the game.

The four colonists walk in from the right along the bottom of the screen
and up the left side to their rows (best score first), while the status
music plays. Then each player's money, land, goods and total appear, and
the colony's total. A message scrolls along the bottom (shortages; after
the last round of a 12-round game the colony's rating, "OVERALL, THE COLONY
SURVIVED / FAILED / SUCCEEDED..."), and the screen waits until every human
player has pressed A or B.

With a mod's 5-8 players (big_colony) the screen is two summaries side by
side (512 pixels wide): the best four on the left, the others on the right,
in the extra background palettes.
"""
from __future__ import annotations

from ..engine.input import Button
from ..engine.scene import Scene
from ..engine.screen import player_sprite_palette
from . import town_sprites
from .. import config

PLAYER_COLORS = list(config.player_colors())       # blue, green, magenta, red
STATUS_PALETTES = [
    [0x01, 0x30, 0x21, 0x28], [0x01, 0x30, 0x2A, 0x28],
    [0x01, 0x30, 0x24, 0x28], [0x01, 0x30, 0x26, 0x28],
    [0x01, 0x0F, 0x21, 0x31], [0x01, 0x0F, 0x2A, 0x3A],
    [0x01, 0x0F, 0x24, 0x34], [0x01, 0x0F, 0x26, 0x36],
]
ROUND_NUMBER_AT = (24, 2)
SCORE_COLUMN = 23
FIRST_SCORE_ROW = 4                 # money; land, goods, total below; 5 rows per player
DEBT_LABEL_COL = 5                  # (mods) a player's debts on the 5th row
COLONY_TOTAL_ROW = 24
COLONY_LABEL_AT = (2, 24)
MESSAGE_ROW = 26
MESSAGE_START_COLUMN, MESSAGE_END_COLUMN = 28, 30
PROMPT_AT = (4, 27)

# The parade: colonist i starts at x = 0xF0 + 32 i on the bottom line, walks
# left to x = 0x10, turns to face us for 15 frames, then walks up to its row.
PARADE_START_X, PARADE_TURN_X, PARADE_Y = 0xF0, 0x10, 0xDC
PARADE_STOP_Y = [0x3C, 0x64, 0x8C, 0xB4]
PAUSE_AFTER_PARADE = 121
MESSAGE_STEP_FRAMES = 12
NO_MESSAGE_FRAMES = 120

# A mod's 5-8 players: positions 4-7 in a second summary to the right.
BLOCKS_PER_SCREEN = 4
SECOND_SCREEN_X, SECOND_SCREEN_COL = 256, 32


def block_place(position: int) -> tuple[int, int]:
    """(screen 0 or 1, block 0-3) of the player in place ``position``."""
    return divmod(position, BLOCKS_PER_SCREEN)


# Colonist poses: the direction they face (the original's animations 0..2).
STAND, WALK_LEFT, WALK_UP = 0, 1, 2


class Colonist:
    """One player's character walking in the parade."""

    def __init__(self, player, position: int):
        self.player = player
        half, block = block_place(position)
        self.x = PARADE_START_X + 32 * position + SECOND_SCREEN_X * half
        self.turn_x = PARADE_TURN_X + SECOND_SCREEN_X * half
        self.y = PARADE_Y
        self.stop_y = PARADE_STOP_Y[block]
        self.pose, self.animated = WALK_LEFT, True
        self.arrived = False
        self.shown = False          # the original's sprites appear with the first step
        self._walk = self._steps()

    def _steps(self):
        while self.x > self.turn_x:
            yield
            self.x -= 1
            self.shown = True
        self.x = self.turn_x
        self.pose, self.animated = WALK_UP, False
        for _ in range(15):
            yield
        self.pose, self.animated = WALK_UP, True
        while True:
            yield
            self.y -= 1
            if self.stop_y >= self.y:
                break
        self.pose, self.animated = STAND, False
        self.arrived = True

    def step(self) -> None:
        next(self._walk, None)

    def draw(self, screen, frame: int) -> None:
        if not self.shown:
            return
        name, index, flip = town_sprites.player_street_graphic(
            self.player.species, self.pose, self.animated, frame)
        screen.metasprite(name, index, self.x, self.y, player_sprite_palette(int(self.player.color)),
                          flip_x=flip)


def score_digits(value: int) -> int:
    """Places for a score: the original's 6; a mod's bigger score (prices
    without the cap) more, reaching further left instead of losing its
    first digits."""
    return max(6, len(str(value)))


class StatusScene(Scene):
    """STATUS SUMMARY #n. ``scores`` is world.scoring.ColonyScores."""

    def __init__(self, app, scores, then, busy_before: int = 0):
        super().__init__(app)
        self.scores = scores
        self.then = then
        # frames the original is still busy before it builds this screen (after
        # a round: building M.U.L.E.s, the new prices and the scores), the last
        # screen staying on meanwhile
        self.busy_before = busy_before
        self.colonists: list[Colonist] = []
        self.frame = 0
        self.busy_left = 0
        # (for a mod's pace) until the scores are up: building the screen,
        # the colonists walking in
        self.pace_phase: str | None = "parade"

    def screen_tiles(self) -> tuple[int, int]:
        """The NES's 32 x 30; with a mod's 5-8 players two summaries side by side."""
        wide = self.colony is not None and len(self.colony.players) > BLOCKS_PER_SCREEN
        return (64, 30) if wide else (32, 30)

    def players_in_order(self):
        colony = self.colony
        return [colony.players[i] for i in colony.turn_order]

    def script(self):
        screen, colony = self.screen, self.colony
        if self.busy_before:
            self.busy_left = self.busy_before
            yield from self.wait(self.busy_before)
        screen.visible = False             # the original takes 11 frames to build it
        self.busy_left = 10                # (busy for all but the last: no tasks run)
        yield from self.wait(11)
        screen.clear()
        screen.load_background_tiles("bg_font_and_summary")
        screen.load_sprite_tiles("sprites_characters")
        screen.full_screen("screen_status_summary")
        screen.text(*ROUND_NUMBER_AT, str(colony.round))
        for index, colors in enumerate(STATUS_PALETTES):
            screen.set_palette(index, colors)
        if len(colony.players) > BLOCKS_PER_SCREEN:
            self.second_summary()
        for position, player in enumerate(self.players_in_order()):
            half, block = block_place(position)
            colors = list(STATUS_PALETTES[block])
            colors[2] = config.player_color(int(player.color))
            screen.set_palette(block + 8 * half, colors)    # (the second summary: palettes 8-11)
        screen.visible = True
        yield from self.wait(3)
        self.colonists = [Colonist(p, i) for i, p in enumerate(self.players_in_order())]
        self.audio.play_song("status_screen_theme", loop=False)
        while not all(c.arrived for c in self.colonists):
            yield
        yield from self.wait(PAUSE_AFTER_PARADE)
        screen.picture("pic_text_colony", *COLONY_LABEL_AT)
        for position, index in enumerate(colony.turn_order):
            self.print_scores(position, self.scores.players[index])
            yield
        total = self.scores.colony_total
        screen.number(SCORE_COLUMN + 6 - score_digits(total), COLONY_TOTAL_ROW, total, digits=score_digits(total))
        self.pace_phase = None
        yield from self.wait_for_everyone()
        if self.audio.is_playing("status_screen_theme"):
            self.audio.stop_song()
        self.then()

    def second_summary(self) -> None:
        """(A mod's 5-8 players) the summary again on the right for places 5-8:
        its blocks in the extra background palettes, without the title and
        the colony's lines; the extra sprite palettes for players 5-8."""
        screen = self.screen
        screen.full_screen("screen_status_summary", second_screen=True)
        rows, cols = screen.areas.shape
        screen.areas[:, cols // 2:] += 4
        empty = range(FIRST_SCORE_ROW + 5 * (len(self.colony.players) - BLOCKS_PER_SCREEN), COLONY_TOTAL_ROW)
        for row in list(range(0, FIRST_SCORE_ROW)) + list(empty) + list(range(COLONY_TOTAL_ROW, 30)):
            screen.text(SECOND_SCREEN_COL, row, " " * 32)       # (no title, no empty places)
        for color in range(4, len(self.colony.players)):
            c = config.player_color(color)
            screen.set_palette(player_sprite_palette(color), [0x01, 0x0F, c, min(c + 0x10, 0x30)])

    def print_scores(self, position: int, score) -> None:
        half, block = block_place(position)
        row = FIRST_SCORE_ROW + 5 * block
        for offset, value in enumerate((score.money, score.land, score.goods, score.total)):
            digits = score_digits(value)
            self.screen.number(SCORE_COLUMN + 6 - digits + SECOND_SCREEN_COL * half, row + offset, value,
                               digits=digits)
        if score.debt:          # (mods) debts, taken off the total: on the empty line below it
            col = SECOND_SCREEN_COL * half
            self.screen.text(DEBT_LABEL_COL + col, row + 4, "DEBT")
            self.screen.number(SCORE_COLUMN + col, row + 4, -score.debt, digits=6)

    def wait_for_everyone(self):
        """Scroll the message along the bottom line (one letter every 12
        frames) until every human player has pressed A or B."""
        message = self.scores.message or ""
        humans = [i for i, p in enumerate(self.colony.players) if not p.is_computer]
        if getattr(self.app, "watching", False) and not humans:
            humans = [0]                     # (a mod's 0 PLAYERS: the watcher's controller)
        pressed: set[int] = set()
        timer = MESSAGE_STEP_FRAMES if message else NO_MESSAGE_FRAMES
        scroll = MessageScroller(message)
        self.select_pauses = True            # the original reads the pads every frame here
        while True:
            yield
            for player in humans:
                # the original counts a button only when it goes down
                if self.pads.pressed(player, Button.A) or self.pads.pressed(player, Button.B):
                    pressed.add(player)
            if pressed >= set(humans):
                return
            timer -= 1
            if timer > 0:
                continue
            timer = MESSAGE_STEP_FRAMES
            scroll.step(self.screen, MESSAGE_ROW)
            if scroll.done and humans:
                self.screen.text(*PROMPT_AT, "PRESS ALL PLAYER BUTTONS")

    def update(self) -> None:
        self.frame += 1
        for colonist in self.colonists:
            colonist.step()
        super().update()
        # Lag frames (the original's frame counter stands still): while it
        # builds the screen.
        self.lagging = self.busy_left > 0
        if self.busy_left > 0:
            self.busy_left -= 1

    def draw(self) -> None:
        self.screen.clear_sprites()
        for colonist in self.colonists:
            colonist.draw(self.screen, self.frame)


class MessageScroller:
    """A message that enters at the right of a line and scrolls left one
    letter per step, through columns 2..29; ``done`` once it has passed."""

    def __init__(self, text: str):
        self.text = text
        self.column = MESSAGE_START_COLUMN
        self.position = 0
        self.done = not text

    def step(self, screen, row: int) -> None:
        if not self.text:
            self.done = True
            return
        visible = self.text[self.position:self.position + (MESSAGE_END_COLUMN - self.column)]
        screen.text(self.column, row, visible)
        if self.column != 2:
            self.column -= 1
            return
        self.position += 1
        if self.position >= len(self.text):
            self.position, self.column, self.done = 0, MESSAGE_START_COLUMN, True
