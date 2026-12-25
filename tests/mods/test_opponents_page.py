"""One mods-screen page for the computer opponents (mods/ai_personalities,
"Opponents"): the cunning computer (mods/smart_ai, hidden from the list) is
one of its opponents, each opponent is described on its opponent page, and
the seats are chosen on the opponent screen, not on the mods page."""
from __future__ import annotations

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.scenes.mods_screen import ModsScene


def setup_function():
    modding.deactivate()


def teardown_function():
    modding.deactivate()


def screen(tmp_path, chosen, settings=None):
    app = App(headless=True)
    scene = ModsScene(app, then=lambda: None, chosen=chosen, settings=settings or {},
                      settings_path=str(tmp_path / "mods.toml"))
    app.scene = scene
    scene.enter()
    return app, scene


def test_one_entry_for_the_computer_opponents(tmp_path):
    app, scene = screen(tmp_path, ["smart_ai"])         # (a choice remembered from before)
    ids = [m.id for m in scene.mods]
    assert "smart_ai" not in ids and "ai_personalities" in ids
    assert scene.on["ai_personalities"]                  # took over the cunning computers
    page = next(m for m in scene.mods if m.id == "ai_personalities")
    scene.page = page
    keys = [getattr(item, "key", item) for item in scene.page_items()]
    assert keys[:4] == ["MOD", "computers", "level", "variability"] and keys[-1] == "BACK"
    assert not {"blue", "green", "magenta", "red", "others"} & set(keys)     # no seat settings


def test_remembered_seat_settings_are_not_kept(tmp_path):
    app, scene = screen(tmp_path, ["ai_personalities"], {"ai_personalities": {"blue": "adaptive"}})
    assert scene.values["ai_personalities"]["blue"] == "default"


def test_the_opponent_page_describes_each_opponent(tmp_path):
    app, scene = screen(tmp_path, ["ai_personalities"])
    scene.page = next(m for m in scene.mods if m.id == "ai_personalities")
    scene.page_cursor = 1                                # COMPUTERS

    def press(button):
        app.pads.set_frame([int(button)])
        scene.update()
        app.pads.set_frame([0])

    press(Button.A)
    assert scene.detail_item is not None and scene.detail_item.key == "computers"
    seen = set()
    for _ in range(len(scene.detail_item.options)):
        o = scene.opponent_pointed()
        assert o is not None and o.description
        seen.add(o.id)
        scene.draw()
        press(Button.RIGHT)
    assert {"original", "cunning", "neural", "adaptive", "spoiler", "helper", "colony", "director", "random"} == seen
    press(Button.B)
    assert scene.detail_item is None


def test_cunning_is_offered_without_its_own_mod():
    modding.activate(["ai_personalities"], {"ai_personalities": {"computers": "cunning"}})
    assert "cunning" in [o.id for o in modding.opponent_options()]
    assert all(modding.default_opponent(c) == "cunning" for c in ("blue", "red", "yellow", "purple"))
    from mule_game.sim.game import new_colony
    from mule_game.world.model import Difficulty
    colony = new_colony(1, Difficulty.STANDARD)
    strategies = [type(modding.computer_strategy(colony, p)).__name__ for p in colony.players]
    assert strategies == ["SmartComputer"] * 4
    # with smart_ai on by itself (the tools) it offers the cunning computer with its own settings
    ids = modding.activate(["ai_personalities", "smart_ai"])
    assert [o.id for o in modding.opponent_options()].count("cunning") == 1 and ids[-1] == "smart_ai"
