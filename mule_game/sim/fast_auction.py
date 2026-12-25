"""Fast auctions for computer-only games (no screen, no humans).

``FastGoodsAuction`` and ``FastLandAuction`` are the core's ``GoodsAuction``
and ``LandAuction`` (world/auction.py) with what a game without a screen and
without humans does not need taken out, and with the waiting frames run as a
few integer operations. The decisions are the core's own code - the same
methods, called on the same frames, drawing the same random numbers and asking
the mods' computer strategies at the same points - so the trades, prices,
money, goods and the random generator come out exactly as with the core's
auctions (``tools/check_fastsim.py`` checks it on whole games).

What is different from the core's classes:

* **Nothing is drawn.** ``_emit`` only notes that something was drawn this
  frame (the goods auction's board waits a frame for that, as the
  original's does); no events are kept and the trader figures (animation
  only) do not run.
* **The status bars and the declaring clock take no frames.** With no human
  nothing can happen meanwhile (no random numbers, no decisions): the goods,
  the food need and the computers' plans are set at once, exactly as the
  core sets them; a strategy that declares on the clock (``declare_role``)
  is asked once for each of the clock's frames, in a loop. (So ``frames``
  counts from the declaring on; the strategies only use differences of it
  within the trading.)
* **The board and the clock are state machines.** The core runs them as
  generator jobs; here each is one method per frame (``_board_step``,
  ``_clock_step``; the price lines are worked out at once and the board then
  stays busy for the frames the original takes to draw them), and the job
  generators only call those methods.
* **Waiting frames are run without the jobs.** The auctioneer's waits note
  what they wait for (``_wait_kind``); on a frame where the auctioneer will
  not act (it sleeps, or what it waits for has not happened),
  ``_skip_frames`` runs the clock's and the board's step directly instead of
  the job machinery, frame after frame, until the auctioneer acts again;
  stretches on which only counters count (the clock's ticks included) at
  once.
* **The goods auction's trading runs its own frames.** ``_trade_flat`` is
  GoodsAuction._trade (with _try_trade, _trading, _stop_messages,
  _after_trade) as a plain method: where the core yields, it runs the rest
  of the frame and the waiting frames itself (``_next_frame``, ``_sleep``,
  ``_wait_flat``), the board and the clock written out in one loop on local
  variables (``_fused``). With only original computer players (no strategy
  to ask) their buyers' and sellers' moves are written out too
  (``_computer_moves``); the board cycle's other steps (best bid and ask,
  moving the traders, the buyers' limits and allowed moves, the prices,
  the timer) are the core's statements on local variables.
* **Acting frames** run the auctioneer's job, then the board and the
  clock as plain methods (``run``, ``_rest_of_frame``), not through
  ``_Jobs.frame``.

Only for games where every player is a computer.
"""
from __future__ import annotations

from typing import Iterator

from ..world import auction as A
from ..world.auction import (GoodsAuction, LandAuction, _Job, u8, STILL,
                             SELLER_START_Y, BUYER_START_Y, STORE_ASK_Y, STORE_BID_Y,
                             LINE_USAGE, LINE_SPOILAGE, LINE_DONE)
from ..world.model import Good

_ONES = [1, 1, 1, 1]
_ZEROS = [0, 0, 0, 0]

# what the auctioneer waits for (``_wait_kind``)
WAIT_BOARD = 1          # the board has moved the traders (board_ack), and is not drawing
WAIT_LINES = 2          # the board has drawn the price lines (lines_ack), and is not drawing
WAIT_IDLE = 3           # the board is not drawing
WAIT_ACK = 4            # board_ack
WAIT_TIMER = 5          # its job's timer ran out, and the board is not drawing


class _Fast:
    """What both fast auctions share."""

    def _fast_init(self) -> None:
        if self.humans:
            raise ValueError("the fast auctions are for computer players only")
        self._me = self.jobs.places[0]          # the auctioneer's job
        self._wait_kind = 0
        self._clock_inner = False               # the clock ticked last frame (its inner wait)
        self._lines_left = 0                    # frames the board still draws lines
        self.board_counted = False              # the board counted down since the auctioneer acted
        self._board_first = False
        self._period = A.auction_time(self.colony)
        self._ticking = False                   # the plain frames include clock ticks

    # ------------------------------------------------------------ drawing
    def _emit(self, kind, *args):
        self._drew = True

    def _print_trader_prices(self) -> None:
        self._drew = True

    def _draw_timer(self) -> None:
        """Only whether a timer tile changes (a drawn tile makes the goods
        board wait a frame)."""
        t = self.time_left
        shown = self.timer_shown
        for i in range(11, -1, -1):
            v = t - i * 8
            tile = A.TIMER_BAR_TILES[0 if v < 0 else (8 if v > 8 else v)]
            if tile != shown[i]:
                shown[i] = tile
                self._drew = True

    # ------------------------------------------------------------ waiting
    def _waiting(self, kind: int, ready) -> Iterator[None]:
        self._wait_kind = kind
        try:
            while True:
                yield
                if ready():
                    return
        finally:
            self._wait_kind = 0

    def _wait_board(self) -> Iterator[None]:
        return self._waiting(WAIT_BOARD, lambda: not self.board_busy and self.board_ack)

    def _wait_lines(self) -> Iterator[None]:
        return self._waiting(WAIT_LINES, lambda: not self.board_busy and self.lines_ack)

    def _wait_idle(self) -> Iterator[None]:
        return self._waiting(WAIT_IDLE, lambda: not self.board_busy)

    def _wait_ack_plain(self) -> Iterator[None]:
        return self._waiting(WAIT_ACK, lambda: self.board_ack)

    def _acting(self) -> bool:
        """Whether the auctioneer does something this frame (else it only waits)."""
        me = self._me
        if me.sleeping:
            return me.timer < 2
        kind = self._wait_kind
        if kind == WAIT_BOARD:
            return not self.board_busy and bool(self.board_ack)
        if kind == WAIT_LINES:
            return not self.board_busy and bool(self.lines_ack)
        if kind == WAIT_IDLE:
            return not self.board_busy
        if kind == WAIT_ACK:
            return bool(self.board_ack)
        if kind == WAIT_TIMER:
            return not self.board_busy and me.timer < 2
        return True

    # ------------------------------------------------------------ frames run by the auctioneer itself
    def _next_frame(self) -> None:
        """The auctioneer's ``yield`` when it runs the frames itself: the rest of
        this frame (the other jobs, in their places' order), the frames on
        which it only waits, then the start of the next frame it acts on (as
        the job loop starts it: its countdown, its sleep over)."""
        self._rest_of_frame()
        self.frames += 1
        self._skip_frames()
        self._drew = False
        me = self._me
        if me.timer:
            me.timer -= 1
        me.sleeping = False

    def _sleep(self, n: int) -> None:
        """``yield n``: the auctioneer sleeps n frames."""
        me = self._me
        me.timer = n & 0xFF
        me.sleeping = True
        self._next_frame()

    def _wait_flat(self, kind: int) -> None:
        """``yield from`` one of the waits (``_wait_kind``): frames until it is over."""
        self._wait_kind = kind
        while True:
            self._next_frame()
            if kind == WAIT_BOARD:
                done = not self.board_busy and self.board_ack
            elif kind == WAIT_LINES:
                done = not self.board_busy and self.lines_ack
            elif kind == WAIT_IDLE:
                done = not self.board_busy
            elif kind == WAIT_ACK:
                done = self.board_ack
            else:
                done = not self.board_busy and not self._me.timer
            if done:
                break
        self._wait_kind = 0

    def _rest_of_frame(self) -> None:
        """The jobs after the auctioneer's place, this frame (_Jobs.frame from place 1)."""
        places = self.jobs.places
        board, clock = self.board_job, self.clock_job
        for i in range(1, len(places)):
            job = places[i]
            if job is None:
                continue
            if job is board:
                self._board_step()
                continue
            if job is clock:
                self._clock_step()
                continue
            if job.timer:
                job.timer -= 1
                if job.timer and job.sleeping:
                    continue
            job.sleeping = False
            try:
                wait = next(job.gen)
            except StopIteration:
                if places[i] is job:
                    places[i] = None
                continue
            if wait and places[i] is job:
                job.timer = u8(wait)
                job.sleeping = True

    # ------------------------------------------------------------ the clock
    def _clock(self, job) -> Iterator:
        while True:
            self._clock_step()
            yield

    def _clock_step(self) -> None:
        """One frame of the auction clock (GoodsAuction._clock): ticks down while
        nobody trades, one tick every ``clock_period`` frames."""
        if self._clock_inner:
            if self.clock_paused:
                return
            self._clock_inner = False
        if self.trade_kind or self.clock_wait:
            return
        self.clock_wait = self.clock_period
        if self.time_left & 0x80:
            return
        self._draw_timer()
        self.time_left = u8(self.time_left - 1)
        self._clock_inner = True

    def _board(self, job) -> Iterator:
        while True:
            self._board_step()
            yield

    # ------------------------------------------------------------ running
    def _skip_frames(self) -> int:
        """Frames on which the auctioneer only waits: the clock and the board run
        (in that order, as their jobs' places are), nothing else does."""
        if self._acting():
            return 0
        places = self.jobs.places
        clock = self.clock_job is not None and self.clock_job in places
        board = self.board_job is not None and self.board_job in places
        # (the jobs run in the order of their places: in the goods auction the
        # board took the placeholder's place, before the clock's)
        self._board_first = board_first = board and clock and places.index(self.board_job) < places.index(self.clock_job)
        me = self._me
        n = 0
        self.board_counted = False
        while True:
            if me.timer:
                me.timer -= 1
            self._drew = False
            if board_first:
                self._board_step()
                self._clock_step()
            else:
                if clock:
                    self._clock_step()
                if board:
                    self._board_step()
            self.frames += 1
            n += 1
            if self._acting():
                return n
            # the frames from here on on which only countdowns count down, at once
            k = self._plain_frames(clock, board)
            if k > 0:
                self._count_down(k)
                n += k
                if self._acting():
                    return n

    def _plain_frames(self, clock: bool, board: bool) -> int:
        """How many frames from now on are plain: the auctioneer only waits,
        the clock does not tick and the board only counts its countdowns
        down (it is not drawing, moving the traders or blinking). The board's
        countdown has run at least once since the auctioneer last acted, so
        what it sets besides counting down stays as it is."""
        k = 1 << 30
        me = self._me
        if me.sleeping or self._wait_kind == WAIT_TIMER:
            k = me.timer - 1
        self._ticking = False
        if clock and not (self._clock_inner and self.clock_paused) and not self.trade_kind:
            if (board and not self.clock_paused and self.clock_period >= 1
                    and (self.clock_wait >= 1 or not self._board_first)):
                # the clock ticks every clock_period frames: worked out at once (_count_down)
                self._ticking = True
            else:
                # no tick: the clock must find its wait above 0 (after the board's
                # countdown when the board runs first)
                k = min(k, self.clock_wait - 1 if self._board_first else self.clock_wait)
        if board:
            if self.board_busy or not self.lines_ack:
                return 0
            k = min(k, self._board_plain_frames())
        elif not clock:
            return 0
        return k

    def _count_down(self, k: int) -> None:
        """k plain frames (see _plain_frames)."""
        me = self._me
        me.timer = max(0, me.timer - k)
        if self._clock_inner and not self.clock_paused:
            self._clock_inner = False
        if self.board_job is not None and self.board_job in self.jobs.places:
            self.board_frame = (self.board_frame - k) & 0xFF
            self.signal_delay = max(0, self.signal_delay - k)
            if self._ticking:
                self._ticks(k)
            else:
                self.clock_wait = max(0, self.clock_wait - k)
            self._count_down_more(k)
        self.frames += k

    def _ticks(self, k: int) -> None:
        """The clock over k plain frames, its ticks at once (see _clock_step):
        with the board counting clock_wait down each frame, the clock ticks on
        the frame it finds the wait at 0 and sets it to clock_period again (the
        board runs first in the goods auction: the tick comes on the frame the
        wait reaches 0; in the land auction the clock runs first: a frame
        later). A tick counts time_left down (and draws the timer) until it is
        negative."""
        w = self.clock_wait
        period = self.clock_period
        first = w if self._board_first else w + 1      # the frame of the first tick (1 = the next)
        if k < first:
            self.clock_wait = w - k
            return
        ticks = 1 + (k - first) // period
        last = first + (ticks - 1) * period            # the frame of the last tick
        self.clock_wait = period - (k - last) - (0 if self._board_first else 1)   # (the board counts after the clock)
        t = self.time_left
        if t & 0x80:
            return
        down = min(ticks, t + 1)
        drawn = t - down + 1                           # time_left when the timer was last drawn
        self.time_left = drawn
        self._draw_timer()
        self.time_left = (drawn - 1) & 0xFF
        if down == ticks and last == k:
            self._clock_inner = True

    def _count_down_more(self, k: int) -> None:
        pass

    def run(self, limit: int = 200000):
        """Run the auction to its end."""
        jobs = self.jobs
        start = self.frames
        me = self._me
        places = jobs.places
        while not self.done:
            if not self._skip_frames():
                self._drew = False
                if places[0] is me:
                    # _Jobs.frame: the auctioneer's place, then the rest (_rest_of_frame
                    # runs the board and the clock as plain methods)
                    run_me = True
                    if me.timer:
                        me.timer -= 1
                        if me.timer and me.sleeping:
                            run_me = False
                    if run_me:
                        me.sleeping = False
                        try:
                            wait = next(me.gen)
                        except StopIteration:
                            if places[0] is me:
                                places[0] = None
                        else:
                            if wait and places[0] is me:
                                me.timer = wait & 0xFF
                                me.sleeping = True
                    self._rest_of_frame()
                else:
                    jobs.frame()
                self.frames += 1
            if self.frames - start > limit:
                raise RuntimeError("the auction does not end")
        return self


# ==================================================================== goods
class FastGoodsAuction(_Fast, GoodsAuction):
    """GoodsAuction for computer-only games (see the module docstring)."""

    def __init__(self, colony, good, *, trace=None):
        super().__init__(colony, good, trace=trace)
        self._fast_init()
        self._original_seats = all(s is None for s in self.strategies)
        self._good_key = Good(good)
        self._timer_last = 0

    # ------------------------------------------------------------ goods and the timer
    def _goods(self, p: int) -> int:
        return self.colony.players[p].goods[self._good_key]

    def _set_goods(self, p: int, v: int) -> None:
        self.colony.players[p].goods[self._good_key] = v & 0xFF

    @property
    def _store_stock(self) -> int:
        return self.colony.store.stock[self._good_key]

    @_store_stock.setter
    def _store_stock(self, v: int) -> None:
        self.colony.store.stock[self._good_key] = v & 0xFF

    def _draw_timer(self) -> None:
        """Whether a timer tile changes: the twelve tiles show min(time_left, 96)
        (their filled pixels add up to it), so they change when that does."""
        t = self.time_left
        last = self._timer_last
        if t != last and (t < 96 or last < 96):
            self._drew = True
        self._timer_last = t

    # ------------------------------------------------------------ the original computer traders
    def _computer_moves(self) -> None:
        """GoodsAuction._computer_moves; with only the original computer players
        (no strategy to ask) its buyers' moves written out without the
        per-player helper calls."""
        if self.collusion_on or not self._original_seats or self.market_kind & 0x80 or self.market_kind == 0:
            return GoodsAuction._computer_moves(self)
        if self.trade_kind == 0:
            patience = self.patience
            if patience >= 0x80:
                self.patience = patience - 2
            else:
                self.patience = patience - 3 if patience >= 3 else 5
        seller, move, allowed, out, wants, y = self.seller, self.move, self.allowed, self.out, self.wants, self.y
        minerals = self.good >= 2
        for p in (3, 2, 1, 0):
            if seller[p]:
                # GoodsAuction._computer_seller_move
                if out[p] or wants[p] == 0:
                    move[p] = self._seller_back_up(p)
                elif minerals:
                    move[p] = A.DOWN
                elif self.stubborn[p]:
                    move[p] = STILL | allowed[p]
                elif not self.scarce and y[p] < STORE_ASK_Y:
                    move[p] = A.DOWN
                elif self.scarce and self.patience >= 0x80:
                    if self.time_left & 0xFF < 0x10 and self.rng.next_byte() < 0x80:
                        self.patience = 0x32
                    move[p] = STILL | allowed[p]
                else:
                    r = self.rng.below(self.patience & 0xFF)
                    self._note("seller_roll", player=p, roll=r)
                    move[p] = A.DOWN if r < self.chance[p] else STILL | allowed[p]
                continue
            # GoodsAuction._computer_buyer_move
            if out[p]:
                allowed[p] = A.DOWN
            here = y[p]
            if minerals:
                if wants[p]:
                    move[p] = (A.UP if here != STORE_BID_Y else STILL) | allowed[p]
                else:
                    move[p] = (A.DOWN if here != BUYER_START_Y else STILL) | allowed[p]
                continue
            if self.store_empty and all(out[q] for q in range(4) if seller[q]):
                move[p] = STILL | allowed[p]
            elif wants[p] == 0:
                move[p] = (A.DOWN if here != BUYER_START_Y else STILL) | allowed[p]
            elif self.stubborn[p]:
                move[p] = STILL | allowed[p]
            elif self.store_side and self.ai_random < 5:
                self.stubborn[p] += 1
                move[p] = STILL | allowed[p]
            elif here >= 0x9B:
                move[p] = A.UP | allowed[p]
            else:
                r = self.rng.below(self.patience & 0xFF)
                self._note("buyer_roll", player=p, roll=r)
                move[p] = (STILL if r >= self.chance[p] else A.UP) | allowed[p]

    # ------------------------------------------------------------ the board cycle's steps, on locals
    def _update_price(self, p: int) -> None:
        """GoodsAuction._update_price (_y_to_price)."""
        steps = ((self.bottom_y - self.y[p]) & 0xFF) >> 1
        if self.price_step != 1:
            steps = (steps << 2) & 0xFF
        self.price[p] = (steps + self.base_price) & 0xFFFF

    def _mark_in_market(self) -> None:
        """GoodsAuction._mark_in_market (its two loops set different players)."""
        y, seller, in_market = self.y, self.seller, self.in_market
        for p in (3, 2, 1, 0):
            if seller[p]:
                in_market[p] = 0 if y[p] < STORE_ASK_Y else 1
            else:
                in_market[p] = 0 if y[p] >= 0x9B else 1

    def _find_best_bid_and_ask(self) -> None:
        """GoodsAuction._find_best_bid_and_ask."""
        y, seller, out, price, in_market = self.y, self.seller, self.out, self.price, self.in_market
        for p in (3, 2, 1, 0):
            if seller[p]:
                in_market[p] = 0 if y[p] < STORE_ASK_Y else 1
            else:
                in_market[p] = 0 if y[p] >= 0x9B else 1
        bottom, base, wide = self.bottom_y, self.base_price, self.price_step != 1
        humans, broke = self.humans, self.broke
        best_bid = 0
        asker = -1
        buyer = self.buyer
        store_ask = self.store_ask
        best_ask = (store_ask + 1) & 0xFFFF
        order = self.colony.turn_order
        for j in (3, 2, 1, 0):
            p = order[j]
            if out[p] and (p < humans or not broke[p]):
                continue
            if not in_market[p]:
                continue
            steps = ((bottom - y[p]) & 0xFF) >> 1
            if wide:
                steps = (steps << 2) & 0xFF
            pr = price[p] = (steps + base) & 0xFFFF
            if not seller[p]:
                if pr > best_bid:
                    best_bid = pr
                    buyer = p
            elif pr < best_ask:
                best_ask = pr
                asker = p
        if best_bid < self.store_bid:
            best_bid = self.store_bid
            buyer = -1
        store_empty = self.store_empty
        if not store_empty and store_ask < best_ask:
            best_ask = store_ask
            asker = -1
        self.best_bid, self.best_ask, self.buyer, self.asker = best_bid, best_ask, buyer, asker
        if store_empty and self.level and buyer >= 0 and y[buyer] == STORE_ASK_Y and self.move[buyer] != A.UP:
            self._set_allowed_moves_money()
            allowed, move = self.allowed, self.move
            for j in (3, 2, 1, 0):
                p = order[j]
                if p != buyer and y[p] < 0x55 and (move[p] | allowed[p]) == A.UP:
                    self.buyer = p
                    break

    def _set_buyer_limits(self) -> None:
        """GoodsAuction._set_buyer_limits."""
        seller, spendable, top_y = self.seller, self.spendable, self.top_y
        store_ask, line_top, store_bid = self.store_ask, self.price_line_top, self.store_bid
        wide = self.price_step != 1
        for p in (3, 2, 1, 0):
            if seller[p]:
                continue
            s = spendable[p]
            if s >= store_ask and line_top:
                top_y[p] = line_top
                continue
            r = s & 0xFFFC if wide else s
            if r < store_bid:
                self.out[p] = 1
                continue
            top_y[p] = self._price_to_y(r)

    def _set_allowed_moves(self) -> None:
        """GoodsAuction._set_allowed_moves."""
        out, y, top_y, floor_y, allowed = self.out, self.y, self.top_y, self.floor_y, self.allowed
        for p in (3, 2, 1, 0):
            if out[p]:
                allowed[p] = STILL
            elif y[p] <= top_y[p]:
                allowed[p] = A.DOWN
            elif y[p] < floor_y[p]:
                allowed[p] = A.FREE
            else:
                allowed[p] = A.UP

    def _apply_moves(self) -> None:
        """GoodsAuction._apply_moves (not the land auction's branch)."""
        move, allowed, y, seller = self.move, self.allowed, self.y, self.seller
        self.side_balance = 0
        ts = self.trade_seller
        if ts < 0x80 and (move[ts] | allowed[ts]) != STILL:
            for p in range(4):
                if p != ts:
                    allowed[p] = STILL
        bt = self.best_trader
        hold = 1 if bt < 0x80 and (move[bt] | allowed[bt]) == A.UP else 0
        self.hold_count = hold
        limit = self.move_limit
        for p in (3, 2, 1, 0):
            a = move[p] | allowed[p]
            if hold and a == A.UP:
                continue
            if hold and not seller[p]:
                step = 2
            elif a == STILL:
                continue
            else:
                d = a & 3
                step = 2 if d == 1 else (-2 if d == 2 else 0)
            ny = (y[p] + step) & 0xFF
            if ny >= limit:
                continue
            if not seller[p] and ny < STORE_ASK_Y:
                continue
            y[p] = ny

    def _auctioneer(self, me) -> Iterator:
        if not A.needs_auction(self.colony, self.good):
            self._finish()
            return
        self._draw_board(A.STATUS_SCREEN_BUILD_FRAMES)
        self.cleanup = 0
        # The placeholder job holds a place until the trading starts, so the board
        # gets that place, before the clock's: each frame the board runs first.
        self.jobs.start("placeholder", lambda job: self._placeholder())
        # stand-ins for the trader figures (the auction's code sets their blink flags)
        self.trader_jobs = [_Job(f"trader{p}") for p in range(4)]
        self._status_at_once()
        yield from self._declare_at_once()
        self._trade_flat(me)
        self._finish()

    def _tally(self):
        """Each player's M.U.L.E.s by good, all of them, and production by good
        (A.mules_of / mule_total / production_of, one look at the plots: they
        do not change during an auction)."""
        n = len(self.colony.players)
        mules = [[0, 0, 0, 0] for _ in range(n)]
        made = [[0, 0, 0, 0] for _ in range(n)]
        total = [0] * n
        for pl in self.colony.all_plots():
            owner, f = pl.owner, pl.outfit
            if owner is None or f is None:
                continue
            p, f = owner.number, int(f)
            mules[p][f] += 1
            made[p][f] += pl.production
            total[p] += 1
        return mules, made, total

    def _set_money_reserve(self) -> None:
        """GoodsAuction._set_money_reserve, the plots counted once."""
        mules, made, total = self._tally()
        mule_price = self.colony.store.mule_price
        for p in reversed(self.computers):
            reserve = A.u16(mule_price + 0x4B)
            if self.good == 0:
                a = total[p] - mules[p][1]
                borrow = a < 0
                a = u8(a) - u8(made[p][1]) - (1 if borrow else 0)
                if a >= 0:
                    reserve = A.u16(reserve + a * u8(A.store_price(self.colony, 1)))
            elif self.good == 1 and self.colony.players[p].goods[Good.FOOD] == 0:
                reserve = 1
            self.reserve[p] = reserve

    def _status_at_once(self) -> None:
        """GoodsAuction._status and _store_units_then_wait without their frames:
        the same changes to the goods, the food need and the auction."""
        c = self.colony
        g = self.good
        good = Good(g)
        players = c.players
        mules, made, _total = self._tally()
        users = [u8(m[3] + m[2] + m[0]) for m in mules]          # (energy users: A's count)
        if g >= 2:
            for p in range(4):
                if players[p].goods[good] >= 0x33:
                    players[p].goods[good] = 0x32
        else:
            for line in (LINE_USAGE, LINE_SPOILAGE):
                for p in range(3, -1, -1):
                    have = players[p].goods[good]
                    if line == LINE_USAGE:
                        used = c.food_need if g == 0 else users[p]
                    else:
                        used = have >> (1 if g == 0 else 2)
                    players[p].goods[good] = u8(max(0, have - used))
        for p in range(3, -1, -1):
            have = players[p].goods[good]
            players[p].goods[good] = u8(min(0xFF, have + u8(made[p][g])))
        self.seller = [False] * 4
        self.status_line = LINE_DONE
        if c.round < c.last_round and g < 2:
            if g == 0:
                if (c.round & 3) == 0:
                    c.food_need = u8(c.food_need + 1)
                for p in range(4):
                    self.need[p] = c.food_need
                    self.role[p] = u8(self.need[p] * 4)
            else:
                for p in range(3, -1, -1):
                    self.need[p] = u8(users[p] + 1)
                    self.role[p] = u8(self.need[p] * 4)
            for p in range(3, -1, -1):
                d = players[p].goods[good] - self.need[p]
                short = d < 0
                self.y[p] = 0x0C if short else 0
                self.in_market[p] = u8(-d if short else d)
                self.allowed[p] = 0x0C if short else 0
            self.status_line = 0            # (_blink_surplus ends on the line it started on)
            self.display_seller_wait += 1
            self.done_flag[0] = 1
        # _store_units_then_wait
        if self.computers and g == 1:
            for p in self.computers:
                self.need[p] = u8(self.need[p] + 1)
        for p in range(3, -1, -1):
            have = players[p].goods[good]
            self.units[p] = have
            if g < 2:
                d = have - self.need[p]
                if d < 0:
                    self.short_count[p] += 1
                self.short_amount[p] = u8(abs(d))

    def _declare_at_once(self) -> Iterator:
        """GoodsAuction._declare without its frames (only computers declare, and
        they decide before the clock starts)."""
        g = self.good
        self.phase = "declare"
        self._draw_board(A.DECLARE_SCREEN_BUILD_FRAMES)
        if not any(self._goods(p) for p in range(4)) and not self._store_stock:
            self.cleanup = 1
            self._finish()
            yield from A._forever()
        for p in range(3, -1, -1):
            have = self._goods(p)
            sells = bool(have) and (g >= 2 or have > self.need[p])
            self.seller[p] = sells
            self.role[p] = int(sells)
            self.y[p] = SELLER_START_Y if sells else BUYER_START_Y
        self._set_money_reserve()
        self._set_spendable()
        self._plan_trades()
        self._strategies_plan()
        for p in range(3, -1, -1):
            self.seller[p] = bool(self.role[p])
        self._note("plan", wants=list(self.wants), roles=list(self.role))
        declaring = self._declaring_seats()
        if declaring:
            # (mods) the strategies that declare on the clock: asked on each of
            # its frames, as the core asks them (nothing else happens meanwhile)
            for left in range(A.declare_frames(self.colony) - 1, -1, -1):
                self._strategies_declare(declaring, left)
        self.allowed = [STILL] * 4
        self.board_frame = 0
        self.lines_ack = 0

    # ------------------------------------------------------------ the trading, without generators
    def _trade_flat(self, me) -> None:
        """GoodsAuction._trade as a plain method: the auctioneer runs the frames
        itself (``_next_frame``, ``_sleep``, the waits), the board's and the
        clock's steps called directly, instead of yielding to the job loop each
        frame. The same statements in the same order on the same frames."""
        c = self.colony
        g = self.good
        self.ready = [1] * 4
        self.store_empty = 0
        if not self._store_stock:
            self.store_empty = 1
            if not any(self.seller) or not any(self.seller[p] and self._goods(p) for p in range(4)):
                self._drew = True
                self._sleep(0x3C)
                self._cleanup_flat()
                return
        self._next_frame()
        self.store_side = 0
        self.collusion_on = self.collusion_started = self.collusion_count = self.collusion_timer = 0
        self.marker_shown = 0
        for p in range(4):
            self.out[p] = 0
            self.collusion_wait[p] = 0
            self.done_flag[p] = 0
            self.units[p] = 0
            self.in_market[p] = 0
            self.broke[p] = self.held_out[p] = self.stubborn[p] = 0
        self.board_ack = 0xFF
        self.trade_log = []
        self.trade_seller = 0xFF
        self.best_trader = 0xFF
        self.lines_ack = 0xFF
        self.trade_hold = 0xFF
        self.signal_delay = 0
        self.clock_wait = 0
        self.phase = "trade"
        self.time_left = 0x46
        self.patience = 0xFA
        self.move_limit = A.MOVE_LIMIT_Y
        self.bottom_y = STORE_BID_Y
        self.board_frame = 0
        self.trade_kind = 0
        self.units_traded = 0
        self.units_this_trade = 0
        self.trade_price_sum = 0
        self.price_step = A.PRICE_STEP_TABLE[g]
        self._drew = True
        self._set_price_range()
        self.price_line_top = STORE_ASK_Y
        for p in range(3, -1, -1):
            if self.seller[p]:
                self.floor_y[p] = STORE_BID_Y
                have = self._goods(p)
                if not have or (self.level == 0 and g < 2 and have <= self.need[p]):
                    self.out[p] = 1
        if self.computers:
            n = sum(self.seller)
            self.market_kind = 0xFF if n == 0 else (0 if n == 4 else 1)
            if self.market_kind & 0x80 and self.level == 2:
                self._buy_out_store()
            self._tally_supply_and_demand()
        for p in range(3, -1, -1):
            if not self.seller[p]:
                self.y[p] = self.floor_y[p] = BUYER_START_Y
        for p in range(3, -1, -1):
            if self.seller[p]:
                self.y[p] = self.top_y[p] = SELLER_START_Y
        self.buyer = self.asker = -1
        self.bid_line = STORE_BID_Y
        self.ask_line = STORE_ASK_Y
        self.clock_period = 0x0C
        self.clock_paused = 1
        self.clock_job = self.jobs.start("clock", self._clock)
        self.timer_shown = [0] * 12
        self._timer_last = 0
        self._sleep(2)
        self.cleanup = 1
        self._sleep(0x3C)
        self._drew = True
        self.clock_paused = 0
        self.board_job = self.jobs.start("board", self._board)
        for job in self.trader_jobs:
            job.arg_a = 1
        self.ai_first = 1
        self._note("start", wants=list(self.wants), chance=list(self.chance), seller=list(self.seller),
                   out=list(self.out))
        skip_limits = False
        while True:
            if not skip_limits:
                self._set_buyer_limits()
                self._set_allowed_moves()
            skip_limits = False
            if self.computers:
                if self.ai_first:
                    self.ai_first = 0
                    for p in self.computers:
                        self.move[p] = STILL
                else:
                    self._computer_moves()
            self.board_ack = 0
            self._wait_flat(WAIT_BOARD)
            if self.collusion_on:
                raise RuntimeError("collusion in a computer-only auction")
            self._no_frames(self._raise_price_scale())
            self._find_best_bid_and_ask()
            self.lines_ack = 0
            self._wait_flat(WAIT_LINES)
            self._drew = True                   # (the traders' prices)
            if self._try_trade_flat():
                self._trading_flat(me)
                self._after_trade_flat()
            if self.time_left & 0x80:
                break
            if self.store_empty and self.level and self.buyer >= 0 and self.y[self.buyer] == STORE_ASK_Y:
                self.best_trader = self.buyer
                self._set_allowed_moves_money()
                skip_limits = True
        if self.units_traded and g < 2:
            A.set_store_price(c, g, A.u16(self.trade_price_sum // self.units_traded))
        self._note("end", price=A.store_price(c, g))
        self._reset_allowed()
        self._wait_flat(WAIT_ACK)
        self._drew = True
        self._sleep(0x32)
        self._sleep(0x32)
        self.jobs.stop(self.clock_job)
        self.jobs.stop(self.board_job)
        self._cleanup_flat()

    def _cleanup_flat(self) -> None:
        self.cleanup = 1
        self._sleep(2)
        self._finish()

    @staticmethod
    def _no_frames(gen) -> None:
        for _ in gen:
            raise RuntimeError("a step that takes no frames took one")

    def _try_trade_flat(self) -> int:
        """GoodsAuction._try_trade."""
        if self.buyer >= 0 and self.asker >= 0:
            if self.best_bid >= self.best_ask:
                b, a = self.buyer, self.asker
                self.y[b] = self.y[a]
                self.price[b] = self.price[a]
                self.lines_ack = 0
                self._wait_flat(WAIT_IDLE)
                if self._money(b) < self.price[a]:
                    return 0
                for p in range(3, -1, -1):
                    if self.out[p]:
                        continue
                    if not self.seller[p]:
                        if self.y[a] >= self.y[p]:
                            self.y[p] = self.y[a]
                            self.price[p] = self.price[a]
                    elif self.y[a] < self.y[p]:
                        self.y[p] = self.y[a]
                        self.price[p] = self.price[a]
                self._reset_allowed()
                self._wait_flat(WAIT_BOARD)
                self._drew = True
                self.trade_kind = 1
                return self._trade_start()
        if not self.store_empty and self.best_bid >= self.store_ask:
            self.trade_kind = 0xFF
            return self._trade_start()
        if self.store_side & 0x80:
            return 0
        if self.store_bid >= self.best_ask:
            self.trade_kind = 0x80
            return self._trade_start()
        return 0

    def _trading_flat(self, me) -> None:
        """GoodsAuction._trading."""
        self._reset_allowed()
        self._wait_flat(WAIT_BOARD)
        self.units_this_trade = 0
        lo = hi = 0
        if self.trade_kind != 0x80:
            self.allowed[self.buyer] = A.DOWN
            lo = self.y[self.buyer]
        if self.trade_kind != 0xFF:
            self.allowed[self.asker] = A.UP
            hi = self.y[self.asker]
        self.trade_level = lo | hi
        self._note("trade", kind=self.trade_kind, buyer=self.buyer, seller=self.asker,
                   bid=self.best_bid, ask=self.best_ask, frame=self.frames)
        self.trade_hold = 0
        self.seller_wait = 0
        self.buyer_wait = 0
        self._drew = True
        while True:
            if self.board_frame & 0x80:
                self._set_allowed_moves_trading()
                self._computer_moves()
                self.board_ack = 0
                self._wait_flat(WAIT_BOARD)
                self._mark_in_market()
                for p in range(3, -1, -1):
                    if not self.out[p] and self.in_market[p]:
                        self._update_price(p)
                self._drew = True
            if self.trade_kind != 0x80:
                if self.seller_wait == A.DOWN:
                    self.y[self.buyer] = u8(self.y[self.buyer] + 2)
                    self._update_price(self.buyer)
                    self._trade_wait_flat()
                    return
            if self.trade_kind != 0xFF:
                if self.buyer_wait == A.UP:
                    self.y[self.asker] = u8(self.y[self.asker] - 2)
                    self._update_price(self.asker)
                    self._trade_wait_flat()
                    return
            self.trade_tick = u8(self.trade_tick - 1)
            if self.trade_tick:
                continue
            self._transfer_unit()
            self._next_frame()
            self._transfer_money()
            self._sleep(0x2D)
            if self.trade_log:
                self._stop_messages_flat(me)
                return
            self.trade_tick = max(self.trade_speed, 2)
            self.second_ticks = u8(self.second_ticks - 1)
            if self.second_ticks == 0 and self.trade_speed:
                self.trade_speed -= 2
            self._wait_flat(WAIT_IDLE)

    def _trade_wait_flat(self) -> None:
        self._reset_allowed()
        self._wait_flat(WAIT_ACK)
        self.trade_hold = 0x18
        self._show_all_traders()
        self.trade_log = []

    def _stop_messages_flat(self, me) -> None:
        """GoodsAuction._stop_messages."""
        self._reset_allowed()
        self._wait_flat(WAIT_ACK)
        for code in reversed(self.trade_log):
            self.trade_hold = 0x14
            if code == A.STOP_STORE_DRY:
                self._show_all_traders()
            elif code == A.STOP_BUYER_BROKE:
                b = self.buyer
                if b >= self.humans and not self.broke_as_human[b]:
                    self.wants[b] = 0
                    self.broke[b] = 1
                self._show_all_traders()
            elif code == A.STOP_SELLER_CRITICAL:
                if self._out_at_critical_level(self.asker):
                    self.out[self.asker] = 1
            else:
                self._show_all_traders()
            self._drew = True
            self._reset_allowed()
            self._wait_flat(WAIT_ACK)
            self.trade_hold = 0x18
            self._show_all_traders()
        b = self.buyer
        if not (b >= 0 and self.broke[b]):
            self._wait_flat(WAIT_IDLE)
            me.timer = 0x78
            self._wait_flat(WAIT_TIMER)
            self._drew = True
        for code in reversed(self.trade_log):
            if code == A.STOP_STORE_DRY:
                continue
            if code == A.STOP_BUYER_BROKE:
                b = self.buyer
                if b >= self.humans and not self.broke_as_human[b]:
                    continue
                self.y[b] = self.floor_y[b]
                self._update_price(b)
            else:
                a = self.asker
                self.y[a] = self.top_y[a]
                self._update_price(a)
        self.trade_log = []

    def _after_trade_flat(self) -> None:
        """GoodsAuction._after_trade."""
        self.trade_kind = 0
        self.board_ack = 1
        self._wait_flat(WAIT_IDLE)
        self._set_spendable()
        self._set_buyer_limits()
        if self.computers and self.good < 2:
            self._set_eagerness(3)
            a = self.asker
            if a >= 0 and a >= self.humans and self.wants[a] and not self.stubborn[a]:
                self.best_bid >>= 1
                m = 0x41 - self.best_bid
                if m >= 0:
                    r = self._below(0x64)
                    self._note("stubborn_roll", player=a, roll=r)
                    if r < u8(m):
                        self.stubborn[a] += 1
        if not self.collusion_on:
            self._humans_to_start()

    # ------------------------------------------------------------ the waiting frames, fused
    def _skip_frames(self) -> int:
        """_Fast._skip_frames for the trading (the board and the clock running,
        the board first): the frames on which the auctioneer only waits, the
        board's and the clock's steps written out in one loop on local
        variables (the same statements as _board_step, _board_countdown and
        _clock_step); what is more than counting (the price lines, moving
        the traders, blinking, the timer drawn, the first countdown with its
        settings) is the methods themselves."""
        if self._acting():
            return 0
        n = self._fused(False)
        return _Fast._skip_frames(self) if n < 0 else n

    def _next_frame(self) -> None:
        if self._fused(True) < 0:
            self._rest_of_frame()
            self.frames += 1
            self._skip_frames()
        self._drew = False
        me = self._me
        if me.timer:
            me.timer -= 1
        me.sleeping = False

    def _fused(self, partial: bool) -> int:
        """The frames up to the auctioneer's next (see _skip_frames); ``partial``:
        starting with the rest of the frame it has acted on. -1: not now (the
        board and the clock are not both running, the board first)."""
        places = self.jobs.places
        board_job = self.board_job
        if board_job is None or places[1] is not board_job or places[2] is not self.clock_job or self.clock_paused:
            return -1
        me = self._me
        kind = self._wait_kind
        sleeping = me.sleeping
        timer = me.timer
        trade_kind = self.trade_kind
        trade_hold = self.trade_hold
        bf, cw, sd = self.board_frame, self.clock_wait, self.signal_delay
        tl = self.time_left
        busy, lines_left, lines_ack, ack = self.board_busy, self._lines_left, self.lines_ack, self.board_ack
        inner = self._clock_inner
        counted = False
        n = 0
        drew = self._drew if partial else False
        while True:
            if partial:
                partial = False
            elif timer:
                timer -= 1
            # ---- the board
            countdown = True
            if busy:
                lines_left -= 1
                if lines_left:
                    countdown = False
                else:
                    busy = 0
                    lines_ack = (lines_ack + 1) & 0xFF
            elif lines_ack == 0:
                if drew:
                    countdown = False
                    k = -1
                else:
                    k = self._place_lines()
                if k < 0:
                    pass
                elif k:
                    busy = 1
                    lines_left = k
                    countdown = False
                else:
                    lines_ack = 1
            elif trade_hold == 0 and sd == 0:
                sd = 0x15
                self._blink_trading()
                self.board_frame, self.clock_wait, self.signal_delay = bf, cw, sd
                self._board_countdown()
                bf, cw, sd = self.board_frame, self.clock_wait, self.signal_delay
                counted = True
                countdown = False
            elif not ack and bf & 0x80:
                bf = (bf + 8) & 0xFF
                self._apply_moves()
                ack = 1
            if countdown and not (trade_kind == 0 and cw == 0 and (tl & 0x80 or tl == 0)):
                if counted:
                    bf = (bf - 1) & 0xFF
                    if sd:
                        sd -= 1
                    if cw:
                        cw -= 1
                else:
                    self.board_frame, self.clock_wait, self.signal_delay = bf, cw, sd
                    self._board_countdown()
                    bf, cw, sd = self.board_frame, self.clock_wait, self.signal_delay
                    counted = True
            # ---- the clock
            if inner:
                inner = False
            if not trade_kind and not cw:
                cw = self.clock_period
                if not tl & 0x80:
                    self.time_left = tl
                    self._draw_timer()
                    tl = (tl - 1) & 0xFF
                    inner = True
            n += 1
            drew = False
            # ---- does the auctioneer act on the next frame?
            if sleeping:
                acting = timer < 2
            elif kind == WAIT_BOARD:
                acting = not busy and ack
            elif kind == WAIT_LINES:
                acting = not busy and lines_ack
            elif kind == WAIT_IDLE:
                acting = not busy
            elif kind == WAIT_ACK:
                acting = ack
            elif kind == WAIT_TIMER:
                acting = not busy and timer < 2
            else:
                acting = True
            if acting:
                break
            # ---- frames from here on on which only counters count (see _plain_frames), at once
            if not counted or busy or not lines_ack:
                continue
            k = 1 << 30
            if sleeping or kind == WAIT_TIMER:
                k = timer - 1
            if trade_hold == 0 and sd < k:
                k = sd                          # it blinks when the delay is out
            if not ack:
                if bf & 0x80:
                    continue
                if bf + 1 < k:
                    k = bf + 1                  # it moves the traders
            if not trade_kind:
                period = self.clock_period
                if cw == 0 or period < 1:
                    continue
            if k <= 0:
                continue
            timer = timer - k if timer > k else 0
            bf = (bf - k) & 0xFF
            sd = sd - k if sd > k else 0
            if trade_kind:
                inner = False
                cw = cw - k if cw > k else 0
            elif k < cw:
                inner = False
                cw -= k
            else:
                # the clock ticks on the frames cw, cw + period, ... (see _ticks)
                ticks = 1 + (k - cw) // period
                last = cw + (ticks - 1) * period
                cw = period - (k - last)
                inner = False
                if not tl & 0x80:
                    down = min(ticks, tl + 1)
                    self.time_left = tl - down + 1
                    self._draw_timer()
                    tl = (tl - down) & 0xFF
                    inner = down == ticks and last == k
            n += k
            if (sleeping or kind == WAIT_TIMER) and timer < 2:
                break                           # (busy is 0 here)
        me.timer = timer
        self.board_frame, self.clock_wait, self.signal_delay = bf, cw, sd
        self.time_left = tl
        self.board_busy, self._lines_left, self.lines_ack, self.board_ack = busy, lines_left, lines_ack, ack
        self._clock_inner = inner
        self._drew = False
        self.frames += n
        return n

    # ------------------------------------------------------------ the board
    def _board_step(self) -> None:
        """One frame of the board (GoodsAuction._board): the price lines when
        asked (busy for the frames the original draws them), the traders moved
        every 8 frames, the countdowns."""
        if self.board_busy:
            self._lines_left -= 1
            if self._lines_left:
                return
            self.board_busy = 0
            self.lines_ack = u8(self.lines_ack + 1)
        elif self.lines_ack == 0:
            if self._drew:
                return
            n = self._place_lines()
            if n:
                self.board_busy = 1
                self._lines_left = n
                return
            self.lines_ack = u8(self.lines_ack + 1)
        else:
            if self.trade_hold == 0 and self.signal_delay == 0:
                self.signal_delay = 0x15
                self._blink_trading()
                self._board_countdown()
                return
            if not self.board_ack and self.board_frame & 0x80:
                self.board_frame = u8(self.board_frame + 8)
                self._apply_moves()
                self.board_ack = 1
        if self.trade_kind == 0 and self.clock_wait == 0 and (self.time_left & 0x80 or self.time_left == 0):
            return
        self._board_countdown()

    def _board_plain_frames(self) -> int:
        """Frames on which GoodsAuction._board only counts down (see _plain_frames)."""
        if not self.board_counted:
            return 0
        k = 1 << 30
        if self.trade_hold == 0:
            k = self.signal_delay           # it blinks when the delay is out
        if not self.board_ack:
            if self.board_frame & 0x80:
                return 0
            k = min(k, self.board_frame + 1)
        if not self.trade_kind and self.clock_wait == 0:
            return 0
        return k

    def _place_lines(self) -> int:
        """GoodsAuction._draw_lines at once: the traders it puts level and where
        the two price lines go. Returns the frames the original takes to draw
        them (each line drawn is a frame)."""
        y = self.y
        b, a = self.buyer, self.asker
        if b >= 0 and a >= 0:
            if y[b] < y[a]:
                y[b] = y[a]
        elif b < 0 and a >= 0:
            if y[a] > STORE_BID_Y:
                y[a] = STORE_BID_Y
        elif a < 0 and b >= 0:
            if y[b] < SELLER_START_Y:
                y[b] = SELLER_START_Y
        n = 0
        if b >= 0:
            self.bid_line = y[b]
            if a < 0:
                if self._store_stock and not self.collusion_on and y[b] >> 3 == 0x0A:
                    self.ask_line = STORE_ASK_Y
                    return 1
            elif y[b] >> 3 == y[a] >> 3:
                self.ask_line = y[a]
                return 1
            n = 1
        if a >= 0:
            self.ask_line = y[a]
            if b < 0 and not self.store_side & 0x80 and y[a] >> 3 == 0x13:
                self.bid_line = STORE_BID_Y
                return n + 1
            n += 1
        if b < 0:
            if not self.store_side & 0x80:
                self.bid_line = STORE_BID_Y
                n += 1
        elif a >= 0:
            return n
        if a < 0 and not self.collusion_on and self._store_stock:
            self.ask_line = STORE_ASK_Y
            n += 1
        return n

    def _board_countdown(self) -> None:
        """GoodsAuction._board_countdown with the clock speed looked up once and
        the collusion check skipped while it cannot change anything (nobody can
        press a button: every collusion_wait is 1 and nobody is flagged)."""
        self.board_counted = True
        self.board_frame = (self.board_frame - 1) & 0xFF
        if self.signal_delay:
            self.signal_delay -= 1
        if self.clock_wait:
            self.clock_wait -= 1
        move, allowed = self.move, self.allowed
        b, a = self.buyer, self.asker
        if b >= 0 and (move[b] | allowed[b]) != STILL:
            self.seller_wait = move[b] | allowed[b]
        if a >= 0 and (move[a] | allowed[a]) != STILL:
            self.buyer_wait = move[a] | allowed[a]
        in_market = self.in_market
        a_all = STILL
        for p in (3, 2, 1, 0):
            if in_market[p]:
                a_all &= move[p]
        self.clock_period = self._period >> 2 if (a_all | 0x0C) == STILL else self._period
        if (not self.collusion_on and self.level == 2
                and (self.collusion_wait != _ONES or self.done_flag != _ZEROS)):
            self._check_collusion()
        if self.trade_kind:
            if a >= 0:
                if (move[a] | 0x0C) != A.DOWN:
                    self.second_ticks = 5
            elif (move[b] | 0x0C) != A.UP:
                self.second_ticks = 5


# ==================================================================== land
class FastLandAuction(_Fast, LandAuction):
    """LandAuction for computer-only games (see the module docstring)."""

    def __init__(self, colony, plot, seller=None, values=None, *, trace=None):
        super().__init__(colony, plot, seller, values, trace=trace)
        self._fast_init()

    def _land_figure(self, job, p) -> Iterator:
        return
        yield

    def _placeholder(self) -> Iterator:
        return
        yield

    def _wait_board_land(self) -> Iterator:
        self.message_done = 0
        return self._waiting(WAIT_BOARD, lambda: not self.board_busy and self.board_ack)

    def _wait_lines_land(self) -> Iterator:
        self.message_done = 0
        return self._waiting(WAIT_LINES, lambda: not self.board_busy and self.lines_ack)

    def _wait_ack_land(self) -> Iterator:
        self.message_done = 0
        return self._waiting(WAIT_ACK, lambda: self.board_ack)

    def _land_board(self, job) -> Iterator:
        while True:
            self._board_step()
            yield

    def _board_step(self) -> None:
        """One frame of LandAuction._land_board."""
        if self.board_busy:
            self._lines_left -= 1
            if self._lines_left:
                return
            self.board_busy = 0
            self.lines_ack = u8(self.lines_ack + 1)
        else:
            if self.message_done:
                return
            if self.lines_ack == 0:
                self.board_busy = 1
                self._lines_left = 2
                return
        blink = True
        if not self.board_ack:
            if self.board_frame & 0x80:
                self.board_frame = u8(self.board_frame + 8)
                self._apply_moves()
                self.board_ack = 1
            else:
                blink = False
        if blink and self.buyer >= 0 and self.trade_hold == 0 and self.signal_delay == 0:
            self.signal_delay = 0x0A
            j = self.trader_jobs[self.buyer]
            j.arg_b = 0 if j.arg_b else 1
        if self.buyer_wait == 0 and self.clock_wait == 0 and self.time_left == 0:
            self.buyer_wait += 1
        self.board_counted = True
        self.board_frame = u8(self.board_frame - 1)
        if self.signal_delay:
            self.signal_delay -= 1
        if self.clock_wait:
            self.clock_wait -= 1
        a_all = STILL
        in_market, move = self.in_market, self.move
        for p in (3, 2, 1, 0):
            if in_market[p]:
                a_all &= move[p]
        t = self._period
        if (a_all | 0x0C) == STILL and self.trade_seller & 0x80:
            t >>= 2
        self.clock_period = t
        self.sound_count = u8(self.sound_count - 1)

    def _board_plain_frames(self) -> int:
        """Frames on which LandAuction._land_board only counts down (see _plain_frames)."""
        if not self.board_counted or self.message_done:
            return 0
        k = 1 << 30
        if not self.board_ack:
            if self.board_frame & 0x80:
                return 0
            k = self.board_frame + 1
        elif self.buyer >= 0 and self.trade_hold == 0:
            k = self.signal_delay           # the leader blinks when the delay is out
        if self.buyer_wait == 0 and self.time_left == 0:
            k = min(k, self.clock_wait)
        return k

    def _count_down_more(self, k: int) -> None:
        self.sound_count = (self.sound_count - k) & 0xFF
