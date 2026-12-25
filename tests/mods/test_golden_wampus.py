"""The golden wampus mod (mods/golden_wampus): now and then the wampus is
golden, drawn in gold, and pays the mod's reward."""
from __future__ import annotations

import random

import numpy as np

from mule_game import modding
from mule_game.engine.screen import IMAGE_SETS
from mule_game.scenes import town_sprites as gfx
from mule_game.world import events
from mule_game.world.model import Colony, Difficulty, Player, PlayerColor, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random

import test_town as T


def colony():
    players = [Player(PlayerColor(p), Species.HUMANOID, p > 0) for p in range(4)]
    c = Colony(Difficulty.STANDARD, players, rng=Random.power_on())
    new_game(c)
    c.round = 1
    return c


def test_always_golden_pays_the_reward_and_looks_golden():
    modding.activate(["golden_wampus"], {"golden_wampus": {"chance": 1, "reward": 2500}})
    c = colony()
    events.place_wampus(c)
    assert modding.adjusted("wampus_graphic", gfx.WAMPUS, c) == ("golden_wampus", 0)
    money = c.players[0].money
    assert events.catch_wampus(c, c.players[0]) == 2500
    assert c.players[0].money == money + 2500


def test_mostly_ordinary_and_the_games_random_numbers_are_untouched():
    plain, modded = colony(), colony()
    spots = [events.place_wampus(plain) for _ in range(200)]
    modding.activate(["golden_wampus"])                    # 1 in 10, $1000
    from mods import golden_wampus
    rewards = []
    for spot in spots:
        assert events.place_wampus(modded) == spot          # (the same spots: its own random numbers)
        rewards.append(events.wampus_reward(modded) if modding.adjusted("wampus_graphic", gfx.WAMPUS, modded)
                       == gfx.WAMPUS else events.catch_wampus(modded, modded.players[1]))
    golden = rewards.count(1000)
    assert 5 <= golden <= 50                                  # about 1 in 10 of 200
    assert set(rewards) == {100, 1000}                        # (round 1: the original's $100)
    assert golden_wampus.GoldenWampus(1000, 10, random.Random(1)).wampus_reward(300, None, None) == 300


def test_without_the_mod_the_wampus_is_the_original():
    c = colony()
    events.place_wampus(c)
    assert modding.adjusted("wampus_graphic", gfx.WAMPUS, c) == gfx.WAMPUS
    assert events.catch_wampus(c, c.players[0]) == 100      # round 1: the original's $100


def test_the_golden_wampus_is_drawn_in_gold_on_the_map():
    modding.activate(["golden_wampus"], {"golden_wampus": {"chance": 1}})
    pixels = IMAGE_SETS["golden_wampus"][0].pixels
    solid = pixels[:, :, 3] > 0
    from mule_game import assets
    assert (solid == (assets.graphics("sprites_map_objects")[243] != 0)).all()
    assert (pixels[solid][:, 0] > pixels[solid][:, 2]).all()   # (yellow: more red than blue)
    app = T.make_app()                                       # (an App starts with no mods)
    modding.activate(["golden_wampus"], {"golden_wampus": {"chance": 1}})
    scene, _ = T.start_turn(app)
    T.hold(app, 0, 60)
    scene.place_wampus()
    scene.wampus_visible = True
    scene.draw()
    assert any(img[1] == "golden_wampus" for img in app.screen.images)
    picture = np.asarray(app.screen.render())
    assert picture is not None
