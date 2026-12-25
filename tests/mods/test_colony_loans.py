"""The colony stock's bank (mods/colony_stock/bank.py): loans with interest,
the overdraft (money below $0 through the core's ``credit`` adjuster), debts
on the status screen, the computers' borrowing."""
from __future__ import annotations

import copy
import os
import sys

import pytest

from mule_game import modding
from mule_game.engine.app import App
from mule_game.engine.input import Button
from mule_game.engine.screen import Screen
from mule_game.sim import game as sim
from mule_game.scenes.town import SCROLL_RANGE
from mule_game.sim.game import new_colony, play_game
from mule_game.world import auction as A
from mule_game.world import events, maps, scoring, store
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species
from mule_game.world.planet import new_game
from mule_game.world.rng import Random

from mods.colony_stock import bank as B
from mods.colony_stock import market as M
from mods.colony_stock import traders

MOD = "colony_stock"


def on(**settings):
    modding.activate([MOD], {MOD: settings})


def colony(humans=1, money=1000, smithore=0):
    """A new Standard colony; the humans hold ``smithore`` units (worth credit)."""
    players = [Player(PlayerColor(p), Species.MECHTRON, p >= humans) for p in range(4)]
    c = Colony(Difficulty.STANDARD, players, rng=Random.power_on())
    new_game(c)
    c.round = 1
    for p in c.players:
        p.money = money
        if not p.is_computer:
            p.goods[Good.SMITHORE] = smithore
    return c


def total(c, player):
    return scoring.player_score(c, player).total



# ---------------------------------------------------------------- loans
def test_a_loan_pays_out_and_is_paid_off_in_installments():
    on(computers="off")
    c = colony(money=1000, smithore=40)
    m, p = M.market(c), c.players[0]
    before = total(c, p)
    loan = B.borrow(c, m, p, 300, 4, 50)
    assert loan.balance == 300 and p.money == 1300 and B.owed(m, p) == 300
    assert total(c, p) == before                                  # (money up, debt up)
    assert loan.installment == B.installment(300, loan.rate, 4)
    paid = 0
    for rnd in range(1, 6):
        c.round = rnd
        money = p.money
        B.settle(c, m, 10)
        paid += money - p.money
    assert B.owed(m, p) == 0 and 300 < paid <= 4 * loan.installment + 4


def test_longer_terms_cost_more_interest_and_terms_fit_the_game():
    on()
    c = colony()
    m = M.market(c)
    assert B.term_rate(m, 2) < B.term_rate(m, 4) < B.term_rate(m, 6)
    totals = [t * B.installment(600, B.term_rate(m, t), t) for t in B.TERMS]
    assert totals == sorted(totals) and totals[0] > 600
    c.round = c.last_round - 2
    assert B.terms(c) == [2, 3]


def test_the_credit_limit_is_a_share_of_the_total():
    on()
    c = colony(money=0, smithore=40)
    m, p = M.market(c), c.players[0]
    limit = B.credit_limit(c, p, 50)
    assert limit == max(0, total(c, p)) // 2
    m.funds_cap = 10**6                         # (the bank's funds are not what limits here)
    loan = B.borrow(c, m, p, 100_000, 2, 50)
    assert loan.balance == limit // B.STEP * B.STEP


def test_repaying_early_pays_the_balance_without_more_interest():
    on()
    c = colony(money=1000)
    m, p = M.market(c), c.players[0]
    B.borrow(c, m, p, 400, 6, 50)
    assert B.repay(m, p, 100) == 100 and B.owed(m, p) == 300
    assert B.loans(m, p)[0].installment == B.installment(300, B.loans(m, p)[0].rate, 6)
    assert B.repay(m, p) == 300 and B.owed(m, p) == 0 and p.money == 1000


def test_a_missed_installment_rolls_over_with_a_penalty():
    on()
    c = colony(money=1000, smithore=40)
    m, p = M.market(c), c.players[0]
    loan = B.borrow(c, m, p, 400, 2, 50)
    p.money = 0
    B.settle(c, m, 10)
    assert loan.missed == 1 and loan.rounds == 2
    assert loan.balance > 400 + B.interest(400, loan.rate)         # interest and the penalty
    assert B.behind(m, p) and B.headroom(c, m, p, 50) == 0
    p.money = 1000
    B.repay(m, p, 50)
    assert not B.behind(m, p)


def test_the_rate_moves_and_a_weak_colony_borrows_dearer(monkeypatch):
    on()
    c = colony()
    m = M.market(c)
    rates = []
    for rnd in range(1, 12):
        c.round = rnd
        rates.append(B.move_rate(c, m, 5))
    assert len(set(rates)) > 1 and all(B.MIN_RATE <= r <= B.MAX_RATE for r in rates)
    m.rate_walk = 0
    m.rng.gauss = lambda mu, sd: 0.0
    monkeypatch.setattr(M, "health", lambda c, m=None: 0.4)
    weak = B.move_rate(c, m, 5)
    monkeypatch.setattr(M, "health", lambda c, m=None: 2.0)
    strong = B.move_rate(c, m, 5)
    assert weak > 5 > strong


def test_a_richer_player_borrows_cheaper():
    on()
    c = colony(money=1000)
    m = M.market(c)
    rich, poor = c.players[0], c.players[1]
    rich.money, poor.money = 6000, 200
    assert B.player_rate(c, m, rich) < m.rate < B.player_rate(c, m, poor)
    before = B.player_rate(c, m, poor)
    B.borrow(c, m, poor, 100, 2, 100)
    assert B.player_rate(c, m, poor) > before                   # in debt: dearer still
    loan = B.borrow(c, m, rich, 500, 2, 50)
    assert loan.rate == B.term_rate(m, 2, B.player_rate(c, m, rich))


def test_the_round_end_takes_installments_and_the_overdraft():
    on(computers="off")
    c = colony()
    m, p = M.market(c), c.players[0]
    loan = B.borrow(c, m, p, 200, 2, 50)
    p.money = -300
    modding.round_ended(c)
    assert p.money == -330 and loan.missed == 1                 # nothing to pay the installment with
    assert m.updated_round == 1                                 # the price moved too


# ---------------------------------------------------------------- the overdraft
def test_negative_money_buys_only_with_the_overdraft():
    on(overdraft=False)
    c = colony(money=40, smithore=30)
    c.store.mules = 5
    p = c.players[0]
    assert store.spendable_money(c, p) == 40
    assert store.buy_mule(c, p) == store.StoreError.NOT_ENOUGH_MONEY
    on()
    assert store.spendable_money(c, p) == 40 + B.credit_limit(c, p, 50)
    price = store.mule_price(c, p)
    assert store.buy_mule(c, p) is None and p.money == 40 - price < 0
    assert store.outfit_mule(c, p, Good.FOOD) is None and p.money == 40 - price - c.store.outfit_price[Good.FOOD]
    computer = c.players[1]
    computer.money = 40
    assert store.spendable_money(c, computer) == 40                # computers never overdraw
    assert store.buy_mule(c, computer) == store.StoreError.NOT_ENOUGH_MONEY


def test_the_overdraft_stops_at_the_credit_limit():
    on()
    c = colony(money=0, smithore=30)
    c.store.mules = 25
    p = c.players[0]
    bought = 0
    while store.buy_mule(c, p) is None:
        p.leading_mule = False
        bought += 1
    assert bought > 0
    assert -p.money <= B.credit_limit(c, p, 50) + store.mule_price(c, p)
    assert store.spendable_money(c, p) < store.mule_price(c, p)


def test_the_overdraft_costs_interest_on_the_round_s_lowest_point():
    """Below $0 in the development turn and back above it by the round's
    end is no free loan: the interest goes on the most it was below $0."""
    on(computers="off")
    c = colony(money=40, smithore=30)
    c.store.mules = 5
    m, p = M.market(c), c.players[0]
    assert store.buy_mule(c, p) is None and p.money < 0
    low = -p.money
    store.spendable_money(c, p)                     # (a look at what they may spend)
    p.money = 500                                   # (sold well at the auction)
    modding.round_ended(c)
    assert m.interest[0] == B.interest(low, 10) and p.money == 500 - B.interest(low, 10)
    p.money = 500
    c.round += 1
    modding.round_ended(c)                          # (a round never below $0: nothing)
    assert 0 not in m.interest and p.money == 500


def test_money_coming_in_pays_the_overdraft_back():
    assert events.paid(-300, 100) == -200
    assert events.paid(-50, 100) == 50
    assert events.paid(65500, 100) == (65600 & 0xFFFF)          # the original's 16 bits


def test_a_negative_number_keeps_its_minus_sign():
    screen = Screen()
    screen.number(0, 0, -345, digits=6)
    screen.number(0, 1, 1234567, digits=6)
    screen.number(0, 2, -1234567, digits=6)
    from mule_game.engine.screen import char_tile
    row = lambda r: "".join(chr(int(t) + 0x20) for t in screen.tiles[r, :6])  # noqa: E731
    assert row(0) == "  -345" and row(1) == "234567" and row(2) == "-34567"
    assert char_tile("-") == ord("-") - 0x20


def test_a_human_buys_goods_in_the_auction_on_credit():
    on()
    c = colony(money=-100, smithore=40)
    c.round = 2
    for p in c.players[1:]:
        p.money, p.goods[Good.FOOD] = 1000, 8
    c.players[0].goods[Good.FOOD] = 0
    c.store.stock[Good.FOOD] = 20
    a = A.GoodsAuction(c, Good.FOOD)
    assert a.credit[0] == B.credit_limit(c, c.players[0], 50) and a.credit[1:] == [0, 0, 0]
    frames = 0
    while not a.done and frames < 40000:
        a.frame([Button.UP if a.phase == "trade" else 0, 0, 0, 0])     # (a buyer: Up in the declare sells)
        a.take_events()
        frames += 1
    assert a.done
    human = c.players[0]
    assert human.goods[Good.FOOD] > 0 and human.money < -100
    assert human.money >= -a.credit[0]
    assert all(p.money >= 0 for p in c.players[1:])


def test_a_human_wins_land_on_credit():
    on()
    c = colony(money=50, smithore=40)
    c.round = 2
    plot = next(p for p in c.all_plots() if p.owner is None and p.terrain.name != "TOWN")
    a = A.LandAuction(c, plot, values=[0, 0, 0, 0])
    frames = 0
    while not a.done and frames < 40000:
        a.frame([Button.UP, 0, 0, 0])
        a.take_events()
        frames += 1
    assert a.done and plot.owner is c.players[0]
    assert c.players[0].money == 50 - a.sale_price < 0


def test_with_no_mods_nobody_has_credit():
    modding.deactivate()
    c = colony(money=40)
    assert store.spendable_money(c, c.players[0]) == 40
    assert A.GoodsAuction(c, Good.FOOD).credit == [0, 0, 0, 0]
    assert not sim.has_credit(c)
    assert scoring.player_score(c, c.players[0]).debt == 0


def test_the_simulations_keep_their_fast_auctions():
    """colony_stock gives computers no credit: the fast auctions play on."""
    on()
    c = colony(humans=0)
    assert not sim.has_credit(c)
    c.players[0].is_computer = False
    assert sim.has_credit(c)


# ---------------------------------------------------------------- the computers
def test_the_original_computers_never_borrow():
    on(computers="all")
    c = colony(humans=0)
    assert all(traders.margin(c, p) is None for p in c.players)
    assert traders.bank_all(c, "all", 50) == {}


def test_computers_borrow_and_their_money_stays_positive():
    seen = {"loans": set(), "money": True}

    def watch(stage, c, info):
        if stage == "round":
            m = c.mod_state[MOD]
            seen["loans"].update(n for n, ls in m.loans.items() if ls)
            seen["money"] &= all(p.money >= 0 for p in c.players)
            assert 3 not in m.loans                             # the original computer
    for seed in range(3):
        play_game(seed, "standard", ["cunning", "p:shark", "p:spoiler", "original"], mods=[MOD], observer=watch)
    assert seen["money"] and 2 in seen["loans"]


def test_the_same_seed_gives_the_same_loans():
    def game():
        loans = []
        r = play_game(5, "beginner", ["cunning", "p:shark", "p:saver", "p:spoiler"], mods=[MOD],
                      observer=lambda s, c, i: s == "round" and loans.append(
                          {n: [x.balance for x in ls] for n, ls in c.mod_state[MOD].loans.items()}))
        return loans, r.scores
    assert game() == game()


def test_loans_off_no_computer_borrows():
    seen = []
    play_game(2, "beginner", ["cunning", "p:shark", "p:spoiler", "original"], mods=[MOD],
              settings={MOD: {"loans": False}},
              observer=lambda s, c, i: s == "round" and seen.append(len(c.mod_state[MOD].loans)))
    assert not any(seen)


def test_the_final_score_is_net_of_debts():
    totals = []

    def watch(stage, c, scores):
        if stage == "round" and c.round == c.last_round:
            m = c.mod_state[MOD]
            for p in c.players:
                s = scores.players[p.number]
                totals.append((s.total, s.money + s.land + s.goods - B.owed(m, p), s.debt, B.owed(m, p)))
    r = play_game(1, "beginner", ["cunning", "p:spoiler", "original", "original"], mods=[MOD], observer=watch)
    assert all(t == net and debt == owed for t, net, debt, owed in totals)
    assert r.scores == [t[0] for t in totals]


# ---------------------------------------------------------------- the bank in town
SHOTS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "screenshots", "colony_stock")


def town_app(difficulty, players=4, planet=None):
    """A human's development turn up to the street, keyboard only (A to start)."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import test_town as T
    mods = [MOD] + (["big_colony"] if players > 4 else [])
    settings = {MOD: {}, "big_colony": {"players": players, "map": planet or "standard"}}
    app = App(headless=True, pads_script=[], mute=True, mods=mods, mod_settings=settings)
    modding.activate(mods, settings)
    kw = {"players": players} if players > 4 else {}
    if planet:
        kw["planet_map"] = maps.presets()[planet]
    app.colony = new_colony(3, difficulty, **kw)
    app.colony.round = 1
    for p in app.colony.players:
        p.is_computer = p.number != 0
    app.colony.players[0].money = 1200
    T.into_town(app, (1, 1))
    return app, T


def walk_to(app, T, town, building):
    """Hold Left / Right until the player stands in front of ``building``."""
    for _ in range(3000):
        pos = town.street_position()
        if building[0] + 5 <= pos <= building[1] - 5:
            return
        T.hold(app, Button.RIGHT if pos < building[0] + 5 else Button.LEFT)
    raise AssertionError("never got there")


@pytest.mark.parametrize("difficulty, players, planet", [
    (Difficulty.STANDARD, 4, None), (Difficulty.BEGINNER, 4, None), (Difficulty.TOURNAMENT, 4, None),
    (Difficulty.STANDARD, 8, "large"), (Difficulty.STANDARD, 6, "huge")])
def test_a_human_walks_into_the_bank_and_takes_a_loan(difficulty, players, planet):
    """From the town's entrance on the keyboard: along the street to the
    BANK (a building in the row after the pub), up into its door, a loan
    over 4 rounds, out again."""
    os.makedirs(SHOTS, exist_ok=True)
    tag = f"bank_{difficulty.name.lower()}_{players}p" + (f"_{planet}" if planet else "")
    keep = (difficulty, players) in ((Difficulty.STANDARD, 4), (Difficulty.STANDARD, 8))
    app, T = town_app(difficulty, players, planet)
    t = app.scene
    names = [b[2] if isinstance(b[2], str) else b[2].name for b in t.buildings]
    assert names == ["corral", "pub", "BANK", "land office", "assay office"]
    assert t.scroll_max == SCROLL_RANGE[app.colony.level][1] + 0x40     # (a building longer)
    bank = t.buildings[2]
    walk_to(app, T, t, bank)
    T.hold(app, 0, 2)
    if keep:
        app.screenshot(os.path.join(SHOTS, f"{tag}_1_at_the_door.png"))
    for _ in range(200):
        T.hold(app, Button.UP)
        if t.corral_cursor_y is not None:
            break
    assert t.corral_cursor_y is not None, "the bank's door did not open"
    T.hold(app, 0, 20)
    if keep:
        app.screenshot(os.path.join(SHOTS, f"{tag}_2_menu.png"))
    first = t.corral_cursor_y
    for _ in range(40):                             # down to the 4-round loan
        T.hold(app, Button.DOWN)
        if t.corral_cursor_y != first:
            break
    T.hold(app, 0, 20)
    m = app.colony.mod_state[MOD]
    money = app.colony.players[0].money
    for _ in range(40):
        T.hold(app, Button.A if app.frame % 4 < 2 else 0)
        if B.loans(m, app.colony.players[0]):
            break
    T.hold(app, 0, 20)
    if keep:
        app.screenshot(os.path.join(SHOTS, f"{tag}_3_borrowed.png"))
    loan = B.loans(m, app.colony.players[0])[0]
    assert loan.rounds == 4 and app.colony.players[0].money == money + loan.balance
    T.hold(app, Button.B, 4)
    T.hold(app, 0, 120)
    if keep:
        app.screenshot(os.path.join(SHOTS, f"{tag}_4_back_on_the_street.png"))
    assert t.corral_cursor_y is None and t.sprites_shown and app.scene is t
    assert t.y > 0xA2                               # (out of the door, like the corral's)


def test_no_mules_in_the_bank():
    """Leading a M.U.L.E. (bought at the corral on the keyboard) the bank
    says NO MULES ALLOWED, like the pub and the offices."""
    from mule_game.scenes.town import CORRAL
    app, T = town_app(Difficulty.STANDARD)
    t = app.scene
    walk_to(app, T, t, next(b for b in t.buildings if b[2] == CORRAL))
    for _ in range(200):
        T.hold(app, Button.UP)
        if t.corral_cursor_y is not None:
            break
    T.hold(app, 0, 20)
    for _ in range(60):
        T.hold(app, Button.A if app.frame % 4 < 2 else 0)
        if t.leading:
            break
    T.hold(app, 0, 150)
    assert t.leading
    walk_to(app, T, t, t.buildings[2])
    T.hold(app, Button.UP, 30)
    app.screenshot(os.path.join(SHOTS, "bank_with_a_mule.png"))
    shown = ["".join(chr(int(c) + 0x20) for c in row) for row in app.screen.tiles[:, :32]]
    assert any("NO MULES ALLOWED" in line for line in shown)
    assert t.corral_cursor_y is None and not B.loans(app.colony.mod_state.get(MOD), app.colony.players[0])


def test_the_town_is_the_original_without_the_bank():
    """With the bank off (or no mods) the street is the original's."""
    from mule_game.scenes.town import BUILDINGS, street_buildings
    modding.activate([MOD], {MOD: {"loans": False}})
    assert street_buildings() == (BUILDINGS, [])
    modding.activate([], {})
    assert street_buildings() == (BUILDINGS, [])


# ---------------------------------------------------------------- the bank's funds
def test_the_bank_lends_only_what_it_has():
    on()
    c = colony(money=1000, smithore=40)
    m = M.market(c)
    B.set_funds(c, m)
    rich = c.players[0]
    room = B.credit_room(c, m, rich, 100)
    m.funds_cap = 200                                # (a small pool)
    assert room > 200 and B.headroom(c, m, rich, 100) == 200
    loan = B.borrow(c, m, rich, 1000, 4, 100)
    assert loan.balance == 200 and B.funds_left(c, m) == 0
    assert B.borrow(c, m, rich, 100, 4, 100) is None          # first come, first served
    B.repay(m, rich, 100)
    assert B.funds_left(c, m) == 100                          # repaying refills it


def test_a_crash_shrinks_the_banks_funds():
    on()
    c = colony()
    m = M.market(c)
    before = B.set_funds(c, m)
    m.price = 12                                     # (crashed)
    after = B.set_funds(c, m)
    assert 0 < after < before / 2


def test_interest_taken_is_lent_again():
    on()
    c = colony(money=1000, smithore=40)
    m = M.market(c)
    B.set_funds(c, m)
    B.borrow(c, m, c.players[0], 200, 4, 100)
    left = B.funds_left(c, m)
    B.settle(c, m, 10)
    assert m.earned > 0 and B.funds_left(c, m) > left


def test_the_status_screen_shows_the_debt():
    from mule_game.scenes.status import DEBT_LABEL_COL, FIRST_SCORE_ROW, SCORE_COLUMN, StatusScene
    on()
    app = App(headless=True, pads_script=[[0] * 4] * 50, mute=True, mods=[MOD])
    c = app.colony = colony()
    m = M.market(c)
    B.borrow(c, m, c.players[0], 250, 4, 50)
    scores = scoring.compute_scores(c)
    scene = StatusScene(app, scores, lambda: None)
    scene.print_scores(0, scores.players[0])
    text = lambda col, row, n: "".join(chr(int(t) + 0x20) for t in app.screen.tiles[row, col:col + n])  # noqa: E731
    assert text(DEBT_LABEL_COL, FIRST_SCORE_ROW + 4, 4) == "DEBT"
    assert text(SCORE_COLUMN, FIRST_SCORE_ROW + 4, 6) == "  -250"
    scene.print_scores(1, scores.players[1])                    # no debt: the line stays empty
    assert text(DEBT_LABEL_COL, FIRST_SCORE_ROW + 9, 4) != "DEBT"


def test_copying_a_colony_copies_the_bank():
    on()
    c = colony()
    B.borrow(c, M.market(c), c.players[0], 100, 4, 50)
    d = copy.deepcopy(c)
    assert B.owed(d.mod_state[MOD], d.players[0]) == 100


def test_the_status_message_shows_the_price_rate_and_funds():
    on()
    c = colony()
    m = M.market(c)
    scores = scoring.compute_scores(c)
    assert f"SHARES ${m.price}" in scores.message and f"BANK RATE {m.rate}%" in scores.message
    assert f"BANK FUNDS ${B.funds_left(c, m)}" in scores.message
    modding.activate([], {})
    assert "BANK" not in scoring.compute_scores(c).message


def test_the_bank_in_town_lends_no_more_than_its_funds():
    """A bank short of funds: the menu shows BANK FUNDS, a loan is cut to
    them, the next try finds NO FUNDS TO LEND."""
    app, T = town_app(Difficulty.STANDARD)
    t = app.scene
    m = M.market(app.colony)
    m.funds_cap = 300
    walk_to(app, T, t, t.buildings[2])
    for _ in range(200):
        T.hold(app, Button.UP)
        if t.corral_cursor_y is not None:
            break
    T.hold(app, 0, 20)
    shown = lambda: ["".join(chr(int(c) + 0x20) for c in row) for row in app.screen.tiles[:, :32]]  # noqa: E731
    assert any("THE BANK HAS $300 LEFT" in line for line in shown())
    assert any("YOU MAY BORROW $300" in line for line in shown())
    you = app.colony.players[0]
    for _ in range(40):
        T.hold(app, Button.A if app.frame % 4 < 2 else 0)
        if B.loans(m, you):
            break
    assert B.owed(m, you) == 300 and B.funds_left(app.colony, m) == 0
    T.hold(app, 0, 20)
    for _ in range(40):                             # (the cursor is on the first loan again)
        T.hold(app, Button.A if app.frame % 4 < 2 else 0)
        if any("NO FUNDS TO LEND" in line for line in shown()[20:]):
            break
    T.hold(app, 0, 4)
    app.screenshot(os.path.join(SHOTS, "bank_no_funds.png"))
    assert any("NO FUNDS TO LEND" in line for line in shown())
    assert B.owed(m, you) == 300
