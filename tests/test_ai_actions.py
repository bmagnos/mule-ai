"""The options a human player has that a mod's computer strategy may now take
too (docs/ai_actions.md): declaring on the clock (``declare_role``), the
human's rule at the critical level (``human_critical_level``), moving and
selling M.U.L.E.s (``mule_move`` MOVE / SELL) and samples on every level
(``assay_every_level``). The core's auctions, the fast path and the C engine
play the same game with them; strategies without them play as before."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

import check_fastsim  # noqa: E402
from mule_game import modding  # noqa: E402
from mule_game.sim import c_engine, game  # noqa: E402
from mule_game.sim.seats import Seats  # noqa: E402
from mule_game.world import auction as A  # noqa: E402
from mule_game.world.model import Good  # noqa: E402


class HumanOptions(modding.ComputerStrategy):
    """Takes every new option, deterministically from what it sees."""
    human_critical_level = True
    human_broke_rule = True
    assay_every_level = True

    def __init__(self, log):
        self.log = log

    def declare_role(self, auction, p, left):
        self.log["declare"].append((auction.good, p, left))
        # changes its mind twice on the clock, as a human may
        if left == 40:
            return 0
        if left == 7:
            return 1 if auction._goods(p) > (auction.need[p] if auction.good < 2 else 0) else 0
        return None

    def button_press(self, auction, p):
        if auction.land:
            if auction.collusion_on:
                self.log["private_sale"] += 1
            # the seller offers the plot privately, then passes the offer on
            return auction.buyer >= 0 and auction.time_left in (0x30, 0x2E, 0x1C)
        return (auction.time_left & 7) == 3

    def goods_move(self, auction, p):
        if auction.collusion_on:
            self.log["collusion"] += 1
        # (a broke buyer is not asked: the other seat of this kind sees it)
        self.log["broke"] += sum(auction.broke[q] for q in range(4) if isinstance(auction.strategies[q], HumanOptions))
        if auction.seller[p] and not auction.out[p]:
            if auction.good < 2 and auction._goods(p) < auction.need[p]:
                self.log["below_need"] += 1
            return A.DOWN
        if not auction.seller[p] and not auction.out[p] and auction.good in (0, 2):
            return A.UP                 # (buys all the food and smithore it can pay for)
        return None

    def mule_move(self, colony, player, done):
        if done:
            return None
        mules = [pl for pl in player.plots if pl.outfit is not None]
        if colony.round == 3 and mules:
            self.log["sell"] += 1
            return (self.SELL, mules[0])
        if colony.round % 3 == 1 and len(mules) >= 2 and not mules[0].is_river:
            self.log["move"] += 1
            return (self.MOVE, mules[0], mules[1], None)
        if colony.round % 3 == 2 and mules:
            empty = [pl for pl in player.plots if pl.outfit is None and not pl.is_river]
            if empty:
                self.log["move"] += 1
                return (self.MOVE, mules[-1], empty[0], Good.ENERGY)
        return None

    def plan_goods(self, auction, p):
        # a human may spend all its money: no reserve kept back
        auction.reserve[p] = 0
        auction.spendable[p] = auction._purse(p)

    def land_sale_plot(self, colony, player):
        if colony.round >= 2 and self.log["land_sale"] < 3:
            plots = sorted(player.plots, key=lambda pl: (pl.outfit is not None, pl.index))
            if plots and plots[0] not in colony.land_for_sale:
                self.log["land_sale"] += 1
                return plots[0]
        return None

    def land_auction_move(self, auction, p):
        if p == auction.selling_player:
            self.log["seller_moves"] += 1
            if auction.buyer < 0 and auction.store_bid > 60:
                return A.DOWN
            return A.STILL
        return None

    def assay_plot(self, colony, player):
        free = [pl for pl in colony.all_plots() if pl.owner is None and pl.crystite_guess and not pl.is_river]
        return free[0] if free and colony.round % 2 else self.PASS


def _play(seed, difficulty, fast, seats_with=(1, 3)):
    log = {"declare": [], "below_need": 0, "move": 0, "sell": 0, "land_sale": 0, "seller_moves": 0,
           "collusion": 0, "private_sale": 0, "broke": 0}
    seats = Seats(["original"] * 4, 1, (), None)
    snaps = []
    try:
        mine = {p: HumanOptions(log) for p in seats_with}
        modding._active.strategies.append(lambda colony, player: mine.get(player.number))
        colony = game.new_colony(seed, game.Difficulty(difficulty))
        game.play_colony(colony, fast,
                         observer=lambda stage, c, info: snaps.append(check_fastsim.snapshot(stage, c, info)))
    finally:
        seats.close()
    return snaps, log


def _same(a, b):
    assert len(a) == len(b)
    for x, y in zip(a, b):
        assert x == y, f"differs at {x[0]} of round {x[1]}"


@pytest.mark.parametrize("seed,difficulty", [(3, "beginner"), (4, "standard"), (5, "tournament")])
def test_core_and_fast_path_play_the_same_game_with_the_new_options(seed, difficulty):
    slow, log = _play(seed, difficulty, False)
    fast, log2 = _play(seed, difficulty, True)
    _same(slow, fast)
    assert log == log2                      # (every declare_role call too, with the same `left`)
    assert log["move"] and log["sell"] and log["land_sale"] and log["seller_moves"]
    assert log["private_sale"]              # (the seller's press: a private land sale)
    assert log["broke"] == 0                # (human_broke_rule: never marked broke)
    if difficulty == "tournament":
        assert log["collusion"]             # (both pressed: a private deal)
    if difficulty != "beginner":
        assert log["below_need"]            # (sent back up at the critical level, sold again)


@pytest.mark.skipif(not c_engine.available(), reason="C engine not built")
@pytest.mark.parametrize("seed,difficulty", [(6, "standard"), (7, "tournament"), (8, "beginner")])
def test_c_engine_plays_the_same_game_with_the_new_options(seed, difficulty):
    py, log = _play(seed, difficulty, True)
    c, log2 = _play(seed, difficulty, "c")
    _same(py, c)
    assert log == log2
    if difficulty != "beginner":
        assert log["below_need"]


def test_declare_role_is_asked_on_every_frame_of_the_clock():
    _snaps, log = _play(3, "standard", False, seats_with=(2,))
    by_auction = {}
    for good, p, left in log["declare"]:
        by_auction.setdefault(good, []).append(left)
    assert by_auction
    for lefts in by_auction.values():
        # one auction of each good per round: each run counts down to 0
        runs, run = [], []
        for v in lefts:
            run.append(v)
            if v == 0:
                runs.append(run)
                run = []
        assert not run
        for r in runs:
            assert r == list(range(len(r) - 1, -1, -1))
            assert len(r) in {A.declare_frames(type("C", (), {"auction_time": t})()) for t in (0x13, 0x17, 0x26, 0x4C)}


def _play_with(cls, seed, difficulty, fast=True):
    log = {"declare": [], "below_need": 0, "move": 0, "sell": 0, "land_sale": 0, "seller_moves": 0,
           "collusion": 0, "private_sale": 0, "broke": 0}
    seats = Seats(["original"] * 4, 1, (), None)
    try:
        mine = {p: cls(log) for p in (1, 3)}
        modding._active.strategies.append(lambda colony, player: mine.get(player.number))
        game.play_colony(game.new_colony(seed, game.Difficulty(difficulty)), fast)
    finally:
        seats.close()
    return log


def test_a_strapped_buyer_is_marked_broke_without_the_flag():
    class Plain(HumanOptions):
        human_broke_rule = False
    assert _play_with(Plain, 4, "standard")["broke"]
    assert _play_with(HumanOptions, 4, "standard")["broke"] == 0


def test_the_approximate_auctions_refuse_the_human_options():
    with pytest.raises(ValueError, match="approximate goods auction does not model"):
        _play_with(HumanOptions, 4, "standard", fast="approx")


def test_original_rule_at_the_critical_level_without_the_flag():
    class Plain(HumanOptions):
        human_critical_level = False
    log = {"declare": [], "below_need": 0, "move": 0, "sell": 0, "land_sale": 0, "seller_moves": 0,
           "collusion": 0, "private_sale": 0, "broke": 0}
    seats = Seats(["original"] * 4, 1, (), None)
    try:
        mine = {p: Plain(log) for p in (1, 3)}
        modding._active.strategies.append(lambda colony, player: mine.get(player.number))
        game.play_colony(game.new_colony(4, game.Difficulty("standard")), True)
    finally:
        seats.close()
    assert log["below_need"] == 0


def test_a_strategy_that_answers_everything_is_not_asked_to_declare():
    class Anything:
        def __getattr__(self, name):
            return lambda *args: None
    assert not modding.declares_itself(Anything())
    assert not modding.strategy_flag(Anything(), "human_critical_level")
    assert not modding.declares_itself(modding.ComputerStrategy())
    assert modding.declares_itself(HumanOptions({}))
    assert modding.strategy_flag(HumanOptions({}), "human_critical_level")
