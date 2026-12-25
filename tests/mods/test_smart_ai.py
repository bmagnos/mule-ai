"""Cunning computers (mods/smart_ai): each tactic in a scripted auction, the
development choices, and the original computers unchanged when the mod does
not cover them."""
from __future__ import annotations

from test_auction import make_colony, run

from mule_game import modding
from mule_game.world import ai
from mule_game.world import auction as A
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species, Terrain
from mule_game.world.planet import new_game
from mule_game.world.rng import Random

UP, DOWN = 0x08, 0x04


def smart(**settings):
    modding.activate(["smart_ai"], {"smart_ai": settings})


# ------------------------------------------------------------------ the hook
def test_without_the_mod_no_computer_has_a_strategy():
    colony = make_colony([0] * 4)
    assert all(modding.computer_strategy(colony, p) is None for p in colony.players)
    assert A.GoodsAuction(colony, Good.FOOD).strategies == [None] * 4


def test_only_the_chosen_colour_and_never_a_human():
    smart(computers="red")
    colony = make_colony([0] * 4, humans=1)
    got = [modding.computer_strategy(colony, p) is not None for p in colony.players]
    assert got == [False, False, False, True]
    smart(computers="blue")                     # blue is the human here: nobody is cunning
    assert all(modding.computer_strategy(colony, p) is None for p in colony.players)


def test_covering_no_computer_plays_exactly_like_the_original():
    def play():
        colony = make_colony([2, 8, 1, 6], Good.FOOD)
        a = A.GoodsAuction(colony, Good.FOOD)
        run(a, lambda f: [UP if f > 500 else 0, 0, 0, 0])
        return [p.money for p in colony.players], [p.goods[Good.FOOD] for p in colony.players], \
            colony.rng.next_byte(), a.frames
    plain = play()
    smart(computers="blue")                     # the human: the computers stay original
    assert play() == plain


# ------------------------------------------------------------------ land auctions
def land_colony(rival_money=3000, smart_money=1000):
    colony = make_colony([0] * 4, humans=1)
    colony.difficulty = Difficulty.STANDARD
    colony.players[0].money = 0                 # the human does not bid
    colony.players[1].money = rival_money
    colony.players[3].money = smart_money
    return colony


def test_land_bluff_makes_the_rival_pay_more():
    values = [0, 2000, 0, 0]                    # player 1 (original) wants the plot badly
    colony = land_colony()
    a = A.LandAuction(colony, colony.plot_at(0, 0), values=values)
    run(a)
    plain_price = a.sale_price
    assert a.winner == 1

    smart(computers="red")
    colony = land_colony()
    a = A.LandAuction(colony, colony.plot_at(0, 0), values=values)
    run(a)
    assert a.winner == 1                        # the bluffer never ends up with it ...
    assert a.sale_price >= plain_price + 400    # ... but the rival paid far more
    assert colony.players[3].money == 1000


def test_land_bluff_never_wins_above_its_own_worth():
    smart(computers="red")
    for rival_money in (700, 900, 1200, 2000):
        colony = land_colony(rival_money)
        a = A.LandAuction(colony, colony.plot_at(0, 0), values=[0, 5000, 0, 0])
        run(a)
        if a.winner == 3:
            assert a.sale_price <= 500          # the plot's worth to it (land value, no yield here)


def test_buys_a_plot_worth_it():
    smart(computers="red")
    colony = land_colony(rival_money=900)
    a = A.LandAuction(colony, colony.plot_at(0, 0), values=[0, 300, 0, 0])
    run(a)
    assert a.winner == 3 and a.sale_price <= 425      # $500 of land for less


# ------------------------------------------------------------------ goods auctions
def corner_colony():
    colony = make_colony([0, 0, 0, 30], Good.FOOD, store=6, price=30)
    colony.players[3].money = 2000
    return colony


def test_food_corner_buys_the_store_out_and_leaves_rivals_short():
    colony = corner_colony()
    run(A.GoodsAuction(colony, Good.FOOD))
    plain_rivals = sum(p.goods[Good.FOOD] for p in colony.players[:3])
    assert plain_rivals > 0                     # the original sells its surplus to them

    smart(computers="red")
    colony = corner_colony()
    run(A.GoodsAuction(colony, Good.FOOD))
    assert colony.store.stock[Good.FOOD] == 0           # bought out
    assert colony.players[3].goods[Good.FOOD] == 14 + 6  # its own (after eating and spoilage) + the store's
    assert sum(p.goods[Good.FOOD] for p in colony.players[:3]) == 0


def squeeze_colony():
    colony = make_colony([0, 0, 0, 20], Good.ENERGY, store=0, price=30)
    colony.difficulty = Difficulty.STANDARD     # (a buyer at the top raises the empty store's scale)
    colony.players[0].money = 3000
    for column in range(5):                     # the human's five smithore M.U.L.E.s need energy
        plot = colony.plot_at(column, 0)
        plot.owner, plot.outfit = colony.players[0], Good.SMITHORE
    return colony


def human_walking_up(colony):
    """A human short of energy holds Up the whole auction; the price per unit it paid."""
    human = colony.players[0]
    money = human.money
    a = A.GoodsAuction(colony, Good.ENERGY)
    run(a, lambda f: [UP if a.phase == "trade" else DOWN, 0, 0, 0])     # (Down declares a buyer)
    units = human.goods[Good.ENERGY]
    return units, (money - human.money) / units if units else 0


def test_energy_squeeze_sells_to_a_human_walking_up_only_at_a_high_price():
    units, plain_price = human_walking_up(squeeze_colony())
    assert units > 0
    smart(computers="red")
    units, price = human_walking_up(squeeze_colony())
    assert units > 0                            # it does sell ...
    assert price >= plain_price + 15            # ... at a squeeze price


def test_last_round_sells_nothing_below_the_score_price():
    smart(computers="red")
    colony = make_colony([0, 0, 0, 20], Good.FOOD, store=10, price=30, round_=6)
    money = colony.players[3].money
    run(A.GoodsAuction(colony, Good.FOOD))
    sold = 20 - 3 - 8 - colony.players[3].goods[Good.FOOD]    # (after eating and spoilage: 9)
    assert colony.players[3].money - money >= max(0, sold) * 31


# ------------------------------------------------------------------ development and land grant
def game(level=Difficulty.STANDARD):
    players = [Player(PlayerColor(p), Species.MECHTRON, True) for p in range(4)]
    colony = Colony(level, players, rng=Random.power_on())
    new_game(colony)
    colony.round = 2
    return colony


def test_land_grant_takes_the_plot_worth_most():
    from mods.smart_ai import development, valuation
    smart()
    colony = game()
    player = colony.players[2]
    plot = ai.land_grant_targets(colony)[2]
    holdings = colony.holdings()
    worth = lambda q: valuation.plot_worth(colony, player, q, holdings) - development.WALK_PENALTY * \
        ai.distance_to_town(q)                                              # noqa: E731
    assert plot.is_free and worth(plot) == max(worth(q) for q in colony.free_plots())


def test_feeds_itself_first_then_mines():
    smart()
    colony = game()
    player = colony.players[3]
    river = next(p for p in colony.all_plots() if p.terrain is Terrain.RIVER and p.is_free)
    plain = next(p for p in colony.all_plots() if p.terrain is Terrain.PLAINS and p.is_free)
    river.owner = plain.owner = player
    player.money = 2000
    player.goods[Good.FOOD] = 0
    plot, good = ai.best_mule_move(colony, player, [])
    assert (plot, good) == (river, Good.FOOD)               # no food yet: the river farms
    river.outfit = Good.FOOD
    plot, good = ai.best_mule_move(colony, player, [river])
    assert plot is plain and good in (Good.ENERGY, Good.SMITHORE)


def test_nothing_to_do_ends_the_turn():
    smart()
    colony = game()
    assert ai.best_mule_move(colony, colony.players[0], []) is None


# ------------------------------------------------------------------ the model (market.py, planner.py)
def test_pirate_odds_follow_the_events_left():
    from mods.smart_ai import market
    from mule_game.world.model import RoundEvent
    colony = game()
    colony.event_quota = {RoundEvent.PIRATE_SHIP: 2, RoundEvent.PEST_ATTACK: 18}
    assert market.no_pirates_odds(colony, 1) == 18 / 20
    assert abs(market.no_pirates_odds(colony, 2) - (18 / 20) * (17 / 19)) < 1e-12
    colony.event_quota[RoundEvent.PIRATE_SHIP] = 0
    assert market.no_pirates_odds(colony, 5) == 1.0


def test_crystite_is_worth_keeping_when_the_price_is_low_and_no_pirates_can_come():
    from mods.smart_ai import market
    from mule_game.world.model import RoundEvent
    colony = game(Difficulty.TOURNAMENT)
    colony.round = 5
    colony.event_quota = {RoundEvent.PEST_ATTACK: 10}
    keep = market.mineral_hold_value(colony, Good.CRYSTITE)
    assert keep > 110                       # several more random prices: waiting beats the mean (~100)
    colony.event_quota = {RoundEvent.PIRATE_SHIP: 2, RoundEvent.PEST_ATTACK: 2}
    assert market.mineral_hold_value(colony, Good.CRYSTITE) < keep      # the pirates cost
    colony.round = colony.last_round
    colony.store.price[Good.CRYSTITE] = 77
    assert market.mineral_hold_value(colony, Good.CRYSTITE) == 77      # the last round: scored at it


def test_price_curve_falls_with_our_output():
    from mods.smart_ai import market
    colony = game()
    curve = market.PriceCurve(colony, colony.players[0], Good.FOOD)
    prices = [curve(units) for units in range(0, 40, 4)]
    assert prices == sorted(prices, reverse=True) and prices[0] > prices[-1]


def test_planner_counts_production_exactly():
    from mods.smart_ai import planner
    from mule_game.world import production
    from mule_game.world.production import Estimate
    smart()
    colony = game()
    player = colony.players[1]
    plots = [p for p in colony.all_plots() if p.is_free and not p.is_river][:7]
    for i, plot in enumerate(plots):
        plot.owner, plot.outfit = player, (Good.SMITHORE if i < 5 else Good.ENERGY)
    farm = planner.Farm(colony, player)
    units = farm.units([plot.outfit for plot in farm.plots])
    holdings = colony.holdings()
    expect = [production.clamp_output(production.plot_output(colony, holdings, plot, plot.outfit, 1,
                                                             Estimate.PRODUCTION), colony, plot)
              for plot in farm.plots]
    assert units == expect


def test_planner_builds_towards_the_learning_curve():
    """Five smithore M.U.L.E.s: a sixth lifts all six (6 // 3 = 2), so the planner
    puts smithore on the free plot even where energy would make more units alone."""
    from mods.smart_ai import planner
    smart()
    colony = game()
    player = colony.players[1]
    player.money = 5000
    player.goods[Good.FOOD] = player.goods[Good.ENERGY] = 30
    plots = [p for p in colony.all_plots() if p.is_free and not p.is_river][:6]
    for plot in plots[:5]:
        plot.owner, plot.outfit = player, Good.SMITHORE
    plots[5].owner = player
    farm = planner.Farm(colony, player)
    plan = farm.plan()
    assert plan[farm.plots.index(plots[5])] is Good.SMITHORE


def test_tuned_constants_are_applied(tmp_path):
    import json
    from mods.smart_ai import goods_auction, tuning
    saved = goods_auction.SPEC_EDGE
    path = tmp_path / "tuned.json"
    path.write_text(json.dumps({"params": {"goods_auction.SPEC_EDGE": 33, "goods_auction.NOT_THERE": 1}}))
    try:
        assert tuning.load(str(path))["goods_auction.SPEC_EDGE"] == 33
        assert goods_auction.SPEC_EDGE == 33 and not hasattr(goods_auction, "NOT_THERE")
    finally:
        goods_auction.SPEC_EDGE = saved


# ------------------------------------------------------------------ species (ComputerStrategy.species)
def test_without_mods_computers_stay_mechtrons():
    colony = game(Difficulty.STANDARD)
    assert all(p.species is Species.MECHTRON and p.money == 1000 for p in colony.players)


def test_cunning_computers_play_as_flappers():
    smart()
    colony = game(Difficulty.STANDARD)
    assert all(p.species is Species.FLAPPER and p.money == 1600 for p in colony.players)
    colony = game(Difficulty.TOURNAMENT)
    assert all(p.species is Species.FLAPPER and p.money == 1200 for p in colony.players)  # every computer: $1200
    smart(species="original", computers="red")
    colony = game(Difficulty.STANDARD)
    assert [p.species for p in colony.players] == [Species.MECHTRON] * 4
    smart(species="humanoid", computers="red")
    colony = game(Difficulty.STANDARD)
    assert colony.players[3].species is Species.HUMANOID and colony.players[3].money == 600
    assert colony.players[0].species is Species.MECHTRON


# ------------------------------------------------------------------ crystite (crystite.py)
def test_crystite_map_is_read_from_public_knowledge_only():
    from mods.smart_ai import crystite
    colony = game(Difficulty.TOURNAMENT)
    before = crystite.posterior(colony).copy()
    middle, corner = colony.plot_at(2, 2), colony.plot_at(0, 0)
    assert before[middle.index] > before[corner.index] > 0           # more peaks can reach the middle
    assert all(before[p.index] == 0 for p in colony.all_plots() if p.column == 4)    # the river: none
    for plot in colony.all_plots():                                   # the hidden levels are never read
        plot.crystite = 3 - plot.crystite
    assert (crystite.posterior(colony) == before).all()


def test_an_assay_of_a_peak_pins_its_diamond():
    from mods.smart_ai import crystite
    colony = game(Difficulty.TOURNAMENT)
    peak = colony.plot_at(2, 2)
    peak.crystite_survey, peak.crystite_guess = 3, False
    post = crystite.posterior(colony)
    assert crystite.expected_level(colony, peak) == 3
    for near in colony.neighbours(peak):
        assert post[near.index] >= 2                                  # at least the diamond's 2
    empty = colony.plot_at(7, 0)
    empty.crystite_survey, empty.crystite_guess = 0, False
    assert crystite.expected_level(colony, empty) == 0


def test_cunning_computer_chooses_its_own_soil_samples():
    smart()
    colony = game(Difficulty.TOURNAMENT)
    player = colony.players[0]
    ai.start_computer_turn(colony, player)
    action = None
    for _ in range(3):
        action = ai.next_development_action(colony, player, 120)
        if action is not None and action.kind == "assay":
            break
    assert action is not None and action.kind == "assay"
    assert not action.plot.crystite_guess and action.plot.column != 4


# ------------------------------------------------------------------ food and energy carried over
def test_carry_over_counts_eating_then_spoilage():
    from mods.smart_ai import valuation
    colony = game()
    player = colony.players[0]
    colony.food_need = 3
    player.goods[Good.FOOD], player.goods[Good.ENERGY] = 9, 8
    food, energy = valuation.carried_over(colony, player)
    assert food == 3                     # 9 - 3 eaten = 6, half spoils
    assert energy == 6                   # no working M.U.L.E.s: 8, a quarter spoils


def test_planner_grows_food_above_the_need():
    from mods.smart_ai import planner
    smart()
    colony = game()
    player = colony.players[1]
    player.money = 5000
    player.goods[Good.FOOD] = 0
    player.goods[Good.ENERGY] = 30
    plots = [p for p in colony.all_plots() if p.is_free and p.is_river][:2] + \
        [p for p in colony.all_plots() if p.is_free and not p.is_river][:4]
    for plot in plots:
        plot.owner = player
    farm = planner.Farm(colony, player)
    plan = farm.plan()
    units = farm.units(plan)
    food = sum(u for g, u in zip(plan, units) if g is Good.FOOD)
    assert food >= colony.food_need + planner.FOOD_SAFETY


def test_planner_runs_its_own_energy_with_a_margin():
    from mods.smart_ai import planner
    smart()
    colony = game()
    player = colony.players[1]
    player.money = 5000
    player.goods[Good.FOOD] = 30
    player.goods[Good.ENERGY] = 0
    for plot in [p for p in colony.all_plots() if p.is_free and not p.is_river][:8]:
        plot.owner = player
    farm = planner.Farm(colony, player)
    plan = farm.plan()
    units = farm.units(plan)
    energy = sum(u for g, u in zip(plan, units) if g is Good.ENERGY)
    users = sum(1 for g in plan if g is not None and g is not Good.ENERGY)
    assert energy >= users + 1                  # never planned short (the margin is weighed against a M.U.L.E.)
