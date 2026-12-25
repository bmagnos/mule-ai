"""A computer buyer that goes broke at the store's selling line must not keep
buying from the store. The original never checks the buyer's money when the
store sells (5:9C72-9C88; only a trade between two players does, 5:9C0A-9C22),
keeps a broke computer in the market (5:9A9E) and does not send it back to its
start (5:9EF8); what saves it is that its computers then walk away (wants 0,
out -> allowed DOWN, 8DC1-8DC8). A mod's strategy left standing at the line
used to keep buying until its 16-bit money wrapped to about $65,000."""
from __future__ import annotations

import pytest

from mule_game import modding
from mule_game.sim import c_engine, play_game
from mule_game.world.auction import UP


class PushUp(modding.ComputerStrategy):
    """A buyer that always pushes up to the store's line (sellers: the original's)."""
    name = "push-up"

    def goods_move(self, auction, p):
        return None if auction.seller[p] else UP


def _wraps(seed, difficulty, **kw):
    jumps = []
    last = {}

    def observe(stage, colony, info):
        money = [p.money for p in colony.players]
        if "m" in last:
            jumps.extend((stage, colony.round, p, last["m"][p], money[p])
                         for p in range(4) if money[p] - last["m"][p] > 30000)
        last["m"] = money

    play_game(seed, difficulty, [PushUp(), "original", PushUp(), PushUp()], observer=observe, **kw)
    return jumps


GAMES = [(1, "beginner"), (2, "standard"), (3, "tournament")]


@pytest.mark.parametrize("seed,difficulty", GAMES)
@pytest.mark.parametrize("kw", [dict(fast=False), dict(mode="fast")], ids=["core", "fast"])
def test_broke_strategy_buyer_does_not_wrap(seed, difficulty, kw):
    assert _wraps(seed, difficulty, **kw) == []


@pytest.mark.skipif(not c_engine.available(), reason="C engine not built")
@pytest.mark.parametrize("seed,difficulty", GAMES)
def test_broke_strategy_buyer_does_not_wrap_c(seed, difficulty):
    assert _wraps(seed, difficulty, engine="c") == []
