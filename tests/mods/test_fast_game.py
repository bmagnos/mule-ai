"""The fast game mod (mods/fast_game): the game's frames run faster than
they are shown, phase by phase (``ModSetup.pace``), so the game itself is the
same; a human's turn clock runs on the seconds shown (``turn_clock``). With
it off, one frame a step and the original's clock."""
from __future__ import annotations

import os
import sys

import pytest

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.engine.scene import Scene
from mule_game.scenes.town import TownScene
from mule_game.scenes.town_world import TurnState
from mule_game.world.model import Difficulty, Player, PlayerColor

from test_town import hold, into_town, make_app

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tools"))
from human_bot import BotApp  # noqa: E402

FAST = "fast_game"


class Phased(Scene):
    """A scene in a given phase; counts its frames."""

    def __init__(self, app, phase, frames_in_phase=None):
        super().__init__(app)
        self.phase, self.left, self.frames = phase, frames_in_phase, 0

    @property
    def pace_phase(self):
        return self.phase

    def update(self):
        self.frames += 1
        if self.left is not None:
            self.left -= 1
            if self.left <= 0:
                self.phase = None


def paced(phase, settings=None, watching=False):
    app = App(headless=True, mods=[FAST], mod_settings={FAST: settings or {}})
    app.watching = watching
    return modding.frame_pace(app, Phased(app, phase))


def test_with_the_mod_off_every_step_is_one_frame():
    app = App(headless=True)
    for phase in list(modding.PACE_PHASES) + [None]:
        assert modding.frame_pace(app, Phased(app, phase)) == 1
    app.switch_to(Phased(app, "walk"))
    for _ in range(10):
        app.step()
    assert app.frame == app.steps == 10
    assert TurnState(Player(PlayerColor.BLUE)).clock_steps(None, None) == 1


@pytest.mark.parametrize("phase,pace", [
    ("land_grant", 2), ("auction", 2), ("auction_idle", 4), ("auction_status", modding.INSTANT),
    ("auction_hold", 1), ("intro", 2), ("walk", 2), ("computer_turn", modding.INSTANT),
    ("event", 4), ("reveal", modding.INSTANT), ("results", 2), ("parade", modding.INSTANT), (None, 1)])
def test_the_paces_by_phase(phase, pace):
    assert paced(phase) == pace


def test_the_settings_change_the_paces():
    assert paced("walk", {"speed": 3}) == 3 and paced("auction_idle", {"speed": 3}) == 6
    assert paced("event", {"events": 8}) == 8
    assert paced("reveal", {"production": False}) == 4
    assert paced("computer_turn", {"computers": False}) == 2
    assert paced("computer_turn", watching=True) == 2          # (a watched game: something to watch)


def test_a_paced_step_runs_whole_frames_with_the_buttons_held():
    app = App(headless=True, mods=[FAST], pads_script=[[int(Button.A), 0, 0, 0]] * 100)
    scene = Phased(app, "walk")
    seen = []
    scene.update = lambda: seen.append((app.pads.held(0, Button.A), app.pads.pressed(0, Button.A)))
    app.switch_to(scene)
    for _ in range(5):
        app.step()
    assert app.steps == 5 and app.frame == 10
    assert seen[0] == (True, True) and all(s == (True, False) for s in seen[1:])


def test_an_instant_stretch_runs_until_the_phase_ends_in_one_step():
    app = App(headless=True, mods=[FAST])
    scene = Phased(app, "parade", frames_in_phase=500)
    app.switch_to(scene)
    app.step()
    assert scene.frames == 500 and app.steps == 1
    app.step()
    assert scene.frames == 501


def test_the_turn_clock_carries_its_fractions():
    walking = Phased(App(headless=True, mods=[FAST]), "walk")
    st = TurnState(Player(PlayerColor.BLUE, is_computer=False))
    steps = [st.clock_steps(None, walking) for _ in range(12)]
    assert sum(steps) == 10 and set(steps) == {0, 1}           # 1 / (2 x 0.6) a frame
    computer = TurnState(Player(PlayerColor.BLUE, is_computer=True))
    assert computer.clock_steps(None, walking) == 1


@pytest.mark.parametrize("mods,shown_per_second", [([], 60), ([FAST], 36)])
def test_a_town_second_lasts_turn_time_of_the_originals_shown_frames(mods, shown_per_second):
    """Standing on the street (60 PCT): a town second is 36 frames shown."""
    app = make_app()
    app.set_mods(mods)
    into_town(app)
    town = app.scene
    assert isinstance(town, TownScene) and town.pace_phase == "walk"
    start = town.town_time
    while town.town_time == start:
        hold(app, 0)
    first = app.steps
    while town.town_time == start - 1:
        hold(app, 0)
    assert abs(app.steps - first - shown_per_second) <= 1


def test_a_game_of_computers_is_the_same_game_in_fewer_steps():
    """No human (and no watching): every phase paced, the same game."""
    results = []
    for mods in ([], [FAST]):
        app = BotApp(mods=mods, difficulty=Difficulty.BEGINNER, humans=0)
        r = app.play()
        results.append((r, [(p.money, dict(p.goods)) for p in app.colony.players],
                        [(pl.owner.number if pl.owner else None, pl.outfit) for pl in app.colony.all_plots()]))
    (plain, *rest_plain), (fast, *rest_fast) = results
    assert rest_plain == rest_fast
    assert plain["frames"] == fast["frames"] == plain["steps"]
    assert fast["steps"] < plain["steps"] * 0.45


def test_a_human_game_with_the_mod_plays_through_faster():
    plain = BotApp(difficulty=Difficulty.BEGINNER).play()
    fast = BotApp(mods=[FAST], difficulty=Difficulty.BEGINNER).play()
    assert plain["round"] == fast["round"] == 6
    assert fast["mules"] >= 3
    assert fast["steps"] < plain["steps"] * 0.6


@pytest.mark.parametrize("others", [
    ["big_colony"], ["big_colony", "ai_personalities"], ["colony_stock"], ["ai_personalities"],
    ["species_abilities", "factory", "terrain", "crystite_market"],
    ["golden_wampus", "wampus_difficulty", "one_wampus_per_turn", "output_cap", "uncapped_prices"]])
def test_with_other_mods_two_rounds_play_through(others):
    settings = {"big_colony": {"players": 8, "map": "large"}} if "big_colony" in others else {}
    app = BotApp(mods=[FAST] + others, mod_settings=settings, difficulty=Difficulty.STANDARD)
    if "big_colony" in others:
        assert len(app.colony.players) == 8 and app.colony.shape.columns > 9
    from mule_game.scenes import rounds
    rounds.start_game(app)
    names = set()
    while app.colony.round < 3 and app.steps < 60_000:
        app.step()
        names.add(type(app.scene).__name__)
    assert app.colony.round >= 3, names
    assert {"LandGrantScene", "TownScene", "ProductionScene", "GoodsAuctionScene", "StatusScene"} <= names
    assert len(modding._active.paces) == 1


def test_a_saved_choice_with_the_removed_mods_loads(tmp_path):
    path = tmp_path / "mods_enabled.toml"
    path.write_text('enabled = ["skip_computer_turns", "fast_trading", "fast_game"]\n\n'
                    '[settings.fast_trading]\nspeed = 3\n\n[settings.skip_computer_turns]\nmode = "press"\n')
    assert modding.load_choice(str(path)) == [FAST]
    settings = modding.load_settings(str(path))
    assert "fast_trading" not in settings and settings[FAST]["turn_time"] == 60
    modding.activate(modding.load_choice(str(path)), settings)
    assert modding.enabled() == [FAST]
