"""The colony stock mod (mods/colony_stock): a share price that follows the
colony's health, moved by the round's news and sometimes a crash; shares
traded at a share auction - the last auction of every round - between
players and with the store's float; shares count in the goods."""
from __future__ import annotations

import copy
import math
import os

import numpy as np

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.scenes import rounds
from mule_game.sim.game import new_colony, play_game
from mule_game.world import auction as A
from mule_game.world import maps, scoring
from mule_game.world.model import Colony, Difficulty, MapShape, Player, PlayerColor, RoundEvent, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random

from mods.colony_stock import market as M
from mods.colony_stock import traders
from mods.colony_stock.share_auction import ShareAuction

MOD = "colony_stock"
SCREENSHOTS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                           "screenshots", "colony_stock")


def colony(humans=1, money=1000):
    players = [Player(PlayerColor(p), Species.MECHTRON, p >= humans) for p in range(4)]
    c = Colony(Difficulty.STANDARD, players, rng=Random.power_on())
    new_game(c)
    c.round = 1
    for p in c.players:
        p.money = money
    return c


def on(**settings):
    modding.activate([MOD], {MOD: settings})


# ---------------------------------------------------------------- the price
def test_the_price_tracks_the_colony_s_health_over_simulated_games():
    health, price, finals = [], [], []

    def watch(stage, c, scores):
        if stage == "round":
            m = c.mod_state[MOD]
            health.append(math.log(M.health(c, m)))
            price.append(math.log(m.price))
            if c.round == c.last_round:
                finals.append((scores.colony_total, m.price))

    for seed in range(8):
        play_game(seed, "standard", mods=[MOD], settings={MOD: {"computers": "off", "crash": 0}}, observer=watch)
    assert np.corrcoef(health, price)[0, 1] > 0.6
    finals = np.array(finals)
    assert np.corrcoef(finals[:, 0], finals[:, 1])[0, 1] > 0.6      # a richer colony, a dearer stock
    assert 70 < math.exp(np.mean(price)) < 150                        # an average colony: about $100


def test_a_bigger_colony_is_priced_like_an_average_one():
    """8 seats on the large map: an average colony of original computers
    rates about 1 (the price used to run far above $100)."""
    prices = []
    play_game(1, "standard", mods=[MOD], settings={MOD: {"computers": "off", "crash": 0}}, players=8,
              planet_map=maps.presets()["large"],
              observer=lambda s, c, i: s == "round" and prices.append((M.health(c), c.mod_state[MOD].price)))
    assert all(0.6 < h < 1.5 for h, _ in prices)
    assert max(p for _, p in prices) < 220


def twins():
    """Two copies of one colony with its market made (the same generator state)."""
    on(crash=0)
    c = colony()
    M.update(c, crash_chance=0)
    c.round = 2
    return c, copy.deepcopy(c)


def test_bad_news_drops_the_price_and_good_news_raises_it():
    quiet, pirates = twins()
    pirates.event_quota[RoundEvent.PIRATE_SHIP] -= 1
    assert M.update(pirates).price < M.update(quiet).price
    assert pirates.mod_state[MOD].news == "PIRATES RAIDED THE COLONY"
    quiet, meteorite = twins()
    meteorite.event_quota[RoundEvent.METEORITE] -= 1
    assert M.update(meteorite).price > M.update(quiet).price


def test_the_price_moves_once_a_round_and_follows_its_value():
    poor, rich = twins()
    m = poor.mod_state[MOD]
    assert M.update(poor).price == M.update(poor).price and len(m.history) == 3   # (once a round)
    for p in rich.players:
        p.money = 9000
    for rnd in range(3, 8):
        poor.round = rich.round = rnd
        M.update(poor, "low")
        M.update(rich, "low")
    assert rich.mod_state[MOD].price > 2 * m.price
    assert rich.mod_state[MOD].value > M.START_PRICE > m.value


def test_shares_count_in_the_goods_at_the_market_price():
    on()
    c = colony()
    before = scoring.player_score(c, c.players[0])
    m = M.market(c)
    m.shares[0], m.price = 7, 120
    after = scoring.player_score(c, c.players[0])
    assert after.goods == before.goods + 840 and after.money == before.money
    modding.deactivate()
    assert scoring.player_score(c, c.players[0]).goods == before.goods


# ---------------------------------------------------------------- the crash
def test_about_half_the_games_have_a_crash_in_the_middle():
    on()
    c = colony()
    rounds_seen = []
    for seed in range(400):
        m = M.Market()
        m.rng = __import__("random").Random(seed)
        M.plan_crash(c, m, 50)
        rounds_seen.append(m.crash_round)
    crashes = [r for r in rounds_seen if r]
    assert 0.4 < len(crashes) / 400 < 0.6
    assert min(crashes) >= M.FIRST_CRASH_ROUND and max(crashes) <= c.last_round - M.CRASH_BEFORE_END
    m = M.Market()
    m.rng = __import__("random").Random(1)
    M.plan_crash(c, m, 0)
    assert m.crash_round == 0


def average(c):
    """Every player worth about an average colony's seat this round."""
    for p in c.players:
        p.money = int(M.par(c)) - 500


def crash_game(recovers: bool):
    on()
    c = colony()
    m = M.market(c, 0)
    M.update(c, "low", 0)
    m.crash_round = 3
    for rnd in (2, 3):
        c.round = rnd
        average(c)
        before = m.price
        if rnd == 3:
            m.rng.random = iter([0.5, 0.0 if recovers else 0.999, 0.5] + [0.5] * 100).__next__
        M.update(c, "low", 0)
    return c, m, before


def test_a_crash_drops_the_price_to_a_fraction_and_makes_news():
    c, m, before = crash_game(recovers=True)
    assert m.crashed and m.news == M.CRASH_NEWS
    assert m.price <= before * (M.CRASH_HIGH + 0.05)


def test_a_recovering_market_climbs_back_and_a_broken_one_does_not():
    up, m_up, _ = crash_game(recovers=True)
    down, m_down, _ = crash_game(recovers=False)
    del m_up.rng.random, m_down.rng.random
    low = m_up.price
    for rnd in range(4, 10):
        up.round = down.round = rnd
        average(up)
        average(down)
        M.update(up, "low", 0)
        M.update(down, "low", 0)
    assert m_up.recovers and not m_down.recovers
    assert m_up.price > 2.5 * low and m_up.damage > 0.5
    assert m_down.damage <= M.CRASH_HIGH * M.BROKEN_HIGH + 1e-9
    assert m_down.price < m_up.price / 2


# ---------------------------------------------------------------- calibration
def test_buying_is_sometimes_worth_it_and_sometimes_not():
    """Buy a share from the store in round k, hold to the end: about break
    even on average, a spread both ways (some big wins), and buying every
    round beats never buying in some games but not most."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(SCREENSHOTS), "..", "tools"))
    from stock_calibration import one_game
    returns, beats, crashed = [], 0, 0
    games = 14
    for seed in range(games):
        rows = one_game({"seed": seed, "difficulty": "standard", "players": 4, "map": "", "computers": "off",
                         "crash": 50, "volatility": "normal"})["rows"]
        final = rows[-1]["price"]
        returns += [final / r["ask"] for r in rows[:-1]]
        beats += final * (len(rows) - 1) > sum(r["ask"] for r in rows[:-1])
        crashed += bool(rows[-1].get("crash"))
    mean = sum(returns) / len(returns)
    assert 0.8 < mean < 1.35
    assert 0.25 < sum(r > 1 for r in returns) / len(returns) < 0.75
    assert max(returns) > 1.8 and min(returns) < 0.6
    assert 2 <= beats <= games - 2
    assert 2 <= crashed <= games - 2


# ---------------------------------------------------------------- the computers
def test_computers_bid_up_cheap_stock_and_offer_dear_stock():
    on()
    c = colony(humans=0, money=3000)
    m = M.update(c, crash_chance=0)
    style = traders.CUNNING
    m.price = max(M.MIN_PRICE, int(M.fundamental(c) * 0.5))
    most, least = traders.limits(c, m, style, "normal", 0)
    assert most > M.store_ask(m)                                     # pays more than the store asks
    m.price = int(M.fundamental(c) * 2)
    most, least = traders.limits(c, m, style, "normal", 0)
    assert least < M.store_bid(m) + 35 and most < M.store_bid(m)     # sells; would not buy
    assert traders.style_of(c, c.players[1], "ai") is None            # an original computer: only with "all"
    assert traders.style_of(c, c.players[1], "all") == traders.ORIGINAL
    c.players[0].is_computer = False
    assert traders.style_of(c, c.players[0], "all") is None           # humans trade themselves


def test_no_event_is_expected_before_the_last_round():
    on()
    c = colony()
    c.round = 3
    assert traders.expected_shock(c)[1] < 0
    c.round = c.last_round - 1
    assert traders.expected_shock(c) == (0.0, 0.0)


# ---------------------------------------------------------------- the share auction
def run_auction(c, script, settings=None, limit=30000):
    """The world's share auction to its end; ``script(auction)`` gives the
    players' buttons each frame."""
    on(**(settings or {}))
    a = ShareAuction(c, modding.settings(MOD))
    frames = 0
    while not a.done and frames < limit:
        a.frame(script(a))
        a.take_events()
        frames += 1
    assert a.done
    return a


def buyer_up(a):
    return [Button.DOWN if a.phase == "declare" else Button.UP if a.phase == "trade" else 0, 0, 0, 0]


def test_the_store_sells_from_its_float():
    on(computers="off")
    c = colony(money=1000)
    c.round = 3
    m = M.market(c)
    m.price = 80
    a = run_auction(c, buyer_up, {"computers": "off"})
    p = c.players[0]
    bought = m.shares[0]
    assert bought > 0 and m.float == M.FLOAT_PER_SEAT * 4 - bought
    assert p.money == 1000 - bought * M.store_ask(m)                  # at the store's top line
    assert a.traded[0] == bought and m.trades[0] == bought


def test_the_store_buys_back_and_a_full_holder_buys_no_more():
    c = colony(money=1000)
    c.round = 3
    m = M.market(c)
    m.price, m.shares[0] = 80, 6

    def seller_down(a):
        return [Button.UP if a.phase == "declare" else Button.DOWN if a.phase == "trade" else 0, 0, 0, 0]
    run_auction(c, seller_down, {"computers": "off"})
    assert m.shares[0] == 0 and c.players[0].money == 1000 + 6 * M.store_bid(m)
    assert m.float == M.FLOAT_PER_SEAT * 4 + 6
    c2 = colony(money=5000)
    c2.round = 3
    m2 = M.market(c2)
    m2.price = 50
    run_auction(c2, buyer_up, {"computers": "off", "max_shares": 10})
    assert m2.shares[0] == 10


def test_players_trade_shares_with_each_other():
    c = colony(humans=2, money=1000)
    c.round = 3
    m = M.market(c)
    m.price, m.shares[0] = 80, 10
    m.float = 0                                     # (nothing from the store: they meet)

    def script(a):
        if a.phase == "declare":
            return [Button.UP, Button.DOWN, 0, 0]
        if a.phase == "trade":
            return [Button.DOWN, Button.UP, 0, 0]
        return [0, 0, 0, 0]
    a = run_auction(c, script, {"computers": "off"})
    sold = 10 - m.shares[0]
    assert sold > 0 and m.shares[1] == sold and a.units_traded == sold
    assert c.players[0].money - 1000 == 1000 - c.players[1].money > 0    # (no fee)
    assert m.float == 0


def test_the_fee_is_taken_from_both_sides():
    c = colony(humans=2, money=1000)
    c.round = 3
    m = M.market(c)
    m.price, m.shares[0], m.float = 80, 10, 0

    def script(a):
        if a.phase == "declare":
            return [Button.UP, Button.DOWN, 0, 0]
        return [Button.DOWN, Button.UP, 0, 0] if a.phase == "trade" else [0] * 4
    a = run_auction(c, script, {"computers": "off", "fee": 5})
    paid = a.trade_price_sum
    assert c.players[0].money + c.players[1].money == 2000 - a.fees and a.fees >= 2 * a.units_traded
    assert c.players[0].money == 1000 + paid - a.fees // 2


def test_shares_are_not_bought_on_an_overdraft():
    c = colony(money=-200)
    c.round = 3
    M.market(c).price = 50
    run_auction(c, buyer_up, {"computers": "off"})
    assert M.market(c).shares[0] == 0 and c.players[0].money == -200


def test_computers_trade_at_the_auction():
    c = new_colony(2, Difficulty.STANDARD)
    c.round = 4
    for p in c.players:
        p.money = 3000
    m = M.market(c, 0)
    M.update(c, crash_chance=0)
    m.price = max(5, int(M.fundamental(c) * 0.3))     # cheap: they buy
    on(computers="all")
    a = run_auction(c, lambda a: [0, 0, 0, 0], {"computers": "all"})
    assert sum(m.shares) > 0 and all(p.money >= 0 for p in c.players)


def test_with_no_mods_there_is_no_share_auction_and_no_bank():
    modding.deactivate()
    c = colony()
    assert list(modding.mod_auctions(c)) == [] and modding.town_doors() == ()
    on()
    assert len(list(modding.mod_auctions(c))) == 1 and len(modding.town_doors()) == 1
    on(loans=False)
    assert modding.town_doors() == ()


# ---------------------------------------------------------------- whole games
def test_the_same_seed_gives_the_same_prices_and_trades():
    def game():
        prices = []
        r = play_game(7, "beginner", ["cunning", "p:shark", "original", "p:saver"], mods=[MOD],
                      settings={MOD: {"computers": "all"}},
                      observer=lambda s, c, i: s == "round" and prices.append(
                          (c.mod_state[MOD].price, list(c.mod_state[MOD].shares))))
        return prices, r.scores
    assert game() == game()


def test_the_game_s_random_numbers_are_untouched():
    """Mod on with no trades: the same game as the original, draw for draw."""
    def game(mods, settings=None):
        seen = []
        r = play_game(3, "standard", mods=mods, settings=settings,
                      observer=lambda s, c, i: seen.append((s, c.rng.draws, c.colony_total)))
        return seen, r.scores, r.money, r.land, r.goods
    assert game([MOD], {MOD: {"computers": "off", "loans": False}}) == game([])


def test_computers_trade_in_an_eight_player_game_on_a_big_map():
    entrants = ["cunning", "p:shark", "p:saver", "p:gambler", "p:trader", "p:baron", "original", "p:hoarder"]
    traded = set()

    def watch(stage, c, info):
        if stage == "round":
            m = c.mod_state[MOD]
            assert len(m.shares) == 8 and all(0 <= n <= 40 for n in m.shares)
            assert all(p.money >= 0 for p in c.players)
            traded.update(n for n, k in m.trades.items() if k)
    r = play_game(4, "beginner", entrants, mods=[MOD], settings={MOD: {"computers": "all"}},
                  players=8, planet_map=maps.presets()["large"], observer=watch)
    assert len(r.scores) == 8 and len(traded) >= 2


# ---------------------------------------------------------------- the screens, headless
def shot(app, name):
    os.makedirs(SCREENSHOTS, exist_ok=True)
    app.screenshot(os.path.join(SCREENSHOTS, name))


def play_rounds(app, label, rounds_wanted=2, limit=400_000):
    """Play the real scenes from the landing, the human (seat 0) pressing A
    every other frame (and buying shares at the share auction); screenshots
    of each share auction and the round's status."""
    rounds.start_game(app)
    seen = []
    auctions = 0
    taken = set()
    for f in range(limit):
        scene = app.scene
        name = type(scene).__name__
        buttons = Button.A if f % 3 else 0
        if name == "ShareAuctionScene":
            a = scene.auction
            buttons = Button.DOWN if a.phase == "declare" else Button.UP if a.phase == "trade" else 0
            key = (app.colony.round, a.phase, scene.frame_count // 300)
            if a.phase != "status" and key not in taken or (a.phase == "status" and scene.frame_count in (420, 700)):
                taken.add(key)
                shot(app, f"{label}_r{app.colony.round}_{a.phase}_{scene.frame_count:04d}.png")
        app.pads_script.append([int(buttons)] + [0] * 7)
        app.step()
        if not seen or seen[-1] != name:
            seen.append(name)
            if name == "ShareAuctionScene":
                auctions += 1
            if name == "StatusScene" and app.colony.round:
                shot(app, f"{label}_r{app.colony.round}_status.png")
        if app.colony.round > rounds_wanted:
            break
    return seen, auctions


def test_a_human_plays_three_rounds_with_the_share_auction_and_a_crash():
    settings = {MOD: {"computers": "all", "crash": 100}}
    on(computers="all", crash=100)
    app = App(headless=True, pads_script=[], mute=True, mods=[MOD], mod_settings=settings)
    app.colony = new_colony(3, Difficulty.BEGINNER)
    app.colony.players[0].is_computer = False
    seen, auctions = play_rounds(app, "game4", rounds_wanted=3)
    assert auctions == 3
    k = seen.index("ShareAuctionScene")
    assert seen[k - 1] == "GoodsAuctionScene" and seen[k + 1] == "StatusScene"
    m = app.colony.mod_state[MOD]
    assert len(m.history) >= 4 and sum(m.shares) > 0
    assert m.crash_round > 3 or m.crashed


def test_eight_players_on_the_large_map_with_the_share_auction():
    settings = {MOD: {"computers": "all"}, "big_colony": {"players": 8, "map": "large"}}
    modding.activate([MOD, "big_colony"], settings)
    app = App(headless=True, pads_script=[], mute=True, mods=[MOD, "big_colony"], mod_settings=settings)
    app.colony = new_colony(5, Difficulty.BEGINNER, players=8, planet_map=maps.presets()["large"])
    app.colony.players[0].is_computer = False
    seen, auctions = play_rounds(app, "game8", rounds_wanted=1)
    assert auctions == 1
    assert app.screen.size_in_tiles[0] >= 32
    assert len(app.colony.mod_state[MOD].shares) == 8
