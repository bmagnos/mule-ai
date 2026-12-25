"""The species pager mod (mods/species_pager): the species screen shows one
character at a time, enlarged, paged with Left/Right, instead of the
original's 3x3 grid. Runs on test_title's fake app."""
import numpy as np
import pytest

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.engine.screen import Screen
from mule_game.scenes import setup
from mule_game.scenes.setup import SetupState, SpeciesPickScene
from mule_game.scenes.title import TitleScene
from mule_game.world.model import PlayerColor, Species
from mule_game.world.rng import Random

from test_title import RIGHT, FakeApp, beginner_recording, no_rounds, press  # noqa: F401 (fixture)


@pytest.fixture(autouse=True)
def pager_on():
    modding.activate(["species_pager"])


def ness():
    from mods.ness import NESS
    return NESS


def pager_class():
    from mods.species_pager.scene import PagerSpeciesPickScene
    return PagerSpeciesPickScene


def test_pager_walking_demo():
    """A page's character stands still for 45 frames, then walks: a new
    pose every 4 frames, 16 poses facing each of the 4 ways (the 4th is the
    2nd mirrored), then it starts over."""
    script = beginner_recording()
    for f in range(806, 3000):
        script[f] = [0, 0, 0, 0]
    app = FakeApp(script)
    app.switch_to(TitleScene(app))
    app.run_until(760)                       # the Gollumer's page has just come up
    scene = app.scene
    assert isinstance(scene, pager_class()) and scene.species is Species.GOLLUMER
    poses = {scene.shown_frames: scene.pose}
    for f in range(761, 761 + 45 + 4 * 64 + 2):
        app.run_until(f)
        poses[scene.shown_frames] = scene.pose
    assert {poses[t] for t in range(45)} == {(0, 0)}
    assert poses[45 + 3] == poses[45] != poses[45 + 4]
    assert [poses[45 + 64 * k][0] for k in range(4)] == [0, 1, 2, 3]
    assert poses[45 + 4 * 64] == (0, 0)                    # standing again
    assert app.audio.played[-1][0] != "speech"


def test_paging_wraps_and_repeats_when_held():
    """(With Ness on too: Left from the first page wraps to him.)"""
    modding.activate(["species_pager", "ness"])
    script = beginner_recording()
    for f in range(806, 3000):
        script[f] = [0, 0, 0, 0]
    press(script, [770, 772], int(Button.LEFT))            # Gollumer -> Mechtron -> Ness (wraps)
    press(script, [780], RIGHT)                            # -> Mechtron
    press(script, range(800, 800 + 24 + 12 + 1), RIGHT)    # held: 1, then 1 after 24, 1 after 12 more
    app = FakeApp(script)
    app.switch_to(TitleScene(app))
    app.run_until(773)
    assert app.scene.species is ness() and "NESS" in app.screen.all_text()
    app.run_until(781)
    assert app.scene.species is Species.MECHTRON
    app.run_until(823)
    assert app.scene.species is Species.GOLLUMER
    app.run_until(824)
    assert app.scene.species is Species.PACKER
    app.run_until(840)
    assert app.scene.species is Species.BONZOID


def test_the_pager_replaces_the_grid_only_when_on():
    app = App(headless=True, mute=True, mods=["species_pager"])
    state = SetupState(rng=Random.power_on(), humans=1)
    state.colors[0] = PlayerColor.RED
    assert type(setup.species_pick_scene(app, state, 0)) is pager_class()
    app.set_mods([])
    assert type(setup.species_pick_scene(app, state, 0)) is SpeciesPickScene
    # replays of the original's input keep the grid whatever is chosen
    app = App(headless=True, mute=True, mods=["species_pager"], classic_species_screen=True)
    assert app.mods == [] and type(setup.species_pick_scene(app, state, 0)) is SpeciesPickScene


def test_choosing_on_the_pager():
    """Right twice: the Packer; A takes it (and the game says its name)."""
    pads = [[0, 0, 0, 0]] * 20 + [[RIGHT, 0, 0, 0], [0, 0, 0, 0]] * 2 + [[0, 0, 0, 0]] * 30 \
        + [[int(Button.A), 0, 0, 0]] * 2 + [[0, 0, 0, 0]] * 400
    app = App(headless=True, pads_script=pads, mute=True, mods=["species_pager"])
    state = SetupState(rng=Random.power_on(), humans=1)
    state.colors[0] = PlayerColor.GREEN
    scene = setup.species_pick_scene(app, state, 0)
    app.switch_to(scene)
    app.run(frames=40)
    assert scene.species is Species.PACKER and scene.page == 2
    app.run(frames=400)
    assert state.species[0] is Species.PACKER


def test_scaled_metasprite_is_the_sprite_twice_as_large():
    """The pager draws the NES species twice as large on the image layer:
    each sprite pixel becomes 2x2, in the sprite colours."""
    name, frame, _ = setup.character_frame(int(Species.HUMANOID), 0, 0)
    small, big = Screen(), Screen()
    for s in (small, big):
        s.load_sprite_tiles("sprites_characters")
        s.set_palettes(setup.COLOR_PALETTES[PlayerColor.RED])
    before = big.render_indices().copy()
    small.metasprite(name, frame, 100, 100, palette=3)
    big.scaled_metasprite(name, frame, 100, 200, 2, palette=3)
    assert not big.sprites and np.array_equal(big.render_indices(), before)
    a = small.render()[100 - 31:101, 100:116]
    b = big.render()[200 - 63:201, 100:132]
    assert np.array_equal(np.repeat(np.repeat(a, 2, 0), 2, 1), b)
