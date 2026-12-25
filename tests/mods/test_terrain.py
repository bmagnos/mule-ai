"""The terrain mod (mods/terrain): mountains make smithore by their number
of peaks; optionally the computer versions' other yields."""
from __future__ import annotations

from mule_game import modding
from mule_game.world import production
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species, Terrain
from mule_game.world.planet import new_game
from mule_game.world.rng import Random

PEAKS = {Terrain.MOUNTAIN_1: 1, Terrain.MOUNTAIN_2: 2, Terrain.MOUNTAIN_3: 3}


def colony():
    players = [Player(PlayerColor(p), Species.HUMANOID, p > 0) for p in range(4)]
    c = Colony(Difficulty.BEGINNER, players, rng=Random.power_on())
    new_game(c)
    return c


def yields(c, terrain):
    return {tuple(p.base_yield[g] for g in (Good.FOOD, Good.ENERGY, Good.SMITHORE))
            for p in c.all_plots() if p.terrain in terrain}


def test_without_the_mod_every_plot_makes_one_smithore():
    c = colony()
    assert all(p.base_yield[Good.SMITHORE] == 1 for p in c.all_plots())


def test_smithore_by_peaks_default_two_to_four():
    modding.activate(["terrain"])
    c = colony()
    mountains = [p for p in c.all_plots() if p.terrain.is_mountain]
    assert {p.terrain for p in mountains} >= {Terrain.MOUNTAIN_2, Terrain.MOUNTAIN_3}
    for plot in mountains:
        assert plot.base_yield[Good.SMITHORE] == {1: 2, 2: 3, 3: 4}[PEAKS[plot.terrain]]
        assert (plot.base_yield[Good.FOOD], plot.base_yield[Good.ENERGY]) == (2, 3)
    assert yields(c, {Terrain.PLAINS}) == {(2, 3, 1)}
    assert yields(c, {Terrain.RIVER, Terrain.TOWN}) == {(4, 2, 1)}
    # a smithore M.U.L.E. on a 3-peak mountain makes 4 (before neighbours and the spread)
    plot = next(p for p in mountains if p.terrain is Terrain.MOUNTAIN_3)
    plot.owner, plot.outfit = c.players[0], Good.SMITHORE
    assert production.plot_output(c, c.holdings(), plot, Good.SMITHORE, 0) == 4


def test_the_range_and_computer_yields_are_settings():
    modding.activate(["terrain"], {"terrain": {"smithore_min": 1, "smithore_max": 6, "computer_yields": True}})
    c = colony()
    for plot in c.all_plots():
        if plot.terrain.is_mountain:
            assert plot.base_yield[Good.SMITHORE] == {1: 1, 2: 3, 3: 6}[PEAKS[plot.terrain]]
            assert (plot.base_yield[Good.FOOD], plot.base_yield[Good.ENERGY]) == (1, 1)
    assert yields(c, {Terrain.RIVER}) == {(4, 2, 0)}
    assert yields(c, {Terrain.PLAINS}) == {(2, 3, 1)}
    from mods.terrain import smithore_by_peaks
    assert smithore_by_peaks(5, 2) == {1: 2, 2: 3, 3: 5}                 # (given the wrong way round)


def test_one_peak_makes_the_least():
    from mods.terrain import base_yields
    yields = base_yields({"smithore_min": 2, "smithore_max": 4, "computer_yields": False})
    assert [yields[f"mountain_{n}"]["smithore"] for n in (1, 2, 3)] == [2, 3, 4]
