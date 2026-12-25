"""The rule numbers of mule_game.world checked against the original's ROM tables and code
(see RULES.md for where each one comes from)."""
from mule_game import config
from mule_game.world import auction, events, planet, production, store
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.rng import Random


def make_colony(difficulty=Difficulty.STANDARD, species=(Species.HUMANOID,) * 4, humans=1):
    players = [Player(PlayerColor(i), species[i], i >= humans) for i in range(4)]
    colony = Colony(difficulty, players, rng=Random.power_on())
    planet.new_game(colony)
    return colony


# ---------------------------------------------------------------- tables read from the ROM
def test_tables_match_rom():
    assert planet.EVENT_QUOTA == (3, 2, 3, 3, 3, 2, 2, 2)
    assert events.EVENT_AMOUNTS == (1, 1, -1, 2, -3, 4, -2, -1, 2, 4, 8, 2, 3, 6, 4, 2, -6, -4, -4, -4, -1, 1)
    assert events.PUB_ROUND_BONUS == (50, 100, 150, 200)
    assert events.WAMPUS_REWARD == (100, 200, 300, 400)
    assert auction.AUCTION_TIME_TABLE == (0x26, 0x17, 0x13)
    assert [planet.GRANT_SPEED[d] for d in Difficulty] == [8, 4, 3]
    assert auction.PRICE_STEP_TABLE == (1, 1, 1, 4, 1, 4, 4)
    assert (auction.LAND_DEFAULT_PRICE, auction.LAND_DEFAULT_BASE) == (160, 112)
    assert planet.START_PRICE[Good.FOOD] == 25
    assert planet.MULE_SCORE_VALUE == 35


def test_rules_come_from_the_config_files():
    rules = config.rules()
    assert planet.STARTING_MONEY == rules["start"]["money"] == 1000
    assert store.price_cap() == rules["store"]["price_cap"] == 250
    assert production.max_output() == rules["production"]["max_output"] == 8
    assert planet.OUTFIT_PRICE == {Good.FOOD: 25, Good.ENERGY: 50, Good.SMITHORE: 75, Good.CRYSTITE: 100}


# ---------------------------------------------------------------- species and difficulty
def test_starting_money_by_species_and_difficulty():
    sp = (Species.HUMANOID, Species.FLAPPER, Species.MECHTRON, Species.FLAPPER)
    c = make_colony(Difficulty.STANDARD, sp, humans=4)
    assert [p.money for p in c.players] == [600, 1600, 1000, 1600]
    # Tournament: computer players get $1200 whatever their species (6:874A)
    c = make_colony(Difficulty.TOURNAMENT, sp, humans=1)
    assert [p.money for p in c.players] == [600, 1200, 1200, 1200]
    c = make_colony(Difficulty.BEGINNER, sp, humans=1)
    assert [p.money for p in c.players] == [600, 1600, 1000, 1600]


def test_beginner_doubles_goods_and_store_food_energy():
    b, s = make_colony(Difficulty.BEGINNER), make_colony(Difficulty.STANDARD)
    assert b.players[0].goods[Good.FOOD] == 8 and b.players[0].goods[Good.ENERGY] == 4
    assert s.players[0].goods[Good.FOOD] == 4 and s.players[0].goods[Good.ENERGY] == 2
    assert [b.store.stock[g] for g in Good] == [16, 16, 8, 0]
    assert [s.store.stock[g] for g in Good] == [8, 8, 8, 0]
    assert (b.last_round, s.last_round) == (6, 12)


def test_auction_time_doubled_on_beginner_first_round_only():
    # new_game_init (6:86CB) doubles it on Beginner; end_round (6:8F3A) resets it
    for diff, first, later in ((Difficulty.BEGINNER, 0x4C, 0x26), (Difficulty.STANDARD, 0x17, 0x17),
                               (Difficulty.TOURNAMENT, 0x13, 0x13)):
        c = make_colony(diff)
        c.round = 1
        assert auction.auction_time(c) == first
        c.round = 2
        assert auction.auction_time(c) == later


# ---------------------------------------------------------------- store prices
def test_store_start_prices_and_floors():
    c = make_colony()
    assert [c.store.price[g] for g in Good] == [25, 25, 50, 0]
    assert [c.store.price_floor[g] for g in Good][:3] == [30, 25, 35]
    assert c.store.mules == 14 and c.store.mule_price == 100
    assert [c.store.outfit_price[g] for g in Good] == [25, 50, 75, 100]


def test_smithore_price_move_is_byte_arithmetic():
    assert store.smithore_price_moved(50, 14) == 64
    assert store.smithore_price_moved(50, 0x100 - 14) == 36
    assert store.smithore_price_moved(250, 14) == 0xFF          # capped to 250 afterwards
    # a fall below 0 (unreachable in play) adds the price again, as 6:9C08 does
    assert store.smithore_price_moved(20, 0x100 - 42) == 254


def test_mule_price_from_smithore():
    assert store.mule_price_from_smithore(50) == 100
    assert store.mule_price_from_smithore(74) == 140
    assert store.mule_price_from_smithore(250) == 500


def test_store_lines_spread():
    """Food/energy: the store buys at price - 15 and sells $35 above that; smithore and
    crystite: buys at the price (crystite rounded down to $4, at least 4 steps)."""
    import types
    c = make_colony()
    c.store.price.update({Good.FOOD: 30, Good.ENERGY: 25, Good.SMITHORE: 50, Good.CRYSTITE: 103})
    lines = []
    for g in range(4):
        a = types.SimpleNamespace(good=g, colony=c)
        auction.GoodsAuction._set_price_range(a)
        lines.append((a.store_bid, a.store_ask))
    assert lines == [(15, 50), (10, 45), (50, 85), (100, 240)]
    c.store.price[Good.SMITHORE] = 2
    a = types.SimpleNamespace(good=2, colony=c)
    auction.GoodsAuction._set_price_range(a)
    assert (a.store_bid, a.store_ask) == (4, 39)


# ---------------------------------------------------------------- land price
def test_land_price_after_colony_sale():
    # adjust_store_price (7:E15D): -$60, never below $52
    assert auction.land_price_adjusted(300) == 240
    assert auction.land_price_adjusted(100) == 52
    assert auction.land_price_after_sale(160, 400) == 340
    assert auction.land_price_after_sale(160, None) == auction.land_price_adjusted(80 + 0x34)
    assert auction.land_price_average(200, 0, 0) == 200
    assert auction.land_price_average(200, 500, 2) == 190
