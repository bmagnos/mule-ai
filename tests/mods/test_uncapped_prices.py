"""The uncapped prices mod (mods/uncapped_prices): the store's $250 price
cap is lifted (or raised); smithore stays a one-byte price."""
from __future__ import annotations

from mule_game import modding
from mule_game.world import store
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random


def starving_colony():
    """Food is short: the store's food price climbs round after round."""
    players = [Player(PlayerColor(p), Species.HUMANOID, p > 0) for p in range(4)]
    c = Colony(Difficulty.STANDARD, players, rng=Random.power_on())
    new_game(c)
    c.round = 1
    c.store.price[Good.FOOD] = 200
    for p in c.players:
        p.goods[Good.FOOD] = 0
    return c


def food_price_after(c, rounds=3):
    for _ in range(rounds):
        store.update_food_price(c, c.holdings(), 0)
    return c.store.price[Good.FOOD]


def test_the_original_caps_at_250():
    assert store.price_cap() == 250 and store.capped_price(400, 30) == 250
    assert food_price_after(starving_colony()) == 250


def test_no_cap():
    modding.activate(["uncapped_prices"])
    assert store.price_cap() == 0 and store.capped_price(4000, 30) == 4000
    assert food_price_after(starving_colony()) > 1000
    assert store.capped_price(5, 30) == 30                       # (floors stay)


def test_a_higher_cap():
    modding.activate(["uncapped_prices"], {"uncapped_prices": {"cap": 500}})
    assert food_price_after(starving_colony()) == 500


def test_smithore_stays_one_byte():
    modding.activate(["uncapped_prices"])
    c = starving_colony()
    c.store.price[Good.SMITHORE] = 250
    for _ in range(5):
        store.update_smithore_and_crystite_price(c, supply=1, demand=8, spread_width=0)
        assert c.store.price[Good.SMITHORE] <= 255
    assert c.store.price[Good.SMITHORE] == 255


# --- money past $65,535 -------------------------------------------------------
def rich_food_sellers(price=5000):
    """Food at $5000; the computers hold food to sell and $60,000 each."""
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    from test_auction import make_colony
    colony = make_colony([0, 40, 40, 40], Good.FOOD, store=0, price=price, humans=0)
    for p in colony.players:
        p.money = 60_000
    return colony


def test_money_stops_at_the_limit_with_a_mod_and_wraps_without():
    from mule_game.world import events
    assert events.paid(65_000, 1_000) == 464                    # the original's 16 bits
    modding.activate(["uncapped_prices"])
    assert events.paid(65_000, 1_000) == 66_000
    assert events.paid(99_000, 5_000) == events.MOD_MONEY_LIMIT == 99_999
    assert events.paid(-50, 20) == -30                          # (an overdraft as is)


def test_selling_dear_food_never_wraps_the_money_round():
    from mule_game.world import auction as A
    modding.activate(["uncapped_prices"])
    colony = rich_food_sellers()
    a = A.GoodsAuction(colony, Good.FOOD)
    while not a.done:
        a.frame([0, 0, 0, 0])
        a.take_events()
    assert a.units_traded > 0
    sold = [p for p in colony.players if p.money > 60_000]
    assert sold, [p.money for p in colony.players]
    assert all(0 <= p.money <= 99_999 for p in colony.players)


def test_the_c_engine_leaves_an_auction_that_could_pass_65535_to_python(monkeypatch):
    from mule_game.sim import game as G
    modding.activate(["uncapped_prices"])
    assert not G._c_money_fits(rich_food_sellers(), Good.FOOD)
    cheap = rich_food_sellers(price=30)
    for p in cheap.players:
        p.money = 1000
    assert G._c_money_fits(cheap, Good.FOOD)
    modding.deactivate()
    assert G._c_money_fits(rich_food_sellers(), Good.FOOD)       # (no mods: the original's wrap)


def test_a_score_of_a_million_shows_every_digit():
    """Food at thousands of dollars can make a score of 7 digits: the status
    screen shows it whole, one place further left (the original's 6 places
    for the rest)."""
    from mule_game.engine.app import App
    from mule_game.scenes.status import FIRST_SCORE_ROW, SCORE_COLUMN, StatusScene
    from mule_game.world import scoring
    modding.activate(["uncapped_prices"])
    app = App(headless=True, mute=True, mods=["uncapped_prices"])
    c = app.colony = starving_colony()
    c.store.price[Good.FOOD] = 5000
    c.players[0].goods[Good.FOOD] = 250
    scores = scoring.compute_scores(c)
    assert scores.players[0].goods >= 1_250_000
    scene = StatusScene(app, scores, lambda: None)
    scene.print_scores(0, scores.players[0])
    scene.print_scores(1, scores.players[1])
    text = lambda col, row, n: "".join(chr(int(t) + 0x20) for t in app.screen.tiles[row, col:col + n])  # noqa: E731
    assert text(SCORE_COLUMN - 1, FIRST_SCORE_ROW + 2, 7) == str(scores.players[0].goods)
    assert text(SCORE_COLUMN - 1, FIRST_SCORE_ROW + 3, 7) == str(scores.players[0].total)
    assert text(SCORE_COLUMN, FIRST_SCORE_ROW, 6) == f"{scores.players[0].money:>6}"
    assert text(SCORE_COLUMN - 1, FIRST_SCORE_ROW + 5, 7) == f"{scores.players[1].money:>7}"


def test_the_c_engine_leaves_a_land_auction_with_a_fortune_to_python():
    from mule_game.sim import game as G
    modding.activate(["uncapped_prices"])
    colony = rich_food_sellers(price=30)
    for p in colony.players:
        p.money = 1000
    assert G._c_money_fits(colony)
    colony.players[2].money = 80_000
    assert not G._c_money_fits(colony)
