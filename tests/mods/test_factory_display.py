"""The production screen with a factory: a plot making more than 9 units shows
the whole number (the factory's picture hides the plot's bottom row, where the
number would be)."""
from __future__ import annotations

from mule_game import modding
from mule_game.scenes import world_calls
from mule_game.scenes.map_view import COUNT_LABELS, plot_tile_position
from mule_game.scenes.production import ProductionScene
from mule_game.world.model import Good

import test_town as T


def production_screen(energy_yield, building, monkeypatch):
    """The production screen of a colony with one energy plot (with a factory
    of at most 15 units: twice ``energy_yield``)."""
    app = T.make_app()
    modding.activate(["factory"], {"factory": {"cap": 15}})
    monkeypatch.setattr(world_calls, "pick_round_event", lambda colony: None)
    plot = app.colony.plot_at(0, 0)
    plot.owner, plot.outfit, plot.building = app.colony.players[0], Good.ENERGY, building
    plot.base_yield = {**plot.base_yield, Good.ENERGY: energy_yield}
    done = []
    scene = ProductionScene(app, lambda: done.append(True))
    app.switch_to(scene)
    return app, scene, plot, done


def test_a_factory_plot_counts_up_to_15_on_screen(monkeypatch):
    app, scene, plot, done = production_screen(8, "factory", monkeypatch)
    seen, labels = [], []
    for _ in range(2000):
        T.hold(app, 0, 1)
        if done:
            break
        count = scene.count_labels.get((0, 0))
        if count is not None:
            seen.append(count)
            labels = [i for i in app.screen.images if i[1] == COUNT_LABELS]
    assert plot.production == 15
    assert seen == sorted(seen) and set(seen) == set(range(1, 16))
    # the label drawn is "15", above the factory's picture
    assert [i[2] for i in labels] == [15]
    factory_top = min(i[4] - 12 for i in app.screen.images if i[1] == "factory_building")
    assert labels[0][4] < factory_top
    col, bottom = plot_tile_position(0, 0)
    assert col * 8 <= labels[0][3] and labels[0][3] + 13 <= (col + 3) * 8


def test_a_plot_without_a_building_has_no_label(monkeypatch):
    app, scene, plot, done = production_screen(8, None, monkeypatch)
    for _ in range(600):
        T.hold(app, 0, 1)
    assert scene.marks_shown[(0, 0)] == 8 and not scene.count_labels
