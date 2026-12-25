"""Tests of the world rules (mule_game/world). They need nothing but mule_game.

The full check against the original is mule-python/tools/check_world.py, which
replays a RAM recording of a whole Beginner game rule by rule; the values marked
"recording" below come from that recording.
"""
from __future__ import annotations

import pytest

from mule_game.world import ai, events, planet, production, scoring, store, turn
from mule_game.world.model import (Colony, Difficulty, Good, Player, PlayerColor, RoundEvent, Species,
                                   Terrain)
from mule_game.world.rng import BOOT_WAIT_STEPS, Random


def make_colony(difficulty=Difficulty.BEGINNER, humans=1, title_steps=176, species=None) -> Colony:
    species = species or [Species.SPHEROID] + [Species.MECHTRON] * 3
    players = [Player(PlayerColor(i), species[i], i >= humans) for i in range(4)]
    rng = Random.power_on()
    rng.skip(title_steps)
    colony = Colony(difficulty, players, rng=rng)
    planet.new_game(colony)
    return colony


def give(colony, player, index, outfit=None):
    plot = colony.plot(index)
    plot.owner = colony.players[player]
    plot.outfit = outfit
    return plot


# ---------------------------------------------------------------- the generator
def test_power_on_table():
    table = Random.initial_table()
    assert table[54] == 0x4B and table[53] == 0x60
    assert Random.power_on().draws == 0


def test_below_and_spread():
    rng = Random()
    b = Random()
    assert rng.below(0) == 0 and rng.draws == 1         # below(0) still uses a byte
    assert rng.spread(5, 0) == 5 and rng.draws == 1     # no spread: no draws
    rng.spread(5, 2)
    assert rng.draws == 13                              # a spread adds up 12 bytes
    for _ in range(13):
        b.next_byte()
    assert rng.state() == b.state()


def test_copy_is_independent():
    rng = Random.power_on()
    twin = rng.copy()
    assert [rng.next_byte() for _ in range(5)] == [twin.next_byte() for _ in range(5)]


# ---------------------------------------------------------------- the planet (recording)
RECORDED_CRYSTITE = [0, 1, 2, 3, None, 1, 0, 0, 0, 0, 0, 1, 2, None, 0, 0, 0, 0, 0, 0, 1, 2, None, 0, 0,
                     0, 0, 0, 1, 2, 3, None, 1, 0, 0, 0, 0, 1, 2, 3, None, 1, 0, 0, 0]
RECORDED_MOUNTAIN_COLUMNS = [0, 8, 2, 6, 2, 7, 3, 7, 3, 5]
RECORDED_MOUNTAIN_PICTURES = [1, 4, 3, 4, 1, 1, 0, 3, 1, 4]


def test_new_game_matches_recording():
    """The recorded game: 176 title-screen frames after power-on, then new game."""
    colony = make_colony()
    for plot, level in zip(colony.all_plots(), RECORDED_CRYSTITE):
        if level is not None:
            assert plot.crystite == level, plot.index
    mountains = [(p.column, p.mountain_picture) for p in colony.all_plots() if p.mountain_picture is not None]
    assert mountains == list(zip(RECORDED_MOUNTAIN_COLUMNS, RECORDED_MOUNTAIN_PICTURES))
    assert colony.map_variant == 0
    assert colony.rng.state()[:2] == (0, 31)           # 24 draws: 3 peaks, 10 columns, 10 pictures, variant
    assert colony.plot(22).terrain is Terrain.TOWN and colony.plot(4).terrain is Terrain.RIVER


def test_new_game_starting_values():
    colony = make_colony(species=[Species.HUMANOID, Species.FLAPPER, Species.MECHTRON, Species.PACKER])
    assert [p.money for p in colony.players] == [600, 1600, 1000, 1000]
    assert colony.players[0].goods == {Good.FOOD: 8, Good.ENERGY: 4, Good.SMITHORE: 0, Good.CRYSTITE: 0}
    s = colony.store
    assert (s.stock[Good.FOOD], s.stock[Good.ENERGY], s.stock[Good.SMITHORE], s.mules) == (16, 16, 8, 14)
    assert (s.price[Good.FOOD], s.price[Good.ENERGY], s.price[Good.SMITHORE], s.mule_price) == (25, 25, 50, 100)
    assert colony.last_round == 6 and colony.food_need == 3
    tournament = make_colony(Difficulty.TOURNAMENT)
    assert tournament.last_round == 12 and tournament.players[1].money == 1200
    assert tournament.players[0].goods[Good.FOOD] == 4


def test_base_yields():
    colony = make_colony()
    plains = next(p for p in colony.all_plots() if p.terrain is Terrain.PLAINS)
    river = colony.plot(4)
    assert plains.base_yield[Good.FOOD] == 2 and plains.base_yield[Good.ENERGY] == 3
    assert river.base_yield[Good.FOOD] == 4 and river.base_yield[Good.ENERGY] == 2
    assert all(p.base_yield[Good.SMITHORE] == 1 for p in colony.all_plots())


def test_random_free_plot_draws_only_with_free_land():
    colony = make_colony()
    before = colony.rng.draws
    assert planet.random_free_plot(colony).is_free
    assert colony.rng.draws == before + 1
    for plot in colony.all_plots():
        plot.owner = colony.players[0]
    assert planet.random_free_plot(colony) is None and colony.rng.draws == before + 1


def test_spread_crystite_from_a_known_high_plot():
    colony = make_colony()
    plot = colony.plot(10)
    plot.crystite_survey, plot.crystite_guess = 3, False
    planet.spread_crystite(colony)
    assert (colony.plot(11).crystite_survey, colony.plot(11).crystite_guess) == (2, False)
    assert colony.plot(12).crystite_survey == 1


# ---------------------------------------------------------------- production
def test_learning_curve_and_neighbours():
    colony = make_colony()
    plots = [give(colony, 1, i, Good.ENERGY) for i in (9, 10, 11)]        # a row of plains
    for p in plots:
        p.terrain = Terrain.PLAINS
    production.run_production(colony)
    # 3 energy each + 1 (three M.U.L.E.s) + 1 (a neighbour works energy too)
    assert [p.production for p in plots] == [5, 5, 5]


def test_energy_shortage_switches_mules_off():
    colony = make_colony()
    player = colony.players[1]
    player.goods[Good.ENERGY] = 0
    food = [give(colony, 1, i, Good.FOOD) for i in (0, 2)]
    production.run_production(colony)
    assert [p.production for p in food] == [0, 0]
    player.goods[Good.ENERGY] = 1
    production.run_production(colony)
    assert sorted(p.production for p in food) == [0, 2]


def test_spread_and_limits():
    colony = make_colony(Difficulty.TOURNAMENT)
    give(colony, 1, 0, Good.FOOD)
    for _ in range(30):
        production.run_production(colony)
        assert 0 <= colony.plot(0).production <= 8


def test_reveal_steps_show_every_unit():
    colony = make_colony()
    colony.round = 1
    give(colony, 1, 0, Good.FOOD).production = 3
    give(colony, 2, 8, Good.ENERGY).production = 2
    steps = list(production.reveal_steps(colony))
    assert len(steps) == 5
    assert all(1 <= pause <= 16 for _p, _n, pause in steps)
    assert max(n for p, n, _ in steps if p.index == 0) == 3


def test_goods_before_auction():
    colony = make_colony()
    p = colony.players[1]
    give(colony, 1, 0, Good.FOOD).production = 4
    p.goods[Good.FOOD] = 8                       # recording, round 1: 8 - 3 = 5, spoil 2, +4 = 7
    production.goods_before_auction(colony, Good.FOOD)
    assert p.goods[Good.FOOD] == 7
    p.goods[Good.ENERGY] = 4                     # one non-energy M.U.L.E. uses 1; 3 left, none spoil
    production.goods_before_auction(colony, Good.ENERGY)
    assert p.goods[Good.ENERGY] == 3
    p.goods[Good.SMITHORE] = 70
    production.goods_before_auction(colony, Good.SMITHORE)
    assert p.goods[Good.SMITHORE] == 50


def test_food_need_rises_every_fourth_round():
    colony = make_colony(Difficulty.STANDARD)
    colony.round = 4
    production.raise_food_need(colony)
    assert colony.food_need == 4
    colony.round = 5
    production.raise_food_need(colony)
    assert colony.food_need == 4


# ---------------------------------------------------------------- store
def test_supply_equal_to_demand_keeps_the_price():
    assert store.supply_and_demand_price(100, 20, 20) == 100
    assert store.supply_and_demand_price(100, 40, 20) < 100 < store.supply_and_demand_price(100, 10, 20)


def test_store_prices_recording_round_1():
    """Recording, round 1: food 25 -> 30, energy and smithore unchanged."""
    colony = make_colony()
    give(colony, 0, 0)
    give(colony, 1, 13, Good.FOOD).production = 4
    give(colony, 2, 21, Good.SMITHORE).production = 1
    give(colony, 3, 23, Good.SMITHORE).production = 1
    colony.round = 1
    colony.players[0].goods[Good.FOOD] = 4
    colony.store.stock[Good.SMITHORE], colony.store.mules = 0, 21
    store.settle_production(colony)
    assert [colony.store.price[g] for g in (Good.FOOD, Good.ENERGY, Good.SMITHORE)] == [30, 25, 50]
    assert 50 <= colony.store.price[Good.CRYSTITE] < 150
    assert colony.store.price_floor[Good.SMITHORE] == 20


def test_build_mules():
    colony = make_colony()
    s = colony.store
    s.stock[Good.SMITHORE], s.mules, s.price[Good.SMITHORE] = 9, 10, 64
    assert store.build_mules(colony) == 4
    assert (s.stock[Good.SMITHORE], s.mules, s.mule_price) == (1, 14, 120)


def test_buy_outfit_return():
    colony = make_colony()
    p = colony.players[0]
    assert store.outfit_mule(colony, p, Good.FOOD) is store.StoreError.NEED_A_MULE
    assert store.buy_mule(colony, p) is None and p.leading_mule and p.money == 900
    assert store.outfit_mule(colony, p, Good.CRYSTITE) is None and p.money == 800
    assert store.require_no_mule(p) is store.StoreError.NO_MULES_ALLOWED
    store.return_mule(colony, p)
    assert p.money == 900 and not p.leading_mule and colony.store.mules == 14
    p.money = 10
    assert store.buy_mule(colony, p) is store.StoreError.NOT_ENOUGH_MONEY


# ---------------------------------------------------------------- events
def test_round_event_quota():
    colony = make_colony()
    seen = [events.pick_round_event(colony) for _ in range(20)]
    assert sorted(seen) == sorted(e for e in RoundEvent for _ in range(planet.EVENT_QUOTA[e]))
    assert events.pick_round_event(colony) is None


def test_round_event_effects():
    colony = make_colony()
    energy = give(colony, 1, 0, Good.ENERGY)
    ore = give(colony, 2, 2, Good.SMITHORE)
    energy.production, ore.production = 7, 5
    events.apply_round_event(colony, RoundEvent.SUNSPOT)
    events.apply_round_event(colony, RoundEvent.PLANETQUAKE)
    assert (energy.production, ore.production) == (8, 2)
    events.apply_round_event(colony, RoundEvent.STORE_FIRE)
    assert colony.store.stock[Good.FOOD] == colony.store.stock[Good.SMITHORE] == 0
    colony.players[2].goods[Good.SMITHORE] = 6
    assert events.apply_round_event(colony, RoundEvent.PIRATE_SHIP) is Good.SMITHORE
    assert colony.players[2].goods[Good.SMITHORE] == 0 and ore.production == 0
    row = events.apply_round_event(colony, RoundEvent.ACID_RAIN)
    assert 0 <= row < 5
    hit = events.apply_round_event(colony, RoundEvent.METEORITE)
    assert hit.crystite == 4 and not hit.is_river


def test_bad_luck_spares_the_bottom_two():
    colony = make_colony()
    give(colony, 0, 0, Good.FOOD)
    colony.turn_order = [1, 2, 3, 0]          # player 0 is last
    colony.personal_events_seen = {e for e in range(22) if not events.is_bad(e)}
    for _ in range(200):
        assert events.personal_event(colony, colony.players[0]) is None


def test_personal_event_money_and_text():
    colony = make_colony()
    colony.round = 5
    assert events.event_money(colony, 15) == 2 * 25 * 2
    event = events._try_event(colony, colony.players[1], 15, colony.holdings())
    assert event.money == 100 and "$100" in event.text and event.text.startswith("   ***   ")


def test_pub_and_wampus():
    colony = make_colony()
    colony.round = 1
    assert 50 <= events.pub_winnings(colony, 100) < 250
    colony.round = 9
    assert events.wampus_reward(colony) == 300
    assert events.pub_winnings(colony, 127) <= 250
    spot = events.place_wampus(colony)
    assert 0 <= spot.mountain < 10


# ---------------------------------------------------------------- turn time
def test_development_time():
    colony = make_colony()
    p = colony.players[0]
    assert turn.development_time(colony, p) == 127
    p.goods[Good.FOOD] = 1
    assert turn.development_time(colony, p) == 49        # recording, round 2
    p.goods[Good.FOOD] = 0
    assert turn.development_time(colony, p) == 10        # recording, rounds 3, 5, 6


def test_turn_clock():
    clock = turn.TurnClock(4)
    for _ in range(61):
        clock.tick()
    assert clock.time == 2
    for _ in range(122):
        clock.tick()
    assert clock.time == 0 and clock.expired


def test_distance_to_town():
    colony = make_colony()
    assert turn.distance_to_town(colony.plot(23)) == 1
    assert turn.distance_to_town(colony.plot(4)) == 5          # river column: 2 x 2 rows + 1
    assert turn.walk_cost(colony.plot(23), turn.INSTALL_ERRAND) == 29


# ---------------------------------------------------------------- scores
def test_scores_leave_out_food_outfits():
    """Recording, round 3: land = $500 a plot + outfits, but not food outfits."""
    colony = make_colony()
    for i, outfit in zip((0, 1, 2), (Good.FOOD, Good.ENERGY, Good.SMITHORE)):
        give(colony, 1, i, outfit)
    score = scoring.player_score(colony, colony.players[1])
    assert score.land == 1500 + 50 + 75
    assert score.goods == 3 * 35 + 8 * 25 + 4 * 25


def test_ranking_and_message():
    colony = make_colony()
    colony.players[2].money = 5000
    result = scoring.compute_scores(colony)
    assert colony.turn_order[0] == 2 and len(set(colony.turn_order)) == 4
    assert result.colony_total == sum(s.total for s in result.players)
    assert result.message.startswith("THE COLONY HAS A SHORTAGE OF") or result.message == ""


def test_starvation():
    colony = make_colony()
    colony.round = 2
    for p in colony.players:
        p.goods[Good.FOOD] = 0
    colony.store.stock[Good.FOOD] = 0
    result = scoring.compute_scores(colony)
    assert colony.starved is Good.FOOD and "TOTAL LACK OF FOOD" in result.message


def test_verdict():
    assert "SUCCEEDED" in scoring.verdict(6) and "FAILED" in scoring.verdict(2)
    assert "BARELY" in scoring.verdict(4)


# ---------------------------------------------------------------- computer players
def test_land_grant_targets_are_free_and_distinct():
    colony = make_colony()
    planet.start_round(colony)
    targets = ai.land_grant_targets(colony)
    assert set(targets) == {1, 2, 3}
    plots = [t.index for t in targets.values()]
    assert len(set(plots)) == 3 and all(colony.plot(i).is_free for i in plots)
    later = ai.pick_best_plot(colony, 1, colony.plot(30))
    assert later.index >= 30


def test_computer_development_turn():
    colony = make_colony()
    colony.round = 2
    player = colony.players[1]
    give(colony, 1, 23)
    give(colony, 1, 21)
    clock = turn.TurnClock(turn.development_time(colony, player))
    actions = [a for a in ai.development_turn(colony, player, clock) if a is not None]
    installs = [a for a in actions if isinstance(a, ai.InstallMule)]
    assert installs and all(a.plot.owner is player and a.plot.outfit is a.good for a in installs)
    assert isinstance(actions[-1], (ai.Gamble, ai.TimeUp))
    # a second turn starts with a clean memory
    ai.start_computer_turn(colony, player)
    assert ai.next_development_action(colony, player, 0) is None


def test_land_auction_values():
    colony = make_colony()
    colony.round = 2
    values = ai.land_auction_values(colony, colony.plot(10))
    assert len(values) == 4 and all(v % 8 == 0 for v in values)


def test_a_whole_game_runs():
    """Six Beginner rounds with computers only (land grant claims taken directly)."""
    colony = make_colony(humans=0)
    while not colony.is_last_round:
        planet.start_round(colony)
        if colony.free_plots():
            for number, target in ai.land_grant_targets(colony).items():
                if target is not None and target.owner is None:
                    target.owner = colony.players[number]
        store.prepare_development(colony)
        for number in colony.turn_order:
            player = colony.players[number]
            events.place_wampus(colony)
            events.personal_event(colony, player)
            colony.rng.below(64)
            clock = turn.TurnClock(turn.development_time(colony, player))
            for _ in ai.development_turn(colony, player, clock):
                pass
        production.run_production(colony)
        list(production.reveal_steps(colony))
        if not colony.is_last_round:
            event = events.pick_round_event(colony)
            if event is not None:
                events.apply_round_event(colony, event)
        store.settle_production(colony)
        for good in (Good.SMITHORE, Good.CRYSTITE, Good.FOOD, Good.ENERGY):
            production.goods_before_auction(colony, good)
            if good is Good.FOOD:
                production.raise_food_need(colony)
        if not colony.is_last_round:
            store.build_mules(colony)
        scores = scoring.compute_scores(colony)
        assert scores.colony_total > 0
    assert colony.round == 6
    assert sum(len(p.mules) for p in colony.players) > 0


@pytest.mark.parametrize("difficulty", list(Difficulty))
def test_every_difficulty_starts(difficulty):
    colony = make_colony(difficulty)
    planet.start_round(colony)
    assert ai.land_grant_targets(colony)
    assert BOOT_WAIT_STEPS == 318
