"""Everything the round flow asks of other owners, in one place.

The round screens (rounds, land grant, production, events, status) change the
world only through these functions. Each one names the rule it stands for and
the module that owns it; the bodies just forward. Keeping them here means the
round code reads as game flow, a change of name in world/ is a one-line fix,
and the tests can replace the rules with simple fakes.

Owners: world/ = rules agent, scenes/town.py = town agent, scenes/auction.py =
auction agent, scenes/title.py = title agent. The signatures below are the
ones the rounds agent asked for (see README, "Rounds").
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..world.model import Colony, Plot

from ..world.model import COLUMNS as MAP_COLUMNS, ROWS as MAP_ROWS, TOWN_COLUMN, TOWN_ROW

TOWN_PLOT = (TOWN_COLUMN, TOWN_ROW)


# --- the planet -----------------------------------------------------------

def new_game(colony: "Colony") -> None:
    """Make a new planet and give everyone their starting money and goods
    (draws the map layout from colony.rng; sets round 0)."""
    from ..world import planet
    planet.new_game(colony)


def start_round(colony: "Colony") -> "Plot | None":
    """Count the next round and spread the crystite knowledge; returns a
    random free plot (None: no land left, so no land grant)."""
    from ..world import planet
    return planet.start_round(colony)


# --- computer players -----------------------------------------------------

def land_grant_targets(colony: "Colony") -> dict[int, "Plot | None"]:
    """Before the land grant: the plot each computer player wants, by player
    number, with no two computers after the same plot (world/ai.py)."""
    try:
        from ..world import ai
    except ImportError:          # not written yet: computers claim nothing
        return {}
    return ai.land_grant_targets(colony)


def pick_best_plot(colony: "Colony", player: int, from_plot: "Plot") -> "Plot | None":
    """During the land grant, once the cursor has passed a computer's
    target: its best free plot at or after ``from_plot`` in the sweep."""
    from ..world import ai
    return ai.pick_best_plot(colony, player, from_plot)


# --- production and events ------------------------------------------------

def run_production(colony: "Colony") -> None:
    """Every plot with a M.U.L.E. produces (plot.production); energy
    shortages switch some M.U.L.E.s off (production 0)."""
    from ..world import production
    production.run_production(colony)


def production_reveal_steps(colony: "Colony"):
    """The output marks in the order they appear: (plot, marks now, frames
    to wait). Draws colony.rng like the original."""
    from ..world import production
    return production.reveal_steps(colony)


def pick_round_event(colony: "Colony"):
    """This round's colony-wide event (world.model.RoundEvent) or None."""
    from ..world import events
    return events.pick_round_event(colony)


def apply_round_event(colony: "Colony", event):
    """Do the event's effect. Returns what was hit, for the animation:
    the Plot (meteorite, radiation, pest attack), the map row (acid rain),
    the Good taken (pirates) or None."""
    from ..world import events
    return events.apply_round_event(colony, event)


def settle_after_production(colony: "Colony") -> None:
    """After production: the store sets new prices."""
    from ..world import store
    store.settle_production(colony)


def end_of_round(colony: "Colony") -> None:
    """After the auctions: the store builds M.U.L.E.s from smithore and
    sets their price."""
    from ..world import store
    store.build_mules(colony)


def compute_scores(colony: "Colony"):
    """Score every player (money, land, goods), rank them (this sets
    colony.turn_order) and write the colony's status message.
    Returns world.scoring.ColonyScores."""
    from ..world import scoring
    return scoring.compute_scores(colony)


def colony_failed(colony: "Colony") -> bool:
    """The colony ran completely out of food or energy (set by scoring)."""
    return getattr(colony, "starved", None) is not None


def prepare_development(colony: "Colony") -> None:
    """On Beginner the store starts each development phase with 25
    M.U.L.E.s and no smithore."""
    from ..world import store
    store.prepare_development(colony)


# --- other owners' scenes -------------------------------------------------

def development_turn_scene(app, player: int, on_done, after_turn: bool = False,
                           turn_follows: bool = False):
    from .development import DevelopmentTurnScene
    return DevelopmentTurnScene(app, player, on_done, after_turn=after_turn, turn_follows=turn_follows)


def land_auction_scene(app):
    """This round's land auctions, or None if there are none. (The auction
    scene goes on with rounds.continue_game when it is done.)"""
    try:
        from . import auction
    except ImportError:          # not written yet
        return None
    return auction.land_auction_scene(app)


def goods_auction_scene(app, good, on_done):
    from .auction import GoodsAuctionScene
    return GoodsAuctionScene(app, good, on_done)


def title_scene(app):
    from .title import TitleScene
    return TitleScene(app)
