"""The Ness mod (mods/ness): a ninth, full-colour character. Choosing him
(on the original's grid and with the species pager), his graphics on every
screen, and a development turn with him. The original species must be
unaffected (their graphics are NES art), and without the mod he is gone."""
from __future__ import annotations

import numpy as np
import pytest

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.engine.screen import IMAGE_SETS, NES_RGB, Screen
from mule_game.scenes import setup, town_sprites as gfx
from mule_game.scenes.setup import SetupState, SpeciesPickScene, description_lines
from mule_game.scenes.auction import GoodsAuctionScene
from mule_game.scenes.status import StatusScene
from mule_game.scenes import world_calls
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.planet import new_game, starting_money
from mule_game.world.rng import Random

import test_town as T


@pytest.fixture(autouse=True)
def ness_on():
    modding.activate(["ness"])


def ness_species():
    from mods.ness import NESS
    return NESS


def sprites():
    from mods.ness import sprites
    return sprites


def ness_colony(humans=1):
    players = [Player(color=PlayerColor(p), species=ness_species() if p == 0 else Species.MECHTRON,
                      is_computer=p >= humans) for p in range(4)]
    colony = Colony(difficulty=Difficulty.BEGINNER, players=players, rng=Random.power_on())
    new_game(colony)
    return colony


# --- rules ------------------------------------------------------------------------

def test_ness_is_the_ninth_species_with_ordinary_money():
    assert int(ness_species()) == 8 and len(Species) == 8
    assert modding.extra_species() == (ness_species(),)
    assert modding.mod_species(8) is ness_species() and modding.mod_species(Species.HUMANOID) is None
    colony = ness_colony()
    assert starting_money(colony, colony.players[0]) == 1000
    assert setup.COMPUTER_SPECIES is Species.MECHTRON


# --- the species screen -----------------------------------------------------------

def test_ness_is_the_last_page():
    from mods.species_pager.scene import species_pages
    assert species_pages()[:8] == tuple(Species)                  # the original's order
    assert species_pages()[-1] is ness_species() and len(species_pages()) == 9


def test_ness_description_fits_like_the_others():
    lines = description_lines(ness_species())
    assert len(lines) == 5 and all(len(line) <= 32 for line in lines)
    for line in lines:
        Screen().text(0, 0, line)                 # only characters of the game's font
    assert description_lines(Species.SPHEROID)[0].strip() == "FROM THE ROLLDOE SYSTEM,"


def test_choosing_ness_in_setup():
    """With the pager: Left from the first page wraps round to Ness (enlarged,
    full colour); A takes him."""
    pads = [[0, 0, 0, 0]] * 20 + [[int(Button.LEFT), 0, 0, 0]] + [[0, 0, 0, 0]] * 80 \
        + [[int(Button.A), 0, 0, 0]] * 8 + [[0, 0, 0, 0]] * 600   # (looked at every 4 frames)
    app = App(headless=True, pads_script=pads, mute=True, mods=["ness", "species_pager"])
    state = SetupState(rng=Random.power_on(), humans=1)
    state.colors[0] = PlayerColor.RED
    scene = setup.species_pick_scene(app, state, 0)
    app.switch_to(scene)
    app.run(frames=60)
    assert scene.species is ness_species()
    assert "9/9" in " ".join("".join(chr(32 + t) for t in row) for row in app.screen.tiles[:, :32])
    assert any(im[1] == sprites().STREET for im in app.screen.images)
    picture = app.screen.render()
    from mods.species_pager import scene as pager
    x, y = pager.FIGURE_X, pager.FIGURE_BOTTOM
    figure = picture[y - 45:y + 1, x:x + 32]                                  # twice 16x23
    assert len(np.unique(figure.reshape(-1, 3), axis=0)) > 6                 # full colour
    assert not np.array_equal(picture[y - 45, x:x + 32], picture[y - 60, x:x + 32])
    app.run(frames=400)
    assert state.species[0] is ness_species()
    assert app.colony.players[0].species is ness_species()


# --- graphics ---------------------------------------------------------------------

def test_ness_graphics_resolve_on_every_screen():
    for direction in range(4):
        for frame in range(0, 64, 4):
            name, index, flip = gfx.player_street_graphic(ness_species(), direction, True, frame)
            assert name == sprites().STREET and 0 <= index < len(IMAGE_SETS[name])
            assert flip == (direction == 3)
    for sideways in (False, True):
        name, index = gfx.map_standing(ness_species(), sideways)
        assert name == sprites().MAP and index < len(IMAGE_SETS[name])
        for step in range(4):
            name, index = gfx.map_walking(ness_species(), sideways, step)
            assert name == sprites().MAP and index < len(IMAGE_SETS[name])
    # the others (and the M.U.L.E., sprite 8) are still the original's art
    assert gfx.player_street_graphic(Species.HUMANOID, 0, False, 0) == gfx.street_graphic(7, 0, False, 0)
    assert gfx.street_graphic(gfx.MULE_SPRITE, 0, False, 0)[0] not in IMAGE_SETS


def test_his_frames_fit_the_others():
    street, small = IMAGE_SETS[sprites().STREET], IMAGE_SETS[sprites().MAP]
    assert all(f.pixels.shape[1] == 16 and f.pixels.shape[0] <= 24 for f in street)
    assert all(f.pixels.shape[0] <= 12 and f.pixels.shape[1] <= 8 for f in small)
    assert all(f.pixels[-1, :, 3].any() for f in street)          # feet on the bottom row
    left, right = sprites().LEFT[0], sprites().RIGHT[0]
    assert street[left].mirror == right and street[right].mirror == left


def test_image_layer_leaves_the_nes_picture_alone():
    s = Screen()
    s.set_colors(0, [0x01] * 32)
    before = s.render_indices().copy()
    s.metasprite(sprites().STREET, sprites().FRONT[0], 100, 120, palette=2)
    assert not s.sprites and len(s.images) == 1
    assert np.array_equal(s.render_indices(), before)
    rgb = s.render()
    assert len(np.unique(rgb[97:121, 100:116].reshape(-1, 3), axis=0)) > 6
    # the marker under his feet is the palette's player colour (entry 2)
    marker = rgb[121, 104]
    assert tuple(marker) == tuple(NES_RGB[s.palette(6)[2]])
    snap = s.snapshot()
    s.clear_sprites()
    assert not s.images and np.array_equal(s.render(), np.take(NES_RGB, before, axis=0))
    s.restore(snap)
    assert len(s.images) == 1


def test_status_and_auction_draw_him():
    app = App(headless=True, pads_script=[[0, 0, 0, 0]] * 2000, mute=True, mods=["ness"])
    app.colony = ness_colony(humans=2)
    app.switch_to(StatusScene(app, world_calls.compute_scores(app.colony), lambda: None))
    app.run(frames=700)
    assert any(im[1] == sprites().STREET for im in app.screen.images)

    app = App(headless=True, pads_script=[[0, 0, 0, 0]] * 2000, mute=True, mods=["ness"])
    app.colony = ness_colony(humans=2)
    app.colony.round = 1
    for p in app.colony.players:
        p.goods[Good.SMITHORE] = 3 if p.number % 2 else 0
    app.switch_to(GoodsAuctionScene(app, Good.SMITHORE, lambda: None))
    app.run(frames=1100)
    assert any(im[1] == sprites().STREET for im in app.screen.images)


# --- a development turn -----------------------------------------------------------

def test_a_development_turn_with_ness():
    app = T.make_app()
    app.set_mods(["ness"])
    app.colony.players[0].species = ness_species()
    scene, done = T.into_town(app)
    town = app.scene
    assert any(im[1] == sprites().STREET for im in app.screen.images)
    for buttons in (Button.LEFT, Button.UP, Button.RIGHT, Button.DOWN):
        T.hold(app, buttons, 12)
    # out to the map and walk around there
    town.x, town.y, town.scroll = 0xF0, 0xC8, town.scroll_max
    T.hold(app, Button.RIGHT, 3)
    T.hold(app, 0, 30)
    assert app.scene is scene and scene.on_map
    for buttons in (Button.RIGHT, Button.DOWN, Button.LEFT, Button.UP):
        T.hold(app, buttons, 20)
    assert scene.walker.graphic[0] == sprites().MAP
    assert any(im[1] == sprites().MAP for im in app.screen.images)
    scene.state.turn_time = 1
    T.hold(app, 0, 600)
    assert done


# --- the original's grid, and no mod ----------------------------------------------

def screen_text(app):
    return " ".join("".join(chr(32 + t) for t in row) for row in app.screen.tiles[:, :32])


def grid_scene(pads, mods):
    app = App(headless=True, pads_script=pads, mute=True, mods=mods)
    state = SetupState(rng=Random.power_on(), humans=1)
    state.colors[0] = PlayerColor.BLUE
    scene = setup.species_pick_scene(app, state, 0)
    app.switch_to(scene)
    return app, state, scene


def test_start_points_at_ness_on_the_original_grid():
    pads = [[0, 0, 0, 0]] * 20 + [[int(Button.START), 0, 0, 0]] + [[0, 0, 0, 0]] * 80 \
        + [[int(Button.A), 0, 0, 0]] * 8 + [[0, 0, 0, 0]] * 600
    app, state, scene = grid_scene(pads, ["ness"])
    assert type(scene) is SpeciesPickScene                     # (no pager: the grid)
    app.run(frames=15)
    assert "START" in screen_text(app) and "icon_NESS" in scene.objects
    app.run(frames=40)
    assert scene.species is ness_species() and "NESS NEVER GOES" in screen_text(app)
    app.run(frames=600)
    assert state.species[0] is ness_species()


def test_without_the_mod_he_is_gone():
    modding.deactivate()
    assert modding.extra_species() == () and modding.mod_species(8) is None
    assert setup.pointed_species(int(Button.START)) is None
    pads = [[0, 0, 0, 0]] * 20 + [[int(Button.START), 0, 0, 0]] + [[0, 0, 0, 0]] * 80
    app, state, scene = grid_scene(pads, [])
    app.run(frames=100)
    assert scene.species is None and "START" not in screen_text(app)
    assert not any(k.startswith("icon_NESS") for k in scene.objects)
