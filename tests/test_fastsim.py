"""The fast simulation (mule_game/sim) plays exactly the game the core's
auctions play: the colony after every step is the same (a few games here;
tools/check_fastsim.py checks hundreds, with the mods' strategies too)."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import check_fastsim  # noqa: E402
from mule_game.sim import play_game  # noqa: E402
from mule_game.world.model import Difficulty  # noqa: E402


def _steps(seed, difficulty, fast):
    snaps = []
    result = play_game(seed, difficulty, fast=fast,
                       observer=lambda stage, colony, info: snaps.append(check_fastsim.snapshot(stage, colony, info)))
    return snaps, result.scores


@pytest.mark.parametrize("seed,difficulty", [(7, Difficulty.BEGINNER), (8, Difficulty.STANDARD),
                                             (9, Difficulty.TOURNAMENT)])
def test_fast_auctions_play_the_same_game(seed, difficulty):
    slow, slow_scores = _steps(seed, difficulty, False)
    fast, fast_scores = _steps(seed, difficulty, True)
    assert len(slow) == len(fast)
    for a, b in zip(slow, fast):
        assert a == b, f"differs at {a[0]} of round {a[1]}"
    assert slow_scores == fast_scores


def test_fast_auctions_are_for_computers_only():
    from mule_game.sim.fast_auction import FastGoodsAuction
    from mule_game.world import planet
    from mule_game.world.model import Colony, Good, Player, PlayerColor, Species
    players = [Player(PlayerColor(i), Species.HUMANOID, i > 0) for i in range(4)]
    colony = Colony(Difficulty.STANDARD, players)
    planet.new_game(colony)
    with pytest.raises(ValueError):
        FastGoodsAuction(colony, Good.FOOD)
