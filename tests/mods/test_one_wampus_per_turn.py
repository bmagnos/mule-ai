"""The one-wampus-a-turn mod (mods/one_wampus_per_turn): after a catch the
wampus stays out of sight for the rest of the player's turn, and shows again
on the next turn. Played in the real headless App, on the map."""
from __future__ import annotations

from mule_game import modding
from mule_game.engine.input import Button
from mule_game.scenes import development
from mule_game.scenes import town_sprites as gfx
from mule_game.scenes.development import DevelopmentTurnScene, Walker

import test_town as T
from test_factory import out_on_the_map


def catches(scene) -> list:
    return [d["reward"] for _, what, d in scene.state.log if what == "wampus"]


def hunt(app, scene, frames: int) -> None:
    """Chase the wampus for ``frames`` frames: stand off it until it blinks
    into sight (it does not show under the player), then step onto it; a
    catch's message is pressed away. The clock is held still."""
    st = scene.state
    home = (scene.walker.x, scene.walker.y)
    for _ in range(frames):
        st.turn_time = 100
        if scene.walker is not None and not scene.wampus_touched:
            if scene.wampus_visible:
                scene.walker.x, scene.walker.y = scene.wampus_x + 2, scene.wampus_y + 2
            else:
                scene.walker.x, scene.walker.y = home
        T.hold(app, Button.A if scene.wampus_touched and app.frame % 20 == 0 else 0)


def caught_once(app, mods=(), settings=None):
    modding.activate(list(mods), settings or {})   # (after the App: a headless App turns mods off)
    scene = out_on_the_map(app)
    for _ in range(40):
        hunt(app, scene, 100)
        if catches(scene):
            break
    assert len(catches(scene)) == 1
    hunt(app, scene, 60)                            # (the message is pressed away)
    assert not scene.wampus_touched
    return scene


def test_one_catch_then_the_wampus_stays_hidden_this_turn(monkeypatch):
    app = T.make_app()
    scene = caught_once(app, ["one_wampus_per_turn"])
    drawn = []
    monkeypatch.setattr(development.gfx, "draw", lambda s, graphic, *a, **k: drawn.append(graphic))
    blinked = 0
    for _ in range(3000):
        hunt(app, scene, 1)
        blinked += scene.wampus_visible
        assert not scene.wampus_seen()
    assert blinked > 0                       # (it still blinks and moves, unseen)
    assert gfx.WAMPUS not in drawn
    assert len(catches(scene)) == 1


def test_without_the_mod_it_can_be_caught_again():
    app = T.make_app()
    scene = caught_once(app)
    for _ in range(40):
        hunt(app, scene, 100)
        if len(catches(scene)) > 1:
            break
    assert catches(scene) == [100, 100]


def test_the_next_turn_it_shows_again():
    app = T.make_app(humans=2)
    first = caught_once(app, ["one_wampus_per_turn"])
    assert first.state.wampus_catches == 1
    nxt = DevelopmentTurnScene(app, 1, lambda: None)
    assert nxt.state.wampus_catches == 0
    nxt.walker = Walker(0, 0, gfx.WAMPUS)
    nxt.wampus_visible = True
    assert nxt.wampus_seen()
    # (and a later turn of the same player)
    again = DevelopmentTurnScene(app, 0, lambda: None)
    again.wampus_visible = True
    assert again.wampus_seen()


def test_with_the_golden_wampus():
    app = T.make_app()
    scene = caught_once(app, ["golden_wampus", "one_wampus_per_turn"],
                        {"golden_wampus": {"chance": 1, "reward": 2500}})
    assert catches(scene) == [2500]
    hunt(app, scene, 2000)
    assert catches(scene) == [2500] and not scene.wampus_seen()


def test_the_hook_with_no_mods_always_shows():
    assert modding.adjusted("wampus_shows", True, None, None, 3) is True
    modding.activate(["one_wampus_per_turn"])
    assert modding.adjusted("wampus_shows", True, None, None, 0) is True
    assert modding.adjusted("wampus_shows", True, None, None, 1) is False
    assert modding.adjusted("wampus_shows", False, None, None, 0) is False
