"""Tests of the development turn and the town (scenes/development.py,
scenes/town.py), run in the real headless App with a real colony (the
engine's Screen, world/ rules and AI). The frame-by-frame comparison with
the original is ../mule-python/tools/compare_town.py."""
from __future__ import annotations

import pytest

from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.scenes import town_sprites as gfx
from mule_game.scenes.development import DevelopmentTurnScene, plot_under
from mule_game.scenes.town import SCROLL_RANGE, TownScene
from mule_game.scenes.town_world import Msg, TownExit, TurnState, map_message, store_message
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random


# --- helpers -------------------------------------------------------------------

def make_app(difficulty=Difficulty.BEGINNER, humans=1):
    app = App(headless=True, pads_script=[])
    players = [Player(color=PlayerColor(p), species=Species.HUMANOID if p < humans else Species.MECHTRON,
                      is_computer=p >= humans) for p in range(4)]
    colony = Colony(difficulty=difficulty, players=players, rng=Random.power_on())
    new_game(colony)
    colony.round = 1
    app.colony = colony
    return app


def hold(app, buttons=0, frames=1):
    """Hold ``buttons`` on pad 1 for ``frames`` frames, running them."""
    for _ in range(frames):
        while len(app.pads_script) < app.frame:
            app.pads_script.append([0, 0, 0, 0])
        app.pads_script.append([int(buttons), 0, 0, 0])
        app.step()


def tap(app, button=Button.A, then=1):
    hold(app, button)
    hold(app, 0, then)


def start_turn(app, player=0):
    done = []
    scene = DevelopmentTurnScene(app, player, lambda: done.append(app.frame))
    app.switch_to(scene)
    return scene, done


def into_town(app, plot=(5, 2)):
    """A human turn up to the street (owning ``plot``)."""
    colony = app.colony
    colony.plot_at(*plot).owner = colony.players[0]
    scene, done = start_turn(app)
    hold(app, 0, 200)                    # (the colour and species are spoken first)
    hold(app, Button.A, 12)              # (the button is looked at every 10 frames)
    for _ in range(300):                 # (a food shortage message takes a while)
        if isinstance(app.scene, TownScene):
            break
        hold(app, 0)
    assert isinstance(app.scene, TownScene)
    hold(app, 0, 20)                     # (the street is being built)
    return scene, done


def walk_up_to(app, town, street_position):
    """Stand below the shop at ``street_position`` and walk up into it."""
    town.scroll = town.scroll_min
    town.x = street_position * 2 + 4 - town.scroll
    town.y = 0xA4
    hold(app, Button.UP, 4)


# --- the turn ------------------------------------------------------------------

def test_no_land_no_turn():
    app = make_app()
    scene, done = start_turn(app)
    hold(app, 0, 25)                     # (the map is built first, as in every turn)
    assert done and scene.state.log[-1][1] == "turn over"


def test_turn_time_and_town():
    app = make_app()
    scene, _ = into_town(app)
    assert scene.state.turn_time == 0x75 + 10
    town = app.scene
    assert town.town_time == (0x75 + 10) >> 1
    assert (town.x, town.scroll) == (0xE8, SCROLL_RANGE[0][1])    # in from the right


def test_food_shortage_cuts_time():
    app = make_app()
    app.colony.players[0].goods[Good.FOOD] = 1
    need = app.colony.food_need
    scene, _ = into_town(app)
    assert scene.state.turn_time == 0x75 * 1 // need + 10


def test_corral_buy_then_must_outfit():
    app = make_app()
    into_town(app)
    town, player, store = app.scene, app.colony.players[0], app.colony.store
    money, mules, price = player.money, store.mules, store.mule_price
    walk_up_to(app, town, 0x90)
    hold(app, 0, 130)                                 # the door opens, the corral comes up
    tap(app, Button.A, then=150)
    assert (player.money, store.mules, town.leading) == (money - price, mules - 1, True)
    # leaving with a bare M.U.L.E.: MUST OUTFIT MULE
    town.x, town.y = 0xF0, 0xC8
    town.scroll = town.scroll_max
    hold(app, Button.RIGHT, 2)
    assert app.scene is town and store_message(Msg.MUST_OUTFIT_MULE).strip() == "MUST OUTFIT MULE"


def test_outfit_food_and_install_on_own_plot():
    app = make_app()
    scene, _ = into_town(app, plot=(5, 2))
    town, player, colony = app.scene, app.colony.players[0], app.colony
    town.leading = True
    money = player.money
    walk_up_to(app, town, 0x70)                       # the food outfitter
    hold(app, 0, 500)
    assert player.money == money - colony.store.outfit_price[Good.FOOD]
    assert town.event == int(Good.FOOD) + 1
    town.x, town.y, town.scroll = 0xF0, 0xC8, town.scroll_max
    hold(app, Button.RIGHT, 3)
    hold(app, 0, 30)                                  # (the map is being built)
    assert app.scene is scene and scene.on_map and scene.state.leading_mule
    assert plot_under(colony, scene.walker.x, scene.walker.y) is colony.plot_at(5, 2)
    tap(app, Button.A, then=10)
    assert colony.plot_at(5, 2).outfit is Good.FOOD and not scene.state.leading_mule


def test_not_your_plot_and_the_mule_runs_away():
    app = make_app()
    scene, _ = into_town(app, plot=(0, 0))
    town = app.scene
    town.leading, town.event = True, int(Good.ENERGY) + 1
    town.x, town.y, town.scroll = 0xF0, 0xC8, town.scroll_max
    hold(app, Button.RIGHT, 3)
    hold(app, 0, 30)                                  # (the map is being built)
    tap(app, Button.A, then=2)
    assert not scene.state.leading_mule and scene.mule is not None and scene.mule.mode == "run"
    assert ("not your plot" in [w for _, w, *_ in scene.state.log])
    hold(app, 0, 200)
    assert scene.mule is None                              # gone off the screen
    assert map_message(Msg.NOT_YOUR_PLOT).strip() == "NOT YOUR PLOT"


def test_pub_ends_the_turn_with_winnings():
    app = make_app()
    scene, done = into_town(app)
    town, player = app.scene, app.colony.players[0]
    money = player.money
    walk_up_to(app, town, 0xB0)
    hold(app, 0, 600)
    assert done and scene.state.gambled > 0
    assert player.money == money + scene.state.gambled


def test_time_runs_out_in_town():
    app = make_app()
    scene, done = into_town(app)
    app.scene.town_time = 1
    hold(app, 0, 70 + 10 + 250)
    assert done and scene.state.time_ran_out


def test_computer_turn_runs_to_the_end():
    app = make_app()
    colony = app.colony
    colony.plot_at(6, 1).owner = colony.players[3]
    scene, done = start_turn(app, 3)
    hold(app, 0, 3000)
    assert done
    kinds = [w for _, w, *_ in scene.state.log]
    assert "pub" in kinds or "time has run out" in kinds


@pytest.mark.parametrize("difficulty, scroll", [(Difficulty.BEGINNER, (0x40, 0x80)),
                                                 (Difficulty.STANDARD, (0x40, 0xC8)),
                                                 (Difficulty.TOURNAMENT, (0x00, 0xFF))])
def test_street_length_by_difficulty(difficulty, scroll):
    app = make_app(difficulty)
    st = TurnState(app.colony.players[0])
    st.turn_time, st.town_exit = 100, TownExit.LEFT
    town = TownScene(app, st, lambda: None)
    assert (town.scroll_min, town.scroll_max) == scroll and town.scroll == scroll[0]


def test_every_species_has_street_and_map_graphics():
    for species in range(9):          # 8 = the M.U.L.E.
        for direction in range(4):
            for frame in range(0, 32, 4):
                gfx.street_graphic(species, direction, True, frame)
    for species in range(8):
        gfx.map_standing(species, True)
        gfx.map_walking(species, False, 3)
    app = make_app()
    gfx.draw(app.screen, gfx.street_graphic(3, 0, True, 0)[:2], 100, 200)   # the Bonzoid


def test_select_pauses_the_street_until_any_button():
    app = make_app()
    into_town(app)
    town = app.scene
    town.x, town.y, town.scroll = 0x80, 0xC8, town.scroll_min
    clock = town.town_time
    tap(app, Button.SELECT)
    hold(app, 0, 130)                     # paused: the clock stands still
    assert town.town_time == clock and town.x == 0x80
    hold(app, Button.LEFT, 4)             # a direction ends the pause
    assert 0x80 - 4 <= town.x < 0x80


def test_a_button_held_from_before_starts_the_turn():
    """The lead-in looks at the button every 10 frames; held down before the
    wait began, it still counts (the original compares with its last look)."""
    app = make_app()
    app.colony.plot_at(5, 2).owner = app.colony.players[0]
    start_turn(app)
    hold(app, 0, 2)
    hold(app, Button.A, 400)
    assert isinstance(app.scene, TownScene)


# --- walking speed on the map --------------------------------------------------
def test_walking_step_rule_follows_the_original_frame_counter():
    """The original moves the walker when (frame_count & mask) == 0: every
    frame on plains, every 2nd on a river, every 4th in the mountains; its
    pose comes from (frame_count & anim_mask) >> anim_shift, halved."""
    from mule_game.scenes.development import (MOUNTAIN_SPEED, PLAINS_SPEED, RIVER_SPEED,
                                              walk_step)
    moves = lambda speed: [t for t in range(16) if walk_step(t, *speed)[0]]
    assert moves(PLAINS_SPEED) == list(range(16))
    assert moves(RIVER_SPEED) == list(range(0, 16, 2))
    assert moves(MOUNTAIN_SPEED) == [0, 4, 8, 12]
    poses = lambda speed: [walk_step(t, *speed)[1] for t in range(0, 64, 4)]
    assert poses(PLAINS_SPEED) == [0, 1, 2, 3] * 4
    assert poses(RIVER_SPEED) == [0, 0, 1, 1, 2, 2, 3, 3] * 2
    assert walk_step(0x30, *MOUNTAIN_SPEED) == (True, 3)


def test_app_ticks_stand_still_on_lag_frames():
    """app.ticks (the original's frame counter) counts the frames a scene does
    not report as lag frames, wrapping at 256."""
    from mule_game.engine.scene import Scene

    class Lagging(Scene):
        def update(self):
            self.lagging = self.app.frame % 3 == 0

    app = App(headless=True)
    app.switch_to(Lagging(app))
    for _ in range(300):
        app.step()
    assert app.ticks == 200
