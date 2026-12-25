"""Production: the M.U.L.E.s work and the round's event happens.

After the last development turn every plot with a M.U.L.E. produces (the
amounts come from world/production.py; plots switched off by an energy
shortage produce nothing). Then, except in the last round, a random colony
event may strike (events.py), and the output is shown as marks appearing
one at a time on random plots. In the last round the transport ship comes
back instead. The screen stays for 4 seconds or until someone presses A or B.
"""
from __future__ import annotations

from . import events, world_calls
from .arrival import ship_landing
from .map_view import MapScene

SHOW_RESULTS_FRAMES = 240
# The last turn's map and the map built again before the event keep the
# original busy 26 frames and one more per round (measured on the Beginner
# recording, rounds 1-6: 27 to 32; the maps take longer as plots are owned),
# the first of them still in the last turn.
MAP_BUILDS_FRAMES = 26


class ProductionScene(MapScene):
    counts_lag_frames = True

    def __init__(self, app, then):
        super().__init__(app)
        self.then = then
        self.event = None
        # (for a mod's pace) the event and the maps before it, the marks
        # appearing, the marks all up
        self.pace_phase = "event"

    def script(self):
        colony = self.colony
        world_calls.run_production(colony)
        if colony.round >= colony.last_round:
            self.draw_map()
            yield from self.fade_in()
            yield
            self.top_message(" THE SHIP IS BACK!")
            yield
            yield from ship_landing(self)
            yield from self.show_production()
        else:
            # The original is still building the map the last turn began,
            # then builds it again to pick the event; its frame counter
            # stands still and the picture is off.
            frames = MAP_BUILDS_FRAMES + colony.round - 1
            self.screen.visible = False
            self.busy(frames)
            yield from self.wait(frames)
            self.draw_map()
            self.screen.visible = True
            self.event = world_calls.pick_round_event(colony)
            yield
            if self.event is not None:
                yield from events.play_round_event(self, self.event)
            else:
                yield from self.show_production()
        self.pace_phase = "results"
        yield from self.wait_or_button(SHOW_RESULTS_FRAMES)
        world_calls.settle_after_production(colony)
        self.then()

    def show_production(self):
        """The output marks appear one by one: a random plot is picked
        again and again, and gets its next mark if it has a M.U.L.E. and
        not all its marks yet, followed by a short random pause."""
        colony = self.colony
        if colony.round == 0:
            return
        self.bottom_message(f" PRODUCTION #{colony.round}")
        yield from self.wait(6)
        self.pace_phase = "reveal"
        for plot, marks, pause in world_calls.production_reveal_steps(colony):
            self.draw_mark(plot, marks)
            yield from self.wait(pause)
        self.pace_phase = "event"
