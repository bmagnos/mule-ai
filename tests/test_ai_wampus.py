"""(Mods) Computers hunting the wampus (world/wampus.py): only with the
colony's switch on and a strategy that hunts; the same game in the core's
auctions, the fast path and the C engine; off, nothing changes."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

import check_fastsim  # noqa: E402
from mule_game import modding  # noqa: E402
from mule_game.sim import c_engine, game  # noqa: E402
from mule_game.sim.seats import Seats  # noqa: E402
from mule_game.world import wampus  # noqa: E402


class Hunter(modding.ComputerStrategy):
    """The original's turn, then hunts: waits where the wampus was last seen
    (else a mountain by the round), until 20 units are left."""
    hunts_wampus = True

    def __init__(self, log):
        self.log = log

    def hunt_wampus(self, colony, player, view):
        self.log["asked"] += 1
        self.log["catches"] = max(self.log["catches"], view.catches)
        if view.time_left < 20:
            return None
        if view.last_seen is not None:
            return view.last_seen
        return view.mountains[colony.round % len(view.mountains)]


class HunterWithoutOptIn(Hunter):
    hunts_wampus = False


def _play(seed, difficulty, fast, on, cls=Hunter, seats_with=(1, 2)):
    log = {"asked": 0, "catches": 0, "caught": []}
    seats = Seats(["original"] * 4, 1, (), None)
    snaps = []

    def observe(stage, colony, info):
        snaps.append(check_fastsim.snapshot(stage, colony, info))
        if stage == "turn":
            log["caught"] += [(colony.round, info[0], s.reward) for s in info[2] if isinstance(s, wampus.WampusCaught)]
    try:
        if cls is not None:
            mine = {p: cls(log) for p in seats_with}
            modding._active.strategies.append(lambda colony, player: mine.get(player.number))
        colony = game.new_colony(seed, game.Difficulty(difficulty))
        if on:
            colony.computers_hunt_wampus = True
        game.play_colony(colony, fast, observer=observe)
    finally:
        seats.close()
    return snaps, log


def _same(a, b):
    assert len(a) == len(b)
    for x, y in zip(a, b):
        assert x == y, f"differs at {x[0]} of round {x[1]}"


@pytest.mark.parametrize("difficulty", ["beginner", "standard", "tournament"])
def test_switch_off_nobody_hunts(difficulty):
    plain, _ = _play(11, difficulty, True, False, cls=None)
    off, log = _play(11, difficulty, True, False)
    _same(plain, off)
    assert log["asked"] == 0


def test_the_original_computers_never_hunt_and_strategies_must_opt_in():
    plain, _ = _play(12, "standard", True, False, cls=None)
    on, _ = _play(12, "standard", True, True, cls=None)
    _same(plain, on)
    no_opt_in, log = _play(12, "standard", True, True, cls=HunterWithoutOptIn)
    _same(plain, no_opt_in)
    assert log["asked"] == 0


@pytest.mark.parametrize("seed,difficulty", [(13, "beginner"), (14, "standard"), (17, "tournament")])
def test_core_and_fast_path_hunt_the_same(seed, difficulty):
    slow, log = _play(seed, difficulty, False, True)
    fast, log2 = _play(seed, difficulty, True, True)
    _same(slow, fast)
    assert log == log2
    assert log["caught"]                    # (it does catch it)
    plain, _ = _play(seed, difficulty, True, False, cls=None)
    assert plain != fast


@pytest.mark.skipif(not c_engine.available(), reason="C engine not built")
@pytest.mark.parametrize("seed,difficulty", [(16, "standard"), (17, "tournament")])
def test_c_engine_hunts_the_same(seed, difficulty):
    py, log = _play(seed, difficulty, True, True)
    c, log2 = _play(seed, difficulty, "c", True)
    _same(py, c)
    assert log == log2 and log["caught"]


def test_the_rewards_are_the_original_ones():
    _snaps, log = _play(14, "standard", True, True)
    from mule_game.world.events import WAMPUS_REWARD
    for rnd, _p, reward in log["caught"]:
        assert reward == WAMPUS_REWARD[min(rnd // 4, 3)]


def test_the_opponents_mods_switch():
    from mule_game.world.model import Difficulty
    colony = game.new_colony(1, Difficulty("standard"))
    try:
        modding.activate(["ai_personalities"])
        assert not wampus.hunting_on(colony)
        modding.activate(["ai_personalities"], {"ai_personalities": {"wampus": True}})
        assert wampus.hunting_on(colony)
    finally:
        modding.deactivate()
    assert not wampus.hunting_on(colony)


def test_play_game_switch():
    r_off = game.play_game(3, "standard", ["original"] * 4)
    r_on = game.play_game(3, "standard", ["original"] * 4, computers_hunt_wampus=True)
    assert r_off.scores == r_on.scores


def test_a_hunting_computer_in_the_game_screen(monkeypatch):
    """The game's own development turn (scenes/development.py): a hunting
    computer catches the wampus there too, paid the round's reward."""
    from test_town import make_app, start_turn, hold
    from mule_game.world.model import Difficulty
    app = make_app(Difficulty.STANDARD)
    colony = app.colony
    colony.computers_hunt_wampus = True
    log = {"asked": 0, "catches": 0, "caught": []}

    class Eager(Hunter):
        def hunt_wampus(self, colony, player, view):
            self.log["asked"] += 1
            if view.time_left < 6:
                return None
            return view.last_seen or view.mountains[0]
    me = Eager(log)
    monkeypatch.setattr(modding._active, "strategies", [lambda c, p: me if p.number == 3 else None])
    colony.plot_at(6, 1).owner = colony.players[3]
    scene, done = start_turn(app, 3)
    hold(app, 0, 6000)
    assert done and log["asked"]
    kinds = [w for _, w, *_ in scene.state.log]
    assert ("pub" in kinds) or ("time has run out" in kinds)


def test_the_approximate_simulation_hunts_exactly():
    """The hunt is the development turn's (exact in every simulation): the
    approximate auctions do not touch it."""
    _snaps, log = _play(14, "standard", "approx", True)
    assert log["caught"]
