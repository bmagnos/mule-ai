"""Watching the computers (mods/watch_computers): the player menu offers
only 0 PLAYERS; every seat is then a computer and the whole game plays
itself, through the game's own screens, from the title to the final scores,
with no button pressed after the menus, with the fast_game mod's speed-ups
(whole frames run per frame shown, so the game is the same). The watcher may
change the speed on top of that and pause anywhere. With the mod off, the
menu and the game are the original's."""
from __future__ import annotations

import pytest

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.scenes.land_grant import LandGrantScene
from mule_game.scenes.opponents import OpponentScene
from mule_game.scenes.setup import DifficultyScene, PlayerCountScene, SetupState
from mule_game.scenes.status import StatusScene
from mule_game.scenes.title import TitleScene
from mule_game.world.model import PlayerColor
from mule_game.world.rng import Random

WATCH = "watch_computers"
A, UP, START, SELECT = (int(b) for b in (Button.A, Button.UP, Button.START, Button.SELECT))
Z = [0, 0, 0, 0]
TITLE_WAIT = 300            # the title takes A after 21 + 254 frames
SCENE_LIMIT = 40_000        # no screen of a watched game lasts this long (none waits for a press)
GAME_LIMIT = 250_000        # a Beginner game: about 95,000 frames


def press(button, hold=6, then=30):
    return [[button, 0, 0, 0]] * hold + [Z] * then


def menus(players_up: int = 1, opponents: bool = False) -> list:
    """The title, then ``players_up`` presses of Up on the player menu (from
    1 PLAYER: one is 0 PLAYERS), A, and A on BEGINNER (and Start on the
    opponent screen)."""
    script = [Z] * TITLE_WAIT + press(A) + [Z] * 10
    for _ in range(players_up):
        script += press(UP)
    script += [Z] * 30 + press(A) + [Z] * 60 + press(A)
    if opponents:
        script += [Z] * 150 + press(START)
    return script


SCORES_SEEN = 90            # frames the watcher looks at a summary's scores before pressing A


def presses_on_the_scores(app) -> None:
    """The watcher presses A once a summary's scores have been up
    ``SCORES_SEEN`` frames (counted in the game's frames, so at any speed
    the same frame)."""
    buttons_for_frame = app._buttons_for_frame

    def buttons():
        row = list(buttons_for_frame())
        scene = app._next or app.scene
        if isinstance(scene, StatusScene) and scene.pace_phase is None:
            since = scene.__dict__.setdefault("scores_up_at", scene.frame)
            if SCORES_SEEN <= scene.frame - since < SCORES_SEEN + 3:
                row[0] = A
        return row
    app._buttons_for_frame = buttons


def watching_app(mods=(WATCH,), settings=None, seed=0, opponents=None, tmp_path=None, script=None,
                 press_on_scores=True) -> App:
    """An app on the title that will choose 0 PLAYERS (``opponents``: the
    opponent screen's choices, kept in a settings file in ``tmp_path``),
    whose watcher presses A on each summary."""
    app = App(headless=True, mute=True, mods=list(mods), mod_settings=settings,
              pads_script=script if script is not None else menus(opponents=opponents is not None))
    rng = Random.power_on()
    rng.skip(7919 * seed)                 # (another game for each seed)
    app.rng = rng
    if opponents is not None:
        path = str(tmp_path / "mods_enabled.toml")
        modding.save_opponents(opponents, {c: modding.default_opponent(c) for c in opponents}, path)
        app.mods_settings_path = path
        app.choose_opponents = True
    if press_on_scores:
        presses_on_the_scores(app)
    app.switch_to(TitleScene(app))
    return app


def play_to_the_end(app) -> dict:
    """Run until the game is over (back on the title); what was seen."""
    seen = {"scenes": [], "status": [], "longest": (0, None), "final": None}
    scene, start, frames, round_shown = None, 0, 0, 0
    while frames < GAME_LIMIT:
        app.step()
        frames += 1
        if app.scene is not scene:
            if scene is not None:
                length = frames - start
                if isinstance(scene, StatusScene):
                    seen["status"].append((round_shown, length))
                if length > seen["longest"][0] and not isinstance(scene, TitleScene):
                    seen["longest"] = (length, type(scene).__name__)
            scene, start = app.scene, frames
            round_shown = app.colony.round if app.colony is not None else 0
            seen["scenes"].append(type(scene).__name__)
            if isinstance(scene, TitleScene) and app.colony is not None:
                c = app.colony
                seen["final"] = (c.round, c.last_round)
                return seen
        assert frames - start < SCENE_LIMIT, f"{type(scene).__name__} hangs"
    raise AssertionError("the game did not end")


# --- the player menu ----------------------------------------------------------------

def test_with_the_mod_off_the_menu_is_the_original():
    app = App(headless=True)
    menu = PlayerCountScene(app, SetupState())
    assert modding.zero_players() is None
    assert menu.ITEMS == ("1 PLAYER", "2 PLAYERS", "3 PLAYERS", "4 PLAYERS")
    assert menu.cursor == 0 and menu.first_row == 8 and menu.item_rows == 4
    assert app.watch_speed == 1
    app.change_watch_speed(1)
    assert app.watch_speed == 1 and (app.picture() == app.screen.render()).all()


@pytest.mark.parametrize("seats", [4, 8])
def test_the_menu_offers_only_0_players(seats):
    mods = [WATCH] + (["big_colony"] if seats > 4 else [])
    app = App(headless=True, mods=mods, mod_settings={"big_colony": {"players": seats}} if seats > 4 else None)
    menu = PlayerCountScene(app, SetupState())
    assert menu.ITEMS == ("0 PLAYERS",) and menu.cursor == 0
    assert menu.cursor_spacing == 8 * menu.item_rows


def test_0_players_skips_the_controller_check_colours_and_species():
    app = watching_app()
    scenes = []
    app.run_until(lambda: (scenes.append(type(app.scene).__name__) or app.colony is not None), limit=2_000)
    assert "ColorPickScene" not in scenes and "SpeciesPickScene" not in scenes
    assert app.watching and app.colony.humans == []
    assert [p.color for p in app.colony.players] == list(PlayerColor.original())


def test_up_and_down_stay_on_0_players():
    app = watching_app(script=menus(players_up=3))
    app.run_until(lambda: app.colony is not None, limit=2_000)
    assert app.watching and app.colony.humans == []


@pytest.mark.parametrize("both", [False, True])
def test_a_watched_game_has_the_fast_games_speed_ups_once(both):
    from mods import fast_game
    mods = [WATCH, "fast_game"] if both else [WATCH]
    app = watching_app(mods=mods)
    assert len(modding._active.paces) == 1
    assert len(modding._active.adjusters["turn_clock"]) == 1
    assert fast_game.default_settings()["speed"] == 2
    app.run_until(lambda: app.colony is not None, limit=2_000)
    assert modding.frame_pace(app, LandGrantScene(app, lambda: None)) == 2


# --- a whole watched game -------------------------------------------------------------

@pytest.mark.parametrize("seed", [0, 1])
def test_a_0_player_game_plays_from_the_title_to_the_final_scores(seed):
    app = watching_app(seed=seed)
    seen = play_to_the_end(app)
    assert seen["final"] == (6, 6)
    assert app.colony.humans == []
    for name in ("LandingScene", "StatusScene", "LandGrantScene", "DevelopmentTurnScene",
                 "ProductionScene", "GoodsAuctionScene"):
        assert name in seen["scenes"], name
    # every summary waited for the watcher's press
    rounds = [r for r, _ in seen["status"]]
    assert rounds[-1] == 6 and set(range(7)) <= set(rounds)
    assert min(length for _, length in seen["status"]) > SCORES_SEEN
    assert app.watching is False                    # (the title: the watched game is over)


def test_a_summary_waits_for_the_watchers_button():
    app = watching_app(press_on_scores=False)
    app.run_until(lambda: isinstance(app.scene, StatusScene) and app.scene.pace_phase is None, limit=5_000)
    summary = app.scene
    app.run(3_000)
    assert app.scene is summary
    shown = "".join(chr(32 + t) for t in app.screen.tiles[27, :32])
    assert "PRESS ALL PLAYER BUTTONS" in shown            # (the original's prompt)
    app.pads_script = app.pads_script + [Z] * (app.power_on_frames - len(app.pads_script)) + press(A)
    app.run(10)
    assert app.scene is not summary


def test_a_0_player_game_with_the_opponents_mod_and_the_neural_champion(tmp_path):
    """The opponent screen comes up for all four seats; the choices (the
    Neural Champion among them) play the game through."""
    choices = {"blue": "neural", "green": "adaptive", "magenta": "cunning", "red": "helper"}
    app = watching_app(mods=("ai_personalities", WATCH), seed=2, opponents=choices, tmp_path=tmp_path)
    app.run_until(lambda: isinstance(app.scene, OpponentScene), limit=2_000)
    assert app.scene.colours == ["blue", "green", "magenta", "red"]
    assert app.scene.choice == choices
    seen = play_to_the_end(app)
    assert "OpponentScene" in seen["scenes"]
    assert seen["final"] == (6, 6)
    assert modding.opponent_choice(app.colony, app.colony.players[0]) == "neural"
    assert type(modding.computer_strategy(app.colony, app.colony.players[0])).__name__ != "NoneType"


def test_the_opponent_screen_has_room_for_8_computers(tmp_path):
    from mule_game.scenes.opponents import DESCRIPTION_LINES, LAST_DESCRIPTION_ROW, WATCH_HEADER
    for seats in (4, 8):
        mods = ["big_colony", "ai_personalities", WATCH] if seats > 4 else ["ai_personalities", WATCH]
        modding.activate(mods, {"big_colony": {"players": seats}} if seats > 4 else {})
        state = SetupState(rng=Random(), seats=seats, humans=0)
        state.colors, state.species = [None] * seats, [None] * seats
        scene = OpponentScene(App(headless=True), state, settings_path=str(tmp_path / "s.toml"))
        assert len(scene.colours) == seats
        rows = [scene.row(k) for k in range(len(scene.items))]
        assert rows == sorted(set(rows))
        top = scene.detail_row
        assert top % 2 == 1 and top >= rows[-1] + 2
        assert LAST_DESCRIPTION_ROW - (top + 3) + 1 >= DESCRIPTION_LINES
        col, _, text = WATCH_HEADER
        assert col + len(text) <= 31


# --- speed and pause ---------------------------------------------------------------

class FakeWindow:
    """Stands in for the window: no buttons, counts the pictures shown."""

    def __init__(self, speed_keys=()):
        self.shown = 0
        self.keys = list(speed_keys)

    def poll(self):
        return [0] * 8, True

    def play(self, samples):
        pass

    def present(self, rgb):
        self.shown += 1

    def wait_frame(self):
        return True

    def take_speed_keys(self):
        keys, self.keys = self.keys, []
        return keys

    def close(self):
        pass


def state_of(app) -> tuple:
    c = app.colony
    return (app.frame, app.power_on_frames, c.round,
            [(p.money, dict(p.goods)) for p in c.players],
            [(pl.owner.number if pl.owner else None, pl.outfit) for pl in c.all_plots()],
            (list(c.rng.table), c.rng.first, c.rng.second, c.rng.draws),
            app.screen.render().tobytes())


def to_the_end(app) -> None:
    for _ in range(GAME_LIMIT):
        app.run(1)
        if isinstance(app.scene, TitleScene) and app.colony is not None:
            return
    raise AssertionError("the game did not end")


@pytest.mark.parametrize("speed", [2, 8])
def test_faster_watching_is_the_same_game(speed):
    """With the watcher's speed on top of the fast game's (and a window, where
    an instant stretch runs a frame's time at most), the same game to the end."""
    plain = watching_app()
    to_the_end(plain)
    fast = watching_app(settings={WATCH: {"speed": speed}})
    fast._platform = window = FakeWindow()
    to_the_end(fast)
    assert state_of(fast) == state_of(plain)
    assert window.shown < plain.steps // speed + 1_000


def test_plus_and_minus_go_round_the_speeds_and_show_it():
    app = watching_app()
    app.run_until(lambda: app.colony is not None, limit=2_000)
    assert app.watch_speed == 1
    speeds = []
    for _ in range(4):
        app.change_watch_speed(1)
        speeds.append(app.watch_speed)
    assert speeds == [2, 4, 8, 1]
    app.change_watch_speed(-1)
    assert app.watch_speed == 8
    assert (app.picture() != app.screen.render()).any()      # the speed, on the picture
    app.run(120)
    assert (app.picture() == app.screen.render()).all()      # ... for a moment
    # the window's + and - presses
    app._platform = window = FakeWindow(speed_keys=[1])
    app.run(8)
    assert app.watch_speed == 1 and window.shown >= 1


def test_select_pauses_anywhere_and_a_goes_on():
    app = watching_app()
    app.run_until(lambda: app.colony is not None, limit=2_000)
    app.run(3_000)
    at = app.power_on_frames
    app.pads_script = [Z] * at + press(SELECT, hold=3, then=60) + press(A, hold=3, then=10)
    app.run(10)
    assert app.paused
    frame = app.frame
    app.run(50)
    assert app.paused and app.frame == frame
    assert (app.picture() != app.screen.render()).any()       # PAUSED
    app.run(10)
    assert not app.paused and app.frame > frame
