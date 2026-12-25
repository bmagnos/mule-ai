"""The C engine (mule_game/sim/c_engine) plays exactly the game the Python fast
path plays: the colony after every step is the same, with original computers
and with the mods' strategies (asked from C through the callback). A few games
here; tools/check_fastsim.py --engine c checks hundreds. Skipped when the
library is not built (tools/build_c_engine.ps1)."""
from __future__ import annotations

import os
import random
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import check_fastsim  # noqa: E402
from mule_game.sim import c_engine, game, play_game  # noqa: E402
from mule_game.world.rng import Random  # noqa: E402

pytestmark = pytest.mark.skipif(not c_engine.available(),
                                reason=f"C engine not built: {c_engine.unavailable_reason()}")


def _steps(seed, difficulty, table, engine):
    snaps = []
    result = play_game(seed, difficulty, table, engine=engine,
                       observer=lambda stage, colony, info: snaps.append(check_fastsim.snapshot(stage, colony, info)))
    return snaps, result.scores, {k: v for k, v in result.record.items() if k != "seconds"}


def test_random_generator_is_shared():
    """The C generator continues the Python one's sequence from any state."""
    ffi, lib = c_engine.ffi, c_engine.lib
    r = random.Random(3)
    for _ in range(20):
        py = Random.power_on()
        py.skip(r.randrange(5000))
        c = ffi.new("MuleRng *")
        c_engine.rng_to_c(py, c)
        for _ in range(300):
            n = r.randrange(256)
            assert lib.mule_rng_below(c, n) == py.below(n)
        assert lib.mule_rng_next_byte(c) == py.next_byte()
        back = Random()
        c_engine.rng_from_c(c, back)
        assert back.state() == py.state() and back.draws == py.draws


@pytest.mark.parametrize("seed,difficulty,table", [
    (7, "beginner", ["original"] * 4),
    (8, "standard", ["original"] * 4),
    (9, "tournament", ["original"] * 4),
    (10, "tournament", ["cunning", "p:champion", "original", "cunning:ruthless"]),
    (11, "standard", ["p:shark", "original", "p:trader", "cunning"]),
])
def test_c_engine_plays_the_same_game(seed, difficulty, table):
    py = _steps(seed, difficulty, table, "python")
    c = _steps(seed, difficulty, table, "c")
    assert len(py[0]) == len(c[0])
    for a, b in zip(py[0], c[0]):
        assert a == b, f"differs at {a[0]} of round {a[1]}"
    assert py[1] == c[1]
    assert py[2] == c[2]                    # the records too (trades, land bought ...)


def test_a_strategy_error_comes_back_to_python():
    from mule_game.sim.seats import Seats

    class Broken(Exception):
        pass

    class Bad:
        def __getattr__(self, name):
            def hook(*args):
                if name == "goods_move":
                    raise Broken()
                return None
            return hook

    seats = Seats(["original"] * 4, 1, (), None)
    try:
        colony = game.new_colony(1, game.Difficulty("standard"))
        from mule_game import modding
        modding._active.strategies.append(lambda colony, player: Bad() if player.number == 2 else None)
        with pytest.raises(Broken):
            game.play_colony(colony, "c")
    finally:
        seats.close()


def test_fallback_when_not_built(monkeypatch, capsys):
    """Without the library play_game(engine="c") plays the Python fast path (and says so)."""
    monkeypatch.setattr(game, "_c_engine_classes", None)
    py = _steps(7, "beginner", ["original"] * 4, "python")
    c = _steps(7, "beginner", ["original"] * 4, "c")
    assert py == c


# ---------------------------------------------------------------- the strategies in C
@pytest.mark.parametrize("seed,difficulty,table", [
    (21, "beginner", ["p:spoiler", "cunning", "p:helper", "p:champion"]),
    (22, "standard", ["cunning:ruthless", "p:shark", "p:erratic", "p:helper"]),
    (23, "tournament", ["cunning", "cunning:ruthless", "p:spoiler", "p:broker"]),
    (24, "tournament", ["p:gambler", "p:trader", "p:helper", "original"]),
])
def test_strategies_in_c_play_the_same_game(seed, difficulty, table):
    """The goods and land traders (traders.c) and the planner (planner.c) in C:
    the same game as with every strategy in Python (the reference)."""
    c_engine.strategies_in_c(False)
    try:
        py = _steps(seed, difficulty, table, "c")
    finally:
        c_engine.strategies_in_c(True)
    c = _steps(seed, difficulty, table, "c")
    assert len(py[0]) == len(c[0])
    for a, b in zip(py[0], c[0]):
        assert a == b, f"differs at {a[0]} of round {a[1]}"
    assert py[1:] == c[1:]


def test_planner_in_c_gives_the_python_plan(monkeypatch):
    """Every Farm.plan of a few games: planner.c's plan is the Python one."""
    from mods.smart_ai import planner
    from mule_game.sim.c_engine import kernels, mirrors
    assert mirrors.unchanged("planner")       # (worked out before Farm.plan is wrapped here)
    python_plan = planner.Farm.plan
    checked = []

    def both(farm):
        lib = kernels.active
        assert lib is not None
        kernels.active = None
        try:
            want = python_plan(farm)
        finally:
            kernels.active = lib
        got = kernels.farm_plan(farm, planner)
        if got is not None:
            assert got == want
            checked.append(1)
        return want
    monkeypatch.setattr(planner.Farm, "plan", both)
    for seed, difficulty in ((31, "tournament"), (32, "standard")):
        play_game(seed, difficulty, ["cunning", "cunning:ruthless", "p:champion", "cunning"], engine="c")
    assert len(checked) > 50


def test_mirrored_python_is_unchanged():
    """The Python functions the C code mirrors are the source it was mirrored
    from (mirrors.py): else the C engine leaves them to Python - re-mirror the
    change in C, run check_fastsim --py-strategies, update the fingerprints."""
    from mule_game.sim.c_engine import mirrors
    changed = [k for k, v in mirrors.MIRRORED.items() if mirrors.fingerprint(k) != v]
    if changed:
        # (not a failure: the games stay right - those strategies run in Python
        # - only slower, until the change is mirrored in C)
        pytest.skip("changed since mirrored in C (left to Python until re-mirrored): " + ", ".join(changed))


def test_genome_valuation_in_c_gives_the_python_values(monkeypatch):
    """Every plot_worth and mule_value_per_round of a few games with genome
    personalities: genome.c's value is the Python one, bit for bit."""
    from mods.ai_personalities.strategies import valuation as v
    from mule_game.sim.c_engine import kernels, mirrors
    assert mirrors.unchanged("genome_value")
    counts = {"worth": 0, "value": 0}

    def python(fn, *args, **kw):
        lib = kernels.active
        kernels.active = None
        try:
            return fn(*args, **kw)
        finally:
            kernels.active = lib

    real_worth, real_value = v.plot_worth, v.mule_value_per_round

    def worth(colony, player, plot, g, holdings=None, needs=None):
        holdings = holdings or colony.holdings()
        needs = needs or v.Needs(colony, holdings, player, g)
        got = kernels.genome_plot_worth(colony, player, plot, g, holdings, needs, v)
        want = python(real_worth, colony, player, plot, g, holdings, needs)
        assert got is not None and got == want and type(got) is float
        counts["worth"] += 1
        return want

    def value(colony, holdings, needs, plot, good, player, g, replacing=None):
        if kernels.active is None:          # (inside the Python plot_worth's best_use)
            return real_value(colony, holdings, needs, plot, good, player, g, replacing)
        got = kernels.genome_mule_value(colony, holdings, needs, plot, good, player, g, replacing, v)
        want = python(real_value, colony, holdings, needs, plot, good, player, g, replacing)
        assert got is not None and got == want
        counts["value"] += 1
        return want
    monkeypatch.setattr(v, "plot_worth", worth)
    monkeypatch.setattr(v, "mule_value_per_round", value)
    for seed, difficulty, table in ((41, "tournament", ["p:champion", "p:crystal", "p:helper", "p:baron"]),
                                    (42, "standard", ["p:spoiler", "p:grabber", "p:erratic", "p:homestead"])):
        play_game(seed, difficulty, table, engine="c")
    assert counts["worth"] > 100 and counts["value"] > 100, counts


def test_smart_valuation_in_c_gives_the_python_values(monkeypatch):
    """Every plot_worth and mule_value_per_round of the cunning computers in a
    few games: genome.c (``smart``) gives the Python value, bit for bit."""
    from mods.smart_ai import valuation as v
    from mule_game.sim.c_engine import kernels, mirrors
    assert mirrors.unchanged("smart_value")
    counts = {"worth": 0, "value": 0}
    real_worth, real_value = v.plot_worth, v.mule_value_per_round

    def python(fn, *args):
        lib = kernels.active
        kernels.active = None
        try:
            return fn(*args)
        finally:
            kernels.active = lib

    def worth(colony, player, plot, holdings=None):
        if kernels.active is None:
            return real_worth(colony, player, plot, holdings)
        holdings = holdings or colony.holdings()
        got = kernels.smart_plot_worth(colony, player, plot, holdings, v._needs(colony, holdings, player), v)
        want = python(real_worth, colony, player, plot, holdings)
        assert got is not None and got == want
        counts["worth"] += 1
        return want

    def value(colony, holdings, needs, plot, good, player, replacing=None):
        if kernels.active is None:
            return real_value(colony, holdings, needs, plot, good, player, replacing)
        got = kernels.smart_mule_value(colony, holdings, needs, plot, good, player, replacing, v)
        want = python(real_value, colony, holdings, needs, plot, good, player, replacing)
        assert got is not None and got == want
        counts["value"] += 1
        return want
    monkeypatch.setattr(v, "plot_worth", worth)
    monkeypatch.setattr(v, "mule_value_per_round", value)
    for seed, difficulty in ((51, "tournament"), (52, "standard")):
        play_game(seed, difficulty, ["cunning", "cunning:ruthless", "p:champion", "cunning"], engine="c")
    assert counts["worth"] > 100, counts


def test_original_ai_in_c_gives_the_python_answers(monkeypatch):
    """Every best_mule_move and score_land of the original computers in a few
    games: ai.c gives the Python answer and leaves the colony as the Python
    functions leave it (production, crystite revealed, prices, generator)."""
    import copy
    from mule_game.sim import fast_ai
    from mule_game.sim.c_engine import kernels, mirrors
    assert mirrors.unchanged("original_ai")         # (checked - and kept - before the wrapping below)
    counts = {"move": 0, "land": 0}
    real_move, real_land = fast_ai.best_mule_move, fast_ai.score_land

    def state(colony):
        return ([(pl.production, pl.crystite_survey, pl.crystite_guess) for pl in colony.all_plots()],
                dict(colony.store.price), dict(colony.store.price_floor), list(colony.goods_need),
                colony.rng.state(), colony.rng.draws, list(colony.computer_turn.get("values", [])))

    def python(fn, *args):
        lib = kernels.active
        kernels.active = None
        try:
            return fn(*args)
        finally:
            kernels.active = lib

    def clone(colony, *extra):
        """A deep copy of the colony (and extra objects in it), its C caches left out."""
        saved = {k: colony.__dict__.pop(k) for k in list(colony.__dict__) if k.startswith("_c_")}
        try:
            return copy.deepcopy((colony,) + extra)
        finally:
            colony.__dict__.update(saved)

    def move(colony, player, done):
        if kernels.active is None or modding_strategy(colony, player):
            return real_move(colony, player, done)
        before = clone(colony, player, done)
        want = python(real_move, colony, player, done)
        twin, twin_player, twin_done = before
        got = real_move(twin, twin_player, twin_done)
        assert state(twin) == state(colony)
        assert (got is None) == (want is None)
        if got is not None:
            assert (got[0].index, got[1]) == (want[0].index, want[1])
        counts["move"] += 1
        return want

    def land(colony):
        if kernels.active is None:
            return real_land(colony)
        twin, = clone(colony)
        want = python(real_land, colony)
        got = real_land(twin)
        assert got == want and list(got) == list(want)
        assert state(twin) == state(colony)
        counts["land"] += 1
        return want

    def modding_strategy(colony, player):
        from mule_game import modding
        return modding.computer_strategy(colony, player) is not None
    monkeypatch.setattr(fast_ai, "best_mule_move", move)
    monkeypatch.setattr(fast_ai, "score_land", land)
    for seed, difficulty in ((61, "tournament"), (62, "standard"), (63, "beginner")):
        play_game(seed, difficulty, ["original", "original", "p:champion", "original"], engine="c")
    assert counts["move"] > 50 and counts["land"] > 10, counts


def test_production_in_c_gives_the_python_production(monkeypatch):
    """Every round's production (and its draws) and every crystite spread of a
    few games: ai.c leaves the colony as the Python functions leave it."""
    import copy
    from mule_game.sim import game as sim_game
    from mule_game.sim.c_engine import kernels, mirrors
    assert mirrors.unchanged("production")
    counts = {"produce": 0, "spread": 0}
    real_produce, real_spread = kernels.ai_produce, kernels.spread_crystite

    def state(colony):
        return ([(pl.production, pl.crystite_survey, pl.crystite_guess) for pl in colony.all_plots()],
                colony.rng.state(), colony.rng.draws)

    def clone(colony):
        saved = {k: colony.__dict__.pop(k) for k in list(colony.__dict__) if k.startswith("_c_")}
        try:
            return copy.deepcopy(colony)
        finally:
            colony.__dict__.update(saved)

    def produce(colony, fast_ai):
        twin = clone(colony)
        assert real_produce(colony, fast_ai)
        from mule_game.world import production
        production.run_production(twin)
        lib = kernels.active
        kernels.active = None
        try:
            sim_game.reveal_draws(twin)
        finally:
            kernels.active = lib
        assert state(twin) == state(colony)
        counts["produce"] += 1
        return True

    def spread(colony):
        twin = clone(colony)
        assert real_spread(colony)
        lib = kernels.active
        kernels.active = None
        try:
            from mule_game.world import planet
            planet.spread_crystite(twin)
        finally:
            kernels.active = lib
        assert state(twin) == state(colony)
        counts["spread"] += 1
        return True
    monkeypatch.setattr(kernels, "ai_produce", produce)
    monkeypatch.setattr(kernels, "spread_crystite", spread)
    for seed, difficulty in ((71, "tournament"), (72, "standard"), (73, "beginner")):
        play_game(seed, difficulty, ["original", "cunning", "p:champion", "original"], engine="c")
    assert counts["produce"] >= 30 and counts["spread"] >= 30, counts
