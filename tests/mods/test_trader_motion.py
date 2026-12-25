"""How the mod computers walk on the goods-auction board (mods/smart_ai/motion.py):
no up-one-down-one jitter, no long lockstep walks, temperaments that differ
by seat and replay exactly for a game, and the original computers untouched.
Plus the cunning computer's "bids climbing: sell late" tactic (BidWatch)."""
from __future__ import annotations

import pytest

from mule_game.sim import play_game
from mule_game.world import auction as A

from mods.smart_ai import goods_auction as GA
from mods.smart_ai import motion

TABLE = ["cunning", "p:champion", "p:trader", "cunning"]


def record(monkeypatch):
    """Every board step of every goods auction: (strategy seats, sellers, steps)."""
    log = []
    orig = A.GoodsAuction._apply_moves

    def rec(self):
        before = list(self.y)
        orig(self)
        if getattr(self, "land", False):
            return
        tag = self.__dict__.get("_rec")
        if tag is None:
            tag = self.__dict__["_rec"] = ([s is not None for s in self.strategies], list(self.seller), [])
            log.append(tag)
        tag[2].append((before, list(self.y), self.hold_count))
    monkeypatch.setattr(A.GoodsAuction, "_apply_moves", rec)
    return log


def directions(steps, p):
    return [(0 if a[p] == b[p] else (1 if a[p] > b[p] else -1)) for b, a, _h in steps]


def reversal_rate(log) -> float:
    reversals = seconds = 0
    for strategy, _seller, steps in log:
        for p, has in enumerate(strategy):
            if not has:
                continue
            moves = [d for d in directions(steps, p) if d]
            reversals += sum(1 for i in range(1, len(moves)) if moves[i] != moves[i - 1])
            seconds += len(steps) * 8 / 60
    return reversals / max(1.0, seconds)


def longest_lockstep(log) -> int:
    """The longest run of board steps two strategy computers on one side walk
    level, the same way (not counting the board's own shifts while the scale rises)."""
    best = 0
    for strategy, seller, steps in log:
        seats = [p for p, has in enumerate(strategy) if has]
        dirs = {p: directions(steps, p) for p in seats}
        for i, p in enumerate(seats):
            for q in seats[i + 1:]:
                if seller[p] != seller[q]:
                    continue
                run = 0
                for k, (_b, after, hold) in enumerate(steps):
                    if hold:
                        continue
                    dp, dq = dirs[p][k], dirs[q][k]
                    if dp and dp == dq and after[p] == after[q]:
                        run += 1
                        best = max(best, run)
                    elif dp or dq:
                        run = 0
    return best


@pytest.fixture(scope="module")
def games():
    mp = pytest.MonkeyPatch()
    try:
        first = record(mp)
        play_game(11, "tournament", TABLE, mode="slow")
        mp.undo()
        second = record(mp)
        play_game(11, "tournament", TABLE, mode="slow")
    finally:
        mp.undo()
    return first, second


def test_mod_computers_do_not_jitter(games):
    log, _ = games
    assert sum(len(s) for _st, _se, s in log) > 500
    assert reversal_rate(log) < 0.1          # (before the fix: 0.65 a second, some 2.4)


def test_mod_computers_do_not_walk_in_lockstep(games):
    log, _ = games
    assert longest_lockstep(log) <= 8        # (before: runs of 300 board steps)


def test_same_seed_same_walk(games):
    first, second = games
    assert [s for _a, _b, s in first] == [s for _a, _b, s in second]


def test_temperaments_differ_by_seat_and_replay():
    seed = motion.hash_of(1, 2, 3)
    a = [motion.temperament(seed, p, 50) for p in range(8)]
    assert a == [motion.temperament(seed, p, 50) for p in range(8)]
    assert len({(t.reaction, round(t.pace, 3), t.lean) for t in a}) >= 6
    assert motion.temperament(seed, 0, 0) == motion.Temperament()
    for t in a:
        assert 0 <= t.reaction <= 13 and 0.5 <= t.pace <= 1 and abs(t.lean) <= 3


def test_mix32_values():
    """(The C engine mirrors the hash: these values pin it.)"""
    assert motion.mix32(0) == 0
    assert motion.mix32(1) == 0x688990C0
    assert motion.mix32(0x12345678) == 0xF5E71C96
    assert motion.hash_of(5, 6) == 0x7744A03D == motion.mix32(motion.mix32(0x9E3779B9 ^ 5) ^ 6)


def test_motion_seed_reads_the_game_generator_without_drawing():
    from mule_game.sim.game import new_colony
    from mule_game.world.model import Difficulty
    colony = new_colony(3, Difficulty.TOURNAMENT)
    draws, table = colony.rng.draws, list(colony.rng.table)
    seed = motion.game_seed(colony)
    assert motion.game_seed(colony) == seed
    assert colony.rng.draws == draws and colony.rng.table == table


def test_original_computers_have_no_walker(monkeypatch):
    """No mods: the auction asks no strategy (the original computers' moves and
    their random draws are the core's, checked frame by frame elsewhere)."""
    log = record(monkeypatch)
    play_game(5, "beginner", ["original"] * 4, mode="slow")
    assert log and all(not any(strategy) for strategy, _s, _st in log)


class _Board:
    """Just enough of a goods auction for BidWatch."""

    def __init__(self):
        self.good = 1
        self.n = 4
        self.price_step = 1
        self.store_empty = 1
        self.seller = [True, False, False, False]
        self.out = [0] * 4
        self.need = [0, 5, 5, 5]
        self.y = [0x52, 0x80, 0x90, 0x90]
        self.buyer = 1
        self.best_bid = 100
        self.time_left = 0x40
        self.goods = [10, 0, 0, 0]

        class C:
            auction_time = 19
        self.colony = C()

    def _goods(self, p):
        return self.goods[p]


def test_bid_watch_holds_while_bids_climb_and_lets_go_in_time():
    a = _Board()
    w = GA.BidWatch()
    for bid in range(100, 112):
        a.best_bid = bid
        w.observe(a)
    assert w.holds(a, 0, 5)
    a.time_left = 4                          # too late to wait: sell
    assert not w.holds(a, 0, 5)
    a.time_left = 0x40
    a.best_bid = 109                         # the bids fall back: sell
    w.observe(a)
    assert not w.holds(a, 0, 5)


def test_bid_watch_not_when_supply_covers_demand():
    a = _Board()
    a.seller = [True, True, False, False]
    a.goods = [10, 30, 0, 0]
    w = GA.BidWatch()
    for bid in range(100, 112):
        a.best_bid = bid
        w.observe(a)
    assert not w.holds(a, 0, 5)
