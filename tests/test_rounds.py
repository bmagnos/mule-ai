"""Tests of the round flow and the round screens (land grant, production,
events, status), run headless with the real App, Screen and world rules.
Only the screens of other owners that the flow merely passes through
(development turns, auctions, the title) are replaced by one-frame stand-ins."""
from __future__ import annotations

import numpy as np
import pytest

from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.engine.scene import Scene
from mule_game.scenes import rounds, world_calls
from mule_game.scenes.arrival import LandingScene
from mule_game.scenes.land_grant import BUILD_FRAMES, PAUSE_BEFORE_SWEEP, LandGrantScene
from mule_game.scenes.production import ProductionScene
from mule_game.scenes.status import MessageScroller, StatusScene
from mule_game.world import planet
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, RoundEvent, Species
from mule_game.world.rng import Random

A_EVERY_OTHER_FRAME = [[Button.A if f % 2 else 0, 0, 0, 0] for f in range(200_000)]
NOBODY = [[0, 0, 0, 0]] * 200_000


def make_app(pads=NOBODY, difficulty=Difficulty.BEGINNER, humans=1) -> App:
    app = App(headless=True, pads_script=pads, mute=True)
    species = [Species.HUMANOID, Species.MECHTRON, Species.PACKER, Species.FLAPPER]
    players = [Player(color=PlayerColor(i), species=species[i], is_computer=i >= humans)
               for i in range(4)]
    app.colony = Colony(difficulty=difficulty, players=players, rng=Random.power_on())
    planet.new_game(app.colony)
    return app


class StandIn(Scene):
    """Another owner's screen: logs itself and is done after one frame."""

    def __init__(self, app, label, on_done=None):
        super().__init__(app)
        self.label, self.on_done = label, on_done

    def script(self):
        self.app.log.append(self.label)
        yield
        (self.on_done or (lambda: rounds.continue_game(self.app)))()


@pytest.fixture
def stand_ins(monkeypatch):
    monkeypatch.setattr(world_calls, "development_turn_scene",
                        lambda app, p, done, **_: StandIn(app, f"turn {p}", done))
    monkeypatch.setattr(world_calls, "goods_auction_scene",
                        lambda app, g, done: StandIn(app, f"auction {g.name}", done))
    monkeypatch.setattr(world_calls, "land_auction_scene", lambda app: None)
    monkeypatch.setattr(world_calls, "title_scene", lambda app: StandIn(app, "title"))


def run_scene(app, scene_class, *args, limit=20_000) -> int:
    """Run one scene to its end; returns the frames it took."""
    finished = []
    app.switch_to(scene_class(app, *args, lambda: finished.append(app.frame)))
    start = app.frame
    app.run_until(lambda: bool(finished), limit=limit)
    assert finished, f"{scene_class.__name__} did not finish"
    return finished[0] - start


# --- the flow -----------------------------------------------------------------

def test_a_beginner_game_has_six_rounds_then_returns_to_the_title(stand_ins):
    app = make_app(A_EVERY_OTHER_FRAME)
    app.log = []
    seen = []
    switch = app.switch_to
    app.switch_to = lambda scene: (seen.append(type(scene).__name__), switch(scene))
    rounds.start_game(app)
    app.run_until(lambda: "title" in app.log, limit=300_000)
    assert app.colony.round == 6
    assert seen[:4] == ["LandingScene", "StatusScene", "ShipLeavingScene", "LandGrantScene"]
    assert seen.count("StatusScene") == 7                  # #0 .. #6
    assert seen.count("ProductionScene") == 6
    auctions = [entry for entry in app.log if entry.startswith("auction")]
    assert auctions[:4] == ["auction SMITHORE", "auction CRYSTITE", "auction FOOD", "auction ENERGY"]
    assert len(auctions) == 24
    assert len([e for e in app.log if e.startswith("turn")]) == 24


def test_turns_reverse_when_the_store_is_short_of_mules():
    app = make_app()
    app.colony.turn_order = [2, 0, 3, 1]
    flow = rounds.RoundFlow(app)
    app.colony.store.mules = 25
    assert flow.development_order() == [2, 0, 3, 1]
    app.colony.store.mules = 7
    assert flow.development_order() == [1, 3, 0, 2]


# --- the ship -------------------------------------------------------------------

def test_landing_takes_the_original_time():
    """The original: 532 frames from the new game to status #0
    (compare_title.py: pixel-identical frame by frame)."""
    app = make_app()
    frames = run_scene(app, LandingScene)
    assert frames == 2 + 14 + 2 + 1 + 60 + 175 + 51 + 30 + 150 + 10 + 30 + 6


# --- land grant -------------------------------------------------------------------

def test_land_grant_cursor_waits_four_times_the_grant_speed_per_plot(monkeypatch):
    monkeypatch.setattr(world_calls, "land_grant_targets", lambda c: {})
    app = make_app(humans=4)
    frames = run_scene(app, LandGrantScene)
    # blank while built, pause, 44 free plots x 32 frames, 120 at the end
    assert frames == BUILD_FRAMES + PAUSE_BEFORE_SWEEP + 44 * 32 + 120


def test_land_grant_claims(monkeypatch):
    app = make_app(humans=1)
    colony = app.colony
    target = colony.plot(30)
    monkeypatch.setattr(world_calls, "land_grant_targets", lambda c: {2: target})
    start = BUILD_FRAMES + PAUSE_BEFORE_SWEEP + 1
    app.pads_script = [[Button.A if start <= f < start + 8 else 0, 0, 0, 0] for f in range(5000)]
    run_scene(app, LandGrantScene)
    assert colony.plot(0).owner is colony.players[0]          # the human, on the first plot
    assert target.owner is colony.players[2]                  # the computer, on its target


# --- production -------------------------------------------------------------------

def give_mules(colony):
    for number in (0, 1, 2, 10, 11):
        plot = colony.plot(number)
        plot.owner, plot.outfit = colony.players[number % 4], Good.FOOD


def test_production_shows_the_marks(monkeypatch):
    app = make_app()
    colony = app.colony
    colony.round = 1
    give_mules(colony)
    monkeypatch.setattr(world_calls, "pick_round_event", lambda c: None)
    run_scene(app, ProductionScene)
    assert sum(colony.plot(n).production for n in (0, 1, 2, 10, 11)) > 0


@pytest.mark.parametrize("event", list(RoundEvent))
def test_every_round_event_plays_to_the_end(event, monkeypatch, tmp_path):
    app = make_app()
    colony = app.colony
    colony.round = 2
    give_mules(colony)
    monkeypatch.setattr(world_calls, "pick_round_event", lambda c: event)
    run_scene(app, ProductionScene, limit=6000)
    app.screenshot(str(tmp_path / f"{event.name}.png"))


# --- status -----------------------------------------------------------------------

def test_status_waits_for_every_human():
    app = make_app()
    scores = world_calls.compute_scores(app.colony)
    app.pads_script = [[Button.B if f >= 1500 else 0, 0, 0, 0] for f in range(5000)]
    frames = run_scene(app, StatusScene, scores)
    assert frames == 1500
    picture = app.screen.render()
    assert np.any(picture != picture[0, 0])


def test_message_scrolls_in_from_the_right():
    class Line:
        def __init__(self):
            self.cells = {}

        def text(self, col, row, text):
            for i, ch in enumerate(text):
                self.cells[col + i] = ch
    line = Line()
    scroller = MessageScroller("HELLO")
    scroller.step(line, 26)
    assert line.cells[28] == "H"
    for _ in range(26):
        scroller.step(line, 26)
    assert line.cells[2] == "H"
    steps = 0
    while not scroller.done:
        scroller.step(line, 26)
        steps += 1
    assert steps == 4
