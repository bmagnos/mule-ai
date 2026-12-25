"""Big colony (mods/big_colony) and planet maps (world/maps.py): 5-8 players
and bigger or hand-made maps play whole games; with no mods the colony,
its map and the setup screens are exactly the original's."""
from __future__ import annotations

import os

import pytest

from mule_game import modding
from mule_game.world import maps
from mule_game.world.auction import GoodsAuction, LandAuction, TRADER_X
from mule_game.world.model import ORIGINAL_MAP, Colony, Difficulty, Good, MapShape, PlayerColor, Terrain
from mule_game.world.planet import mountain_ranges
from mule_game.world.rng import Random
from mule_game.sim.game import new_colony, play_game

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VALLEY = os.path.join(ROOT, "mods", "irata_valley", "maps", "irata_valley.toml")


@pytest.fixture(autouse=True)
def no_mods():
    modding.deactivate()
    yield
    modding.deactivate()


# ------------------------------------------------------------------ mod off = original
def test_without_the_mod_the_colony_is_the_original():
    assert modding.colony_players() == 4
    assert modding.planet_map() is maps.ORIGINAL
    assert modding.map_shape() == ORIGINAL_MAP
    assert ORIGINAL_MAP.is_original and ORIGINAL_MAP.plot_count == 45
    assert (ORIGINAL_MAP.river_column, ORIGINAL_MAP.town_column, ORIGINAL_MAP.town_row) == (4, 4, 2)
    assert mountain_ranges(ORIGINAL_MAP) == [(0, 4), (5, 4)]
    assert list(PlayerColor.original()) == [PlayerColor(c) for c in range(4)]


def test_the_original_generator_draws_the_same_planet():
    """The planet maps' NesPlanet on 9 x 5 is the same planet and random draws
    as a colony with no map set (as before maps.py)."""
    for seed in range(5):
        a, b = new_colony(seed, Difficulty.STANDARD), new_colony(seed, Difficulty.STANDARD,
                                                                planet_map=maps.ORIGINAL)
        assert [(p.terrain, p.crystite, p.mountain_picture) for p in a.all_plots()] \
            == [(p.terrain, p.crystite, p.mountain_picture) for p in b.all_plots()]
        assert a.rng.below(256) == b.rng.below(256)


def test_player_count_menu_is_the_original_without_the_mod():
    from mule_game.engine.app import App
    from mule_game.scenes.setup import PlayerCountScene, SetupState
    app = App(headless=True)
    state = SetupState(rng=Random())
    scene = PlayerCountScene(app, state)
    assert state.seats == 4 and state.planet_map is None
    assert len(scene.ITEMS) == 4


# ------------------------------------------------------------------ the mod's settings
def test_the_mod_seats_players_and_picks_the_map():
    modding.activate(["big_colony"], {"big_colony": {"players": 8, "map": "huge"}})
    assert modding.colony_players() == 8
    shape = modding.map_shape()
    assert (shape.columns, shape.rows, shape.town_column, shape.town_row) == (17, 9, 8, 4)
    modding.activate(["big_colony"], {"big_colony": {"players": 5, "map": "original"}})
    assert modding.colony_players() == 5 and modding.planet_map() is maps.ORIGINAL


def test_bad_sizes_are_refused():
    with pytest.raises(ValueError):
        maps.nes_planet(10, 5)
    with pytest.raises(ValueError):
        maps.FixedPlanet("X", MapShape(3, 3), terrain=["...", ".T.", "..."])     # no river


# ------------------------------------------------------------------ a bigger planet
@pytest.mark.parametrize("columns,rows", [(13, 7), (17, 9)])
def test_a_bigger_planet(columns, rows):
    colony = new_colony(3, Difficulty.STANDARD, players=6, shape=MapShape(columns, rows))
    shape = colony.shape
    assert len(colony.plots) == rows and all(len(r) == columns for r in colony.plots)
    assert colony.plot(shape.town_index).terrain is Terrain.TOWN
    river = [colony.plot(r * columns + shape.river_column) for r in range(rows)]
    assert all(p.terrain in (Terrain.RIVER, Terrain.TOWN) and p.crystite == 0 for p in river)
    mountains = [p for p in colony.all_plots() if p.mountain_picture is not None]
    assert len(mountains) == rows * len(mountain_ranges(shape))
    assert all(p.index == r * columns + c for r, line in enumerate(colony.plots) for c, p in enumerate(line))
    peaks = sum(1 for p in colony.all_plots() if p.crystite == 3)
    assert peaks >= 3
    corner = colony.plot(0)
    assert len(colony.neighbours(corner)) == 2          # (side by side only, as the original)


def test_a_hand_made_map():
    valley = maps.load_map(VALLEY)
    assert (valley.shape.columns, valley.shape.rows) == (11, 7)
    colony = new_colony(1, Difficulty.STANDARD, planet_map=valley)
    assert colony.shape is valley.shape
    assert colony.plot(valley.shape.town_index).is_town
    assert colony.plot(2).mountain_picture == 1
    assert colony.plot(2).crystite == 3


# ------------------------------------------------------------------ N players
def big_colony(players: int, columns=13, rows=7, seed=7) -> Colony:
    return new_colony(seed, Difficulty.STANDARD, players=players, shape=MapShape(columns, rows))


def test_land_grant_gives_every_computer_a_plot():
    from mule_game.sim.game import land_grant
    colony = big_colony(8)
    land_grant(colony)
    owned = [sum(1 for p in colony.all_plots() if p.owner is player) for player in colony.players]
    assert owned == [1] * 8


def test_auctions_seat_every_trader():
    colony = big_colony(8)
    auction = GoodsAuction(colony, Good.SMITHORE)
    assert auction.n == 8 and len(auction.y) == 8 and len(TRADER_X) >= 8
    assert len(LandAuction(colony, colony.plot(0)).y) == 8


@pytest.mark.parametrize("players,columns,rows", [(6, 13, 7), (8, 13, 7)])
def test_a_whole_game_of_computers(players, columns, rows):
    result = play_game(2, "standard", players=players, shape=MapShape(columns, rows))
    assert result.rounds == 12 and len(result.scores) == players
    assert all(score > 0 for score in result.scores)


def test_a_whole_game_on_a_hand_made_map():
    result = play_game(4, "beginner", players=5, planet_map=maps.load_map(VALLEY))
    assert result.rounds == 6 and len(result.scores) == 5


def test_extra_seats_trade_like_the_first_four():
    """The extra computers sell and buy in the auctions too (they used to be
    left out of the computers' loops): over a few games no seat is far behind."""
    ranks = [0] * 8
    for seed in range(3):
        result = play_game(seed, "standard", players=8, shape=MapShape(13, 7))
        for p, rank in enumerate(result.ranks):
            ranks[p] += rank
    assert max(ranks[4:]) / 3 < 7.0


# ------------------------------------------------------------------ the scenes
def test_eight_players_play_through_the_scenes():
    """The real scenes, headless, with 8 computers on the huge map: from the
    landing to the first goods auction."""
    from mule_game.engine.app import App
    from mule_game.scenes.rounds import start_game
    modding.activate(["big_colony"], {"big_colony": {"players": 8, "map": "huge"}})
    app = App(headless=True, mods=["big_colony"], mod_settings={"big_colony": {"players": 8, "map": "huge"}})
    app.colony = new_colony(5, Difficulty.STANDARD, players=8, shape=MapShape(17, 9))
    start_game(app)
    seen = set()
    for _ in range(14000):
        app.step()
        seen.add(type(app.scene).__name__)
        if "GoodsAuctionScene" in seen and app.screen.size_in_tiles[0] > 32:
            break
    assert {"StatusScene", "LandGrantScene", "DevelopmentTurnScene", "GoodsAuctionScene"} <= seen
    assert app.screen.size_in_tiles == (32 + 6 * 4, 30)        # the auction board: 4 more lanes


# ------------------------------------------------------------------ the wider auction board
def test_the_declaring_wipes_every_lane_of_the_units_row():
    """After the buyers and sellers declare, the units row (0x19) is wiped
    under every trader (it was wiped for the first four only: players 5-8
    kept a stale "0" under UNITS TRADED all auction long)."""
    from mule_game.world.auction import PLAYER_TEXT_COL
    colony = big_colony(8)
    for p in colony.players:
        p.goods[Good.SMITHORE] = 5
    a = GoodsAuction(colony, Good.SMITHORE)
    wiped = []
    for _ in range(3000):
        if a.done:
            break
        a.frame([0, 0, 0, 0])
        wiped += [e.args for e in a.events if e.kind == "blank" and e.args[1] == 0x19]
        a.events.clear()
    assert wiped and all(col + count >= PLAYER_TEXT_COL[7] + 5 for col, _, count in wiped)


def test_the_extra_lanes_have_the_fourth_lanes_colours():
    """Players 5-8's lanes get the fourth lane's background palettes for all
    of its 6 columns: a 4-digit amount or "BUY" reached into a column left in
    the wrong colours (its last letter or digit in another colour)."""
    from mule_game.engine.app import App
    from mule_game.scenes.auction import GoodsAuctionScene, LANE_COLUMNS, LANE_COPY_COLS
    modding.activate(["big_colony"], {"big_colony": {"players": 8, "map": "large"}})
    app = App(headless=True, mute=True)
    app.colony = big_colony(8)
    app.switch_to(GoodsAuctionScene(app, Good.SMITHORE, on_done=lambda: None))
    for _ in range(60):
        app.step()
    areas = app.screen.areas
    first = LANE_COPY_COLS[0] // 2
    lane = areas[:, first:first + LANE_COLUMNS // 2]
    for k in range(1, 5):
        to = first + k * LANE_COLUMNS // 2
        assert (areas[11:, to:to + LANE_COLUMNS // 2] == lane[11:]).all(), k


def test_a_runaway_mule_leaves_a_bigger_map_at_its_edge():
    """A M.U.L.E. that escapes runs off to the right and is gone at the
    picture's edge: x 0x100 on the original map, further on a bigger one (it
    vanished in the middle of a 13-column map)."""
    from mule_game.engine.app import App
    from mule_game.scenes.development import DevelopmentTurnScene, Walker
    for columns, rows, gone_x in ((9, 5, 0x100), (13, 7, 8 * (3 * 13 + 4)), (17, 9, 8 * (3 * 17 + 4))):
        app = App(headless=True, mute=True)
        app.colony = new_colony(1, Difficulty.STANDARD, players=4 if columns == 9 else 8,
                                shape=MapShape(columns, rows))
        scene = DevelopmentTurnScene(app, 0, on_done=lambda: None)
        assert not scene.off_the_picture(Walker(gone_x - 1, 0xC0, None))
        assert scene.off_the_picture(Walker(gone_x, 0xC0, None))
        assert scene.off_the_picture(Walker(0x80, 8 * (4 * rows + 10), None))
