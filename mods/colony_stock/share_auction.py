"""The share auction: the last auction of every round, the standard goods
auction (world/auction.py ``GoodsAuction``) with shares of the colony as
its good. Plain world code; scenes.py shows it.

* **Status.** The bars show the shares each player holds; then the price:
  its move since the last round and the round's news (a crash too) and the
  bank's rate.
* **Declaring.** As for any good: up to sell, down to buy (holders start as
  sellers).
* **Trading.** Players meet where a buyer's bid reaches a seller's ask, a
  share at a time, at the asker's price. The store sells from its float at
  its top line (while it has shares: "STORE HAS RUN DRY!") and buys any
  back at its bottom line - the lines from the price (``market.store_bid``
  / ``store_ask``), one step a dollar. A player holds at most
  ``max_shares`` (a buyer who is full stops as if out of money); shares
  are bought with money only (no overdraft). The
  exchange's ``fee`` (% of each share's price, at least $1) is paid by each
  player in a trade, on top.

The rules are the goods auction's, as for smithore (no need, no spoilage),
with the share's own numbers: the goods are the players' shares, the store
stock is the float, the store's lines come from the share price. The
computers that trade (traders.py) decide from what they think a share is
worth: a buyer walks up to its limit (never past the store's top line), a
seller down to its; computers that do not trade stay out. The auction's
random numbers are the market's own (never ``colony.rng``); the mods'
computer strategies are not asked (they know the goods, not shares).
"""
from __future__ import annotations

from typing import Iterator

from mule_game.world import auction as A
from mule_game.world.model import Good

from . import market as M
from . import traders

SHARE_GOOD = int(Good.SMITHORE)        # the rules it trades by (no need, no spoilage)
STEP_CHANCE = 0.6                       # a computer steps toward its limit this often a step


class ShareAuction(A.GoodsAuction):
    def __init__(self, colony, settings: dict, rate: int | None = None):
        self.m = M.market(colony)
        self.settings = settings
        self.fee = int(settings.get("fee", 0))
        self.max_shares = int(settings.get("max_shares", 40))
        self.volatility = settings.get("volatility", "normal")
        self.loan_rate = rate
        super().__init__(colony, SHARE_GOOD)
        self.strategies = [None] * self.n       # (the mods' strategies know the goods, not shares)
        # shares are bought with money, never on an overdraft (money already below $0 stays
        # as it is: no 16-bit wrap)
        self.credit = [0] * self.n
        self.has_credit = True
        who = settings.get("computers", "ai")
        self.styles = [traders.style_of(colony, colony.players[p], who)
                       if p in self.computers and p < len(colony.players) else None for p in range(self.n)]
        self.bid_limit = [0] * self.n           # a computer buyer's most
        self.ask_limit = [0] * self.n           # a computer seller's least
        self.traded = [0] * self.n              # shares bought (+) / sold (-) here
        self.fees = 0

    # ------------------------------------------------------------ the good: shares
    def _goods(self, p: int) -> int:
        return self.m.shares[p] if p < len(self.m.shares) else 0

    def _set_goods(self, p: int, v: int) -> None:
        if p < len(self.m.shares):
            v = max(0, v)
            self.traded[p] += v - self.m.shares[p]
            self.m.trades[p] = self.m.trades.get(p, 0) + v - self.m.shares[p]
            self.m.shares[p] = v

    @property
    def _store_stock(self) -> int:
        return self.m.float

    @_store_stock.setter
    def _store_stock(self, v: int) -> None:
        self.m.float = max(0, min(v, 0xFE))

    # ------------------------------------------------------------ the auction
    def _auctioneer(self, me) -> Iterator:
        """As the goods auction's, but always held (no ``needs_auction``)."""
        self._draw_board(A.STATUS_SCREEN_BUILD_FRAMES)
        self.cleanup = 0
        self.jobs.start("placeholder", lambda job: self._placeholder())
        for p in range(self.n):
            self.trader_jobs.append(self.jobs.start(f"trader{p}", lambda job, p=p: self._figure(job, p)))
        yield 0x3C
        yield from self._status(me)
        yield from self._declare(me)
        yield from self._trade(me)
        self._finish()

    def _status(self, me) -> Iterator:
        """The shares held; then the price and its news."""
        for p in range(self.n):
            self.bar_from[p] = A.u16(self._goods(p) * 4)
        self.status_line = A.LINE_PREVIOUS
        self._emit("blank", 2, 0x1B, 30)
        self._emit("status_text", 8, 0x1B, A.LINE_PREVIOUS)
        yield
        self._start_bars()
        yield from self._wait_bars()
        self._signal_bars()
        yield 0xB4
        self.seller = [False] * self.n
        for p in range(self.n):
            self.bar_from[p] = self.bar_to[p] = A.u16(self._goods(p) * 4)
        self._emit("share_news", self.m.price, self.m.change, self.m.news, self.loan_rate)
        yield from self._status_step(me, A.LINE_PRODUCTION)
        self.status_line = A.LINE_DONE
        yield from self._store_units_then_wait(me)

    def _set_price_range(self) -> None:
        self.price_step = 1
        self.store_bid = M.store_bid(self.m)
        self.base_price = self.store_bid
        self.store_ask = A.u16(self.store_bid + 35)

    def _set_money_reserve(self) -> None:
        for p in self.computers:
            style = self.styles[p]
            self.reserve[p] = style.reserve if style else 0

    def _set_spendable(self) -> None:
        super()._set_spendable()
        for p in range(min(self.n, len(self.colony.players))):
            if self._goods(p) >= self.max_shares:
                self.spendable[p] = 0                   # (full: buys no more)
            elif self.fee and p >= self.humans:
                self.spendable[p] = self.spendable[p] * 100 // (100 + self.fee)

    def _plan_trades(self) -> None:
        """Each trading computer's limits, its side and how many it wants."""
        c, m = self.colony, self.m
        for p in self.computers:
            self.wants[p] = 0
            self.role[p] = 0
            style = self.styles[p]
            if style is None or p >= len(c.players):
                continue
            most, least = traders.limits(c, m, style, self.volatility, self.fee)
            self.bid_limit[p], self.ask_limit[p] = most, least
            have = self._goods(p)
            if have and least < self.store_ask and least <= m.price:
                self.role[p] = 1                        # expects a fall: sells
                self.wants[p] = have
            elif most >= self.store_bid and c.round < c.last_round:
                spare = max(0, self._money(p) - style.reserve)
                want = int(spare * style.budget) // max(1, min(most, self.store_ask))
                self.wants[p] = A.u8(max(0, min(want, self.max_shares - have)))

    # ------------------------------------------------------------ the computers' moves
    def _toward(self, p: int, target_y: int) -> int:
        if self.y[p] > target_y and self.m.rng.random() < STEP_CHANCE:
            return A.UP
        if self.y[p] < target_y:
            return A.DOWN
        return A.STILL

    def _computer_buyer_move(self, p: int) -> int:
        if self.out[p]:
            self.allowed[p] = A.DOWN
        if not self.wants[p] or self.styles[p] is None:
            return (A.DOWN if self.y[p] != A.BUYER_START_Y else A.STILL) | self.allowed[p]
        limit = min(self.bid_limit[p], self.store_ask)
        if limit < self.store_bid:
            return (A.DOWN if self.y[p] != A.BUYER_START_Y else A.STILL) | self.allowed[p]
        target = max(A.STORE_ASK_Y, self._price_to_y(limit))
        return self._toward(p, target) | self.allowed[p]

    def _computer_seller_move(self, p: int) -> int:
        if self.out[p] or not self.wants[p] or self.styles[p] is None:
            return (A.UP if self.y[p] != A.SELLER_START_Y else A.STILL) | self.allowed[p]
        limit = max(self.ask_limit[p], self.store_bid)
        target = min(A.STORE_BID_Y, self._price_to_y(limit)) if limit <= self.store_ask else A.SELLER_START_Y
        if self.y[p] < target:
            return A.DOWN | self.allowed[p] if self.m.rng.random() < STEP_CHANCE else A.STILL | self.allowed[p]
        if self.y[p] > target:
            return A.UP | self.allowed[p]
        return A.STILL | self.allowed[p]

    def _computer_moves_only_buyers(self) -> None:
        for p in range(self.n - 1, self.humans - 1, -1):
            self.move[p] = self._computer_buyer_move(p)

    def _computer_moves_only_sellers(self) -> None:
        for p in range(self.n - 1, self.humans - 1, -1):
            self.move[p] = self._computer_seller_move(p)

    # ------------------------------------------------------------ the fee
    def _transfer_money(self) -> None:
        payer = self.buyer if self.trade_kind != 0x80 else self.asker
        price = self.price[payer]
        super()._transfer_money()
        if not self.fee:
            return
        players = []
        if self.trade_kind != 0x80:
            players.append(self.buyer)          # (not the store)
        if self.trade_kind != 0xFF:
            players.append(self.asker)
        for p in players:
            cut = min(M.fee(price, 1, self.fee), max(0, self._purse(p)))
            if cut:
                self._set_money(p, self._money(p) - cut)
                self.fees += cut
        for p in range(self.n):
            self._emit("number", A.PLAYER_TEXT_COL[p], 0x18, self._money(p))
