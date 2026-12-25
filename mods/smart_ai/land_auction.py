"""Land auctions: win the plots worth it, and make rivals pay for the others.

How the board works (world/auction.py ``LandAuction``): every bidder stands
on the board, the higher the dearer ($4 a step); the highest above the bid
line leads, and when the clock runs out the leader buys at its own price.
The original computers push up until they lead, then drift back down; a
leader pushes up again when a rival comes within a step below it.

**Genuine bids.** The plot's worth to us (``valuation.plot_worth``: $500 of
land plus what a M.U.L.E. there earns over the rounds left), less a margin,
and never more than our money minus a M.U.L.E. and outfit. Below that we
bid like a careful player: step up until we lead, then sit as low as the
others let us.

**The bluff** (``LandBluff``). When the leader values the plot more than we
do, we walk the price up for them: stand one step below the leader, so an
original computer leader steps up again (and a human sees a challenger
right behind). We stop at a fraction of what we think the leader will pay
(``rival_limit``: an original computer's limit from the formula it uses -
the plot's points x 8 x rounds left, at most its money less $400 and its
reserve; a human's from its money and the plot's worth to it).
On ``ruthless`` we even take the lead from a human while the clock has time,
so the human has to outbid us again - and leave the lead (step down) as
soon as the bid is above our own worth and the clock gets short, so we are
never stuck with an overpriced plot. Every step is checked against
``risk``: with less time on the clock than a safe escape needs, a bluffer
only steps down.
"""
from __future__ import annotations

from mule_game.world import auction as A
from mule_game.world.model import Colony

from mule_game.world.scoring import LAND_VALUE

from . import valuation as v

GENUINE_SHARE = 0.85           # bid at most this share of the plot's worth
BLUFF_SHARE = {"sharp": 0.85, "ruthless": 0.95}         # of the rival's limit
HUMAN_BLUFF_SHARE = {"sharp": 0.0, "ruthless": 0.75}    # sharp never bluffs humans
SAFE_TICKS = 10                # clock ticks a bluffer needs to get out of the lead
TAKE_LEAD_TICKS = 24           # ruthless: take a human's lead only with this much clock left
LAND_MARGIN = 20               # pay up to $500 less this for the land itself
OUTFIT_ALLOWANCE = 75          # an outfit, about
RESERVE_AFTER = 30             # money kept besides a M.U.L.E. and outfit
CLUSTER_BIDS = True            # the plot's worth includes what it adds to the land layout (cluster_worth)


def genuine_limit(auction, p: int) -> int:
    """The most we pay for the plot because we want it."""
    colony: Colony = auction.colony
    player = colony.players[p]
    worth = v.plot_worth(colony, player, auction.plot)
    if CLUSTER_BIDS:
        worth += v.cluster_worth(colony, player, auction.plot)
    # the $500 of land is score for sure; what its M.U.L.E. would earn is a forecast
    worth = min(worth, LAND_VALUE - LAND_MARGIN) + max(0.0, worth - LAND_VALUE) * GENUINE_SHARE
    # money for a M.U.L.E. and an outfit on this plot and on every own plot still without one
    unmuled = sum(1 for plot in player.plots if plot.outfit is None and not plot.is_town)
    keep = (unmuled + 1) * (colony.store.mule_price + OUTFIT_ALLOWANCE) + RESERVE_AFTER
    return int(max(0, min(worth, player.money - keep)))


def rival_limit(auction, r: int) -> int:
    """What we think bidder `r` will pay at most."""
    colony: Colony = auction.colony
    player = colony.players[r]
    if player.is_computer and auction.strategies[r] is None:
        # the original computer: 8 x (points + random 0..3) x rounds left (we take the
        # random part as its average), at most its money less $400 and a random byte
        left = (colony.last_round - colony.round) & 0xFF
        worth = auction.values[r] - 12 * left
        return max(0, min(worth, player.money - 0x190 - 0x80))
    # a human (or another smart computer): its money, and the plot's worth to it
    worth = v.plot_worth(colony, player, auction.plot)
    return int(max(0, min(worth, player.money - 150)))


class LandBluff:
    """One smart computer's bidding in one land auction (see the module docstring)."""

    def __init__(self, level: str, bluff: bool):
        self.level = level
        self.bluff = bluff
        self.auction_id = None
        self.limit = 0                 # genuine
        self.ceiling = 0               # the most it ever shows (genuine or bluff)

    def setup(self, auction, p: int) -> int:
        """The most it may bid in this auction (the board stops it there)."""
        self.auction_id = id(auction)
        self._limits = {}
        self.limit = genuine_limit(auction, p)
        self.ceiling = self.limit
        if self.bluff:
            for r in range(auction.n):
                if r == p or r == auction.trade_seller:
                    continue
                self.ceiling = max(self.ceiling, self.bluff_limit(auction, r))
        self.ceiling = max(0, min(self.ceiling, auction.colony.players[p].money - 1))
        return self.ceiling

    def bluff_limit(self, auction, r: int) -> int:
        """How far we walk rival `r` up (worked out once an auction: nobody's
        money changes while it runs)."""
        cache = self.__dict__.setdefault("_limits", {})        # (one LandBluff per auction)
        if r not in cache:
            cache[r] = self._bluff_limit(auction, r)
        return cache[r]

    def _bluff_limit(self, auction, r: int) -> int:
        human = not auction.colony.players[r].is_computer
        share = HUMAN_BLUFF_SHARE[self.level] if human else BLUFF_SHARE[self.level]
        return int(rival_limit(auction, r) * share)

    def move(self, auction, p: int) -> int:
        y = auction.y
        price = auction._y_to_price(y[p])
        up_price = auction._y_to_price(y[p] - 2)
        leader = auction.buyer
        ticks = auction.time_left if not auction.time_left & 0x80 else 0
        if leader == p:
            if price > self.limit:
                return A.DOWN                       # a bluff got us the lead: get out
            return self._lead(auction, p)
        if up_price <= self.limit:
            return A.UP                             # we want it at this price
        if leader < 0 or not self.bluff:
            return self._drop(auction, p)
        rival_human = not auction.colony.players[leader].is_computer
        if up_price > self.bluff_limit(auction, leader) or ticks < SAFE_TICKS:
            return self._drop(auction, p)
        gap = y[p] - y[leader]                      # pixels below the leader
        if rival_human and self.level == "ruthless" and ticks >= TAKE_LEAD_TICKS:
            return A.UP                             # take the lead: the human must bid again
        if gap > 2:
            return A.UP                             # close in to a step below the leader
        return A.STILL

    def _lead(self, auction, p: int) -> int:
        """Leading at a price we want: answer a rival right behind us, else sit at
        the lowest bid."""
        y = auction.y
        for r in range(auction.n):
            if r == p or auction.out[r] or r == auction.trade_seller:
                continue
            gap = y[r] - y[p]
            if 0 <= gap <= 2 and auction._y_to_price(y[p] - 2) <= self.limit:
                return A.UP
        return A.STILL if y[p] >= A.LAND_PRIVATE_Y else A.DOWN

    def _drop(self, auction, p: int) -> int:
        """Not bidding: stand below the bid line."""
        return A.DOWN if auction.y[p] < A.LAND_BID_LINE_Y else A.STILL
