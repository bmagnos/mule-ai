"""The headless simulation (mule_game/sim) against the windowed game's round
flow (mule_game/scenes/rounds.py): what the sim's own round loop does around
the auctions must be what the scenes do.

The scene-driven game here is the real App with the real RoundFlow, landing,
land grant, production and status screens; only the development turns and
the goods auctions are stood in for (one frame each): the turn runs the
core's ai.development_turn (as the sim does) and the auction is the core's
GoodsAuction run headless (the class the auction scene itself runs). The
games are not the sim's games (the scenes draw from the generator frame by
frame), so only the rules around the auctions are compared, not the scores.
(A whole game with every screen real: about 200,000 frames, several minutes.)

Once, the sim raised the food need a second time after the food auction of
rounds 4 and 8 (the auction already does it): 3 -> 5 -> 7, where the game
and the original go 3 -> 4 -> 5."""
from __future__ import annotations

import pytest

from mule_game.engine.scene import Scene
from mule_game.scenes import rounds, world_calls
from mule_game.sim import play_game
from mule_game.sim.game import run_goods_auction
from mule_game.world import ai, events, turn
from mule_game.world.model import Difficulty

from test_rounds import NOBODY, make_app


class _Instant(Scene):
    """A stood-in screen: ``work`` (if any) then done, in one frame."""

    def __init__(self, app, on_done, work=None):
        super().__init__(app)
        self.on_done, self.work = on_done, work

    def script(self):
        if self.work is not None:
            self.work()
        yield
        self.on_done()


def _computer_turn(colony, number: int) -> None:
    player = colony.players[number]
    events.place_wampus(colony)
    events.personal_event(colony, player)
    colony.rng.below(64)
    clock = turn.TurnClock(turn.development_time(colony, player))
    for _ in ai.development_turn(colony, player, clock):
        pass


def scene_game_food_need(difficulty: Difficulty, monkeypatch) -> list[int]:
    """The food need at the end of every round of a scene-driven game (up to
    the end, or a colony failure)."""
    monkeypatch.setattr(world_calls, "development_turn_scene",
                        lambda app, p, done, **_: _Instant(app, done, lambda: _computer_turn(app.colony, p)))
    monkeypatch.setattr(world_calls, "goods_auction_scene",
                        lambda app, g, done: _Instant(app, done,
                                                      lambda: run_goods_auction(app.colony, g, fast=False)))
    monkeypatch.setattr(world_calls, "land_auction_scene", lambda app: None)
    app = make_app(NOBODY, difficulty, humans=0)
    app.log, needs = [], []
    monkeypatch.setattr(world_calls, "title_scene", lambda app: _Instant(app, lambda: app.log.append("title")))
    scores = world_calls.compute_scores
    monkeypatch.setattr(world_calls, "compute_scores",
                        lambda c: (needs.append((c.round, c.food_need)), scores(c))[1])
    rounds.start_game(app)
    app.run_until(lambda: "title" in app.log or world_calls.colony_failed(app.colony), limit=400_000)
    assert "title" in app.log or world_calls.colony_failed(app.colony)
    played = []
    for rnd, need in needs:
        if rnd == 0 and played:
            break                       # (the colony failed: a new game began)
        if rnd > 0:
            played.append(need)
    return played


def sim_food_need(difficulty: str, seed: int, engine: str, mode=None) -> list[int]:
    needs = []
    play_game(seed, difficulty, ["original"] * 4, engine=engine, mode=mode,
              observer=lambda st, c, i: needs.append(c.food_need) if st == "round" else None)
    return needs


@pytest.mark.parametrize("difficulty", [Difficulty.BEGINNER, Difficulty.STANDARD])
def test_sim_food_need_follows_the_scene_driven_game(difficulty, monkeypatch):
    scenes = scene_game_food_need(difficulty, monkeypatch)
    # the original: 3, +1 at the food auction of rounds 4 and 8 (not in the last round)
    last = 6 if difficulty is Difficulty.BEGINNER else 12
    expected = [3 + sum(1 for r in (4, 8) if r <= rnd and r < last) for rnd in range(1, len(scenes) + 1)]
    assert scenes == expected, scenes
    name = difficulty.name.lower()
    for seed in (1, 2):
        for engine, mode in (("python", "slow"), ("python", None), ("c", None), ("python", "approx")):
            sim = sim_food_need(name, seed, engine, mode)
            # (a colony that starves ends early: compare the rounds played)
            assert sim == scenes[:len(sim)], (seed, engine, mode)
