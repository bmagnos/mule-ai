"""The crystite market mod (mods/crystite_market): crystite's price wanders
around an anchor with booms and busts instead of the original's fresh
50..149 each round."""
from __future__ import annotations

import statistics

from mule_game import modding
from mule_game.world import ai, store
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random


def colony():
    players = [Player(PlayerColor(p), Species.MECHTRON, True) for p in range(4)]
    c = Colony(Difficulty.STANDARD, players, rng=Random.power_on())
    new_game(c)
    c.round = 1
    return c


def prices(c, rounds=300):
    out = []
    for _ in range(rounds):
        store.update_store_prices(c)
        out.append(c.store.price[Good.CRYSTITE])
    return out


def test_the_original_price_without_the_mod():
    assert all(50 <= p <= 149 for p in prices(colony()))


def test_the_price_wanders_around_the_anchor_with_booms_and_busts():
    modding.activate(["crystite_market"], {"crystite_market": {"anchor": 60, "swing": 50, "shocks": 20}})
    c = colony()
    seen = prices(c)
    assert all(8 <= p <= 248 for p in seen)
    assert 55 <= statistics.mean(seen) <= 85            # around the anchor (booms lift the mean a bit)
    assert max(seen) >= 120 and min(seen) <= 30         # booms and busts
    shocks = c.mod_state["crystite_market"]
    assert shocks["history"] == seen


def test_no_swing_and_no_shocks_is_the_anchor():
    modding.activate(["crystite_market"], {"crystite_market": {"anchor": 75, "swing": 0, "shocks": 0}})
    assert set(prices(colony(), 20)) == {75}


def test_more_volatile_than_the_original():
    modding.activate(["crystite_market"])
    modded = prices(colony())
    modding.deactivate()
    plain = prices(colony())
    cv = lambda ps: statistics.pstdev(ps) / statistics.mean(ps)       # noqa: E731
    assert cv(modded) > cv(plain)


def test_the_next_price_rule():
    from mods.crystite_market import next_price
    rng = Random.power_on()
    for _ in range(200):
        price, shock = next_price(rng, 200, 100, 0, 0)
        assert (price, shock) == (150, None)            # half the way back to the anchor
        price, shock = next_price(rng, 100, 100, 0, 50)
        assert (price, shock) in ((100, None), (200, "boom"), (50, "bust"))


def test_the_computer_players_expect_the_anchor():
    c = colony()
    ai.forecast_values(c, 2)
    original = c.store.price[Good.CRYSTITE]
    assert original == 104                              # 100 + 4 x round 1
    modding.activate(["crystite_market"], {"crystite_market": {"anchor": 150}})
    ai.forecast_values(c, 2)
    assert c.store.price[Good.CRYSTITE] == 154
