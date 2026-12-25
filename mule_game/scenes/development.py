"""A player's development turn: the planet map part.

``DevelopmentTurnScene(app, player, on_done)`` plays one player's turn and
then calls ``on_done()``. ``player`` is the player's number (0-3) or the
Player. The turn goes like the original's:

1. A player who owns no land has no turn.
2. "PRESS YOUR BUTTON TO START." (humans; their colour and species are
   spoken) or "COMPUTER IS TAKING ITS TURN.", while their personal event
   scrolls along the top line.
3. Time: a full turn is 117 units, less when short of food ("FOOD SHORTAGE
   DECREASES TIME."), plus 10.
4. A human starts in town (town.py). Leaving town at either end puts them on
   the map next to the town. On the map they walk (slower on the river,
   slowest in the mountains), press the button on a plot to install the
   M.U.L.E. they lead (or swap it with the plot's, or pick one up), to mark
   a plot for the land office or take a soil sample for the assay office.
   Walking back into the town square returns to town. Pressing on someone
   else's plot (or off the map): "NOT YOUR PLOT", and a led M.U.L.E. runs
   away. In the mountains the wampus blinks now and then; touching it while
   it shows pays a reward.
5. A computer player's decisions come from world/ai.py; they are shown on
   the map with a flag on each plot it develops.
6. The turn ends at the pub (gambling winnings) or when time has run out.

The map clock: 2 time units every 61 frames. Everything on the map moves once
per frame in a fixed order, like the original's task slots: the turn itself
(the player), the clock bar, the wampus, the M.U.L.E.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterator

from .. import modding
from ..world import events
from ..world import store as world_store
from ..world import wampus as world_wampus
from ..engine.input import Button
from ..world.model import Good, Player, Plot
from . import town_sprites as gfx
from ..engine.screen import player_sprite_palette
from .map_view import MapScene, map_layout, plot_object_position, plot_tile_position
from .town import TownScene
from .town_world import (
    COMPUTER_TURN, CRYSTITE_FOUND_MAP, CRYSTITE_LEVELS_MAP, DEVELOPMENT_TITLE,
    MAP_TICK, MAX_TIMER_BAR, PRESS_TO_RESUME, PRESS_TO_START, PUB_GAMBLING,
    PUB_WON, species_speech, COLOR_SPEECH, WAMPUS_CAUGHT, WAMPUS_FREE, Errand, Msg, TownExit,
    WAMPUS_APPEAR, TurnState, map_message, play_effect, next_computer_action, start_computer_turn, computer_weighs_mules, owns_a_plot, personal_event,
    play_song, play_speech, pub_winnings, random_below, random_byte, song_playing,
    starting_turn_time, wampus_reward,
)

RIGHT, LEFT, DOWN, UP = 1, 2, 4, 8          # direction bits, as the controller's
DIRECTIONS = RIGHT | LEFT | DOWN | UP

# The map: where a walker may go, where the town square is. (On a mod's bigger
# map: the bounds of its MapLayout, and the town's places moved by its
# town_offset - see town_places.)
MAP_LEFT, MAP_RIGHT, MAP_TOP, MAP_BOTTOM = 0x10, 0xE8, 0x30, 0xD0
TOWN_SQUARE = (0x70, 0x89, 0x70, 0x91)       # x from, x to, y from, y to
TOWN_MIDDLE_X = 0x80
OUT_OF_TOWN = {TownExit.RIGHT: (0x94, 0x83, RIGHT), TownExit.LEFT: (0x5C, 0x64, LEFT)}
WALK_Y = 0x80                                 # (player x, M.U.L.E. x, facing)


def town_places(colony) -> tuple[tuple, int, dict, int]:
    """(TOWN_SQUARE, TOWN_MIDDLE_X, OUT_OF_TOWN, WALK_Y) for the colony's map:
    the original's, moved with the town on a bigger map."""
    dx, dy = map_layout(colony).town_offset
    x0, x1, y0, y1 = TOWN_SQUARE
    exits = {k: (x + dx, mx + dx, facing) for k, (x, mx, facing) in OUT_OF_TOWN.items()}
    return (x0 + dx, x1 + dx, y0 + dy, y1 + dy), TOWN_MIDDLE_X + dx, exits, WALK_Y + dy

# Walking speed by terrain: move on frames where (ticks & mask) == 0; the
# walking animation steps with (ticks & anim_mask) >> anim_shift. ticks is the
# original's frame counter (app.ticks), which stands still on lag frames.
PLAINS_SPEED, RIVER_SPEED, MOUNTAIN_SPEED = (0, 0x0C, 1), (1, 0x18, 2), (3, 0x30, 3)
RUNAWAY_ANIMATION = (0x0C, 1)


def walk_step(ticks: int, step_mask: int, anim_mask: int, anim_shift: int) -> tuple[bool, int]:
    """Does the walker move this frame, and which walking pose (0-3)?
    ``ticks`` is the original's frame counter (app.ticks)."""
    return (ticks & step_mask) == 0, ((ticks & anim_mask) >> anim_shift) >> 1

BLINK_EVERY = 10
MAP_LOAD_FRAMES = 14         # the picture is off while the map is built (see map_build_frames)
MAP_SETTLE = 3               # frames after that before the clock starts
TURN_START_WAIT = 3          # (then one more frame) at the start of a turn
MAP_BUILD_FRAMES = 13        # building the map (the counter stands still), at the least
START_WAIT = 6
MESSAGE_PAUSE = 6
ERROR_MESSAGE_TIME, GOOD_MESSAGE_TIME = 0x32, 0x64
TIME_OUT_WAIT = 0xC8
PUB_WAIT = 0x78
COMPUTER_START_WAIT = 0x14
COMPUTER_PLOT_WAIT = 0x64
COMPUTER_ASSAY_WAIT = 0xC8
FOOD_SHORTAGE_WAIT = 0x32
INTRO_STEP = 10
MARKER_SPRITE_BASE = 19        # sprite number of plot 0's marker (256 - 45 * 4 bytes)
WAMPUS_STEP = 12
WAMPUS_CATCH_AREA = (-4, 8, 0, 5)      # the player touches it: x from, x to, y from, y to
WAMPUS_MESSAGE_STEP = 7
TOP_ROW, MESSAGE_LEFT, MESSAGE_RIGHT = 3, 2, 0x1C
PUB_SONG = "round_start_theme"

BLINK_COLOR = ["turn_blink_color_blue", "turn_blink_color_green",
               "turn_blink_color_magenta", "turn_blink_color_red",
               # (players 5-8 of a mod's bigger colony)
               "turn_blink_color_yellow", "turn_blink_color_cyan",
               "turn_blink_color_orange", "turn_blink_color_purple"]
BLINK_WHITE = ["turn_blink_white_blue", "turn_blink_white_green",
               "turn_blink_white_magenta", "turn_blink_white_red",
               "turn_blink_white_yellow", "turn_blink_white_cyan",
               "turn_blink_white_orange", "turn_blink_white_purple"]


def map_build_frames(colony) -> int:
    """Frames the original takes to build the map screen (its frame counter
    stands still; the picture is off one frame more): 13, and one more for
    every 9 plots owned or so (measured on the Beginner recording: 13 with 4
    plots owned, 14 with 8 to 16, 15 with 19 or more)."""
    owned = sum(1 for plot in colony.all_plots() if plot.owner is not None)
    return MAP_BUILD_FRAMES + (owned + 1) // 9


def thinking_frames(colony) -> int:
    """Frames a computer player takes to weigh up a M.U.L.E. (forecasting
    every owned plot's output): the original's frame counter stands still for
    them. Measured on the Beginner recording: 1 with 4 or 8 plots owned, 2
    with 12 or 16, 3 with 19 or 23 (more plots taken as going on so)."""
    owned = sum(1 for plot in colony.all_plots() if plot.owner is not None)
    return 1 + max(0, owned - 3) // 8


def plot_under(colony, x: int, y: int) -> Plot | None:
    """The plot a walker standing at (x, y) is on, or None off the map."""
    left, right, top, bottom = map_layout(colony).bounds
    if not (top <= y < bottom and left <= x < right):
        return None
    return colony.plot_at(((x >> 3) - 2) // 3, ((y >> 3) - 6) >> 2)


def in_town_square(x: int, y: int, colony=None) -> bool:
    x0, x1, y0, y1 = town_places(colony)[0] if colony is not None else TOWN_SQUARE
    return x0 <= x < x1 and y0 <= y < y1


def terrain_speed(colony, x: int, y: int) -> tuple[int, int, int]:
    plot = plot_under(colony, x, y)
    if plot is None:
        return PLAINS_SPEED
    if plot.is_river:
        return RIVER_SPEED
    if plot.mountain_picture is not None:
        return MOUNTAIN_SPEED
    return PLAINS_SPEED


def marker_position(plot: Plot) -> tuple[int, int]:
    """Where the plot's M.U.L.E. marker sprite sits (left edge, top - 1)."""
    col, bottom = plot_tile_position(plot.column, plot.row)
    top = bottom - 1 - (1 if col % 2 == 0 else 0)
    return (col + 1) * 8, top * 8


@dataclass
class Walker:
    """The player or the M.U.L.E. on the map: left edge x, bottom line y."""
    x: int
    y: int
    graphic: gfx.Graphic
    flip: bool = False
    facing: int = RIGHT          # last direction bits it moved/faced
    follow: int = 0              # M.U.L.E.: directions to step this frame
    mode: str = "follow"         # M.U.L.E.: "follow", "vanish", "run"


class TopMessage:
    """The top line's scrolling message (personal events, the wampus)."""

    def __init__(self, screen, text: str, start_col: int):
        self.screen, self.text, self.col, self.pos, self.done = screen, text, start_col, 0, False

    def step(self) -> None:
        if self.pos >= len(self.text):
            self.done = True
            return
        shown = self.text[self.pos:self.pos + (0x1E - self.col)]
        self.screen.text(self.col, TOP_ROW, shown)
        if self.col != MESSAGE_LEFT:
            self.col -= 1
            return
        self.pos += 1
        if self.pos >= len(self.text):
            self.pos, self.done, self.col = 0, True, MESSAGE_RIGHT


class DevelopmentTurnScene(MapScene):
    select_pauses = True        # the original reads the pads through its pausing input routine
    # The original looks at the controllers only in the walk loop (every
    # frame) and in the turn's introduction and the wampus message (every
    # 10 frames): not while it waits, speaks or a computer moves. So the
    # controllers' memory (Pads.last_read) is kept by this scene.
    reads_pads_itself = True
    def __init__(self, app, player: int | Player, on_done: Callable[[], None] | None = None,
                 after_turn: bool = False, turn_follows: bool = False):
        super().__init__(app)
        colony = app.colony
        self.player = colony.players[player] if isinstance(player, int) else player
        self.on_done = on_done
        # Between two turns of a round the original builds the map once, at
        # the end of the earlier turn: a turn that follows another starts on
        # the map that turn left, and a turn that another follows ends by
        # building it (with the picture off).
        self.after_turn = after_turn
        self.turn_follows = turn_follows
        self.state = TurnState(self.player)
        self.finished = False
        self.map_drawn = False
        self.on_map = False                  # the original's "ask_player": walking on the map
        self.walker: Walker | None = None
        self.mule: Walker | None = None
        self.flag: tuple[int, int] | None = None
        self.clock_height = 0
        self.tasks: list[Iterator] = []      # clock, wampus, M.U.L.E. (in that order)
        self.second_ticks = 0
        self.blink_count = BLINK_EVERY
        self.blink_white = False
        self.message_pause = False           # a plot message holds the wampus still
        self.msg_timer = 0

        self.in_town = False
        self.dark_frames = 0
        self.speaking = 0                 # frames left of a spoken word
        self.building = 0                 # frames left of building the map between turns
        self.thinking = False             # a computer player weighs up its next move
        self.speed = PLAINS_SPEED
        # the wampus
        self.wampus_x = self.wampus_y = 0
        self.wampus_visible = False
        self.wampus_touched = False
        self.wampus_timer = 0
        self._pace_phase: str | None = None      # (for a mod's pace) see pace_phase

    # ------------------------------------------------------------ frames
    def enter(self) -> None:
        if not self.map_drawn:
            self.redraw_map()

    def update(self) -> None:
        self._update()
        # The original's frame counter stands still while it builds the map
        # (all but the last two of the dark frames: then it waits with the
        # picture still off), while a word is spoken (a busy loop) and while
        # it builds the map at the end of a turn or a computer player thinks.
        self.lagging = self.dark_frames > 1 or self.speaking > 0 or self.building > 0 or self.thinking
        self.thinking = False
        if self.speaking:
            self.speaking -= 1
        if self.building:
            self.building -= 1

    def _update(self) -> None:
        if self.dark_frames > 0:          # the original is busy building the map:
            self.dark_frames -= 1         # the picture is off and nothing else runs
            if self.dark_frames == 0:
                self.screen.visible = True
            return
        if self.finished or self.in_town:
            return
        super().update()
        if self.in_town:
            return
        for task in list(self.tasks):
            if next(task, StopIteration) is StopIteration:
                self.tasks.remove(task)

    def draw(self) -> None:
        s = self.screen
        s.clear_sprites()
        if self.in_town:
            return
        if self.flag is not None:
            gfx.draw(s, gfx.FLAG, *self.flag)
        if self.walker is not None:
            gfx.draw(s, self.walker.graphic, self.walker.x, self.walker.y,
                     flip_x=self.walker.flip, palette=player_sprite_palette(int(self.player.color)))
        if self.mule is not None:
            gfx.draw(s, self.mule.graphic, self.mule.x, self.mule.y, flip_x=self.mule.flip)
        if self.wampus_seen():
            gfx.draw(s, modding.adjusted("wampus_graphic", gfx.WAMPUS, self.colony), self.wampus_x, self.wampus_y)
        gfx.draw_clock(s, self.clock_height, on_map=True, x=self.layout.bounds[1])
        self.draw_buildings()
        for plot in self.colony.all_plots():
            if plot.owner is not None:
                x, y = marker_position(plot)
                tile = 0 if plot.outfit is None else int(plot.outfit) + 1
                s.sprite(x, y + 1, tile, palette=player_sprite_palette(int(plot.owner.color)))

    # ------------------------------------------------------------ helpers
    @property
    def is_computer_turn(self) -> bool:
        """A computer player's turn (it never goes to town): see Scene."""
        return self.player.is_computer

    @property
    def pace_phase(self) -> str | None:
        """(For a mod's pace) "computer_turn" all through a computer's turn;
        a human's: "intro" while their personal event scrolls, "walk" while
        they walk the map (not while a message holds them, the wampus is
        caught, the pub or the time's end), None otherwise."""
        if self.player.is_computer:
            return "computer_turn"
        return None if self.in_town else self._pace_phase

    def clock_steps(self) -> int:
        """Frames the turn's clock counts this frame: 1 (a mod's ``turn_clock``
        may say otherwise)."""
        return self.state.clock_steps(self.colony, self)

    @property
    def pad(self) -> int:
        return self.player.number

    def button_pressed(self) -> bool:
        return self.pads.pressed(self.pad, Button.A) or self.pads.pressed(self.pad, Button.B)

    def read_ab(self) -> bool:
        """Look at the controllers (the original's read_joypad) of the
        players whose press counts now (all humans during a computer's turn,
        else the player): True if A or B went down since the last look,
        whichever screen took it."""
        players = self.colony.humans if self.player.is_computer else [self.player]
        return any(b & (Button.A | Button.B) for b in self.pads.poll([p.number for p in players]))

    def any_human_button(self) -> bool:
        return any(self.pads.pressed(p.number, Button.A) or self.pads.pressed(p.number, Button.B)
                   for p in self.colony.humans)

    def redraw_map(self) -> None:
        self.screen.scroll(0)
        self.draw_map()
        self.bottom_message(f"{DEVELOPMENT_TITLE}{self.colony.round}")
        self.map_drawn = True

    def clear_top(self) -> None:
        self.screen.text(2, TOP_ROW, " " * 30)
        self.screen.text(2, TOP_ROW + 1, " " * 30)

    def show_message(self, number: int) -> None:
        self.clear_top()
        text = map_message(number)
        if number == Msg.NO_MINING_IN_THE:
            text += map_message(Msg.RIVER_VALLEY)
        self.screen.text(2, TOP_ROW, text)

    def blink(self) -> None:
        """The player's colour flashes white and back while it is their turn."""
        color = int(self.player.color)
        self.blink_white = not self.blink_white
        self.screen.set_palettes((BLINK_WHITE if self.blink_white else BLINK_COLOR)[color])

    def tick(self) -> None:
        """One frame of the turn clock: 2 units off every 61 frames."""
        self.blink_count = (self.blink_count - 1) & 0xFF
        for _ in range(self.clock_steps()):        # (1 but for a mod's turn_clock)
            if self.second_ticks:
                self.second_ticks -= 1
                continue
            self.second_ticks = MAP_TICK
            if self.state.turn_time > 0:
                self.state.turn_time -= 2

    def note(self, what: str, **details) -> None:
        self.state.note(self.app.frame, what, **details)

    # ------------------------------------------------------------ the turn
    def script(self) -> Iterator[None]:
        colony = self.colony
        # The round's first turn starts by building the map screen again
        # (picture off), then a short pause before the player's colour
        # blinks; a later turn starts at once on the map the turn before it
        # built (see end_of_turn).
        if not self.after_turn:
            self.redraw_map()
            self.screen.visible, self.dark_frames = False, map_build_frames(colony) + 1
            yield
            yield from self.wait(TURN_START_WAIT)
        self.blink_white = False           # the turn starts with the colour flashing white
        self.blink()
        if not owns_a_plot(colony, self.player):
            self.note("no land")
            self.finish()
            return
        yield from self.introduction()
        if self.player.is_computer:
            yield from self.computer_turn()
        else:
            while (yield from self.visit_town()) and (yield from self.walk_the_map()):
                pass
        yield from self.end_of_turn()

    def speak(self, word: str) -> Iterator[None]:
        frames = self.speaking = play_speech(self.app, word)
        yield from self.wait(frames)

    def introduction(self) -> Iterator[None]:
        st, colony = self.state, self.colony
        self.clear_top()
        if self.player.is_computer:
            self.screen.text(2, TOP_ROW + 1, COMPUTER_TURN)
        else:
            self.screen.text(2, TOP_ROW + 1, PRESS_TO_START)
            yield from self.wait(6)
            # (a recording stops the whole game while it plays)
            color = int(self.player.color)
            yield from self.speak(COLOR_SPEECH[color] if color < len(COLOR_SPEECH) else "")   # (5-8: none)
            yield from self.wait(5)
            yield from self.speak(species_speech(self.player.species))
            yield from self.wait(5)
        yield from self.wait(6)
        self.place_wampus()
        message = TopMessage(self.screen, personal_event(colony, self.player), MESSAGE_LEFT)
        self.note("personal event", text=message.text)
        # The original looks at the controllers every 10 frames; a "new" press
        # is one that was not down at its previous look, which may have been
        # long before (the previous turn's introduction, its walk on the map).
        self._pace_phase = "intro"
        while True:
            yield from self.wait(INTRO_STEP)
            pressed = self.read_ab()
            if pressed or (self.player.is_computer and message.done):
                break
            message.step()
            self.blink()
        self._pace_phase = None
        self.second_ticks = MAP_TICK
        st.marked_plot, st.marked_this_trip = None, False
        self.wampus_timer = self.wampus_hidden_time(random_below(colony, 0x40))
        if self.player.is_computer:             # (mods: a computer that hunts the wampus)
            world_wampus.begin_turn_at(colony, self.player, self.wampus_x, self.wampus_y, self.wampus_timer)
        st.turn_time, short = starting_turn_time(colony, self.player)
        if short:
            self.show_message(Msg.FOOD_SHORTAGE)
            yield from self.wait(FOOD_SHORTAGE_WAIT)
        st.town_exit = TownExit.RIGHT
        self.note("turn start", time=st.turn_time, food_shortage=short)

    def visit_town(self) -> Iterator[None]:
        """Hand the turn to the town; come back when the player leaves it.
        Returns False when the turn is over (time ran out in town ends on
        the map, so this is always True)."""
        self.stop_map_tasks()
        self.on_map = False
        self.in_town = True
        self.note("enter town", time=self.state.turn_time)
        self.app.switch_to(TownScene(self.app, self.state, self._back_from_town))
        while self.in_town:
            yield
        return True

    def _back_from_town(self) -> None:
        self.in_town = False
        self.app.switch_to(self)

    # ------------------------------------------------------------ the map
    def walk_the_map(self) -> Iterator[None]:
        """Out of town onto the map. Returns True when the player walks
        back into town, False when the turn ended (pub or time)."""
        st = self.state
        self.on_map = True
        self.redraw_map()
        self.screen.visible, self.dark_frames = False, map_build_frames(self.colony) + 1
        yield from self.wait(MAP_SETTLE)
        if st.turn_time <= 0:
            yield from self.time_has_run_out()
            return False
        if st.town_exit is TownExit.PUB:
            play_song(self.app, PUB_SONG)
            yield from self.gamble()
            return False
        _square, _middle, exits, walk_y = town_places(self.colony)
        x, mule_x, facing = exits[st.town_exit]
        self.walker = Walker(x, walk_y, gfx.map_standing(int(self.player.species), True),
                             flip=facing == RIGHT, facing=facing)
        st.walk_direction = facing
        self.tasks = [self.clock_task(), self.wampus_task()]
        if st.leading_mule:
            self.mule = Walker(mule_x, walk_y, gfx.mule_standing(True), flip=facing != RIGHT, facing=facing)
            self.tasks.append(self.mule_task())
        for _ in range(START_WAIT):
            yield
            self.tick()
        self.blink_count = BLINK_EVERY
        while True:
            self._pace_phase = "walk"
            if self.blink_count == 0:
                self.blink()
                self.blink_count = BLINK_EVERY
            yield
            self.tick()
            self.pads.mark_read([self.pad])      # (the walk loop reads every frame)
            if st.turn_time <= 0:
                self._pace_phase = None
                yield from self.time_has_run_out()
                return False
            if self.msg_timer == 0:
                self.clear_top()
                self.msg_timer = -1
            if self.wampus_touched:
                self._pace_phase = None
                yield from self.wampus_caught()
            elif self.button_pressed():
                self._pace_phase = None
                yield from self.press_on_plot()
            elif modding.buildings() and self.pads.pressed(self.pad, Button.START):
                self._pace_phase = None
                yield from self.build_on_plot()          # (mods: a building)
            else:
                held = sum(b for b in (RIGHT, LEFT, DOWN, UP)
                           if self.pads.held(self.pad, Button(b)))
                if held:
                    self.walk(held)
                elif self.mule is not None:
                    self.mule.follow = 0
            if in_town_square(self.walker.x, self.walker.y, self.colony):
                self._pace_phase = None
                middle = town_places(self.colony)[1]
                st.town_exit = TownExit.RIGHT if self.walker.x >= middle else TownExit.LEFT
                st.sync_player()
                return True

    def walk(self, directions: int) -> None:
        """One frame of walking. Turning to a new direction takes a frame
        first; the edges of the map stop the player; the terrain sets the
        speed. The M.U.L.E. is told which way to follow."""
        st, w, mule = self.state, self.walker, self.mule
        if mule is not None:
            mule.follow = 0
        if directions & st.walk_direction == 0:
            self.face(w, directions)
            st.walk_direction = directions
            return
        nx = w.x + (1 if directions & RIGHT else 0) - (1 if directions & LEFT else 0)
        ny = w.y + (1 if directions & DOWN else 0) - (1 if directions & UP else 0)
        left, right, top, bottom = self.layout.bounds
        if not (left <= nx < right and top <= ny < bottom):
            self.face(w, directions)
            st.walk_direction = directions
            return
        self.speed = step_mask, anim_mask, anim_shift = terrain_speed(self.colony, w.x, w.y)
        moves, step = walk_step(self.app.ticks, step_mask, anim_mask, anim_shift)
        species = int(self.player.species)
        reach = 6 if mule is not None and mule.facing & DOWN else 12
        if directions & RIGHT:
            if moves:
                w.x += 1
                w.graphic, w.flip = gfx.map_walking(species, True, step), True
            if mule is not None and mule.x + reach < w.x:
                mule.follow |= RIGHT
        if directions & LEFT:
            if moves:
                w.x -= 1
                w.graphic, w.flip = gfx.map_walking(species, True, step), False
            if mule is not None and w.x < mule.x:
                mule.follow |= LEFT
        if directions & DOWN:
            if moves:
                w.y += 1
                w.graphic, w.flip = gfx.map_walking(species, False, step), False
            if mule is not None and w.y - 4 >= mule.y:
                mule.follow |= DOWN
        if directions & UP:
            if moves:
                w.y -= 1
                w.graphic, w.flip = gfx.map_walking(species, False, step), False
            if mule is not None and mule.y - 4 >= w.y:
                mule.follow |= UP

    def face(self, w: Walker, directions: int) -> None:
        species = int(self.player.species)
        for bit in (RIGHT, LEFT, DOWN, UP):
            if directions & bit:
                w.graphic = gfx.map_standing(species, bit in (RIGHT, LEFT))
                w.flip = bit == RIGHT
        if self.mule is not None:
            self.mule.follow = 0

    # ------------------------------------------------------------ plots
    def press_on_plot(self) -> Iterator[None]:
        """The button on the map: install, swap, pick up a M.U.L.E., or mark
        the plot for an office."""
        st, colony = self.state, self.colony
        self.message_pause = True
        plot = plot_under(colony, self.walker.x, self.walker.y)
        mine = plot is not None and plot.owner is self.player
        sampling = not st.leading_mule and st.errand is Errand.ASSAY
        if plot is None or not (mine or sampling):
            self.show_message(Msg.NOT_YOUR_PLOT)
            self.mule_runs_away()
            st.marked_plot, st.marked_this_trip = None, False
            self.note("not your plot", plot=None if plot is None else plot.index)
            yield from self.message_shown(ERROR_MESSAGE_TIME)
            return
        st.marked_plot = plot
        if not st.leading_mule and st.errand is not None:
            if st.marked_this_trip:
                self.show_message(Msg.ONE_PLOT_PER_TRIP)
                yield from self.message_shown(ERROR_MESSAGE_TIME)
                return
            st.marked_this_trip = True
            self.show_message(Msg.MARKED_FOR_SALE if st.errand is Errand.LAND_SALE else Msg.SAMPLE_READY_TO)
            self.screen.text(2, TOP_ROW + 1, map_message(Msg.RETURN_TO_OFFICE))
            self.note("marked", plot=plot.index, errand=st.errand.name)
            yield from self.message_shown(GOOD_MESSAGE_TIME)
            return
        if plot.outfit is None and not st.leading_mule:
            self.show_message(Msg.NEED_A_MULE)
            yield from self.message_shown(ERROR_MESSAGE_TIME)
            return
        swap = False
        if plot.outfit is not None:
            if st.leading_mule:
                swap = True
            elif self.mule is not None:          # the last one is still running off
                self.message_pause = False
                return
            else:                                # pick the plot's M.U.L.E. up
                x, y = marker_position(plot)
                self.mule = Walker(x, y, gfx.mule_standing(True), facing=RIGHT)
                self.tasks.append(self.mule_task())
                st.leading_mule, swap = True, True
                yield
        if st.outfit is not None and st.outfit >= Good.SMITHORE and plot.is_river:
            self.show_message(Msg.NO_MINING_IN_THE)
            yield from self.message_shown(ERROR_MESSAGE_TIME)
            return
        plot.outfit, st.outfit = st.outfit, plot.outfit
        if not swap:
            st.leading_mule = False
            if self.mule is not None:
                self.mule.mode = "vanish"
        st.sync_player()
        self.redraw_plot(plot)
        self.note("install" if not st.leading_mule else "swap", plot=plot.index,
                  outfit=None if plot.outfit is None else plot.outfit.name,
                  leading=None if st.outfit is None else st.outfit.name)
        self.show_message(Msg.TRANSFERING_MULE if st.leading_mule else Msg.MULE_INSTALLED)
        yield from self.message_shown(GOOD_MESSAGE_TIME)

    def build_on_plot(self) -> Iterator[None]:
        """(Mods) Start on the map: buy the mod's building and put it on the
        player's own plot under them."""
        building = modding.buildings()[0]
        self.message_pause = True
        plot = plot_under(self.colony, self.walker.x, self.walker.y)
        price = building.price(self.colony, self.player)
        if plot is None or plot.owner is not self.player:
            problem = map_message(Msg.NOT_YOUR_PLOT)
        elif plot.building is not None:
            problem = f"{building.name} ALREADY BUILT"
        else:
            problem = building.refusal(self.colony, self.player, plot)
            if problem is None and world_store.spendable_money(self.colony, self.player) < price:
                problem = map_message(Msg.NOT_ENOUGH_MONEY)
        self.clear_top()
        if problem is not None:
            self.screen.text(2, TOP_ROW, problem)
            self.screen.text(2, TOP_ROW + 1, f"{building.name} COSTS ${price}")
            self.note("build refused", plot=None if plot is None else plot.index, why=problem)
            yield from self.message_shown(ERROR_MESSAGE_TIME)
            return
        self.player.money -= price
        plot.building = building.id
        self.redraw_plot(plot)
        self.screen.text(2, TOP_ROW, f"{building.name} BUILT FOR ${price}")
        self.note("build", plot=plot.index, building=building.id, cost=price)
        yield from self.message_shown(GOOD_MESSAGE_TIME)

    def message_shown(self, time: int) -> Iterator[None]:
        self.msg_timer = time
        yield from self.wait(MESSAGE_PAUSE)
        self.message_pause = False

    def mule_runs_away(self) -> None:
        """Pressing the button where you may not: the M.U.L.E. escapes."""
        st = self.state
        if not st.leading_mule:
            return
        if self.mule is not None:
            self.mule.mode = "run"
        st.leading_mule, st.outfit = False, None
        st.sync_player()
        self.note("mule escaped")

    # ------------------------------------------------------------ map tasks
    def clock_task(self) -> Iterator[None]:
        """The clock bar: redrawn once a second from the time left."""
        while True:
            t = self.state.turn_time
            if t < 0 or t >> 1 == 0:
                break
            self.clock_height = min(t >> 1, MAX_TIMER_BAR)
            yield from self.wait(60)
        self.clock_height = 0

    def mule_task(self) -> Iterator[None]:
        """The M.U.L.E. follows the player a step behind; it vanishes when
        installed and runs off to the right when it escapes."""
        while True:
            yield
            mule = self.mule
            if mule is None:
                return
            if mule.mode == "vanish":
                self.mule = None
                return
            if mule.mode == "run":
                mule.follow = RIGHT
                self.mule_step(running=True)
                self.mule_step(running=True)
                if self.off_the_picture(mule):
                    self.mule = None
                    return
                continue
            self.mule_step(running=False)

    def off_the_picture(self, thing) -> bool:
        """Has a runaway M.U.L.E. left the picture? x 0x100 or y 0xF0 in the
        original; a mod's bigger map's picture is wider and taller (it used to
        vanish in the middle of it)."""
        columns, rows = self.layout.screen_tiles
        return thing.x >= 8 * columns or thing.y >= 8 * rows

    def mule_step(self, running: bool) -> None:
        mule = self.mule
        bits = mule.follow
        if bits == 0 or bits & mule.facing == 0:
            for bit in (RIGHT, LEFT, DOWN, UP):
                if (bits or mule.facing) & bit:
                    mule.graphic = gfx.mule_standing(bit in (RIGHT, LEFT))
                    mule.flip = bit == LEFT
            mule.facing = bits
            return
        step_mask, anim_mask, anim_shift = self.speed
        if running:
            anim_mask, anim_shift = RUNAWAY_ANIMATION
        moves, step = walk_step(self.app.ticks, step_mask, anim_mask, anim_shift)
        moves = moves or running
        if not moves:
            return
        if bits & RIGHT:
            mule.x += 1
            mule.graphic, mule.flip = gfx.mule_walking(True, step), False
        if bits & LEFT:
            mule.x -= 1
            mule.graphic, mule.flip = gfx.mule_walking(True, step), True
        if bits & DOWN:
            mule.y += 1
            mule.graphic, mule.flip = gfx.mule_walking(False, step), False
        if bits & UP:
            mule.y -= 1
            mule.graphic, mule.flip = gfx.mule_walking(False, step), False

    def stop_map_tasks(self) -> None:
        self.tasks = []
        self.walker = None
        self.mule = None
        self.wampus_visible = False
        self.clock_height = 0

    # ------------------------------------------------------------ the wampus
    def place_wampus(self) -> None:
        """The wampus hides at one of the spots of a random mountain
        (world.events.place_wampus)."""
        spot = events.place_wampus(self.colony)
        spot = modding.adjusted("wampus_hiding_place", spot, self.colony, self.walker_xy())
        self.wampus_x, self.wampus_y = spot.x, spot.y
        self.wampus_timer = 2
        self.wampus_touched = False
        self.wampus_visible = False

    def walker_xy(self) -> tuple[int, int] | None:
        return None if self.walker is None else (self.walker.x, self.walker.y)

    def near_wampus(self) -> bool:
        """Is the player touching the wampus (to catch it; it does not blink
        into sight there)? A mod may widen or narrow the area
        (``wampus_catch_area``)."""
        w = self.walker
        left, right, top, bottom = modding.adjusted("wampus_catch_area", WAMPUS_CATCH_AREA, self.colony)
        return (self.wampus_x + left <= w.x < self.wampus_x + right
                and self.wampus_y + top <= w.y < self.wampus_y + bottom)

    def wampus_visible_time(self, steps: int) -> int:
        """Steps the wampus stays in sight (a mod: ``wampus_visible_time``)."""
        return max(1, min(0xFF, int(modding.adjusted("wampus_visible_time", steps, self.colony))))

    def wampus_hidden_time(self, steps: int) -> int:
        """Steps the wampus stays out of sight (a mod: ``wampus_hidden_time``)."""
        return max(0, min(0xFF, int(modding.adjusted("wampus_hidden_time", steps, self.colony))))

    def wampus_blocked(self) -> bool:
        """The wampus does not show where it would sit on a plot marker. The
        original means the marker of the plot under the wampus, but it looks
        at sprite number <plot index> of its sprite table, where the plot
        markers start at number 19 (MARKER_SPRITE_BASE): so it finds the
        marker of the plot 19 before it (an owned plot), and for plots 0-18
        one of the moving objects (not modelled here: the clock bar, the
        player, a M.U.L.E., hardly ever beside the wampus). The first
        player's plots are skipped."""
        colony = self.colony
        plot = plot_under(colony, self.wampus_x, self.wampus_y)
        if plot is None or (plot.owner is not None and plot.owner.number == 0):
            return False
        if plot.index < MARKER_SPRITE_BASE or not colony.shape.is_original:
            return False                    # (a mod's bigger map has no such sprite table)
        marked = colony.plot(plot.index - MARKER_SPRITE_BASE)
        if marked.owner is None:
            return False
        mx, my = marker_position(marked)
        return mx - 8 < self.wampus_x <= mx + 8 and my - 8 < self.wampus_y <= my + 8

    def wampus_seen(self) -> bool:
        """Is the wampus in sight, to be drawn and caught? It is whenever it
        has blinked into sight, unless a mod hides it (the ``wampus_shows``
        adjust, e.g. one catch a turn). A hidden wampus still blinks and
        moves as it would (the same random numbers), only unseen."""
        return self.wampus_visible and modding.adjusted(
            "wampus_shows", True, self.colony, self.player, self.state.wampus_catches)

    def wampus_task(self) -> Iterator[None]:
        """Now and then the wampus blinks into sight on a mountain for a
        moment; after a few blinks it may move to another mountain."""
        colony, st = self.colony, self.state
        while True:
            blinks = random_below(colony, 3) + 3
            while True:
                if (self.wampus_touched or self.message_pause or not self.on_map
                        or st.leading_mule or st.errand is not None or self.button_pressed()):
                    yield
                    continue
                if self.near_wampus() and self.wampus_seen():
                    self.wampus_touched = True
                    yield
                    break
                dodge = modding.adjusted("wampus_dodge", None, colony, (self.wampus_x, self.wampus_y),
                                         self.walker_xy(), self.wampus_seen())
                if dodge is not None:            # (a mod: it slips away to another spot)
                    self.wampus_x, self.wampus_y = dodge.x, dodge.y
                    self.wampus_visible = False
                    self.wampus_timer = self.wampus_hidden_time(4)
                if self.wampus_timer == 0:
                    pause = random_byte(colony) & 3
                    if not self.wampus_visible and not self.near_wampus() and not self.wampus_blocked():
                        self.wampus_visible = True
                        if self.wampus_seen():
                            play_effect(self.app, WAMPUS_APPEAR)
                        self.wampus_timer = self.wampus_visible_time(pause + 1)
                        blinks = (blinks - 1) & 0xFF
                    else:
                        self.wampus_visible = False
                        self.wampus_timer = self.wampus_hidden_time(pause + 4)
                        if blinks == 0 and random_byte(colony) < 0x80:
                            self.place_wampus()
                            blinks = random_below(colony, 3) + 3
                self.wampus_timer = (self.wampus_timer - 1) & 0xFF
                yield from self.wait(WAMPUS_STEP)

    def wampus_caught(self) -> Iterator[None]:
        colony = self.colony
        self.wampus_timer = 0xFF
        reward = wampus_reward(colony, self.player)
        self.state.wampus_catches += 1
        self.note("wampus", reward=reward)
        self.clear_top()
        message = TopMessage(self.screen, f"{WAMPUS_CAUGHT}{reward}{WAMPUS_FREE}", MESSAGE_RIGHT)
        while True:
            yield from self.wait(WAMPUS_MESSAGE_STEP)
            message.step()
            if self.read_ab():               # a press new since the last look
                break
            if message.done:
                message.done = False
                self.screen.text(2, TOP_ROW + 1, PRESS_TO_RESUME)
        self.clear_top()
        yield
        self.wampus_visible = False
        self.place_wampus()
        self.wampus_timer = self.wampus_hidden_time(random_below(colony, 0x40))

    # ------------------------------------------------------------ computers
    def computer_turn(self) -> Iterator[None]:
        st, colony = self.state, self.colony
        self.clear_top()
        for _ in range(COMPUTER_START_WAIT):
            yield
            if self.second_ticks == 0:
                self.blink()
            self.tick()
        start_computer_turn(colony, self.player)
        first = True
        while True:
            # Weighing up a M.U.L.E. (the original forecasts the prices) takes
            # the original more than a frame: its counter misses one or more.
            thinking = computer_weighs_mules(colony, self.player, st.turn_time)
            if first or thinking:
                for _ in range(thinking_frames(colony) if thinking else 1):
                    self.thinking = thinking
                    yield
            first = False
            action = next_computer_action(colony, self.player, st.turn_time)
            if action is None:
                break
            plot = action.plot
            self.note("computer " + action.kind, plot=plot.index,
                      outfit=None if action.outfit is None else action.outfit.name)
            if action.kind == "assay":
                self.clear_top()
                self.screen.text(3, TOP_ROW, f"{CRYSTITE_LEVELS_MAP[min(plot.crystite, 3)]}{CRYSTITE_FOUND_MAP}")
                wait = COMPUTER_ASSAY_WAIT
            else:
                self.redraw_plot(plot)
                if action.from_plot is not None:          # (mods) a M.U.L.E. moved
                    self.redraw_plot(action.from_plot)
                wait = COMPUTER_PLOT_WAIT
                st.turn_time -= action.time_cost      # walking there: before the wait
            self.flag = plot_object_position(plot.column, plot.row)
            yield
            for _ in range(wait):
                yield
                if self.second_ticks == 0:
                    self.blink()
                self.tick()
            self.flag = None
            if action.kind == "assay":
                st.turn_time -= action.time_cost      # an assay: after the wait
        yield from self.computer_hunt()
        self.on_map = True
        if not thinking:
            yield
        if st.turn_time < 0:
            yield from self.time_has_run_out()
        else:
            yield from self.gamble()

    def computer_hunt(self) -> Iterator[None]:
        """(Mods) a computer whose strategy hunts the wampus (world/wampus.py),
        frame by frame as ai.development_turn: shown where it waits and
        where the wampus shows."""
        st = self.state
        hunt = world_wampus.start_hunt(self.colony, self.player)
        while hunt is not None and st.turn_time > 0:
            step = hunt.step(st.turn_time)
            if step.over:
                break
            st.turn_time -= step.charge
            if hunt.at is not None:
                self.flag = plot_object_position(hunt.at.column, hunt.at.row)
            self.wampus_x, self.wampus_y, self.wampus_visible = hunt.w.x, hunt.w.y, hunt.w.visible
            if step.reward is not None:
                st.wampus_catches += 1
                self.note("computer wampus", reward=step.reward, plot=step.mountain.index)
            self.tick()
            yield
            if self.second_ticks == 0:
                self.blink()
        self.flag = None
        self.wampus_visible = False

    # ------------------------------------------------------------ the end
    def time_has_run_out(self) -> Iterator[None]:
        st = self.state
        self.show_message(Msg.TIME_HAS_RUN_OUT)
        st.turn_time -= 1
        st.time_ran_out = True
        self.note("time has run out")
        self.lose_mule()
        self.walker = None
        self.tasks = [t for t in self.tasks if t.__name__ != "wampus_task"]
        self.wampus_visible = False
        yield from self.wait(TIME_OUT_WAIT)

    def lose_mule(self) -> None:
        """A M.U.L.E. still in tow when the turn ends goes back where it came from."""
        st = self.state
        if self.mule is not None and self.mule.mode == "follow":
            self.mule.mode = "vanish"
        st.leading_mule, st.outfit = False, None
        st.sync_player()

    def gamble(self) -> Iterator[None]:
        """The pub: the turn ends with gambling winnings."""
        st = self.state
        self.clear_top()
        won = pub_winnings(self.colony, self.player, st.turn_time)
        st.gambled = won
        self.note("pub", won=won, time=st.turn_time)
        self.screen.text(2, TOP_ROW, f"{PUB_WON}{won}{PUB_GAMBLING}")
        for _ in range(PUB_WAIT):
            yield
        while song_playing(self.app, PUB_SONG):
            yield

    def end_of_turn(self) -> Iterator[None]:
        self.clear_top()
        if self.on_map:
            self.lose_mule()
            self.stop_map_tasks()
            yield
        self.redraw_map()
        if self.turn_follows:              # built for the next turn: the picture is off
            frames = map_build_frames(self.colony)
            self.screen.visible, self.building = False, frames
            yield from self.wait(frames)
            self.screen.visible = True
        else:
            # After the round's last turn the original builds the map the same
            # way, but production (scenes/production.py) goes on with it.
            self.screen.visible, self.building = False, 1
        self.blink_white = True
        self.blink()                       # back to the player's colour
        self.finish()

    def finish(self) -> None:
        self.on_map = False
        self.stop_map_tasks()
        self.finished = True
        self.note("turn over", money=self.player.money)
        if self.on_done is not None:
            self.on_done()
