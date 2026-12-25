"""Goods auctions: the rules (world/auction.py) and the scene (scenes/auction.py).

The exact frame-by-frame behaviour is checked against the original by
mule-python's tools/compare_auction.py; these tests check the rules that can
be stated simply.
"""
from mule_game.world import auction as A
from mule_game.world.model import (Colony, Difficulty, Good, Player, PlayerColor, Plot,
                                   Terrain)
from mule_game.world.rng import Random


def make_colony(goods, good=Good.FOOD, store=10, price=30, humans=1, round_=2):
    players = [Player(color=c, is_computer=i >= humans, money=1000) for i, c in enumerate(PlayerColor.original())]
    plots = [[Plot(c, r, Terrain.TOWN if (c, r) == (4, 2) else Terrain.PLAINS) for c in range(9)]
             for r in range(5)]
    colony = Colony(difficulty=Difficulty.BEGINNER, players=players, plots=plots,
                    round=round_, last_round=6)
    colony.rng = Random()
    for p, n in zip(players, goods):
        p.goods[good] = n
    colony.store.stock[good] = store
    colony.store.price[good] = price
    colony.store.mule_price = 100
    return colony


def run(auction, buttons=lambda frame: [0, 0, 0, 0], limit=30000):
    frame = 0
    while not auction.done and frame < limit:
        auction.frame(buttons(frame))
        auction.take_events()
        frame += 1
    return frame


def test_price_range_food_and_crystite():
    colony = make_colony([0] * 4, Good.FOOD, price=30)
    a = A.GoodsAuction(colony, Good.FOOD)
    a._set_price_range()
    assert (a.store_bid, a.store_ask, a.price_step) == (15, 50, 1)
    colony = make_colony([0] * 4, Good.CRYSTITE, price=0x167)
    a = A.GoodsAuction(colony, Good.CRYSTITE)
    a._set_price_range()
    # crystite uses the low byte of its price, in steps of 4
    assert (a.store_bid, a.store_ask, a.price_step) == (0x64, 0x64 + 35 * 4, 4)


def test_height_and_price_round_trip():
    a = A.GoodsAuction(make_colony([0] * 4), Good.FOOD)
    a._set_price_range()
    assert a._y_to_price(A.STORE_BID_Y) == a.store_bid
    assert a._y_to_price(A.STORE_ASK_Y) == a.store_ask
    for price in range(a.store_bid, a.store_ask + 1):
        assert a._y_to_price(a._price_to_y(price)) == price


def test_skipped_mineral_auction_ends_at_once():
    colony = make_colony([0] * 4, Good.SMITHORE, store=0)
    a = A.GoodsAuction(colony, Good.SMITHORE)
    assert run(a) == 1


def test_food_auction_runs_and_keeps_totals():
    colony = make_colony([2, 8, 1, 6], Good.FOOD)
    farm = colony.plot_at(0, 0)
    farm.owner, farm.outfit, farm.production = colony.players[1], Good.FOOD, 5
    money = sum(p.money for p in colony.players)
    a = A.GoodsAuction(colony, Good.FOOD)
    frames = run(a)
    assert a.done and frames < 30000
    # after usage (3 each), spoilage (half) and production (5 for player 2) the
    # players hold 0, 8, 0, 2; trading only moves units between them and the store
    goods = [p.goods[Good.FOOD] for p in colony.players]
    assert sum(goods) + colony.store.stock[Good.FOOD] == 0 + 8 + 0 + 2 + 10
    # money only changes hands between players and the store
    store_paid = money - sum(p.money for p in colony.players)
    assert abs(store_paid) < 1000


def test_store_runs_dry_message():
    colony = make_colony([0, 0, 0, 0], Good.ENERGY, store=1, price=20)
    events = []
    a = A.GoodsAuction(colony, Good.ENERGY)
    while not a.done:
        a.frame([0x08 if a.frames > 3000 else 0, 0, 0, 0])
        events += a.take_events()
    texts = [e.args[2] for e in events if e.kind == "message"]
    assert "AUCTION IS OVER" in texts


def test_scene_draws_with_the_real_screen():
    from mule_game.engine.app import App
    from mule_game.scenes.auction import GoodsAuctionScene
    app = App(headless=True, pads_script=[[0, 0, 0, 0]] * 4000)
    app.colony = make_colony([2, 8, 1, 6], Good.FOOD)
    finished = []
    app.switch_to(GoodsAuctionScene(app, Good.FOOD, on_done=lambda: finished.append(app.frame)))
    app.run(frames=4000)
    rgb = app.screen.render()
    assert rgb.shape == (240, 256, 3)


def test_land_auction_computer_buys_a_plot():
    colony = make_colony([0] * 4, humans=1)
    colony.difficulty = Difficulty.STANDARD
    plot = colony.plot_at(0, 0)
    a = A.LandAuction(colony, plot, values=[0, 400, 300, 0])
    run(a)
    assert a.done
    assert plot.owner is colony.players[1]
    assert colony.players[1].money == 1000 - a.sale_price
    # the land price becomes the sale price less $60 (adjust_store_price 7:E15D,
    # seen in the original: a $408 sale left $348)
    assert a.sale_price >= 160 and colony.store.land_price == A.land_price_adjusted(a.sale_price)


def test_land_auction_nobody_bids():
    colony = make_colony([0] * 4, humans=1)
    plot = colony.plot_at(0, 0)
    a = A.LandAuction(colony, plot, values=[0, 0, 0, 0])
    run(a)
    assert plot.owner is None and a.winner == -1
    # unsold: half the start price + $52, then adjust_store_price (5:A61B, 7:E15D)
    assert colony.store.land_price == A.land_price_adjusted(160 // 2 + 0x34) == 72


def test_land_auctions_scene_runs_on_standard():
    from mule_game.engine.app import App
    from mule_game.scenes.auction import land_auction_scene
    # buttons count when they go down (as in the original), so tap A
    app = App(headless=True, pads_script=[[0x80, 0, 0, 0], [0, 0, 0, 0]] * 10000)
    app.colony = make_colony([0] * 4, humans=1)
    app.colony.difficulty = Difficulty.STANDARD
    finished = []
    scene = land_auction_scene(app)
    scene.on_done = lambda: finished.append(app.frame)
    app.switch_to(scene)
    app.run_until(lambda: bool(finished), 20000)
    assert finished


def test_land_auction_player_sells_and_raises_the_scale():
    # player 0 (human) sells plot (0, 0); holding Up moves the price scale up $16 a step
    colony = make_colony([0] * 4, humans=1)
    plot = colony.plot_at(0, 0)
    plot.owner = colony.players[0]
    a = A.LandAuction(colony, plot, seller=colony.players[0], values=[0, 0, 0, 0])
    start = None
    for frame in range(400):
        a.frame([0x08 if frame > 150 else 0, 0, 0, 0])
        a.take_events()
        if a.phase == "bid" and start is None:
            start = a.store_bid
            assert a.y[0] == A.LAND_SELLER_Y and a.trade_seller == 0
    assert a.store_bid > start and (a.store_bid - start) % 16 == 0
    assert a.base_price == a.store_bid - 0x30


def test_land_auction_private_sale_goes_to_the_first_who_can_pay():
    # the selling human taps A: the plot is offered privately to player 1 at the lowest bid
    colony = make_colony([0] * 4, humans=1)
    colony.difficulty = Difficulty.STANDARD
    plot = colony.plot_at(0, 0)
    plot.owner = colony.players[0]
    price = colony.store.land_price = 200
    a = A.LandAuction(colony, plot, seller=colony.players[0], values=[0, 900, 900, 900])
    tapped = []

    def buttons(frame):
        # press and hold A: a held button starts the private sale once
        if a.phase == "bid" and frame > 150:
            if a.collusion_on:
                tapped.append(frame)
            return [0x80, 0, 0, 0]
        return [0, 0, 0, 0]
    run(a, buttons)
    assert tapped and a.done
    assert a.winner == 1 and plot.owner is colony.players[1]
    assert a.sale_price >= price
    assert colony.players[0].money == 1000 + a.sale_price
    assert colony.players[1].money == 1000 - a.sale_price
    assert colony.store.land_price == price         # a player's sale leaves the land price


def test_a_and_b_count_only_when_newly_pressed():
    # the original's read_joypad passes A/B only as new presses (directions as held)
    colony = make_colony([5, 5, 5, 5], Good.FOOD, humans=2)
    a = A.GoodsAuction(colony, Good.FOOD)
    a.frame([0x80, 0, 0, 0])                    # A already held when the auction starts
    a._buttons = [0x80 | 0x08, 0x40, 0, 0]
    a._read_inputs()
    assert a.ready[0] == 1 and a.move[0] == 2   # held A: no press; Up still counts
    assert a.ready[1] == 0                      # B newly pressed
    a._read_inputs()
    assert a.ready[1] == 1                      # still held at the next reading: no press
    a._buttons = [0, 0x40, 0, 0]
    a._read_inputs()
    a._buttons = [0x80, 0x40, 0, 0]
    a._read_inputs()
    assert a.ready[0] == 0 and a.ready[1] == 1  # released and pressed again: a press


def test_tournament_collusion_in_a_goods_auction():
    """Tournament: a human seller and a human buyer who press their buttons
    together trade privately ("COLLUSION"): the others and the store are left
    out for $32 ticks, then the auction goes on."""
    colony = make_colony([10, 0, 0, 0], Good.SMITHORE, store=5, price=60, humans=2)
    colony.difficulty = Difficulty.TOURNAMENT
    a = A.GoodsAuction(colony, Good.SMITHORE)
    notes = []
    a.trace = lambda auction, what, data: notes.append((what, data))
    start = []

    def buttons(frame):
        if a.phase != "trade":
            return [0x08, 0x04, 0, 0]               # player 1 sells, player 2 buys
        start.append(frame)
        t = frame - start[0]
        if 200 <= t < 212:
            return [0x80, 0x80, 0, 0]               # both press A together
        return [0x04, 0x08, 0, 0] if t > 300 else [0, 0, 0, 0]

    events = []
    frame = 0
    while not a.done and frame < 30000:
        a.frame(buttons(frame))
        events += a.take_events()
        frame += 1
    kinds = [w for w, _ in notes]
    assert ("collusion", {"traders": [0, 1]}) in notes and "collusion_over" in kinds
    private = kinds[kinds.index("collusion"):kinds.index("collusion_over")]
    units = [d for w, d in notes[kinds.index("collusion"):kinds.index("collusion_over")] if w == "unit"]
    assert units and all((u["buyer"], u["seller"]) == (1, 0) for u in units) and "unit" in private
    texts = [e.args[2] for e in events if e.kind in ("text", "message")]
    assert "COLLUSION" in texts and "COLLUSION IS OVER" in texts and "AUCTION IS OVER" in texts


def test_tournament_reserve_is_read_with_the_players_number():
    """5:84D8 indexes the reserve words by player number, not twice it."""
    a = A.GoodsAuction(make_colony([0] * 4), Good.FOOD)
    a.reserve = [0x0000, 0x01C3, 0x02D4, 0x03E5]
    assert [a._reserve_as_read(p) for p in range(4)] == [0x0000, 0xC300, 0x01C3, 0xD401]
