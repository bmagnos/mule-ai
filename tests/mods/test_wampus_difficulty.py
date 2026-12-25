"""The wampus difficulty mod (mods/wampus_difficulty): a preset (NORMAL is
the original) and five settings that make the wampus easier or harder to
catch. Each setting on its own, then played in the real headless App."""
from __future__ import annotations

import random

from mule_game import modding
from mule_game.engine.input import Button
from mule_game.scenes.development import WAMPUS_CATCH_AREA
from mule_game.world import events

import test_town as T
from test_factory import out_on_the_map
from test_one_wampus_per_turn import catches, hunt

from mods import wampus_difficulty as wd


def mod(**values) -> wd.WampusDifficulty:
    return wd.WampusDifficulty({**wd.ORIGINAL, **values}, random.Random(7))


def colony():
    return T.make_app().colony


# ------------------------------------------------------------ the settings
def test_presets_and_settings_that_differ_from_them():
    assert wd.chosen({}) == wd.ORIGINAL
    assert wd.chosen({"preset": "normal", "shows": "preset"}) == wd.ORIGINAL
    hard = wd.chosen({"preset": "hard"})
    assert hard["shows"] < 100 and hard["hides"] > 100 and hard["catch"] < 100
    assert hard["where"] == "far" and hard["slips"] > 0
    very = wd.chosen({"preset": "very hard"})
    assert very["shows"] <= hard["shows"] and very["catch"] <= hard["catch"] and very["slips"] > hard["slips"]
    easy = wd.chosen({"preset": "easy"})
    assert easy["shows"] > 100 and easy["hides"] < 100 and easy["catch"] > 100 and easy["where"] == "near"
    assert wd.chosen({"preset": "hard", "catch": 200, "where": "anywhere"}) == {
        **hard, "catch": 200, "where": "anywhere"}


def test_the_original_values_change_nothing():
    m, c = mod(), colony()
    spot = events.WampusSpot(3, 0x50, 0x60)
    for steps in range(64):
        assert m.wampus_visible_time(steps, c) == steps
        assert m.wampus_hidden_time(steps, c) == steps
    assert m.wampus_catch_area(WAMPUS_CATCH_AREA, c) == WAMPUS_CATCH_AREA
    assert m.wampus_hiding_place(spot, c, (0x50, 0x60)) is spot
    assert m.wampus_dodge(None, c, (0x50, 0x60), (0x50, 0x60), True) is None
    assert m.rng.random() == random.Random(7).random()      # (no random numbers used)


def test_times_scale_with_their_own_random_rounding():
    c = colony()
    assert [mod(shows=200).wampus_visible_time(s, c) for s in (1, 2, 3, 4)] == [2, 4, 6, 8]
    assert [mod(hides=50).wampus_hidden_time(s, c) for s in (4, 6, 0)] == [2, 3, 0]
    quarter = mod(shows=25)
    assert sum(quarter.wampus_visible_time(2, c) for _ in range(2000)) in range(850, 1150)  # ~0.5 each


def test_catch_area_grows_and_shrinks_around_the_same_middle():
    c = colony()
    left, right, top, bottom = WAMPUS_CATCH_AREA
    small = mod(catch=50).wampus_catch_area(WAMPUS_CATCH_AREA, c)
    big = mod(catch=200).wampus_catch_area(WAMPUS_CATCH_AREA, c)
    assert left < small[0] < small[1] < right and top < small[2] < small[3] <= bottom
    assert big[0] < left and big[1] > right and big[2] < top and big[3] > bottom
    assert (big[1] - big[0]) == 2 * (right - left)


def test_near_and_far_hiding_places():
    c = colony()
    spots = events.wampus_spots(c)
    assert len(spots) == len({(s.x, s.y) for s in spots}) >= 10
    player = (0x20, 0x40)
    near, far = mod(where="near"), mod(where="far")
    original = events.WampusSpot(0, 0, 0)
    for _ in range(50):
        n = near.wampus_hiding_place(original, c, player)
        f = far.wampus_hiding_place(original, c, player)
        assert (n.x, n.y) in {(s.x, s.y) for s in spots}
        assert wd.distance((n.x, n.y), player) <= wd.NEAR
        assert wd.distance((f.x, f.y), player) >= wd.FAR
    # in town (no walker): far from the town
    f = far.wampus_hiding_place(original, c, None)
    assert wd.distance((f.x, f.y), wd.TOWN_XY) >= wd.FAR


def test_it_slips_away_only_when_the_player_comes_close():
    c = colony()
    always = mod(slips=100)
    wampus = (0x50, 0x60)
    assert always.wampus_dodge(None, c, wampus, (0x50 + 60, 0x60), True) is None
    assert always.wampus_dodge(None, c, wampus, None, True) is None
    spot = always.wampus_dodge(None, c, wampus, (0x52, 0x62), True)
    assert spot is not None and wd.distance((spot.x, spot.y), (0x52, 0x62)) >= wd.FAR
    assert mod(slips=0).wampus_dodge(None, c, wampus, (0x52, 0x62), True) is None
    some = mod(slips=25)
    ran = sum(some.wampus_dodge(None, c, wampus, (0x52, 0x62), True) is not None for _ in range(2000))
    assert 380 <= ran <= 620


# ------------------------------------------------------------ in the game
def watch(mods=(), settings=None, frames=3000):
    """Stand still on the map (the clock held) and watch the wampus: what it
    does each frame, and the game's next random numbers after."""
    app = T.make_app()
    modding.activate(list(mods), settings or {})
    scene = out_on_the_map(app)
    seen = []
    for _ in range(frames):
        scene.state.turn_time = 100
        T.hold(app, 0)
        seen.append((scene.wampus_visible, scene.wampus_x, scene.wampus_y, scene.wampus_timer))
    rng = [app.colony.rng.below(256) for _ in range(8)]
    modding.activate([])
    return seen, rng


def test_normal_is_the_original():
    assert watch(["wampus_difficulty"]) == watch()
    assert watch(["wampus_difficulty"], {"wampus_difficulty": {
        "preset": "hard", "shows": 100, "hides": 100, "catch": 100, "where": "anywhere", "slips": 0}}) == watch()


def test_with_golden_and_one_a_turn_normal_is_still_the_original_wampus():
    mods = ["golden_wampus", "one_wampus_per_turn"]
    assert watch(mods + ["wampus_difficulty"]) == watch(mods)


def in_sight(seen) -> float:
    return sum(v for v, *_ in seen) / len(seen)


def test_shows_longer_or_hides_longer_in_the_game():
    original = in_sight(watch()[0])
    assert in_sight(watch(["wampus_difficulty"], {"wampus_difficulty": {"shows": 300}})[0]) > 1.5 * original
    assert in_sight(watch(["wampus_difficulty"], {"wampus_difficulty": {"hides": 300}})[0]) < 0.7 * original


def test_far_hides_far_from_the_player_in_the_game():
    seen, _ = watch(["wampus_difficulty"], {"wampus_difficulty": {"where": "far"}})
    assert len({(x, y) for _, x, y, _ in seen}) > 1      # (it moved)


def test_easy_is_caught_more_than_very_hard():
    def caught(settings):
        app = T.make_app()
        modding.activate(["wampus_difficulty"] if settings else [], settings or {})
        scene = out_on_the_map(app)
        hunt(app, scene, 6000)
        modding.activate([])
        return len(catches(scene))
    easy = caught({"wampus_difficulty": {"preset": "easy"}})
    original = caught(None)
    very_hard = caught({"wampus_difficulty": {"preset": "very hard"}})
    assert easy > original > very_hard >= 0


def test_catch_area_and_slipping_away_in_the_game():
    app = T.make_app()
    scene = out_on_the_map(app)
    wx, wy = scene.wampus_x, scene.wampus_y
    scene.walker.x, scene.walker.y = wx - 3, wy
    assert scene.near_wampus()                                   # the original's area
    modding.activate(["wampus_difficulty"], {"wampus_difficulty": {"catch": 50}})
    assert not scene.near_wampus()
    modding.activate(["wampus_difficulty"], {"wampus_difficulty": {"catch": 200}})
    scene.walker.x = wx - 9
    assert scene.near_wampus()
    # close by but not touching: with slips 100% it runs off far away
    modding.activate(["wampus_difficulty"], {"wampus_difficulty": {"slips": 100}})
    here = (wx - 12 if wx < 0x80 else wx + 14, wy + 2)          # (away from the town)
    scene.walker.x, scene.walker.y = here
    for _ in range(30):
        scene.state.turn_time = 100
        T.hold(app, 0)
    assert scene.walker is not None and (scene.walker.x, scene.walker.y) == here
    assert wd.distance((scene.wampus_x, scene.wampus_y), here) >= wd.FAR
    assert len(catches(scene)) == 0
    modding.activate([])
