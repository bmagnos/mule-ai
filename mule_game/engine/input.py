"""Controller input: up to four players, NES-style buttons.

Button values are the original game's bit order, so recorded input from the
original (see the comparison tools in the mule-python repo) can be fed in
unchanged: one byte per player per frame.

Two ways to ask about a controller:

* ``held`` / ``pressed``: what is down this frame, and what went down since
  the previous frame.
* ``read`` / ``poll``: the original's way (its ``read_joypad``). The game
  remembers, per controller, what was held the last time it looked
  (``last_read``, kept across screens). A, B, Select and Start count only if
  they were up at that last look; the joystick directions count while held.
  So a tap between two looks is missed, and a button held down counts once.
  Screens that look at the pads only now and then (menus every 5 frames, the
  land grant every 4) use this.

A scene that does not read this way (``Scene.reads_pads_itself`` False,
the default) counts as the original's loops that read every frame: after
its frame the engine remembers every pad as read (``mark_read``). So a
screen's first ``read`` compares with what was held at the last look,
whichever screen took it.

Owner: engine agent (keyboard/gamepad mapping, recorded-input playback).
"""
from __future__ import annotations

from enum import IntFlag


class Button(IntFlag):
    A = 0x80
    B = 0x40
    SELECT = 0x20
    START = 0x10
    UP = 0x08
    DOWN = 0x04
    LEFT = 0x02
    RIGHT = 0x01


#: The buttons that count only when newly pressed in a ``read`` (A/B/Select/Start).
PRESS_BUTTONS = 0xF0


class Pads:
    """The buttons each player holds this frame, which were just pressed, and
    what the game saw at its last look at each controller."""

    PLAYERS = 8         # the original's four, and four more for a mod's bigger colony

    def __init__(self):
        self.now = [0] * self.PLAYERS
        self.before = [0] * self.PLAYERS
        self._raw = [0] * self.PLAYERS      # what is really held (now may be masked)
        self._ignored = [0] * self.PLAYERS  # buttons read as not held until let go
        self.last_read = [0] * self.PLAYERS  # what each pad held at the game's last look

    def set_frame(self, bytes_per_player: list[int]) -> None:
        """Start a new frame with these held buttons (one byte per player)."""
        self.before = self._raw
        self.now = list(bytes_per_player) + [0] * (self.PLAYERS - len(bytes_per_player))
        self._raw = list(self.now)
        for p in range(self.PLAYERS):
            if self._ignored[p]:
                self._ignored[p] &= self.now[p]          # let go: counts again
                self.now[p] &= ~self._ignored[p]

    def hide_buttons(self, players) -> None:
        """For the rest of this frame, the A/B/Select/Start buttons of these
        players read as not held (directions stay). The next frame still
        knows they were held, so they don't count as newly pressed then."""
        for p in players:
            self.now[p] &= 0x0F

    def ignore_until_released(self, held: list[int], buttons: int = 0xF0) -> None:
        """From the next frame on, ``buttons`` (default A/B/Select/Start)
        of each player that holds them in ``held`` read as not held until
        that player lets go of them (the engine's fast-forward: the press
        that started it does nothing more)."""
        for p, b in enumerate(list(held)[:self.PLAYERS]):
            self._ignored[p] |= int(b) & buttons

    def held(self, player: int, button: Button) -> bool:
        return bool(self.now[player] & button)

    def pressed(self, player: int, button: Button) -> bool:
        """True only on the frame the button goes down."""
        return bool(self.now[player] & button and not self.before[player] & button)

    def pressed_any(self, buttons, player: int | None = None) -> bool:
        players = range(self.PLAYERS) if player is None else [player]
        return any(self.pressed(p, b) for p in players for b in buttons)

    # --- the original's way of reading --------------------------------------
    def peek(self, player: int) -> int:
        """What a ``read`` would give now, without counting as a look."""
        return self.now[player] & ~(self.last_read[player] & PRESS_BUTTONS)

    def read(self, player: int) -> int:
        """Look at a controller as the original does: the directions held,
        and A/B/Select/Start that were up at the previous look. The look is
        remembered (what is really held: a press hidden after a pause still
        does not count as new at the next look)."""
        buttons = self.peek(player)
        self.last_read[player] = self._raw[player]
        return buttons

    def poll(self, players) -> list[int]:
        """``read`` each of ``players`` (the original reads every human's
        controller at once); the results by position in ``players``."""
        return [self.read(p) for p in players]

    def mark_read(self, players) -> None:
        """Remember what ``players`` hold now as seen at the game's last look
        (a frame of a scene that reads every frame, a Select pause)."""
        for p in players:
            self.last_read[p] = self._raw[p]
