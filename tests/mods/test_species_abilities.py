"""The species abilities mod (mods/species_abilities): every original
species gets one skill."""
from __future__ import annotations

import pytest

from mule_game import modding
from mule_game.world import events, production, store
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random

ALL = (Species.MECHTRON, Species.GOLLUMER, Species.PACKER, Species.BONZOID)


def colony(species, humans=4, difficulty=Difficulty.BEGINNER):
    players = [Player(PlayerColor(p), s, p >= humans) for p, s in enumerate(species)]
    c = Colony(difficulty, players, rng=Random.power_on())
    new_game(c)
    c.round = 1
    return c


def output(c, player, good):
    plot = c.plot_at(0, player)
    plot.owner, plot.outfit = c.players[player], good
    return production.plot_output(c, c.holdings(), plot, good, player)


def test_producers_make_more_of_their_good():
    c = colony((Species.MECHTRON, Species.GOLLUMER, Species.SPHEROID, Species.HUMANOID))
    plain = [output(c, 0, Good.ENERGY), output(c, 1, Good.FOOD), output(c, 2, Good.SMITHORE),
             output(c, 3, Good.FOOD)]
    modding.activate(["species_abilities"])
    assert [output(c, 0, Good.ENERGY), output(c, 1, Good.FOOD), output(c, 2, Good.SMITHORE),
            output(c, 3, Good.FOOD)] == [plain[0] + 1, plain[1] + 1, plain[2] + 1, plain[3]]
    modding.activate(["species_abilities"], {"species_abilities": {"strength": "high"}})
    assert output(c, 1, Good.FOOD) == plain[1] + 2


def test_packers_pay_less_for_mules_and_get_as_much_back():
    c = colony((Species.PACKER, Species.HUMANOID, Species.HUMANOID, Species.HUMANOID))
    modding.activate(["species_abilities"])
    price = c.store.mule_price
    packer, other = c.players[0], c.players[1]
    assert store.mule_price(c, packer) == price * 3 // 4 and store.mule_price(c, other) == price
    money = packer.money
    assert store.buy_mule(c, packer) is None and packer.money == money - price * 3 // 4
    store.return_mule(c, packer)
    assert packer.money == money


def test_luck_pub_and_wampus():
    c = colony((Species.BONZOID, Species.FLAPPER, Species.LEGGITE, Species.HUMANOID))
    modding.activate(["species_abilities"])
    assert modding.adjusted("pub_winnings", 100, c, c.players[0]) == 150
    assert modding.adjusted("pub_winnings", 100, c, c.players[1]) == 100
    assert events.personal_money(c, c.players[1], 3) == events.event_money(c, 3) * 3 // 2   # a good event
    bad = next(e for e in range(22) if events.is_bad(e))
    assert events.personal_money(c, c.players[1], bad) == events.event_money(c, bad)
    assert events.catch_wampus(c, c.players[2]) == 150 and events.catch_wampus(c, c.players[3]) == 100



@pytest.mark.parametrize("strength", ["low", "high"])
def test_a_lucky_flappers_food_grant_is_not_wrapped_round_late_in_the_game(strength):
    """The food grant (event 8) pays $50 x (round // 4 + 1) for each food
    M.U.L.E.: $200 in round 12. The original keeps that in a byte; the
    Flapper's luck is added after it, so $300 or $400 each, not $44 or $144."""
    c = colony((Species.FLAPPER, Species.HUMANOID, Species.HUMANOID, Species.HUMANOID))
    modding.activate(["species_abilities"], {"species_abilities": {"strength": strength}})
    c.round = 12
    flapper = c.players[0]
    for col in range(2):
        plot = c.plot_at(col, 0)
        plot.owner, plot.outfit = flapper, Good.FOOD
    c.turn_order = [1, 2, 3, 0]
    money = flapper.money
    result = events._try_event(c, flapper, events.FOOD_GRANT, c.holdings())
    each = 300 if strength == "low" else 400
    assert result.money == 2 * each and flapper.money == money + 2 * each
    assert f"${each} FOR EACH" in result.text and f"${2 * each}." in result.text
    modding.deactivate()
    assert events.personal_money(c, flapper, events.FOOD_GRANT, byte=True) == 200      # (the original's)

def test_computers_can_be_left_without():
    c = colony((Species.GOLLUMER,) * 4, humans=1)
    modding.activate(["species_abilities"], {"species_abilities": {"computers": False}})
    human, computer = output(c, 0, Good.FOOD), output(c, 1, Good.FOOD)
    modding.deactivate()
    assert (human, computer) == (output(c, 0, Good.FOOD) + 1, output(c, 1, Good.FOOD))


def test_mod_species_have_no_skill():
    modding.activate(["ness", "species_abilities"])
    ness = modding.extra_species()[0]
    c = colony((ness, Species.HUMANOID, Species.HUMANOID, Species.HUMANOID))
    assert store.mule_price(c, c.players[0]) == c.store.mule_price
    assert modding.adjusted("wampus_reward", 100, c, c.players[0]) == 100


def test_a_computer_s_expected_output_may_be_fractional():
    # (a crash: the personalities' valuation passes an expected, float output
    # through plot_output; the byte wrap is only for the game's whole units)
    c = colony((Species.GOLLUMER, Species.MECHTRON, Species.MECHTRON, Species.MECHTRON), humans=1)
    modding.activate(["species_abilities"], {"species_abilities": {"strength": "high"}})
    plot = c.plot_at(0, 0)
    assert modding.adjusted("plot_output", 3.5, c, plot, Good.FOOD, 0, production.Estimate.AI_OUTFIT) == 5.5
    assert modding.adjusted("plot_output", 3, c, plot, Good.FOOD, 0, production.Estimate.AI_OUTFIT) == 5
    assert modding.adjusted("plot_output", 0xFF, c, plot, Good.FOOD, 0, production.Estimate.PRODUCTION) == 1


def test_personalities_value_land_with_the_abilities_on():
    from mods.ai_personalities.strategies import genome as G
    from mods.ai_personalities.strategies.strategy import GenomeStrategy
    c = colony((Species.GOLLUMER, Species.HUMANOID, Species.SPHEROID, Species.MECHTRON), humans=1,
               difficulty=Difficulty.TOURNAMENT)        # (crystite: only on Tournament)
    modding.activate(["species_abilities"], {"species_abilities": {"strength": "high", "computers": True}})
    genes = dict(G.defaults(), deny_share=0.5, leader_deny=0.5, crystite_guess=0.66)
    for plot in c.all_plots():
        plot.crystite_survey, plot.crystite_guess = 3, True       # a guess: 3 x 0.66 units
    plot = GenomeStrategy(genes).land_grant_plot(c, c.players[1], c.plot(0))
    assert plot is not None and plot.is_free
