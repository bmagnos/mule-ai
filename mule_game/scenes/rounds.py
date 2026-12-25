"""The course of a game of M.U.L.E. -- the table of contents.

    start_game(app)              the title screens call this once the Colony exists
      the colonists land         "You're landing on the planet Irata."
      status summary #0
      the ship leaves            "The ship will be back in 6 months."
      every round (6 on Beginner, 12 otherwise):
        land grant               each player claims a free plot
        land auction             if any plots are for sale
        development              each player's turn, in turn order
        production               the M.U.L.E.s work; the round's random event
        auctions                 smithore, crystite, food, energy (then a mod's own)
        status summary #n        scores and the new turn order
      after the last round       back to the title screen

If the colony runs completely out of food or energy, it has failed: the
status summary says so and a new colony lands, starting again at round 1.

Each step is a scene. A scene that finishes calls ``continue_game(app)``,
which switches to the next step; the steps come from ``RoundFlow.steps()``,
a generator that reads like the list above.
"""
from __future__ import annotations

from typing import Callable, Iterator

from .. import modding
from ..engine.scene import Scene
from ..world.model import Good
from . import world_calls
from .arrival import LandingScene, ShipLeavingScene
from .land_grant import LandGrantScene
from .production import ProductionScene
from .status import StatusScene

AUCTIONED_GOODS = [Good.SMITHORE, Good.CRYSTITE, Good.FOOD, Good.ENERGY]
FEW_MULES = 8           # with fewer M.U.L.E.s in the store, the last player goes first
END_OF_ROUND_FRAMES = 13    # the original builds M.U.L.E.s, sets prices and scores (busy)


def start_game(app) -> None:
    """Begin the game for ``app.colony`` (players, species, colours and
    difficulty already chosen)."""
    app.round_flow = RoundFlow(app)
    # (a mod's 0 PLAYERS: no human seated, the game is watched - App.watching)
    app.watching = modding.zero_players() is not None and not app.colony.humans
    continue_game(app)


def continue_game(app) -> None:
    """Go on to the next step of the game. Scenes owned by other parts of
    the game (development turns, auctions) call this when they are done."""
    app.switch_to(app.round_flow.next_scene())


class RoundFlow:
    def __init__(self, app):
        self.app = app
        self._steps = self.steps()

    def next_scene(self) -> Scene:
        return next(self._steps)

    def done(self) -> Callable[[], None]:
        """What a scene of ours calls when it has finished."""
        return lambda: continue_game(self.app)

    # --- the game ---------------------------------------------------------
    def steps(self) -> Iterator[Scene]:
        colony = self.app.colony
        yield from self.colonists_land()
        while colony.round < colony.last_round:
            yield from self.play_round()
            world_calls.end_of_round(colony)
            modding.round_ended(colony)
            scores = world_calls.compute_scores(colony)
            yield StatusScene(self.app, scores, self.done(), busy_before=END_OF_ROUND_FRAMES)
            if world_calls.colony_failed(colony):
                yield from self.colonists_land()
            elif colony.round < colony.last_round:
                yield from modding.between_rounds_scenes(self.app, self.done())   # (none with no mods)
        yield world_calls.title_scene(self.app)

    def colonists_land(self) -> Iterator[Scene]:
        colony = self.app.colony
        world_calls.new_game(colony)
        yield LandingScene(self.app, self.done())
        scores = world_calls.compute_scores(colony)
        yield StatusScene(self.app, scores, self.done())
        leaving = ShipLeavingScene(self.app, self.done())
        leaving.starts_at_once = True       # the original goes straight on from the summary
        yield leaving

    def play_round(self) -> Iterator[Scene]:
        app, colony = self.app, self.app.colony
        if world_calls.start_round(colony) is not None:      # round + 1; is any land left?
            grant = LandGrantScene(app, self.done())
            # after a status summary the original goes straight on to the grant
            grant.starts_at_once = colony.round > 1
            yield grant
        land_auction = world_calls.land_auction_scene(app)
        if land_auction is not None:
            yield land_auction
        world_calls.prepare_development(colony)
        order = self.development_order()
        for k, player in enumerate(order):
            yield world_calls.development_turn_scene(app, player, self.done(), after_turn=k > 0,
                                                     turn_follows=k < len(order) - 1)
        yield ProductionScene(app, self.done())
        for k, good in enumerate(AUCTIONED_GOODS):
            auction = world_calls.goods_auction_scene(app, good, self.done())
            auction.starts_at_once = k > 0     # the original goes straight on to the next good
            yield auction
        yield from modding.mod_auction_scenes(app, self.done())     # (none with no mods)

    def development_order(self) -> list[int]:
        """Players take their turns in turn order (the leader first), but
        when the store has fewer than 8 M.U.L.E.s the order is reversed."""
        order = list(self.app.colony.turn_order)
        if self.app.colony.store.mules < FEW_MULES:
            order.reverse()
        return order
