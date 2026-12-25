"""Smarter development: land grant picks and M.U.L.E. placement.

* **Land grant** (``pick_land``): the free plot worth most to the player
  (``valuation.plot_worth``: the best good's earnings over the rounds left,
  with the neighbour bonus of its own plots next to it, + ``cluster_worth``:
  the bonus it gives the own neighbours and the room to grow a same-good
  block), a little less for each step from town (walking costs turn time).
* **M.U.L.E.s** (``best_mule_move``): every own plot and every good is
  weighed in dollars of final score: what the M.U.L.E. earns a round
  (food and energy first for its own needs, then the dearest good; the
  energy it uses counted), times the rounds left, less what it costs in
  score (a new M.U.L.E.: its price less the $35 it scores; an outfit for
  food: $25, the others are scored back as land). Re-outfitting needs a clear
  gain. It keeps a little money back for the auctions.
"""
from __future__ import annotations

from mule_game.world import store as store_rules
from mule_game.world.model import Colony, Good, Plot
from mule_game.world.turn import distance_to_town

from . import valuation as v

WALK_PENALTY = 6               # $ of score per step from town (turn time)
REOUTFIT_MARGIN = 60           # a re-outfit must gain this much more than it costs
MIN_GAIN = 25                  # a new M.U.L.E. must gain at least this
KEEP_FOR_AUCTIONS = 40         # money left after buying
DENY_SHARE = 0.0               # land grant: count this share of the plot's worth to the best rival
PLANNER = True                 # plan the whole farm (planner.py) instead of one M.U.L.E. at a time


def pick_land(colony: Colony, player, from_plot: Plot) -> Plot | None:
    """The best free plot at or after `from_plot` (plot-number order)."""
    holdings = colony.holdings()
    cache: dict = {}
    best, choice = -1.0, None
    for plot in colony.all_plots()[from_plot.index:]:
        if not plot.is_free:
            continue
        worth = v.plot_worth(colony, player, plot, holdings) - WALK_PENALTY * distance_to_town(plot)
        worth += v.cluster_worth(colony, player, plot, holdings, cache)
        if DENY_SHARE:
            # what the best rival would make of it (a plot taken is a plot they don't get)
            rival = max(v.plot_worth(colony, q, plot, holdings) for q in colony.players if q is not player)
            worth += DENY_SHARE * max(0.0, rival - v.LAND_VALUE)
        if worth > best:
            best, choice = worth, plot
    return choice


def best_mule_move(colony: Colony, player, done: list[Plot]) -> tuple[Plot, Good] | None:
    """The M.U.L.E. to install or re-outfit next, or None (see the module docstring)."""
    if PLANNER:
        from . import planner
        return planner.next_move(colony, player, done, KEEP_FOR_AUCTIONS)
    store = colony.store
    holdings = colony.holdings()
    needs = v.Needs(colony, holdings, player)
    left = v.rounds_left(colony)
    if left == 0:
        return None
    mule_price = store_rules.mule_price(colony, player)
    best, choice = 0.0, None
    for plot in player.plots:
        if plot in done or plot.is_town:
            continue
        new_mule = plot.outfit is None
        if new_mule and store.mules == 0:
            continue
        current = 0.0
        if not new_mule:
            current = v.mule_value_per_round(colony, holdings, needs, plot, plot.outfit, player,
                                             replacing=plot.outfit)
        for good in (Good.CRYSTITE, Good.SMITHORE, Good.ENERGY, Good.FOOD):
            if good is plot.outfit or not v.can_mine(colony, plot, good):
                continue
            paid = store.outfit_price[good] + (mule_price if new_mule else 0)
            if player.money - paid < KEEP_FOR_AUCTIONS:
                continue
            value = v.mule_value_per_round(colony, holdings, needs, plot, good, player,
                                           replacing=plot.outfit)
            scored_back = (v.land_score_of_outfit(colony, good) - v.land_score_of_outfit(colony, plot.outfit)
                           + (store.mule_value if new_mule else 0))
            gain = (value - current) * left - (paid - scored_back)
            if not new_mule:
                gain -= REOUTFIT_MARGIN
            elif gain < MIN_GAIN:
                continue
            if gain > best:
                best, choice = gain, (plot, good)
    return choice
