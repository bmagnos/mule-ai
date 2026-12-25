"""The preset maps (world/maps.py ``presets``: mule_game/config/maps/ and the
mods' maps/ folders), more than one river, the map setting with its preview
on the mods screen (scenes/map_preview.py), and big_colony's 5-8 seats on the
setup screens; with the mods off the game is the original's."""
from __future__ import annotations

import os

import numpy as np
import pytest

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.sim.game import new_colony, play_game
from mule_game.world import events, maps
from mule_game.world.model import ORIGINAL_MAP, Difficulty, MapShape, PlayerColor, Species, Terrain
from mule_game.world.planet import mountain_ranges

PRESETS = ["original", "large", "huge", "mountains", "two_rivers", "irata_valley", "delta"]


@pytest.fixture(autouse=True)
def no_mods():
    modding.deactivate()
    yield
    modding.deactivate()


# ------------------------------------------------------------------ the presets
def test_the_presets_are_found():
    found = maps.presets()
    assert list(found)[:len(PRESETS)] == PRESETS
    assert found["original"] is maps.ORIGINAL
    sizes = {k: (m.shape.columns, m.shape.rows, len(m.shape.river_columns)) for k, m in found.items()}
    assert sizes["large"] == (13, 7, 1) and sizes["huge"] == (17, 9, 1)
    assert sizes["two_rivers"] == (13, 7, 2) and sizes["delta"] == (13, 7, 3)
    assert all(len(m.short_name) <= 9 for m in found.values())         # (the mods page's value column)


def test_a_dropped_file_is_a_new_preset(tmp_path, monkeypatch):
    (tmp_path / "tiny.toml").write_text('name = "TINY"\ncolumns = 5\nrows = 3\norder = 5\n')
    (tmp_path / "broken.toml").write_text('columns = 6\nrows = 3\n')     # (river in column 3: refused)
    monkeypatch.setattr(maps, "MAPS_DIR", str(tmp_path))
    found = maps.presets()
    assert "tiny" in found and "broken" not in found
    assert (found["tiny"].shape.columns, found["tiny"].shape.rows) == (5, 3)
    setting = modding.Setting.from_manifest("map", {"type": "map", "default": "tiny"})
    assert setting.options[0] == "tiny" and "irata_valley" in setting.options     # (a mod's maps/ folder too)
    assert setting.show("tiny") == "TINY" and setting.parse("TINY") == "tiny"


def test_the_original_generator_is_exact_with_default_parameters():
    """NesPlanet on 9 x 5 with no parameters: the original's maps and draws."""
    for seed in range(8):
        a = new_colony(seed, Difficulty.STANDARD)
        b = new_colony(seed, Difficulty.STANDARD, planet_map=maps.NesPlanet("X", ORIGINAL_MAP))
        assert [(p.terrain, p.crystite, p.mountain_picture) for p in a.all_plots()] \
            == [(p.terrain, p.crystite, p.mountain_picture) for p in b.all_plots()]
        assert (a.map_variant, a.rng.below(256)) == (b.map_variant, b.rng.below(256))
    assert maps.map_shape(9, 5) is ORIGINAL_MAP


def test_mountains_preset_has_more_and_taller_mountains():
    large, high = maps.preset("large"), maps.preset("mountains")
    count = lambda m: sum(p.mountain_picture is not None for line in m.preview(s)[0] for p in line)  # noqa: E731
    peaks = lambda m: sum(p.crystite == 3 for line in m.preview(s)[0] for p in line)            # noqa: E731
    tall = lambda m: sum(p.terrain is Terrain.MOUNTAIN_3 for line in m.preview(s)[0] for p in line)  # noqa: E731
    for s in range(3):
        assert count(high) == 2 * count(large)
        assert peaks(high) > peaks(large)
        assert tall(high) > tall(large)


@pytest.mark.parametrize("map_id", PRESETS)
def test_every_preset_plays_a_whole_game(map_id):
    players = 8 if map_id in ("huge", "two_rivers", "delta") else 5
    result = play_game(2, "beginner", players=players, planet_map=maps.preset(map_id))
    assert result.rounds == 6 and len(result.scores) == players and all(s > 0 for s in result.scores)


# ------------------------------------------------------------------ more rivers
def test_two_rivers_on_a_generated_map():
    planet = maps.preset("two_rivers")
    shape = planet.shape
    assert shape.river_columns == (6, 2) and not shape.is_original
    # mountain ranges part at every river and at the town
    assert all(not (first <= c < first + width) for first, width in mountain_ranges(shape)
               for c in (*shape.river_columns, shape.town_column))
    colony = new_colony(4, Difficulty.STANDARD, players=6, planet_map=planet)
    for plot in colony.all_plots():
        on_river = plot.column in shape.river_columns
        assert plot.is_river == (on_river and not plot.is_town)
        if on_river:
            assert plot.crystite == 0 and plot.mountain_picture is None
            assert plot.base_yield == maps.ORIGINAL.new_plot(4, 0, Terrain.RIVER).base_yield
    for _ in range(30):                                  # the meteorite never falls on a river or the town
        plot = events.meteorite(colony)
        assert plot.column not in shape.river_columns and not plot.is_town


def test_hand_made_map_with_three_rivers():
    delta = maps.preset("delta")
    assert delta.shape.river_columns == (6, 2, 10) and delta.shape.town_index == 3 * 13 + 6
    colony = new_colony(1, Difficulty.STANDARD, planet_map=delta)
    assert sum(p.is_river for p in colony.all_plots()) == 3 * 7 - 1


def test_rivers_run_down_even_columns():
    with pytest.raises(ValueError, match="even"):
        maps.map_shape(13, 7, rivers=[6, 3])
    with pytest.raises(ValueError, match="even"):
        maps.FixedPlanet("X", MapShape(5, 3, town=(1, 1), river=1), terrain=[".R...", ".T...", ".R..."])
    with pytest.raises(ValueError):
        maps.FixedPlanet("X", MapShape(5, 3, more_rivers=(0,)), terrain=["..R..", "..T..", "..R.."])


def test_every_river_is_drawn_with_its_own_shape():
    """Each river down its column, joining pieces (also below the original's
    eight); an owned plot on the second river gets the owned river picture."""
    from mule_game.scenes import map_preview, map_view
    planet = maps.preset("two_rivers")
    colony = map_preview.preview_colony(planet)
    assert map_view.river_shape(colony, 2) == (colony.map_variant + 1) % 3
    for shape in range(3):
        names = [map_view.RIVER_PICTURES[s][k] for s, k in (map_view.river_piece(shape, p) for p in range(20))]
        joins = {(a, b) for seq in map_view.RIVER_PICTURES for a, b in zip(seq, seq[1:])}
        assert all((a, b) in joins for a, b in zip(names, names[1:]))
    viewer = map_preview._Viewer(colony)
    colony.players = new_colony(1, Difficulty.STANDARD, players=6).players
    plot = colony.plot(2 * 13 + 2)
    plot.owner = colony.players[5]
    scene = map_view.MapScene(viewer)
    scene.draw_map()
    scene.draw_mark(plot, 5)
    scene.draw()
    viewer.screen.render()


# ------------------------------------------------------------------ previews
@pytest.mark.parametrize("map_id", PRESETS)
def test_previews_render(map_id):
    from mule_game.scenes import map_preview
    planet = maps.preset(map_id)
    rows, columns = planet.shape.rows, planet.shape.columns
    picture = map_preview.map_picture(planet)
    assert picture.shape == (32 * rows, 24 * columns, 3)
    assert (map_preview.map_picture(planet) == picture).all()        # (the same at every look)
    mini = map_preview.miniature(picture, 2)
    assert mini.shape == (16 * rows, 12 * columns, 4)
    river = np.all(picture == picture[0, 24 * planet.shape.river_column + 12], axis=2).any()
    assert river
    chart = map_preview.plot_chart(planet, 4)
    assert chart.shape == (4 * rows + 1, 4 * columns + 1, 4)
    name, w, h = map_preview.preview_image(planet, "picture", 2)
    assert w <= 240 and h <= 152


# ------------------------------------------------------------------ the mods screen
def mods_scene(tmp_path):
    from mule_game.scenes.mods_screen import ModsScene
    app = App(headless=True)
    scene = ModsScene(app, then=lambda: None, mods=modding.discover(), chosen=["big_colony"],
                      settings_path=str(tmp_path / "mods.toml"))
    app.scene = scene
    scene.enter()
    return app, scene


def test_map_setting_has_a_preview_and_a_map_page(tmp_path):
    app, scene = mods_scene(tmp_path)
    scene.page = next(m for m in scene.mods if m.id == "big_colony")
    items = scene.page_items()
    scene.page_cursor = next(i for i, it in enumerate(items) if getattr(it, "key", None) == "map")
    scene.show()
    scene.draw()
    assert scene.chart_room() and any(img[1].startswith("map_preview") for img in app.screen.images)
    def press(button):
        app.pads.set_frame([int(button), 0, 0, 0])
        scene.update()
        app.pads.set_frame([0, 0, 0, 0])
    press(Button.A)
    assert scene.detail_item is not None
    before = scene.values["big_colony"]["map"]
    press(Button.RIGHT)
    after = scene.values["big_colony"]["map"]
    assert after != before and after in maps.presets()
    scene.draw()
    images = [img for img in app.screen.images if img[1].startswith("map_preview")]
    assert len(images) == 1
    press(Button.B)
    assert scene.detail_item is None and scene.page is not None


def test_the_mod_plays_on_the_chosen_preset():
    modding.activate(["big_colony"], {"big_colony": {"players": 8, "map": "two_rivers"}})
    assert modding.colony_players() == 8 and modding.planet_map() is maps.preset("two_rivers")
    modding.activate(["big_colony"], {"big_colony": {"players": 4, "map": "original"}})
    assert modding.colony_players() == 4 and modding.planet_map() is maps.ORIGINAL
    modding.deactivate()
    assert modding.planet_map() is maps.ORIGINAL and modding.colony_players() == 4


# ------------------------------------------------------------------ 5-8 seats on the setup screens
def test_opponent_screen_with_seven_computers(tmp_path):
    from mule_game.scenes.opponents import LAST_DESCRIPTION_ROW, OpponentScene, _colour_number
    from mule_game.scenes.setup import SetupState
    from mule_game.world.rng import Random
    app = App(headless=True)
    modding.activate(["big_colony", "ai_personalities", "smart_ai"], {"big_colony": {"players": 8}})
    state = SetupState(rng=Random(), seats=8, humans=1)
    state.colors = [PlayerColor.GREEN] + [None] * 7
    state.species = [Species.HUMANOID] + [None] * 7
    scene = OpponentScene(app, state, settings_path=str(tmp_path / "s.toml"))
    app.scene = scene
    scene.enter()
    assert scene.colours == ["blue", "magenta", "red", "yellow", "cyan", "orange", "purple"]
    numbers = [_colour_number(c) for c in scene.colours]
    assert len(set(numbers)) == 7 and numbers[3:] == [12, 13, 14, 15]
    for k in range(len(scene.items)):
        scene.cursor = k
        scene.show()
        scene.draw()
    assert scene.row(len(scene.items) - 1) < scene.detail_row < LAST_DESCRIPTION_ROW - 3
    # seats 5-8 have their own defaults: the personalities' "others" (random)
    assert scene.defaults["yellow"] == "random"


def test_cunning_computers_setting_names_seats_five_to_eight():
    modding.activate(["smart_ai"], {"smart_ai": {"computers": "cyan"}})
    colony = new_colony(1, Difficulty.STANDARD, players=8, shape=MapShape(13, 7))
    smart = [p.color for p in colony.players if modding.computer_strategy(colony, p) is not None]
    assert smart == [PlayerColor.CYAN]


# ------------------------------------------------------------------ the land grant with 5-8 seats
def test_every_computer_gets_a_plot_in_every_grant():
    """Over many 8-seat games (the simulation's land grant: the same picks),
    every computer claims a plot in every grant while free plots remain."""
    from mule_game.sim import game as g
    missed = []
    land_grant = g.land_grant

    def checked(colony):
        before = [sum(p.owner is q for p in colony.all_plots()) for q in colony.players]
        land_grant(colony)
        after = [sum(p.owner is q for p in colony.all_plots()) for q in colony.players]
        if colony.free_plots():
            missed.extend((colony.round, n) for n in range(len(before)) if after[n] == before[n])
    g.land_grant = checked
    try:
        for seed in range(4):
            for map_id in ("huge", "two_rivers", "original"):
                g.play_game(seed, "beginner", players=8, planet_map=maps.preset(map_id))
    finally:
        g.land_grant = land_grant
    assert missed == []


def grant_app(players: int, humans: int, map_id: str, seed: int = 3):
    from mule_game.scenes.land_grant import LandGrantScene
    from mule_game.world import planet
    app = App(headless=True)
    colony = new_colony(seed, Difficulty.TOURNAMENT, players=players, planet_map=maps.preset(map_id))
    for p in colony.players[:humans]:
        p.is_computer = False
    app.colony = colony
    planet.start_round(colony)
    done = []
    scene = LandGrantScene(app, lambda: done.append(True))
    app.switch_to(scene)
    return app, scene, done


def test_the_grant_scene_gives_every_computer_a_plot():
    """The real scene, 1 human (not pressing) and 7 computers on the huge map."""
    app, scene, done = grant_app(8, 1, "huge")
    for _ in range(20000):
        app.step()
        if done:
            break
    assert done and scene.claimed == set(range(1, 8))


def test_a_short_tap_claims_the_plot_under_the_cursor():
    """With 8 seats a one-frame tap claims the plot the cursor is on at once
    (the original's way reads every 8th frame then and could miss it)."""
    app, scene, done = grant_app(8, 1, "huge")
    for _ in range(400):
        app.step()
        if scene.cursor is not None and scene.cursor_next is not None and 0 not in scene.claimed:
            break
    for _ in range(5):
        app.step()
    x, y = scene.cursor_next
    app.pads.set_frame([int(Button.A)])
    scene.update()
    app.pads.set_frame([0])
    scene.update()
    assert 0 in scene.claimed
    owned = [p for p in app.colony.all_plots() if p.owner is app.colony.players[0]]
    from mule_game.scenes.map_view import plot_object_position
    assert [plot_object_position(p.column, p.row) for p in owned] == [(x, y)]
