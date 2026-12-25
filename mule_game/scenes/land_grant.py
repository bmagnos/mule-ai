"""The land grant: every player gets one free plot per round.

A cursor sweeps over the map, row by row, stopping on each free plot. The
first player to press A or B while it is on a plot gets that plot. Each
player can claim once; the grant ends when all four have claimed or the
cursor has passed the last plot. Computer players have picked their target
plot in advance (world/ai.py) and claim it when the cursor gets there; if
the cursor passes a target that someone else took, they pick again.

Timings (frames): the cursor waits 4 x the grant speed on each free plot
(Beginner 8, Standard 4, Tournament 3: 32, 16 or 12 frames), and a claim
holds it 8 x the grant speed. The players are checked one per frame, in
reverse turn order, so on a tie the player later in turn order wins. The
controllers are read (through the original's pausing input routine, so
Select pauses) only on the first of each four check frames.

A mod's bigger colony (more seats or another map, ``ai.is_original_colony``
false) reads the humans' controllers on every frame instead: with 8 seats the
original's way would look only every 8 frames, a short tap could be missed
and a press near the end of a stop would claim the next plot; there a press
claims the plot the cursor is on at once. Its computers always aim at a free
plot after the cursor, and when the plots run short the next computer
without one takes the next plot (world/ai.py ``free_target``).
"""
from __future__ import annotations

from ..engine.input import Button
from ..world import ai
from ..world.model import Difficulty
from . import world_calls
from .map_view import MapObject, MapScene, all_plots, is_town, plot_number, plot_object_position

GRANT_SPEED = {Difficulty.BEGINNER: 8, Difficulty.STANDARD: 4, Difficulty.TOURNAMENT: 3}
PLAYERS = 4                        # (the original's; a mod's bigger colony: ``self.players``)
BUILD_FRAMES = 39                  # map drawn, computer players' picks made (picture off)
BUILD_BUSY_FRAMES = 37             # the original busy meanwhile (its frame counter still)
PAUSE_BEFORE_SWEEP = 127


class LandGrantScene(MapScene):
    reads_pads_itself = True           # every 4 frames during the sweep (read_buttons)
    counts_lag_frames = True
    pace_phase = "land_grant"

    def __init__(self, app, then):
        super().__init__(app)
        self.then = then
        self.claimed: set[int] = set()        # player indices that have their plot
        self.cursor: MapObject | None = None
        self.cursor_next: tuple[int, int] | None = None
        self.just_claimed: set[tuple[int, int]] = set()
        self.players = max(len(app.colony.players), PLAYERS) if app.colony is not None else PLAYERS
        self.claim_pressed = [False] * self.players   # A/B newly down at the last read
        self.read_due = False                    # the next frame reads the controllers

    # --- who is who ------------------------------------------------------
    def is_computer(self, player: int) -> bool:
        return self.colony.players[player].is_computer

    def turn_order(self) -> list[int]:
        return list(self.colony.turn_order)

    # --- the sweep -------------------------------------------------------
    def script(self):
        colony = self.colony
        speed = GRANT_SPEED[colony.difficulty]
        self.screen.visible = False
        targets = self.plan_computer_picks()
        # the original takes this long to draw the map and let the computer
        # players choose (measured in the Beginner recording)
        self.busy(BUILD_BUSY_FRAMES)
        yield from self.wait(BUILD_FRAMES)
        self.draw_map()
        self.bottom_message(" LAND GRANT")
        self.top_message(" PRESS YOUR BUTTON^ TO SELECT A PLOT.")
        self.screen.visible = True
        yield from self.wait(PAUSE_BEFORE_SWEEP - 1)
        self.read_due = True
        yield

        plots = all_plots(colony)
        cursor = MapObject("gfx_grant_cursor", 0, 0, 0)
        self.cursor = cursor
        for number, plot in enumerate(plots):
            self.cursor_next = plot_object_position(plot.column, plot.row)
            if not is_town(plot) and plot.owner is None:
                self.objects["cursor"] = cursor
                yield from self.cursor_stops_on(plot, targets, speed, plots[number + 1:])
            if len(self.claimed) == self.players:
                break
            if number + 1 == len(plots):
                break
            self.update_computer_targets(targets, plots[number + 1], plots_left=len(plots) - number - 1)
        self.objects.pop("cursor", None)
        self.cursor = None
        yield from self.wait(120)
        self.then()

    def update(self) -> None:
        # The cursor moves on screen one frame after the sweep moves it (the
        # original builds the sprites for the next picture).
        if self.cursor is not None and self.cursor_next is not None:
            self.cursor.x, self.cursor.y = self.cursor_next
        self.hidden_markers.difference_update(self.just_claimed)   # likewise a new owner's marker
        self.just_claimed.clear()
        super().update()

    def plan_computer_picks(self) -> dict[int, object]:
        if not any(p.is_computer for p in self.colony.players):
            return {}
        return dict(world_calls.land_grant_targets(self.colony))

    @property
    def select_pauses(self) -> bool:
        # Select pauses only on the frames the controllers are read
        return self.read_due

    def cursor_stops_on(self, plot, targets, speed, plots_after):
        """The cursor rests on a free plot; players claim with A or B."""
        wanted_by = {p for p, target in targets.items() if target is plot and p not in self.claimed}
        timer = speed * 4
        if not ai.is_original_colony(self.colony):
            yield from self.responsive_stop(plot, wanted_by, speed, timer, plots_after)
            return
        while True:
            self.read_buttons()
            for check, player in enumerate(reversed(self.turn_order()), start=1):
                if player not in self.claimed and (player in wanted_by or self.claim_pressed[player]):
                    self.claim(player, plot)
                    yield from self.wait(speed * 8)
                    self.read_due = self.another_stop(plots_after)
                    yield
                    return
                timer -= 1
                # (after the fourth check the next frame reads again, on this
                # plot or, without a frame between, on the next free one)
                self.read_due = check == self.players and (timer > 0 or self.another_stop(plots_after))
                yield
                if timer <= 0:
                    return

    def responsive_stop(self, plot, wanted_by, speed, timer, plots_after):
        """(A bigger colony) the stop with every human's controller read on
        every frame: a press claims this plot at once (on a tie the player
        later in turn order, as the original); the computers claim on their
        check frames as the original's."""
        order = list(reversed(self.turn_order()))
        check = 0
        while True:
            self.read_buttons()
            pressing = [p for p in order if p not in self.claimed and self.claim_pressed[p]]
            player = order[check % len(order)]
            if not pressing and player not in self.claimed and player in wanted_by:
                pressing = [player]
            if pressing:
                self.claim(pressing[0], plot)
                yield from self.wait(speed * 8)
                self.read_due = self.another_stop(plots_after)
                yield
                return
            check += 1
            timer -= 1
            self.read_due = timer > 0 or self.another_stop(plots_after)     # (Select pauses then)
            yield
            if timer <= 0:
                return

    def another_stop(self, plots_after) -> bool:
        """Will the cursor stop on another plot after this one?"""
        return len(self.claimed) < self.players and any(
            not is_town(p) and p.owner is None for p in plots_after)

    def read_buttons(self) -> None:
        """The original reads every human's controller once per round of four
        checks (every 4 frames), on the frame the first player in reverse turn
        order is checked. A or B counts if it is down now and was up at the
        previous read: a tap between two reads is missed, and a button held
        down claims only once. Each player then acts on that read on their own
        check frame."""
        self.read_due = False
        A_OR_B = int(Button.A | Button.B)
        for player in range(self.players):
            if self.is_computer(player):
                self.claim_pressed[player] = False
                continue
            self.claim_pressed[player] = bool(self.pads.read(player) & A_OR_B)

    def claim(self, player: int, plot) -> None:
        plot.owner = self.colony.players[player]
        self.claimed.add(player)
        self.draw_plot_owner(plot)
        self.just_claimed.add((plot.column, plot.row))
        self.hidden_markers.add((plot.column, plot.row))

    def update_computer_targets(self, targets, next_plot, plots_left: int) -> None:
        """Before the cursor moves on: a computer whose target is behind the
        cursor picks again; and when there are only as many plots left as
        players without one, the next computer in turn order takes the next
        plot (if a human comes after it in the turn order)."""
        if not targets:
            return
        number = plot_number(next_plot)
        for player in range(self.players - 1, -1, -1):
            if not self.is_computer(player) or player in self.claimed:
                continue
            target = targets.get(player)
            if target is not None and plot_number(target) < number:
                targets[player] = world_calls.pick_best_plot(self.colony, player, next_plot)
        if self.players - len(self.claimed) >= plots_left:
            order = self.turn_order()
            if not ai.is_original_colony(self.colony):
                # (a mod's bigger colony: the next computer without a plot
                # takes it, so none is left out when the plots run short)
                waiting = [p for p in order if p not in self.claimed and self.is_computer(p)]
                if waiting:
                    targets[waiting[0]] = next_plot
                return
            position = len(self.claimed)
            player = order[position]
            if self.is_computer(player) and any(
                    not self.is_computer(later) for later in order[position + 1:]):
                targets[player] = next_plot
