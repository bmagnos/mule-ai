"""The approximate land auction (the colony's plots after the land grant).

Exact: the set-up (the land price, the lowest bid, the original computers'
reserves and the plot's worth to them, ``spendable``, the strategies'
``land_auction_limit`` - which also works out their genuine limit and their
bluff). Approximate: the bidding, as an English auction against the clock:

* every bidder's **limit**: an original computer's ``spendable``; a
  strategy's genuine limit (the price it really pays for the plot);
* every bidder's **push**: how far it drives the price without wanting the
  plot - a bluffing strategy walks the leader up to its estimate of the
  leader's limit (times its bluff), never past its ceiling;
* the highest limit wins at one step ($4) above what the best other bidder
  drives it to (its limit, or its push against the winner), at least the
  lowest bid;
* the clock: the bid climbs a step per board cycle once two bidders are
  over the bid line, so with ``K`` cycles (``land_cycles`` per difficulty,
  fitted to exact games) the price cannot pass ``start + 4 * K``; when the
  clock caps it the plot goes to one of the bidders still in (random,
  weighted by how far over the price their limit is).

The land price after the sale, the winner's money and the plot's owner
change as in the game (``LandAuction._sold``). Random numbers: the
approximate auctions' own generator (goods.approx_rng)."""
from __future__ import annotations

from ...world import auction as A
from ...world.auction import LandAuction, u16
from .goods import approx_rng
from .model import MODEL


def _genuine_and_push(a, p: int, winner_guess: int | None):
    """(limit, push against ``winner_guess``) of bidder p."""
    s = a.strategies[p]
    spend = a.spendable[p]
    if s is None:
        return spend, spend
    state = a.__dict__.get("_strategy_state", {}).get(id(s), {})
    if "land" in state:                                 # GenomeStrategy (and spoiler / helper)
        limit, ceiling = state["land"]
        push = limit
        bluff = getattr(s, "g", {}).get("land_bluff", 0) if isinstance(getattr(s, "g", None), dict) else 0
        if bluff and bluff > 0 and winner_guess is not None and winner_guess != p:
            try:
                push = max(limit, min(ceiling, int(s._rival_limit(a, winner_guess) * bluff)))
            except Exception:
                push = ceiling
        return int(limit), int(push)
    if "bluff" in state:                                # smart_ai's LandBluff
        b = state["bluff"]
        push = b.limit
        if b.bluff and winner_guess is not None and winner_guess != p:
            try:
                push = max(b.limit, min(b.ceiling, b.bluff_limit(a, winner_guess)))
            except Exception:
                push = b.ceiling
        return int(b.limit), int(push)
    return spend, spend


class ApproxLandAuction(LandAuction):
    """See the module docstring (the colony's plots only: no selling player)."""

    def __init__(self, colony, plot, seller=None, values=None, *, trace=None):
        super().__init__(colony, plot, seller, values, trace=trace)
        self.rand = approx_rng(colony)

    def _emit(self, kind, *args):
        pass

    def run(self):
        c = self.colony
        if self.computers:
            self._set_money_reserve()
        self.price_step = A.PRICE_STEP_TABLE[5]
        price = c.store.land_price
        if not price:
            price = c.store.land_price = A.LAND_DEFAULT_PRICE
        self.start_price = price
        self.store_bid = price
        self.base_price = u16(price - 0x30)
        self._set_spendable()
        self._note("start", values=list(self.values), spendable=list(self.spendable))
        step = self.price_step
        lowest = price
        bidders = [p for p in range(4) if p != self.selling_player and self.spendable[p] >= lowest]
        limits = {p: _genuine_and_push(self, p, None)[0] for p in bidders}
        winner, sale = -1, 0
        if any(limits[p] >= lowest for p in bidders):
            top = max(bidders, key=lambda p: (limits[p], self.rand.random()))
            beta = MODEL.get("land_bluff_effect", 1.0)
            pushes = {}
            for p in bidders:
                if p != top:
                    lim, push = _genuine_and_push(self, p, top)
                    pushes[p] = int(lim + beta * (push - lim)) if push > lim else push
            self.debug = {"limits": dict(limits), "pushes": dict(pushes), "top": top, "beta": beta}
            # the price on the grid: lowest + 4k
            drive = max([lowest - step] + [v for v in pushes.values()])
            k = max(0, (drive - lowest) // step + 1)
            sale_k = k
            level = self.level
            cycles = MODEL.get("land_cycles", {}).get(str(level))
            if cycles is None:
                cycles = 70 * A.auction_time(c) / 8 - 12
            cap_k = int(cycles * MODEL.get("land_clock_scale", 1.0))
            if limits[top] < lowest + sale_k * step:
                sale_k = max(0, (limits[top] - lowest) // step)
            if sale_k > cap_k:
                # the clock runs out first: one of those still in at that price leads
                at = lowest + cap_k * step
                still = [p for p in bidders if limits[p] >= at or (p != top and pushes.get(p, 0) >= at)]
                genuine = [p for p in still if limits[p] >= at] or [top]
                weights = [1.0 + (limits[p] - at) / 400.0 for p in genuine]
                r = self.rand.random() * sum(weights)
                for p, w in zip(genuine, weights):
                    r -= w
                    if r <= 0:
                        top = p
                        break
                sale_k = cap_k
            winner, sale = top, lowest + sale_k * step
            if self._money(winner) < sale:
                winner, sale = -1, 0
        self.buyer = winner
        if winner >= 0:
            self.price[winner] = sale
        if self.trade_seller >= 0x80 and self.selling_player < 0:
            raw = sale if winner >= 0 else u16((self.store_bid >> 1) + 0x34)
            c.store.land_price = A.land_price_adjusted(raw)
        if winner >= 0:
            self.winner, self.sale_price = winner, sale
            self._set_money(winner, self._money(winner) - sale)
            self.plot.owner = c.players[winner]
        self._note("end", winner=winner, price=self.sale_price, land_price=c.store.land_price)
        self.phase = "sold"
        self.done = True
        return self
