"""The M.U.L.E. output mod (mods/output_cap): one M.U.L.E. may make more
than the original's 8 units in a round."""
from __future__ import annotations

from mule_game import modding
from mule_game.world import production
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random


def rich_plot_production():
    """A food M.U.L.E. on a plot made to yield 11 (Beginner: no spread)."""
    players = [Player(PlayerColor(p), Species.HUMANOID, p > 0) for p in range(4)]
    c = Colony(Difficulty.BEGINNER, players, rng=Random.power_on())
    new_game(c)
    c.round = 1
    plot = c.plot_at(0, 0)
    plot.owner, plot.outfit = c.players[0], Good.FOOD
    plot.base_yield = {**plot.base_yield, Good.FOOD: 11}
    c.players[0].goods[Good.ENERGY] = 10
    production.produce(c)
    return plot.production


def test_the_original_stops_at_8():
    assert production.max_output() == 8 and production.clamp_output(11) == 8
    assert rich_plot_production() == 8


def test_the_mod_raises_the_cap_to_12_or_as_set():
    modding.activate(["output_cap"])
    assert production.clamp_output(11) == 11 and production.clamp_output(15) == 12
    assert rich_plot_production() == 11
    modding.activate(["output_cap"], {"output_cap": {"max_output": 9}})
    assert rich_plot_production() == 9
    assert production.clamp_output(0x90) == 0                          # (a negative spread result)


def test_the_map_shows_at_most_8_marks():
    import test_town as T
    from mule_game.scenes.map_view import MARKS_ROOM
    from mule_game.scenes.production import ProductionScene
    assert MARKS_ROOM == 8
    app = T.make_app()
    modding.activate(["output_cap"])
    scene = ProductionScene(app, lambda: None)
    app.switch_to(scene)
    T.hold(app, 0, 3)
    plot = app.colony.plot_at(0, 0)
    for marks in range(1, 13):
        scene.draw_mark(plot, marks)                                  # (no error past 8)
    assert scene.marks_shown[(0, 0)] == 8
    # past 8 the number is written on the plot's bottom row
    from mule_game.scenes.map_view import plot_tile_position
    col, bottom = plot_tile_position(0, 0)
    before = app.screen.tiles.copy()
    scene.screen.text(col + 1, bottom, "12")
    assert (app.screen.tiles == before).all()                         # (already there)

