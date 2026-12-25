"""Mod settings: declared in a mod's manifest, set on the mods screen (a
mod's page) or on the command line, remembered in mods_enabled.toml and
given to the mod's setup; and the ``adjust`` hook."""
from __future__ import annotations

import pytest

from mule_game import config, modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.scenes.mods_screen import ModsScene
from mule_game.scenes.title import TitleScene
from test_modding import run_main, screen_text

A, B, START = int(Button.A), int(Button.B), int(Button.START)
UP, DOWN, LEFT, RIGHT = int(Button.UP), int(Button.DOWN), int(Button.LEFT), int(Button.RIGHT)
Z = [0, 0, 0, 0]

MANIFEST = '''title = "Test"
description = "A test mod."

[settings.reward]
type = "int"
label = "REWARD"
default = 1000
min = 100
max = 5000
step = 100
format = "${}"

[settings.cap]
type = "choice"
label = "CAP"
choices = ["none", 500, 1000]
default = "none"

[settings.lucky]
type = "bool"
label = "LUCKY"
default = false
'''


@pytest.fixture
def mods_dir(tmp_path):
    folder = tmp_path / "mods" / "testmod"
    folder.mkdir(parents=True)
    (folder / "mod.toml").write_text(MANIFEST)
    return str(tmp_path / "mods")


def test_settings_are_read_from_the_manifest(mods_dir):
    (mod,) = modding.discover(mods_dir)
    reward, cap, lucky = mod.settings
    assert (reward.key, reward.type, reward.default, reward.min, reward.max, reward.step) == \
        ("reward", "int", 1000, 100, 5000, 100)
    assert cap.choices == ("none", 500, 1000) and lucky.default is False
    assert mod.defaults() == {"reward": 1000, "cap": "none", "lucky": False}
    assert reward.show(1500) == "$1500" and cap.show("none") == "NONE" and cap.show(500) == "500"
    assert lucky.show(True) == "ON"


def test_moving_and_parsing_values(mods_dir):
    reward, cap, lucky = modding.discover(mods_dir)[0].settings
    assert reward.moved(1000, 1) == 1100 and reward.moved(5000, 1) == 5000 and reward.moved(100, -1) == 100
    assert cap.moved("none", 1) == 500 and cap.moved("none", -1) == 1000      # (choices go round)
    assert lucky.moved(False, 1) is True
    assert reward.parse("2000") == 2000 and cap.parse("NONE") == "none" and cap.parse("500") == 500
    assert lucky.parse("on") is True and lucky.parse("off") is False
    for setting, text in ((reward, "50"), (reward, "x"), (cap, "7"), (lucky, "maybe")):
        with pytest.raises(ValueError):
            setting.parse(text)


def test_a_bad_manifest_setting_is_an_error(tmp_path):
    folder = tmp_path / "bad"
    folder.mkdir()
    (folder / "mod.toml").write_text('title = "Bad"\n[settings.x]\ntype = "int"\ndefault = 9\nmin = 1\nmax = 5\n')
    with pytest.raises(ValueError):
        modding.discover(str(tmp_path))


def test_setup_gets_the_settings(monkeypatch):
    seen = []
    import mods.output_cap as output_cap
    real_setup = output_cap.setup
    monkeypatch.setattr(output_cap, "setup", lambda mod: (seen.append(dict(mod.settings)), real_setup(mod)))
    modding.activate(["output_cap"], {"output_cap": {"max_output": 15}})
    assert seen[-1] == {"max_output": 15} == modding.settings("output_cap")
    modding.activate(["output_cap"])                                          # defaults
    assert seen[-1] == {"max_output": 12}
    with pytest.raises(KeyError):
        modding.activate(["output_cap"], {"output_cap": {"nope": 1}})
    modding.deactivate()
    assert modding.settings("output_cap") == {}


def test_settings_are_remembered(mods_dir, tmp_path):
    path = str(tmp_path / "mods_enabled.toml")
    assert modding.load_settings(path, mods_dir) == {"testmod": {"reward": 1000, "cap": "none", "lucky": False}}
    modding.save_choice(["testmod"], path, {"testmod": {"reward": 3000, "cap": 500, "lucky": True}})
    assert modding.load_choice(path, mods_dir) == ["testmod"]
    assert modding.load_settings(path, mods_dir) == {"testmod": {"reward": 3000, "cap": 500, "lucky": True}}
    # a value no longer allowed falls back to the default
    modding.save_choice([], path, {"testmod": {"reward": 99999}})
    assert modding.load_settings(path, mods_dir)["testmod"]["reward"] == 1000


def test_the_command_line_takes_settings(mods_dir, monkeypatch):
    ids, settings = modding.parse_mods_arg("testmod:reward=2000:lucky=on", mods_dir)
    assert ids == ["testmod"] and settings == {"testmod": {"reward": 2000, "lucky": True}}
    for bad in ("testmod:reward=1", "testmod:nope=1", "testmod:reward", "nope"):
        with pytest.raises(ValueError):
            modding.parse_mods_arg(bad, mods_dir)
    app, _ = run_main(monkeypatch, ["--headless", "--frames", "1", "--mods",
                                    "golden_wampus:reward=2000:chance=5,ness"])
    assert app.mods == ["golden_wampus", "ness"]
    assert modding.settings("golden_wampus") == {"reward": 2000, "chance": 5}
    with pytest.raises(SystemExit):
        run_main(monkeypatch, ["--headless", "--frames", "1", "--mods", "golden_wampus:reward=7"])


def test_adjust_passes_values_through_the_mods_functions():
    active = modding.ActiveMods()
    mod = modding.ModSetup(modding.ModInfo("test", "Test", ""), active)
    mod.adjust("wampus_reward", lambda reward, colony, player: reward * 2)
    mod.adjust("wampus_reward", lambda reward, colony, player: reward + 1)
    with pytest.raises(ValueError):
        mod.adjust("no_such_number", lambda v: v)
    assert modding.adjusted("wampus_reward", 100, None, None) == 100       # (nothing on)
    modding._active = active
    assert modding.adjusted("wampus_reward", 100, None, None) == 201
    assert modding.adjusted("mule_price", 100, None, None) == 100


def test_config_with_changes_is_kept_until_the_mods_change():
    modding.activate(["output_cap"])
    assert config.rules() is config.rules()                 # (not merged again on every use)
    assert config.rules()["production"]["max_output"] == 12
    modding.activate(["output_cap"], {"output_cap": {"max_output": 16}})
    assert config.rules()["production"]["max_output"] == 16
    modding.deactivate()
    assert config.rules()["production"]["max_output"] == 8


# --- a mod's page on the mods screen --------------------------------------------------

def wampus_screen(pads, tmp_path):
    mods = [m for m in modding.discover() if m.id in ("golden_wampus", "ness")]
    app = App(headless=True, pads_script=pads + [Z] * 30, mute=True)
    path = str(tmp_path / "mods_enabled.toml")
    scene = ModsScene(app, then=lambda: TitleScene(app), settings_path=path, mods=mods)
    app.switch_to(scene)
    return app, scene, path


def test_a_mods_page_changes_its_settings(tmp_path):
    """Right opens the golden wampus's page; Down, Right x5 raises the reward
    to $1500; Down, Left x2 makes the chance 1 in 8; Up x2, A turns it on;
    B back to the list; Start plays with those settings, remembered."""
    def press(b):
        return [[b, 0, 0, 0], Z]
    pads = [Z] * 2 + press(RIGHT) + press(DOWN) + press(RIGHT) * 5 + press(DOWN) + press(LEFT) * 2
    pads += press(UP) * 2 + press(A) + press(B) + [[START, 0, 0, 0]]
    app, scene, path = wampus_screen(pads, tmp_path)
    app.run(frames=4)
    assert scene.page is not None and scene.page.id == "golden_wampus"
    text = screen_text(app)
    assert "GOLDEN WAMPUS" in text and "REWARD" in text and "$1000" in text and "1 IN 10" in text
    assert "BACK" in text and "TURN" not in text
    app.run(frames=2 + 10)
    assert scene.values["golden_wampus"]["reward"] == 1500 and "$1500" in screen_text(app)
    app.run(frames=2 + 4)
    assert scene.values["golden_wampus"]["chance"] == 8
    assert "HOW OFTEN" in screen_text(app)                     # the setting's help
    app.run(frames=4 + 2)
    assert scene.chosen() == ["golden_wampus"]
    app.run(frames=2)
    assert scene.page is None and "CHOOSE YOUR MODS" in screen_text(app)
    app.run(frames=4)
    assert isinstance(app.scene, TitleScene)
    assert app.mods == ["golden_wampus"] and modding.settings("golden_wampus") == {"reward": 1500, "chance": 8}
    assert modding.load_settings(path)["golden_wampus"] == {"reward": 1500, "chance": 8}


def test_holding_right_keeps_changing_and_back_on_a(tmp_path):
    pads = [Z] * 2 + [[RIGHT, 0, 0, 0], Z, [DOWN, 0, 0, 0], Z] + [[RIGHT, 0, 0, 0]] * 60 + [Z]
    pads += [[DOWN, 0, 0, 0], Z, [DOWN, 0, 0, 0], Z, [A, 0, 0, 0], Z]
    app, scene, _ = wampus_screen(pads, tmp_path)
    app.run(frames=6 + 61)
    assert scene.values["golden_wampus"]["reward"] > 1000 + 2 * 100       # (repeats while held)
    app.run(frames=6)
    assert scene.page is None                                            # A on BACK
    assert scene.chosen() == []                                          # (settings do not turn it on)


def test_screen_starts_with_the_remembered_settings(tmp_path):
    path = str(tmp_path / "mods_enabled.toml")
    modding.save_choice(["golden_wampus"], path, {"golden_wampus": {"reward": 4000, "chance": 3}})
    app = App(headless=True, pads_script=[Z] * 3 + [[RIGHT, 0, 0, 0]] + [Z] * 3, mute=True)
    scene = ModsScene(app, then=lambda: TitleScene(app), settings_path=path,
                      mods=[m for m in modding.discover() if m.id == "golden_wampus"])
    app.switch_to(scene)
    app.run(frames=6)
    assert "$4000" in screen_text(app) and "1 IN 3" in screen_text(app)


def test_every_mods_settings_fit_its_page():
    from mule_game.scenes.mods_screen import LABEL_WIDTH, SETTING_HELP_LINES, VALUE_WIDTH, wrap
    for mod in modding.discover():
        for setting in mod.settings:
            assert len(setting.label) <= LABEL_WIDTH and len(wrap(setting.help)) <= SETTING_HELP_LINES
            assert "+" not in setting.help                       # (the font has no plus sign)
            values = [setting.min, setting.max] if setting.type == "int" else \
                list(setting.choices) if setting.type == "choice" else [False, True]
            assert all(len(setting.show(v)) <= VALUE_WIDTH for v in values)
