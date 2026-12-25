"""(Mods) A computer player hunting the mountain wampus, as a human may.

The original's computers never hunt it, and with no mod nothing here runs. A
computer hunts only when both are on:

* the colony's switch - ``colony.computers_hunt_wampus`` (the simulations'
  ``play_game(computers_hunt_wampus=True)``) or a mod's ``computers_hunt_wampus``
  adjust (the Opponents mod's WAMPUS HUNT setting); off by default;
* its strategy's opt-in - ``ComputerStrategy.hunts_wampus = True`` and its own
  ``hunt_wampus(colony, player, view)``.

Then, when its development turn's errands are done (before the pub), the
strategy is asked ``hunt_wampus`` once a wampus step (12 frames): a mountain
plot to wait at, or None to stop and go to the pub. The wampus runs as it
runs while a human walks the map (scenes/development.py ``wampus_task``,
``wampus_caught``): the same steps, timers, blinks, moves to another
mountain, mods' adjusts and random numbers, from where the turn's start hid
it. What a computer's hunt makes of the human's walking:

* Going to a mountain takes the frames a human walks there on the plains
  (24 a column, 32 a row, from the town or the mountain it waited at; the
  original's plains speed, 1 pixel a frame) and 36 more up the mountain
  (its speed is a quarter of that); the clock runs meanwhile. Nothing is
  caught on the way.
* There it waits beside the wampus's spots, never on one (the wampus does not
  show where the player stands): the wampus shows as it would.
* When the wampus is in sight on its mountain at a step, it is caught (a human
  standing there touches it within the step): the reward
  (``events.catch_wampus``), then the wampus hides again as after a human's
  catch (a new spot, a hidden time).
* The turn's clock runs on every frame; with no time left the turn ends
  ("TIME HAS RUN OUT", no pub).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .. import modding
from .model import Colony, Plot

WAMPUS_STEP = 12                # frames per step of the wampus (scenes/development.py)
WALK_FRAMES_COLUMN, WALK_FRAMES_ROW = 24, 32      # a plot's width / height at 1 pixel a frame
MOUNTAIN_CLIMB_FRAMES = 36      # half a plot at a quarter of the speed
MARKER_SPRITE_BASE = 19         # (scenes/development.py wampus_blocked)


def hunting_on(colony: Colony) -> bool:
    """The colony's switch: may any computer hunt the wampus (off by default)?"""
    return bool(colony.__dict__.get("computers_hunt_wampus")) or \
        bool(modding.adjusted("computers_hunt_wampus", False, colony))


def hunter_strategy(colony: Colony, player):
    """The strategy of a computer that hunts the wampus this game, or None."""
    if not player.is_computer or not hunting_on(colony):
        return None
    strategy = modding.computer_strategy(colony, player)
    if not modding.strategy_flag(strategy, "hunts_wampus") or not modding.overrides(strategy, "hunt_wampus"):
        return None
    return strategy


def visible_time(colony: Colony, steps: int) -> int:
    return max(1, min(0xFF, int(modding.adjusted("wampus_visible_time", steps, colony))))


def hidden_time(colony: Colony, steps: int) -> int:
    return max(0, min(0xFF, int(modding.adjusted("wampus_hidden_time", steps, colony))))


def _place(colony: Colony):
    from . import events
    spot = events.place_wampus(colony)
    return modding.adjusted("wampus_hiding_place", spot, colony, None)


@dataclass
class WampusState:
    """Where the wampus is during a turn (screen pixels), its step timer and
    whether it is in sight."""
    x: int
    y: int
    timer: int
    visible: bool = False


def begin_turn(colony: Colony, player, spot, draw: int) -> None:
    """The start of a development turn hid the wampus at ``spot`` and drew
    ``draw`` (0-63) for its hidden time: kept for a hunting computer's turn
    (nothing for anyone else)."""
    colony.__dict__.pop("_wampus", None)
    if hunter_strategy(colony, player) is None:
        return
    spot = modding.adjusted("wampus_hiding_place", spot, colony, None)
    colony.__dict__["_wampus"] = WampusState(spot.x, spot.y, hidden_time(colony, draw))


def begin_turn_at(colony: Colony, player, x: int, y: int, timer: int) -> None:
    """begin_turn for the game's screen (scenes/development.py), which has
    hidden the wampus (and its adjusts) itself."""
    colony.__dict__.pop("_wampus", None)
    if hunter_strategy(colony, player) is not None:
        colony.__dict__["_wampus"] = WampusState(x, y, timer)


@dataclass
class WampusView:
    """What a hunting computer sees (``ComputerStrategy.hunt_wampus``)."""
    mountains: list                 # the plots the wampus hides in (plot-number order)
    seen: Plot | None               # the mountain it is in sight on now (None: hidden)
    last_seen: Plot | None          # where it was last in sight this turn
    at: Plot | None                 # the mountain the computer waits at or walks to (None: not yet)
    walking: int                    # frames still to walk there (0: it waits there)
    time_left: int                  # turn time left (units; 2 every 61 frames)
    catches: int                    # caught this turn
    reward: int                     # what a catch pays now (before a mod's adjust)


@dataclass
class HuntStep:
    """What one frame of the hunt did: time charged for walking, a catch's
    reward, or the end of the hunt."""
    charge: int = 0
    reward: int | None = None
    mountain: Plot | None = None
    over: bool = False


@dataclass
class WampusCaught:
    """(Mods) Step of a computer's development turn: it caught the wampus on
    ``mountain`` for ``reward``."""
    mountain: Plot
    reward: int


@dataclass
class Hunt:
    colony: Colony
    player: object
    strategy: object
    w: WampusState
    mountains: list = field(default_factory=list)
    frame: int = 0
    blinks: int | None = None
    at: Plot | None = None
    walking: int = 0
    last_seen: Plot | None = None
    catches: int = 0

    def _mountain_of(self, x: int, y: int) -> Plot | None:
        from .events import WAMPUS_SPOTS, _spot_at
        for i, plot in enumerate(self.mountains):
            for k in range(len(WAMPUS_SPOTS[plot.mountain_picture])):
                s = _spot_at(i, plot, k)
                if (s.x, s.y) == (x, y):
                    return plot
        return None

    def _seen(self) -> bool:
        return self.w.visible and modding.adjusted("wampus_shows", True, self.colony, self.player, self.catches)

    def _blocked(self) -> bool:
        """scenes/development.py wampus_blocked."""
        colony, w = self.colony, self.w
        left, top = 0x10, 0x30                          # (map_view: plot (0, 0) at tile (2, 6))
        if not (left <= w.x and top <= w.y):
            return False
        col, row = ((w.x >> 3) - 2) // 3, ((w.y >> 3) - 6) >> 2
        if not (0 <= col < colony.shape.columns and 0 <= row < colony.shape.rows):
            return False
        plot = colony.plot_at(col, row)
        if plot is None or (plot.owner is not None and plot.owner.number == 0):
            return False
        if plot.index < MARKER_SPRITE_BASE or not colony.shape.is_original:
            return False
        marked = colony.plot(plot.index - MARKER_SPRITE_BASE)
        if marked.owner is None:
            return False
        tile_col, bottom = marked.column * 3 + 2, marked.row * 4 + 9
        top_tile = bottom - 1 - (1 if tile_col % 2 == 0 else 0)
        mx, my = (tile_col + 1) * 8, top_tile * 8
        return mx - 8 < w.x <= mx + 8 and my - 8 < w.y <= my + 8

    def _view(self, time_left: int) -> WampusView:
        from .events import wampus_reward
        return WampusView(list(self.mountains), self._mountain_of(self.w.x, self.w.y) if self._seen() else None,
                          self.last_seen, self.at, self.walking, time_left, self.catches,
                          wampus_reward(self.colony))

    def _walk_frames(self, to: Plot) -> int:
        shape = self.colony.shape
        col, row = (self.at.column, self.at.row) if self.at is not None else (shape.town_column, shape.town_row)
        return (WALK_FRAMES_COLUMN * abs(to.column - col) + WALK_FRAMES_ROW * abs(to.row - row)
                + MOUNTAIN_CLIMB_FRAMES)

    def step(self, time_left: int) -> HuntStep:
        """One frame of the hunt (before the clock's tick)."""
        colony, rng, w = self.colony, self.colony.rng, self.w
        f, self.frame = self.frame, self.frame + 1
        if self.walking:
            self.walking -= 1
        if f % WAMPUS_STEP:
            return HuntStep()
        out = HuntStep()
        choice = self.strategy.hunt_wampus(colony, self.player, self._view(time_left))
        if choice is None or choice == getattr(self.strategy, "PASS", None) or choice not in self.mountains:
            out.over = True
            return out
        if choice is not self.at:
            self.walking = self._walk_frames(choice)
            self.at = choice
        if self.blinks is None:                          # (wampus_task starts: its first blinks)
            self.blinks = rng.below(3) + 3
        mountain = self._mountain_of(w.x, w.y)
        if self._seen() and mountain is self.at and not self.walking:
            # caught (wampus_task, then wampus_caught)
            from .events import catch_wampus
            out.reward = catch_wampus(colony, self.player)
            out.mountain = mountain
            self.catches += 1
            self.blinks = rng.below(3) + 3
            spot = _place(colony)
            w.x, w.y, w.visible = spot.x, spot.y, False
            w.timer = hidden_time(colony, rng.below(0x40))
            return out
        dodge = modding.adjusted("wampus_dodge", None, colony, (w.x, w.y), None, self._seen())
        if dodge is not None:
            w.x, w.y, w.visible = dodge.x, dodge.y, False
            w.timer = hidden_time(colony, 4)
        if w.timer == 0:
            pause = rng.next_byte() & 3
            if not w.visible and not self._blocked():
                w.visible = True
                w.timer = visible_time(colony, pause + 1)
                self.blinks = (self.blinks - 1) & 0xFF
                if self._seen():
                    self.last_seen = self._mountain_of(w.x, w.y)
            else:
                w.visible = False
                w.timer = hidden_time(colony, pause + 4)
                if self.blinks == 0 and rng.next_byte() < 0x80:
                    spot = _place(colony)
                    w.x, w.y, w.timer, w.visible = spot.x, spot.y, 2, False
                    self.blinks = rng.below(3) + 3
        w.timer = (w.timer - 1) & 0xFF
        return out


def start_hunt(colony: Colony, player) -> Hunt | None:
    """The hunt of a computer whose turn's errands are done, or None (no
    hunting: the original, the switch off, the strategy not hunting)."""
    w = colony.__dict__.pop("_wampus", None)
    strategy = hunter_strategy(colony, player) if w is not None else None
    if strategy is None:
        return None
    from .events import _mountains
    return Hunt(colony, player, strategy, w, _mountains(colony))
