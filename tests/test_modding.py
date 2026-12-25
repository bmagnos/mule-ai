"""The mod system (mule_game/modding.py), the mods screen
(scenes/mods_screen.py) and the command line. With no mods on, the game is
the original: no extra species, the original's species screen, no rule
changes."""
from __future__ import annotations

import pytest

import main
from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.scenes import setup
from mule_game.scenes.mods_screen import ModsScene, wrap
from mule_game.scenes.title import TitleScene
from mule_game.world.model import Species

A, B, START = int(Button.A), int(Button.B), int(Button.START)
UP, DOWN = int(Button.UP), int(Button.DOWN)


# --- finding and turning on mods -----------------------------------------------------

def test_the_repository_mods_are_found_with_their_manifests():
    found = {m.id: m for m in modding.discover()}
    assert {"ness", "species_pager"} <= set(found)
    ness = found["ness"]
    assert ness.title == "Ness" and ness.description and ness.version and ness.default is False
    assert ness.package == "mods.ness"


def test_discovery_reads_any_folder_with_a_manifest(tmp_path):
    (tmp_path / "golden_wampus").mkdir()
    (tmp_path / "golden_wampus" / "mod.toml").write_text(
        'title = "Golden wampus"\ndescription = "Pays $1000."\nversion = "0.1"\ndefault = true\n')
    (tmp_path / "not_a_mod").mkdir()                       # (no manifest)
    found = modding.discover(str(tmp_path))
    assert [m.id for m in found] == ["golden_wampus"]
    assert found[0].default and found[0].version == "0.1"
    assert modding.discover(str(tmp_path / "missing")) == []


def test_no_mods_is_the_original():
    App(headless=True)
    assert modding.enabled() == [] and modding.extra_species() == ()
    assert modding.scene("species_pick", setup.SpeciesPickScene) is setup.SpeciesPickScene
    assert modding.apply_config_overrides("rules", {"store": {"price_cap": 250}}) == {"store": {"price_cap": 250}}
    assert len(Species) == 8


def test_activate_turns_on_exactly_the_mods_given():
    assert modding.activate(["species_pager", "ness"]) == ["ness", "species_pager"]   # (found order)
    assert modding.is_enabled("ness") and len(modding.extra_species()) == 1
    assert modding.activate(["ness"]) == ["ness"]
    assert not modding.is_enabled("species_pager")
    assert int(modding.extra_species()[0]) == 8            # numbered again from 8
    modding.deactivate()
    assert modding.enabled() == [] and modding.extra_species() == ()


def test_an_unknown_mod_is_an_error():
    with pytest.raises(KeyError):
        modding.activate(["no_such_mod"])
    with pytest.raises(KeyError):
        App(headless=True, mods=["no_such_mod"])


def test_each_app_decides_its_mods():
    app = App(headless=True, mods=["ness"])
    assert app.mods == ["ness"] and modding.enabled() == ["ness"]
    App(headless=True)                                     # (tools: no mods unless asked)
    assert modding.enabled() == []


def test_config_overrides_merge_over_the_file_values():
    info = modding.ModInfo("test", "Test", "")
    active = modding.ActiveMods()
    mod = modding.ModSetup(info, active)
    mod.override_config("rules", {"store": {"price_cap": 9999}})
    mod.override_config("rules", {"events": {"wampus_reward": [1000] * 4}})
    modding._active = active                               # (as activate() would)
    data = {"store": {"price_cap": 250, "start_mules": 14}, "events": {"wampus_reward": [100, 200, 300, 400]}}
    merged = modding.apply_config_overrides("rules", data)
    assert merged == {"store": {"price_cap": 9999, "start_mules": 14}, "events": {"wampus_reward": [1000] * 4}}
    assert data["store"]["price_cap"] == 250               # (the file's values are left alone)
    assert modding.apply_config_overrides("palettes", {"a": 1}) == {"a": 1}
    with pytest.raises(ValueError):
        mod.replace_scene("no_such_screen", object)


# --- remembering the choice ----------------------------------------------------------

def test_the_choice_is_remembered(tmp_path):
    path = str(tmp_path / "mods_enabled.toml")
    assert modding.load_choice(path) == [m.id for m in modding.discover() if m.default]
    modding.save_choice(["ness", "gone_mod"], path)
    assert modding.load_choice(path) == ["ness"]          # (mods no longer there are dropped)
    modding.save_choice([], path)
    assert modding.load_choice(path) == []


# --- the mods screen -----------------------------------------------------------------

def screen_text(app):
    return " ".join("".join(chr(32 + t) for t in row) for row in app.screen.tiles[:, :32])


def two_mods():
    """Ness and the species pager (the screen's tests do not depend on what
    else is in mods/)."""
    return [m for m in modding.discover() if m.id in ("ness", "species_pager")]


def run_mods_screen(pads, tmp_path, chosen=None, mods="two", settings=None):
    app = App(headless=True, pads_script=pads, mute=True)
    path = str(tmp_path / "mods_enabled.toml")
    if chosen is not None:
        modding.save_choice(chosen, path, settings)
    scene = ModsScene(app, then=lambda: TitleScene(app), settings_path=path,
                      mods=two_mods() if mods == "two" else mods)
    app.switch_to(scene)
    return app, scene, path


def test_the_mods_screen_lists_every_mod(tmp_path):
    app, scene, _ = run_mods_screen([[0, 0, 0, 0]] * 5, tmp_path)
    app.run(frames=3)
    text = screen_text(app)
    assert "CHOOSE YOUR MODS" in text and "NESS" in text and "SPECIES PAGER" in text
    assert "OFF" in text and "PLAY" in text and "..." not in text
    assert "NINTH PLAYABLE" in text              # the description of the first mod
    assert app.screen.sprites                              # the arrow


def test_a_long_list_scrolls(tmp_path):
    """Every mod in mods/ is listed; past six the list scrolls and "..."
    shows there is more."""
    held_down = [[0, 0, 0, 0]] * 3 + [[DOWN, 0, 0, 0]] * 200
    app, scene, _ = run_mods_screen(held_down, tmp_path, mods=None)
    assert len(scene.mods) > 6
    app.run(frames=3)
    rows = " ".join("".join(chr(32 + t) for t in row) for row in app.screen.tiles[6:19, :32])
    assert scene.mods[0].title.upper() in rows and "PLAY" not in rows and "..." in rows
    seen = set()
    for _ in range(150):                                   # (holding Down repeats)
        app.run(frames=1)
        seen.add(scene.cursor)
        text = screen_text(app)
        if scene.cursor < len(scene.mods):
            assert scene.mods[scene.cursor].title.upper()[:17] in text
    assert seen == set(range(scene.items))


def test_toggle_and_continue(tmp_path):
    """A turns Ness on, Down moves to the pager, A on, A off again; Start
    goes to the title with Ness on, and the choice is saved."""
    pads = [[0, 0, 0, 0]] * 2 + [[A, 0, 0, 0], [0, 0, 0, 0], [DOWN, 0, 0, 0], [0, 0, 0, 0],
                                 [A, 0, 0, 0], [0, 0, 0, 0], [B, 0, 0, 0], [0, 0, 0, 0],
                                 [START, 0, 0, 0]] + [[0, 0, 0, 0]] * 30
    app, scene, path = run_mods_screen(pads, tmp_path)
    app.run(frames=4)
    assert scene.chosen() == ["ness"] and "ON " in screen_text(app)
    app.run(frames=4)
    assert scene.chosen() == ["ness", "species_pager"]
    app.run(frames=2)
    assert scene.chosen() == ["ness"]
    app.run(frames=3)
    assert isinstance(app.scene, TitleScene)
    assert app.mods == ["ness"] and modding.enabled() == ["ness"]
    assert modding.load_choice(path) == ["ness"]
    assert app.ticks < 3                                   # (the title starts as at power-on)


def test_the_screen_starts_with_the_last_choice_and_play_continues(tmp_path):
    pads = [[0, 0, 0, 0]] * 2 + [[UP, 0, 0, 0], [0, 0, 0, 0], [A, 0, 0, 0]] + [[0, 0, 0, 0]] * 5
    app, scene, _ = run_mods_screen(pads, tmp_path, chosen=["species_pager"])
    assert scene.chosen() == ["species_pager"]
    app.run(frames=3)
    assert scene.cursor == len(scene.mods)                 # Up from the top wraps to PLAY
    assert "PLAY WITH 1 MOD ON" in screen_text(app)
    app.run(frames=3)
    assert isinstance(app.scene, TitleScene) and modding.enabled() == ["species_pager"]


def test_all_off_is_the_original_game(tmp_path):
    pads = [[0, 0, 0, 0]] * 2 + [[START, 0, 0, 0]] + [[0, 0, 0, 0]] * 5
    app, scene, path = run_mods_screen(pads, tmp_path, chosen=[])
    app.run(frames=5)
    assert isinstance(app.scene, TitleScene) and modding.enabled() == []


def test_descriptions_fit_the_screen():
    for mod in modding.discover():
        lines = wrap(mod.description)
        assert len(lines) <= 3 and all(len(line) <= 26 for line in lines)
    assert wrap("Pays $1000 ^ and more") == ["PAYS $1000   AND MORE"]


# --- NORMAL PLAY / MODS after the title (scenes/start_choice.py) ------------------------

TITLE_WAIT = 300          # the title takes A after 21 + 254 frames
HOLD = 5                  # the menus look at the controller every 5 frames


def title_then(pads, tmp_path, enabled=("ness",), start=None):
    """A windowed-style app (choice offered) on the title, settings in tmp_path;
    A on the title at frame TITLE_WAIT, then ``pads``."""
    from mule_game.scenes.start_choice import StartChoiceScene  # noqa: F401
    path = str(tmp_path / "mods_enabled.toml")
    modding.save_choice(list(enabled), path)
    if start is not None:
        modding.save_start(start, path)
    z = [0, 0, 0, 0]
    script = [z] * TITLE_WAIT + [[A, 0, 0, 0]] * 3 + [z] * 30 + pads + [z] * 40
    app = App(headless=True, pads_script=script, mute=True)
    app.offer_mods = True
    app.mods_settings_path = path
    app.switch_to(TitleScene(app))
    return app, path


def press(button, then=25):
    return [[button, 0, 0, 0]] * HOLD + [[0, 0, 0, 0]] * then


def test_the_title_comes_first_then_normal_play_or_mods(tmp_path):
    from mule_game.scenes.start_choice import StartChoiceScene
    app, path = title_then([], tmp_path)
    app.run(frames=TITLE_WAIT - 10)
    assert isinstance(app.scene, TitleScene)
    app.run(frames=30)
    assert isinstance(app.scene, StartChoiceScene) and app.scene.cursor == 0
    text = screen_text(app)
    assert "NORMAL PLAY" in text and "MODS" in text


def test_normal_play_is_the_original_and_keeps_the_saved_mods(tmp_path):
    app, path = title_then(press(A), tmp_path, enabled=("ness",))
    app.run(frames=TITLE_WAIT + 3 + 30 + HOLD + 25)
    assert isinstance(app.scene, setup.PlayerCountScene)
    assert app.mods == [] and modding.enabled() == []
    assert modding.load_choice(path) == ["ness"]             # (not erased)
    assert modding.load_start(path) == modding.START_NORMAL


def test_mods_opens_the_mods_screen_b_comes_back_and_play_goes_on(tmp_path):
    from mule_game.scenes.start_choice import StartChoiceScene
    pads = press(DOWN) + press(A) + [[B, 0, 0, 0]] + [[0, 0, 0, 0]] * 30 + press(A) + \
        [[START, 0, 0, 0]] + [[0, 0, 0, 0]] * 20
    app, path = title_then(pads, tmp_path, enabled=("ness",))
    app.run(frames=TITLE_WAIT + 3 + 30 + 2 * (HOLD + 25) - 10)
    assert isinstance(app.scene, ModsScene) and app.mods == []
    assert "B: BACK" in screen_text(app) and app.scene.chosen() == ["ness"]
    app.run(frames=10 + 1 + 15)
    assert isinstance(app.scene, StartChoiceScene) and app.scene.cursor == 1   # (on MODS)
    assert "NORMAL PLAY" in screen_text(app)
    app.run(frames=15 + HOLD + 25)
    assert isinstance(app.scene, ModsScene)
    ticks = app.ticks
    app.run(frames=1 + 15)
    assert isinstance(app.scene, setup.PlayerCountScene)
    assert app.mods == ["ness"] and modding.enabled() == ["ness"]
    assert app.ticks > ticks                                 # (no restart after the title)
    assert modding.load_start(path) == modding.START_MODS
    assert modding.load_choice(path) == ["ness"]
    modding.deactivate()


def test_the_last_choice_is_highlighted_next_time(tmp_path):
    from mule_game.scenes.start_choice import StartChoiceScene
    app, path = title_then(press(START), tmp_path, start=modding.START_MODS)
    app.run(frames=TITLE_WAIT + 30)
    assert isinstance(app.scene, StartChoiceScene) and app.scene.cursor == 1
    app.run(frames=3 + HOLD + 25)                            # (Start chooses too)
    assert isinstance(app.scene, ModsScene)


def test_the_start_choice_and_the_mods_choice_share_the_file(tmp_path):
    path = str(tmp_path / "mods_enabled.toml")
    modding.save_start(modding.START_MODS, path)              # (no file yet)
    assert modding.load_start(path) == modding.START_MODS
    assert modding.load_choice(path) == [m.id for m in modding.discover() if m.default]
    modding.save_choice(["ness"], path, {"golden_wampus": {"reward": 2000}})
    assert modding.load_start(path) == modding.START_MODS     # (kept)
    modding.save_start(modding.START_NORMAL, path)
    assert modding.load_start(path) == modding.START_NORMAL
    assert modding.load_choice(path) == ["ness"]
    assert modding.load_settings(path)["golden_wampus"]["reward"] == 2000
    assert modding.load_start(str(tmp_path / "none.toml")) == modding.START_NORMAL


def test_without_the_choice_the_title_goes_to_the_player_menu(tmp_path):
    """Headless runs and replays: the original's flow, frame for frame."""
    z = [0, 0, 0, 0]
    app = App(headless=True, pads_script=[z] * TITLE_WAIT + [[A, 0, 0, 0]] * 3 + [z] * 30, mute=True)
    assert app.offer_mods is False
    app.switch_to(TitleScene(app))
    app.run(frames=TITLE_WAIT + 2)
    assert isinstance(app.scene, setup.PlayerCountScene)


# --- the command line ----------------------------------------------------------------

def run_main(monkeypatch, args):
    """main.main without running frames; returns the app and its first scene."""
    made = {}

    def fake_run(self, frames=None):
        made["app"], made["scene"] = self, self._next
    monkeypatch.setattr(App, "run", fake_run)
    main.main(args)
    return made["app"], made["scene"]


def test_headless_runs_have_no_mods_and_no_mods_screen(monkeypatch):
    app, scene = run_main(monkeypatch, ["--headless", "--frames", "1"])
    assert app.mods == [] and isinstance(scene, TitleScene) and not app.offer_mods


def test_windowed_play_starts_on_the_title_and_offers_mods(monkeypatch):
    """The title comes first; the NORMAL PLAY / MODS choice after it, unless
    --mods or --no-mods settled it."""
    import mule_game.engine.app as app_module
    monkeypatch.setattr(app_module, "Platform", lambda scale, mute: None)
    app, scene = run_main(monkeypatch, ["--mute"])
    assert isinstance(scene, TitleScene) and app.offer_mods and app.mods == []
    app, scene = run_main(monkeypatch, ["--mute", "--no-mods"])
    assert isinstance(scene, TitleScene) and not app.offer_mods and app.mods == []
    app, scene = run_main(monkeypatch, ["--mute", "--mods", "ness"])
    assert isinstance(scene, TitleScene) and not app.offer_mods and app.mods == ["ness"]
    modding.deactivate()


def test_mods_on_the_command_line(monkeypatch):
    app, scene = run_main(monkeypatch, ["--headless", "--frames", "1", "--mods", "ness,species_pager"])
    assert app.mods == ["ness", "species_pager"] and isinstance(scene, TitleScene)
    app, scene = run_main(monkeypatch, ["--headless", "--frames", "1", "--mods", "ness",
                                        "--classic-species"])
    assert app.mods == ["ness"]
    with pytest.raises(SystemExit):
        run_main(monkeypatch, ["--headless", "--frames", "1", "--mods", "nope"])
    with pytest.raises(SystemExit):
        run_main(monkeypatch, ["--headless", "--frames", "1", "--mods", "ness", "--no-mods"])


def test_config_overrides_reach_the_config_files():
    """A mod's changes show wherever the rules are read through
    mule_game.config while it is on."""
    from mule_game import config
    assert config.get("rules", "store", "price_cap") == 250
    active = modding.ActiveMods()
    modding.ModSetup(modding.ModInfo("test", "Test", ""), active).override_config(
        "rules", {"store": {"price_cap": 9999}})
    modding._active = active
    assert config.get("rules", "store", "price_cap") == 9999
    assert config.rules()["store"]["mule_capacity"] == 14
    modding.deactivate()
    assert config.rules()["store"]["price_cap"] == 250
