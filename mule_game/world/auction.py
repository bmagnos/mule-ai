"""Auctions: the goods auctions after production and the land auctions.

This module holds the rules and the computer traders, with no graphics. A
scene (scenes/auction.py) steps an auction once per frame with the players'
buttons and draws what the auction asks for (``auction.events``) and where the
traders stand (``auction.traders``).

How a goods auction goes, as in the original:

1. **Status.** Bars show each player's previous amount, then (food and
   energy) what was used and what spoiled, (smithore and crystite) what
   spoiled above 50 units, then the production. For food and energy the
   amount needed for the next round is marked and the players with a surplus
   or a shortage blink.
2. **Declaring.** Players push up to sell or down to buy while a clock runs
   out. Everybody starts as a seller if they have more than they need.
3. **Trading.** Sellers stand at the top, buyers at the bottom. Moving up asks
   (or bids) more, moving down less. The store buys at its price line at the
   bottom and sells at its line at the top (while it has stock). When the
   highest bidder reaches the lowest asker they trade one unit at a time
   until one of them backs off, runs out, or can't pay. The clock runs while
   nobody trades, faster when nobody moves.

Positions are the original's screen heights (pixels): higher on the screen is
a higher price. Two pixels are one price step (1 dollar, or 4 for crystite and
land). Money is the original's 16-bit value; the few places where the original
works in 8 bits are kept, because they decide what the computer traders do.

The original runs several jobs side by side every frame: the auctioneer
(``_auctioneer``), the board that moves the traders every 8 frames and draws
the price lines (``_board``), the auction clock, the trader figures and the
status bars. They run in a fixed order each frame, and the auctioneer waits
for the board at the same points as in the original, so every trade happens
on the same frame as in the original for the same input.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator

from .model import MAX_PLAYERS, ORIGINAL_PLAYERS, Colony, Difficulty, Good, Plot
from .. import config, modding

# ---------------------------------------------------------------- screen heights
SELLER_START_Y = 0x52       # sellers wait at the top
BUYER_START_Y = 0xAE        # buyers wait at the bottom
OFF_BOARD_Y = 0xB9          # before the auction, everyone stands below the board
STORE_ASK_Y = 0x54          # the store's selling price (top line)
STORE_BID_Y = 0x9A          # the store's buying price (bottom line)
MOVE_LIMIT_Y = 0xAF         # nobody moves down to here
LAND_START_Y = 0xA8         # land auction: bidders start here
LAND_SELLER_Y = 0x4C        # land auction: a player selling a plot stands here

# The move a trader is making this frame (the original keeps it in the low two bits:
# 1 = down, 2 = up, 3 = both buttons, $F = none). A trader's "allowed" mask is or-ed
# in: its bit set forbids that direction ($0F forbids both).
STILL = 0x0F
DOWN = 0x0D
UP = 0x0E
FREE = 0x0C

_RULES = config.rules()["auction"]                     # the original's numbers (config/rules.toml)
PRICE_STEP_TABLE = tuple(_RULES["price_steps"])        # 5:B4B1: 1 1 1 4 1 4 4, per good, then land (5) and assay (6)
LAND_DEFAULT_PRICE = _RULES["land_price"]              # 5:B4AD: $160 first price
LAND_DEFAULT_BASE = _RULES["land_price_base"]          # 5:B4AE: $112 scale bottom
AI_SELL_LEVEL = tuple(_RULES["ai_sell_level"])         # 5:85D4 $32 $64: smithore, crystite: sell when the store pays this
AI_PRICE_LEVEL = tuple(_RULES["ai_price_level"])       # 5:85D6 $2E $56: ... buy only below this
AUCTION_TIME_TABLE = tuple(_RULES["time"][d] for d in ("beginner", "standard", "tournament"))   # 6:8759 $26 $17 $13: frames per clock tick, by difficulty
TIMER_BAR_TILES = (0x00, 0x63, 0x62, 0x61, 0x60, 0x5F, 0x5E, 0x5D, 0x5C)   # by pixels filled, 0..8
# Each player's column on the board, status bar and numbers: the original's four
# (0x40 0x70 0xA0 0xD0; 8 0x0E 0x14 0x1A; 6 0x0C 0x12 0x18), then a mod's players
# 5-8 further right on a wider board, the same distance apart.
TRADER_X = tuple(0x40 + 0x30 * p for p in range(MAX_PLAYERS))
STATUS_BAR_COL = tuple(0x08 + 6 * p for p in range(MAX_PLAYERS))
PLAYER_TEXT_COL = tuple(0x06 + 6 * p for p in range(MAX_PLAYERS))

# Sounds the auction plays (recordings: the original stands still while one plays).
SOUND_GO = "goods_auction_start"
SOUND_UNITS_TRADED = "auction_units_traded"
SOUND_LAND_GO = "land_auction_start"
SOUND_SOLD = "plot_sold"
SOUND_NO_SALE = "plot_not_sold"

# Why trading stopped (the original's log codes, kept for the messages).
STOP_STORE_DRY = 0xFF
STOP_SELLER_DRY = 1
STOP_SELLER_CRITICAL = 2
STOP_BUYER_BROKE = 0x80

# Status screen lines.
LINE_PREVIOUS, LINE_USAGE, LINE_SPOILAGE, LINE_PRODUCTION, LINE_DONE = 0, 1, 2, 3, 4


def u8(v: int) -> int:
    return v & 0xFF


def u16(v: int) -> int:
    return v & 0xFFFF


# Frames the original takes to build the auction screen (its frame counter
# stands still): for the status bars, and again for declaring.
STATUS_SCREEN_BUILD_FRAMES = 15
DECLARE_SCREEN_BUILD_FRAMES = 16
# Setting up the trading (prices, the computers' plans) runs the original's
# step into the next frame: its counter misses that one.
TRADE_SETUP_OVERRUN_FRAMES = 1


# ---------------------------------------------------------------- events for the scene
@dataclass
class Event:
    """One thing for the screen to show, in the order the auction does it.

    kind: "screen" (draw the empty auction board), "text" (col,row,text),
    "number" (col,row,value: 5 places, right-aligned), "number_left"
    (col,row,value: no padding), "blank" (col,row,count), "picture"
    (name,col,row), "palette" (name), "sound" (name), "tile" (col,row,tile),
    "line" (what: erase/low/high/pair, y, y2, order), "bar" (player, height),
    "need_marker" (player, y), "trader_label" (player, seller), "figure_dim"
    (player), "figure_restore" (player), "overrun" (frames the original's
    step runs on into: no step and no tick of its frame counter then).
    """
    kind: str
    args: tuple = ()


@dataclass
class Trader:
    """One player's figure on the board."""
    y: int = OFF_BOARD_Y
    visible: bool = False
    seller: bool = False
    still: bool = True              # standing (not walking)


# ---------------------------------------------------------------- colony helpers
def difficulty_level(colony: Colony) -> int:
    return {Difficulty.BEGINNER: 0, Difficulty.STANDARD: 1, Difficulty.TOURNAMENT: 2}[colony.difficulty]


def human_count(colony: Colony) -> int:
    """Humans play the first player slots; the rest are computer players."""
    n = 0
    for player in colony.players:
        if player.is_computer:
            break
        n += 1
    return n


def auction_time(colony: Colony) -> int:
    """Frames per tick of the auction clock: by difficulty (6:8759); new_game_init
    (6:86CB) doubles it on Beginner only, and end_round (6:8F3A) sets the table value
    again, so only Beginner's first round has the doubled length."""
    t = getattr(colony, "auction_time", None)
    if t:
        return t
    level = difficulty_level(colony)
    t = AUCTION_TIME_TABLE[level]
    return u8(t * 2) if (level == 0 and colony.round <= 1) else t


def declare_frames(colony: Colony) -> int:
    """Frames on which the players' sticks are read while the declaring clock
    runs out (GoodsAuction._declare): its 12 blocks are wiped one every half
    clock tick, and it ends a half tick after the last; the first frame
    after it is drawn is not read."""
    return 13 * (auction_time(colony) >> 1) - 1


def store_price(colony: Colony, good: int) -> int:
    """The store's base price of a good; the auction scales its lines from it."""
    return colony.store.price[Good(good)]


def set_store_price(colony: Colony, good: int, value: int) -> None:
    colony.store.price[Good(good)] = value


def mules_of(colony: Colony, player: int, good: int) -> int:
    return sum(1 for p in colony.players[player].plots if p.outfit is not None and int(p.outfit) == good)


def mule_total(colony: Colony, player: int) -> int:
    return sum(1 for p in colony.players[player].plots if p.outfit is not None)


def production_of(colony: Colony, player: int, good: int) -> int:
    """Units of the good the player's M.U.L.E.s made at the last production."""
    return u8(sum(p.production for p in colony.players[player].plots
                  if p.outfit is not None and int(p.outfit) == good))


def energy_users(colony: Colony, player: int) -> int:
    """M.U.L.E.s that use one unit of energy each: all but the energy M.U.L.E.s."""
    return u8(sum(mules_of(colony, player, g) for g in (3, 2, 0)))


def needs_auction(colony: Colony, good: int) -> bool:
    """Smithore and crystite are auctioned only if someone has or made some, or
    the store has some. Food and energy always are."""
    if good < 2:
        return True
    if colony.store.stock[Good(good)]:
        return True
    return any(colony.players[p].goods[Good(good)] or production_of(colony, p, good)
               for p in range(len(colony.players)))


# ---------------------------------------------------------------- the jobs that run each frame
class _Job:
    __slots__ = ("gen", "timer", "sleeping", "name", "arg_a", "arg_b", "arg_c")

    def __init__(self, name):
        self.name = name
        self.gen = None
        self.timer = 0
        self.sleeping = False
        self.arg_a = self.arg_b = self.arg_c = 0


class _Jobs:
    """The jobs that run side by side, each frame in a fixed order (a new job takes
    the first free place; one started by an earlier job runs in the same frame).
    A job's ``yield`` waits one frame, ``yield n`` sleeps n frames; ``timer``
    counts down every frame, as the original's countdowns do."""
    PLACES = 10                     # the original's (four players)

    def __init__(self, places: int = PLACES):
        self.places: list[_Job | None] = [None] * places

    def start(self, name, make) -> _Job:
        for i, job in enumerate(self.places):
            if job is None:
                new = _Job(name)
                self.places[i] = new
                new.gen = make(new)
                return new
        raise RuntimeError("no free place for a job")

    def stop(self, job: _Job | None) -> None:
        for i, other in enumerate(self.places):
            if other is job and job is not None:
                self.places[i] = None

    def alive(self, job: _Job | None) -> bool:
        return job is not None and job in self.places

    def frame(self) -> None:
        for i in range(len(self.places)):
            job = self.places[i]
            if job is None:
                continue
            if job.timer:
                job.timer -= 1
                if job.timer and job.sleeping:
                    continue
            job.sleeping = False
            try:
                wait = next(job.gen)
            except StopIteration:
                if self.places[i] is job:
                    self.places[i] = None
                continue
            if wait and self.places[i] is job:
                job.timer = u8(wait)
                job.sleeping = True


def _forever() -> Iterator[None]:
    while True:
        yield


# ================================================================ goods auction
class GoodsAuction:
    """One goods auction, from the status bars to "AUCTION IS OVER".

    Create it with the colony and the good, then call ``frame(buttons)`` once
    per frame with each player's held buttons (game bit order, see
    engine.input.Button) until ``done``. It changes the colony as it goes
    (goods, money, store stock and price).
    """

    def __init__(self, colony: Colony, good: int, *, trace=None):
        self.colony = colony
        self.good = int(good)
        self.rng = colony.rng
        self.level = difficulty_level(colony)
        self.humans = human_count(colony)
        # player seats: the original's 4 (a mod may seat up to 8: every list below has one each)
        self.n = max(len(colony.players), ORIGINAL_PLAYERS)
        self.computers = range(self.humans, self.n) if self.humans < self.n else range(0)
        # (mods) computer players with a strategy of their own decide for themselves
        # (mods) the auction runs this many times faster (the original: 1): units change
        # hands and the clock ticks that much sooner, and the traders walk faster - the
        # board steps them every `board_period` frames plus 2 of its own (the original:
        # 8, a step every 10 frames; 2x: 3, every 5; 3x and 4x: 1, every 4)
        self.trade_pace = max(1, int(modding.adjusted("trade_pace", 1, colony, self.good)))
        self.board_period = max(1, (10 + self.trade_pace // 2) // self.trade_pace - 2)
        # (mods) how far below $0 each player's money may go (the original: 0)
        self.credit = [modding.adjusted("credit", 0, colony, colony.players[p]) if p < len(colony.players) else 0
                       for p in range(self.n)]
        self.has_credit = any(self.credit)
        self.strategies = [modding.computer_strategy(colony, colony.players[p])
                           if p in self.computers and p < len(colony.players) else None for p in range(self.n)]
        # (mods) the computers whose strategy presses A/B (button_press) and
        # those with the human's rule when they cannot pay (human_broke_rule)
        self.pressers = [p for p in range(self.n) if modding.overrides(self.strategies[p], "button_press")]
        self.broke_as_human = [modding.strategy_flag(s, "human_broke_rule") for s in self.strategies]
        self.events: list[Event] = []
        self.traders = [Trader() for _ in range(self.n)]
        self.done = False
        self.phase = "status"               # status, declare, trade
        self.status_shown = False           # the status board's lines all shown
        self.frames = 0
        self.trace = trace                  # optional callback(auction, what, data) for tests/comparison
        self._buttons = [0] * self.n
        self._last_read = None              # each human's buttons at the auction's last reading
        # True when the buttons given are already the original's player_input (A/B
        # only on a new press), as in the recorded comparisons: no edge detection then
        self.inputs_are_presses = False
        self._drew = False                  # the auctioneer drew something this frame

        # per player
        self.seller = [False] * self.n           # declared seller (else buyer)
        self.role = [0] * self.n                 # the role before it is final; on the status screen the need bar
        self.y = [OFF_BOARD_Y] * self.n
        self.out = [0] * self.n                  # 1: may not trade (can't afford / nothing to sell)
        self.top_y = [0] * self.n                # a buyer's highest affordable height; a seller's start
        self.floor_y = [0] * self.n              # a buyer's start; the lowest a seller may go
        self.in_market = [0] * self.n            # between the store's lines; on the status screen the surplus
        self.price = [0] * self.n                # what the trader's height is worth
        self.bar_from = [0] * self.n             # status bars: height before and after (4 pixels a unit)
        self.bar_to = [0] * self.n
        self.move = [STILL] * self.n             # the move each trader makes this frame
        self.allowed = [STILL] * self.n          # directions forbidden by position (or'ed into move)
        self.units = [0] * self.n                # units held at the start, +1 per unit traded
        self.need = colony.goods_need       # units needed for the next round (kept on the colony, $6435)
        self.short_amount = [0] * self.n         # how far above or below the need
        self.short_count = [0] * self.n
        self.ready = [1] * self.n                # 0 while a human holds A or B
        self.done_flag = [0] * self.n            # a human pressed to skip the status screen
        self.collusion_wait = [0] * self.n
        # computer traders
        self.reserve = [0] * self.n              # money a computer keeps back
        self.spendable = [0] * self.n            # money it may spend
        self.broke = [0] * self.n                # has run out of spendable money
        self.held_out = [0] * self.n             # (land) has given up bidding
        self.stubborn = [0] * self.n             # holds its price for the rest of the auction
        self.wants = [0] * self.n                # units it still wants to trade
        self.chance = [0] * self.n               # out of `patience`: how eager it is to step

        # the market
        self.price_step = 1
        self.base_price = 0                 # price at the store's buying line
        self.store_bid = 0                  # the store buys at this (bottom line)
        self.store_ask = 0                  # the store sells at this (top line)
        self.store_empty = 0
        self.store_side = 0                 # $FF: the store has stopped buying
        self.best_bid = 0
        self.best_ask = 0
        self.buyer = -1                     # highest bidder (-1: the store)
        self.asker = -1                     # lowest asker (-1: the store)
        self.trade_kind = 0                 # 0 none, 1 player to player, $FF store sells, $80 store buys
        self.market_kind = 1                # <0 only buyers, 0 only sellers, >0 both
        self.patience = 0xFA
        self.total_short = 0
        self.store_stock_ai = 0
        self.scarce = 0                     # the computers think the good is scarce
        self.first_step = 0
        self.price_line_top = STORE_ASK_Y
        self.bottom_y = STORE_BID_Y
        self.move_limit = MOVE_LIMIT_Y
        self.hold_count = 0
        self.side_balance = 0
        self.best_trader = 0xFF             # (Standard) the buyer at the top when the store is empty
        self.marker_shown = 0
        self.saved_out = [0] * self.n
        self.saved_store_side = 0
        self.saved_store_empty = 0
        self.saved_time = 0
        self.collusion_on = 0
        self.collusion_started = 0
        self.collusion_count = 0
        self.collusion_timer = 0
        self.trade_seller = 0xFF            # land: a player selling the plot
        self.land = False                   # (LandAuction: the land auction's branches)
        # timing
        self.time_left = 0                  # the auction clock: ticks left (signed byte)
        self.clock_period = 0               # frames per tick
        self.clock_wait = 0                 # frames until the next tick
        self.clock_paused = 0
        self.board_frame = 0                # the board moves the traders when this goes negative
        self.board_ack = 0
        self.lines_ack = 0
        self.board_busy = 0
        self.signal_delay = 0
        self.trade_hold = 0
        self.seller_wait = 0
        self.buyer_wait = 0
        self.trade_speed = 0
        self.trade_tick = 0
        self.second_ticks = 0
        self.trade_log: list[int] = []
        self.units_traded = 0
        self.trade_price_sum = 0
        self.units_this_trade = 0
        self.trade_level = 0
        self.bid_line = STORE_BID_Y
        self.ask_line = STORE_ASK_Y
        self.timer_shown = [0] * 12
        self.status_line = 0
        self.display_seller_wait = 0
        self.cleanup = 0
        self.ai_first = 0

        self.jobs = _Jobs(_Jobs.PLACES + 2 * (self.n - ORIGINAL_PLAYERS))   # (a trader and a bar job each)
        self.board_job: _Job | None = None
        self.clock_job: _Job | None = None
        self.trader_jobs: list[_Job] = []
        self.bar_jobs: list[_Job | None] = [None] * self.n
        self.jobs.start("auctioneer", self._auctioneer)

    # ------------------------------------------------------------ outside interface
    def frame(self, buttons) -> None:
        """Advance one frame with each player's held buttons."""
        if self.done:
            return
        self._buttons = list(buttons) + [0] * (self.n - len(buttons))
        if self._last_read is None:
            # (the game last read the pads just before: buttons held then are not new)
            self._last_read = list(self._buttons)
        self._drew = False
        self.jobs.frame()
        self.frames += 1

    def take_events(self) -> list[Event]:
        out, self.events = self.events, []
        return out

    # ------------------------------------------------------------ small helpers
    def _emit(self, kind, *args):
        self.events.append(Event(kind, args))
        self._drew = True

    def _note(self, what, **data):
        if self.trace:
            self.trace(self, what, data)

    def _byte(self) -> int:
        return self.rng.next_byte()

    def _below(self, n: int) -> int:
        return self.rng.below(u8(n))

    def _goods(self, p: int) -> int:
        return self.colony.players[p].goods[Good(self.good)]

    def _set_goods(self, p: int, v: int) -> None:
        self.colony.players[p].goods[Good(self.good)] = u8(v)

    def _money(self, p: int) -> int:
        return self.colony.players[p].money

    def _set_money(self, p: int, v: int) -> None:
        if v > 0xFFFF:                        # (16 bits; a mod on: see events.wrapped_money)
            from .events import wrapped_money
            self.colony.players[p].money = wrapped_money(v)
            return
        self.colony.players[p].money = v if v < 0 and self.has_credit else u16(v)

    def _purse(self, p: int) -> int:
        """What player p may pay: money, plus a mod's credit."""
        return self._money(p) + self.credit[p]

    @property
    def _store_stock(self) -> int:
        return self.colony.store.stock[Good(self.good)]

    @_store_stock.setter
    def _store_stock(self, v: int) -> None:
        self.colony.store.stock[Good(self.good)] = u8(v)

    def _read_inputs(self) -> None:
        """Humans: up/down held on the pad is their move; A or B pressed since the
        auction last read the pad clears `ready` (the original's read_joypad passes
        directions as held but A, B, Select and Start only as new presses)."""
        for p in range(self.humans):
            b = self._buttons[p]
            if self.inputs_are_presses:
                ab = b & 0xC0
            else:
                ab = b & ~self._last_read[p] & 0xC0
                self._last_read[p] = b
            d = (b & 0x0F) >> 2
            self.move[p] = d if d else STILL
            self.ready[p] = 0 if ab else 1

    def _wait_board(self) -> Iterator[None]:
        """Yield until the board has finished drawing and has moved the traders."""
        while True:
            yield
            if self.board_busy:
                continue
            if self.board_ack:
                return

    def _wait_lines(self) -> Iterator[None]:
        while True:
            yield
            if self.board_busy:
                continue
            if self.lines_ack:
                return

    def _wait_idle(self) -> Iterator[None]:
        while True:
            yield
            if not self.board_busy:
                return

    def _wait_ack_plain(self) -> Iterator[None]:
        while True:
            yield
            if self.board_ack:
                return

    # ------------------------------------------------------------ prices and heights
    def _set_price_range(self) -> None:
        """The store's two lines: for food and energy $15 below and $20 above its price;
        smithore and crystite from its price, at least 4 steps, crystite in steps of 4."""
        g = self.good
        self.price_step = PRICE_STEP_TABLE[g]
        price = store_price(self.colony, g)
        if g >= 2:
            low = u8(price)
            if self.price_step != 1:
                low &= 0xFC
            low = max(low, self.price_step * 4)
            self.store_bid = low
        else:
            self.store_bid = u16(price - 15)
        self.base_price = self.store_bid
        self.store_ask = u16(self.store_bid + 35 * self.price_step)

    def _y_to_price(self, y: int) -> int:
        steps = u8(self.bottom_y - y) >> 1
        if self.price_step != 1:
            steps = u8(steps << 2)
        return u16(steps + self.base_price)

    def _price_to_y(self, price: int) -> int:
        d = u16(price - self.base_price)
        if self.price_step != 1:
            d >>= 2
        return u8(self.bottom_y - u8(d << 1))

    def _update_price(self, p: int) -> None:
        self.price[p] = self._y_to_price(self.y[p])

    def _round_to_step(self, money: int) -> int:
        return money & 0xFFFC if self.price_step != 1 else money

    # ------------------------------------------------------------ the computers' money
    def _set_money_reserve(self) -> None:
        """What each computer keeps back: a M.U.L.E. plus $75; before the food auction
        also the energy it will have to buy; before energy, nothing if it has no food."""
        for p in reversed(self.computers):
            reserve = u16(self.colony.store.mule_price + 0x4B)
            if self.good == 0:
                # M.U.L.E.s that will need energy, less what it makes (8-bit, as the original)
                a = mule_total(self.colony, p) - mules_of(self.colony, p, 1)
                borrow = a < 0
                a = u8(a) - production_of(self.colony, p, 1) - (1 if borrow else 0)
                if a >= 0:
                    reserve = u16(reserve + a * u8(store_price(self.colony, 1)))
            elif self.good == 1 and self.colony.players[p].goods[Good.FOOD] == 0:
                reserve = 1
            self.reserve[p] = reserve

    def _set_spendable(self) -> None:
        for p in range(self.n - 1, -1, -1):
            if p < self.humans:
                self.spendable[p] = self._purse(p)
            else:
                s = self._purse(p) - self.reserve[p]
                self.spendable[p] = 1 if s < 0 else s

    def _plan_trades(self) -> None:
        """How many units each computer wants to trade, before declaring."""
        c = self.colony
        if c.round >= c.last_round:
            for p in self.computers:
                self.wants[p] = 0
            return
        if self.good < 2:
            for p in range(self.n - 1, -1, -1):
                a = self.short_amount[p]
                if self.seller[p] and self.level == 2:
                    if not a >= (6 if self.good == 0 else 9):
                        if self.store_bid < 0x51 and self._reserve_as_read(p) < self._money(p):
                            a = self._below(u8(a + 1))
                self.wants[p] = a
            return
        mineral = self.good - 2
        for p in range(self.n - 1, self.humans - 1, -1):
            have = self._goods(p)
            result = None
            if have:
                level = AI_SELL_LEVEL[mineral] + (self.level if mineral == 0 else 0)
                if u8(self.store_bid) >= u8(level):
                    result = have
                else:
                    excess = have - 50 if have >= 51 else 0
                    short = 1000 - self._money(p)
                    if short < 0:
                        want = 0
                    else:
                        q = short // u8(self.store_bid) if u8(self.store_bid) else 0xFFFF
                        want = 0xFF if q >= 0x100 else q
                    if want or excess:
                        result = excess if excess >= want else want
            if result is None:
                result = 0
                if u8(self.store_bid) < AI_PRICE_LEVEL[mineral]:
                    s = self.spendable[p]
                    if s >= 0x44C:
                        q = (s - 0x320) // u8(self.store_bid) if u8(self.store_bid) else 0xFFFF
                        if q:
                            self.role[p] = 0
                            rounds = min(u8(q), 0x19)
                            room = u8(50 - have)
                            result = room if room < rounds else rounds
            self.wants[p] = u8(result)

    def _reserve_as_read(self, p: int) -> int:
        """5:84D8 reads the reserve table (a 16-bit word per player) indexed by the
        player's number instead of twice it, so player p gets the low byte at
        byte p and the high byte at byte p + 1: players 0 and 2 read the reserves
        of players 0 and 1, players 1 and 3 a mix of two neighbours. A human's
        word is not set by the auction (the original holds leftover bytes of the
        computers' planning there; taken as 0 here)."""
        table = []
        for r in self.reserve:
            table += [r & 0xFF, r >> 8 & 0xFF]
        return table[p] | table[p + 1] << 8

    def _strategies_plan(self) -> None:
        """(Mods) a computer with its own strategy may change its plan (role, wants)."""
        for p in self.computers:
            if self.strategies[p] is not None:
                self.strategies[p].plan_goods(self, p)

    def _declaring_seats(self) -> list[int]:
        """(Mods) the computers whose strategy declares on the clock itself
        (``ComputerStrategy.declare_role``)."""
        return [p for p in self.computers if modding.declares_itself(self.strategies[p])]

    def _strategies_declare(self, seats: list[int], left: int) -> None:
        """(Mods) one frame of the declaring clock for the computers whose
        strategy declares itself: as a human's stick, 1 seller, 0 buyer."""
        for p in seats:
            role = self.strategies[p].declare_role(self, p, left)
            if role is None:
                continue
            self.role[p] = 1 if role else 0
            self.seller[p] = bool(role)

    def _strategies_press(self) -> None:
        """(Mods) the computers whose strategy presses A or B (``button_press``),
        read as a human's buttons: ``ready`` 0 when pressed (Tournament goods
        auctions: collusion; a land sale: the seller's private sale)."""
        for p in self.pressers:
            if self.land and p != self.selling_player:
                continue
            self.ready[p] = 0 if self.strategies[p].button_press(self, p) else 1

    def _out_at_critical_level(self, p: int) -> bool:
        """"SELLER AT CRITICAL LEVEL!": is the seller out of this auction? On
        Beginner, and a computer seller always (5:9D9x); a human on Standard
        and Tournament is only sent back up. (Mods) a strategy with
        ``human_critical_level`` gets the human's rule."""
        if self.level == 0:
            return True
        if not (self.computers and p >= self.humans):
            return False
        return not modding.strategy_flag(self.strategies[p], "human_critical_level")

    def _strategy_move(self, p: int) -> bool:
        """(Mods) a computer with its own strategy sets its move itself; False for
        the original computer players (they decide below, as always)."""
        strategy = self.strategies[p]
        if strategy is None:
            return False
        if not self.land and self.broke[p] and not self.seller[p]:
            # A computer buyer who went broke ("strapped for cash", 5:8BB4-8BC1: wants
            # 0, broke flag set) walks back down whatever its strategy, as the
            # original's computer buyer with wants 0 does (allowed DOWN, 8DC1-8DC8).
            # The original relies on that: a broke computer is neither sent back to
            # its start (5:9EF8) nor dropped from the market (5:9A9E), and the store's
            # sale starts without a money check (5:9C72-9C88; only a trade between
            # two players checks it, 5:9C0A-9C22) - a strategy left standing at the
            # store's line kept buying until its money wrapped to about $65,000.
            self.allowed[p] = DOWN
            self.move[p] = (DOWN if self.y[p] != BUYER_START_Y else STILL) | DOWN
            return True
        move = strategy.goods_move(self, p) if not self.land else strategy.land_auction_move(self, p)
        if move is None:
            return False
        self.move[p] = move | self.allowed[p]
        return True

    def _tally_supply_and_demand(self) -> None:
        """Food and energy: what the buyers lack and what the store and sellers can
        spare, then how eager each computer is."""
        if self.good >= 2:
            return
        self.total_short = 0
        self.store_stock_ai = self._store_stock
        for p in range(self.n - 1, -1, -1):
            if not self.seller[p]:
                if self.short_count[p]:
                    self.total_short = u8(self.total_short + self.short_amount[p])
            elif not self.short_count[p]:
                self.store_stock_ai = min(0xFF, self.store_stock_ai + self.short_amount[p])
        self._set_eagerness(3)

    def _set_eagerness(self, first: int) -> None:
        scarce = 0
        if self.store_empty:
            check = bool(self.total_short)
        else:
            check = (self.total_short >> 1) >= self._store_stock
        if check:
            sellers = 0
            ok = True
            for p in range(self.n - 1, self.humans - 1, -1):
                if self.seller[p]:
                    sellers += 1
                    if self.short_amount[p] >= 6:
                        ok = False
                        break
            if ok and sellers:
                scarce = 1
        self.scarce = scarce
        for p in range(first, self.humans - 1, -1):
            goods = self.colony.players[p].goods[Good(self.good)]
            chance = 0xFF
            if not self.seller[p]:
                if goods and self.store_stock_ai:
                    v = u16((self.need[p] * 0x7D) // goods)
                    v = u16(v * self.total_short)
                    q = v // self.store_stock_ai
                    if q < 0x100:
                        chance = q
            else:
                if self.need[p] and self.total_short:
                    v = u16((goods * 0x0F) // self.need[p])
                    v = u16(v * self.store_stock_ai)
                    q = v // self.total_short
                    if q < 0x100:
                        chance = q
            self.chance[p] = chance
            if self.seller[p] and self.scarce:
                self.chance[p] >>= 1

    def _buy_out_store(self) -> None:
        """Tournament, everybody buying: a computer may try to buy all the store has."""
        if self.good >= 2 or self.colony.round == self.colony.last_round:
            return
        stock = self._store_stock
        if stock >= 0x15:
            return
        for p in range(self.n - 1, self.humans - 1, -1):
            if stock > self.wants[p]:
                if u16(self.store_ask * stock) < self.spendable[p]:
                    self.wants[p] = stock

    # ------------------------------------------------------------ positions and colours
    def _set_buyer_limits(self) -> None:
        for p in range(self.n - 1, -1, -1):
            if self.seller[p]:
                continue
            if self.spendable[p] >= self.store_ask and self.price_line_top:
                self.top_y[p] = self.price_line_top
                continue
            r = self._round_to_step(self.spendable[p])
            if r < self.store_bid:
                self.out[p] = 1
                continue
            self.top_y[p] = self._price_to_y(r)

    def _set_allowed_moves(self) -> None:
        for p in range(self.n - 1, -1, -1):
            if self.out[p]:
                self.allowed[p] = STILL
            elif self.y[p] <= self.top_y[p]:
                self.allowed[p] = DOWN
            elif self.y[p] < self.floor_y[p]:
                self.allowed[p] = FREE
            else:
                self.allowed[p] = UP

    def _set_allowed_moves_money(self) -> None:
        for p in range(self.n - 1, -1, -1):
            if self.out[p]:
                self.allowed[p] = STILL
                continue
            if self.seller[p]:
                if self.y[p] <= self.top_y[p]:
                    self.allowed[p] = DOWN
                    continue
            else:
                if self.spendable[p] < u16(self.price[p] + self.price_step):
                    self.allowed[p] = DOWN
                    continue
            self.allowed[p] = FREE if self.y[p] < self.floor_y[p] else UP

    def _set_allowed_moves_trading(self) -> None:
        for p in range(self.n - 1, -1, -1):
            if p in (self.buyer, self.asker):
                continue
            if self.out[p]:
                self.allowed[p] = STILL
                continue
            y = self.y[p]
            if self.seller[p]:
                if y <= SELLER_START_Y:
                    self.allowed[p] = DOWN
                elif y < self.trade_level:
                    self.allowed[p] = FREE
                else:
                    self.allowed[p] = UP
                continue
            if y <= self.trade_level:
                self.allowed[p] = DOWN
            elif self.spendable[p] < u16(self.price[p] + self.price_step):
                self.allowed[p] = DOWN
            elif y < BUYER_START_Y:
                self.allowed[p] = FREE
            else:
                self.allowed[p] = UP

    def _reset_allowed(self) -> None:
        self.allowed = [STILL] * self.n
        self.board_frame = 0xFF
        self.board_ack = 0

    def _mark_in_market(self) -> None:
        for p in range(self.n - 1, -1, -1):
            if not self.seller[p]:
                self.in_market[p] = 0 if self.y[p] >= 0x9B else 1
        for p in range(self.n - 1, -1, -1):
            if self.seller[p]:
                self.in_market[p] = 0 if self.y[p] < STORE_ASK_Y else 1

    def _humans_to_start(self) -> None:
        for p in range(self.n - 1, -1, -1):
            if self.out[p] and (p < self.humans or self.broke_as_human[p]):
                self.y[p] = SELLER_START_Y if self.seller[p] else BUYER_START_Y

    # ------------------------------------------------------------ the computer traders
    def _computer_moves(self) -> None:
        """Each computer trader decides whether to step this frame."""
        if self.collusion_on:
            for p in self.computers:
                if p in self.pressers and self._strategy_move(p):
                    continue            # (mods) a strategy that colludes moves on
                self.move[p] = STILL
            return
        if self.trade_kind == 0:
            if self.patience >= 0x80:
                self.patience -= 2
            else:
                self.patience = self.patience - 3 if self.patience >= 3 else 5
        if self.market_kind & 0x80:
            self._computer_moves_only_buyers()
        elif self.market_kind == 0:
            self._computer_moves_only_sellers()
        else:
            for p in range(self.n - 1, self.humans - 1, -1):
                if self._strategy_move(p):
                    continue
                if self.seller[p]:
                    self.move[p] = self._computer_seller_move(p)
                else:
                    self.move[p] = self._computer_buyer_move(p)

    def _computer_moves_only_buyers(self) -> None:
        """Nobody sells: the buyers who want some go straight up to the store."""
        for p in range(self.n - 1, self.humans - 1, -1):
            if self._strategy_move(p):
                continue
            y = STILL
            if self.good < 2:
                if self.out[p]:
                    self.allowed[p] = DOWN
                if self.wants[p] == 0:
                    if self.y[p] < 0x56:
                        y = DOWN
                elif self.y[p] != STORE_ASK_Y:
                    y = UP
            self.move[p] = y | self.allowed[p]

    def _computer_moves_only_sellers(self) -> None:
        """Nobody buys: the sellers who want to sell go straight down to the store."""
        for p in range(self.n - 1, self.humans - 1, -1):
            if self._strategy_move(p):
                continue
            y = STILL
            if not self.out[p]:
                if self.wants[p]:
                    y = DOWN
                elif self.y[p] >= STORE_BID_Y:
                    y = UP
            self.move[p] = y

    def _computer_buyer_move(self, p: int) -> int:
        allowed_or = lambda y: y | self.allowed[p]
        if self.out[p]:
            self.allowed[p] = DOWN
        if self.good >= 2:
            if self.wants[p]:
                return allowed_or(UP if self.y[p] != STORE_BID_Y else STILL)
            return allowed_or(DOWN if self.y[p] != BUYER_START_Y else STILL)
        if self.store_empty:
            if all(self.out[s] for s in range(self.n) if self.seller[s]):
                return allowed_or(STILL)
        if self.wants[p] == 0:
            return allowed_or(DOWN if self.y[p] != BUYER_START_Y else STILL)
        if self.stubborn[p]:
            return allowed_or(STILL)
        if self.store_side and self.ai_random < 5:
            self.stubborn[p] += 1
            return allowed_or(STILL)
        if self.y[p] >= 0x9B:
            return allowed_or(UP)
        r = self._below(self.patience)
        self._note("buyer_roll", player=p, roll=r)
        return allowed_or(STILL if r >= self.chance[p] else UP)

    def _computer_seller_move(self, p: int) -> int:
        hold = STILL | self.allowed[p]
        c = self.colony
        if not self.out[p] and self.good >= 2:
            return DOWN if self.wants[p] else self._seller_back_up(p)
        if self.out[p]:
            return self._seller_back_up(p)
        if self.wants[p] == 0:
            return self._seller_back_up(p)
        if self.stubborn[p]:
            return hold
        if not self.scarce:
            if self.y[p] < STORE_ASK_Y:
                return DOWN
        elif self.patience >= 0x80:
            if u8(self.time_left) >= 0x10:
                return hold
            v = self._byte()
            if v < 0x80:
                self.patience = 0x32
            return hold
        r = self._below(self.patience)
        self._note("seller_roll", player=p, roll=r)
        return DOWN if r < self.chance[p] else hold

    def _seller_back_up(self, p: int) -> int:
        """A seller with nothing more to sell walks back up to the start; there a
        food or energy seller may decide to sell more if the bids got high."""
        c = self.colony
        while True:
            if self.y[p] != SELLER_START_Y:
                return UP | self.allowed[p]
            if (self.good < 2 and c.round != c.last_round
                    and self.short_amount[p] != self.units[p] and self.best_bid >= 0xC8):
                self.wants[p] = u8(self.short_amount[p] - self.units[p])
                if self.wants[p] == 0:
                    continue
                if self.stubborn[p]:
                    return STILL | self.allowed[p]
                if not self.scarce:
                    return DOWN           # (it stands at the top, above the store's line)
                if self.patience >= 0x80:
                    if u8(self.time_left) >= 0x10:
                        return STILL | self.allowed[p]
                    if self._byte() < 0x80:
                        self.patience = 0x32
                    return STILL | self.allowed[p]
                r = self._below(self.patience)
                return DOWN if r < self.chance[p] else STILL | self.allowed[p]
            self.out[p] = 1
            return STILL | self.allowed[p]

    @property
    def ai_random(self) -> int:
        return getattr(self.colony, "ai_random", 0)

    # ------------------------------------------------------------ the board's moves
    def _apply_moves(self) -> None:
        """Every 8 frames: each trader steps 2 pixels the way it pushes, if allowed."""
        self.hold_count = 0
        self.side_balance = 0
        ts = self.trade_seller
        if ts < 0x80 and (self.move[ts] | self.allowed[ts]) != STILL:
            for p in range(self.n):
                if p != ts:
                    self.allowed[p] = STILL
        bt = self.best_trader
        if bt < 0x80 and (self.move[bt] | self.allowed[bt]) == UP:
            self.hold_count += 1
        for p in range(self.n - 1, -1, -1):
            if self.side_balance:
                continue
            a = self.move[p] | self.allowed[p]
            if self.land and p == ts:
                # land: the selling player moves the whole price scale, not himself
                if a == UP:
                    self.side_balance = 1
                elif a == DOWN:
                    self.side_balance = -1
                continue
            step = None
            if self.hold_count:
                if a == UP:
                    continue
                if not self.seller[p]:
                    step = 2
            if step is None:
                if a == STILL:
                    continue
                d = (a & 3) - 1
                step = {0: 2, 1: -2}.get(d, 0)
            ny = u8(self.y[p] + step)
            if ny >= self.move_limit:
                continue
            if not self.seller[p] and ny < STORE_ASK_Y:
                continue
            self.y[p] = ny

    # ------------------------------------------------------------ the auctioneer (main)
    def _auctioneer(self, me: _Job) -> Iterator:
        c = self.colony
        g = self.good
        if not needs_auction(c, g):
            self._finish()
            return
        self._draw_board(STATUS_SCREEN_BUILD_FRAMES)
        self.cleanup = 0
        self.jobs.start("placeholder", lambda job: self._placeholder())
        for p in range(self.n):
            self.trader_jobs.append(self.jobs.start(f"trader{p}", lambda job, p=p: self._figure(job, p)))
        yield 0x3C
        yield from self._status(me)
        yield from self._declare(me)
        yield from self._trade(me)
        self._finish()

    def _finish(self) -> None:
        if self.good == 3:
            self.colony.store.stock[Good.CRYSTITE] = 0   # the store never keeps crystite
        self.done = True

    def _placeholder(self) -> Iterator:
        while not self.cleanup:
            yield

    def _draw_board(self, build_frames: int) -> None:
        """The auction screen: store crates, store prices, the good, money.
        Building it keeps the original busy for ``build_frames`` frames."""
        self._emit("screen", build_frames)
        self.short_count = [0] * self.n
        for p in range(self.n):
            self.seller[p] = False
            self.allowed[p] = STILL
            self.y[p] = OFF_BOARD_Y
        self._emit("picture", "store_crates", 2, 0x13)
        if self._store_stock:
            self._emit("picture", "store_crates", 2, 9)
        self._set_price_range()
        self._emit("number", 1, 0x14, self.store_bid)
        if self._store_stock:
            self._emit("number", 1, 7, self.store_ask)
        self._emit("picture", "title_status", 0x0C, 2)
        self._emit("number_left", 0x14, 2, self.colony.round)
        self._emit("good", self.good)
        self._emit("picture", "label_units", 2, 0x19)
        self._emit("picture", "label_money", 2, 0x18)
        for p in range(self.n):
            self._emit("number", PLAYER_TEXT_COL[p], 0x18, self._money(p))
        self._emit("palette", "auction")

    # ------------------------------------------------------------ 1. status
    def _start_bars(self) -> None:
        for p in range(self.n - 1, -1, -1):
            self.bar_jobs[p] = self.jobs.start(f"bar{p}", lambda job, p=p: self._bar(job, p))

    def _signal_bars(self) -> None:
        for p in range(self.n):
            if self.bar_jobs[p] is not None:
                self.bar_jobs[p].arg_c = 1

    def _wait_bars(self) -> Iterator[None]:
        while True:
            yield
            if all(self.seller):
                return

    def _status_step(self, me, line) -> Iterator:
        self.status_line = line
        self._emit("blank", 2, 0x1B, 30)
        self._emit("status_text", 10, 0x1B, line)
        yield 0x3C
        self._signal_bars()
        yield from self._wait_bars()
        self._signal_bars()
        yield 0xB4
        self.seller = [False] * self.n

    def _status(self, me: _Job) -> Iterator:
        c = self.colony
        g = self.good
        for p in range(self.n):
            self.bar_from[p] = u16(self._goods(p) * 4)
        self.status_line = LINE_PREVIOUS
        self._emit("blank", 2, 0x1B, 30)
        self._emit("status_text", 8, 0x1B, LINE_PREVIOUS)
        yield
        self._start_bars()
        yield from self._wait_bars()
        self._signal_bars()
        yield 0xB4
        self.seller = [False] * self.n
        if g >= 2:
            spoiled = 0
            for p in range(self.n):
                have = self._goods(p)
                self.bar_from[p] = u16(have * 4)
                if have >= 0x33:
                    self._set_goods(p, 0x32)
                    self.bar_to[p] = 0xC8
                    spoiled += 1
                else:
                    self.bar_to[p] = u16(have * 4)
            self.status_line = LINE_SPOILAGE
            if spoiled:
                self._emit("blank", 2, 0x1B, 30)
                self._emit("status_text", 10, 0x1B, LINE_SPOILAGE)
                yield 0x3C
                self._signal_bars()
                yield
                yield from self._wait_bars()
                self._signal_bars()
                yield 0xB4
                self._signal_bars()
        else:
            for line in (LINE_USAGE, LINE_SPOILAGE):
                self.status_line = line
                for p in range(self.n - 1, -1, -1):
                    have = self._goods(p)
                    if line == LINE_USAGE:
                        used = c.food_need if g == 0 else energy_users(c, p)
                    else:
                        used = have >> (1 if g == 0 else 2)
                    self.bar_from[p] = u16(have * 4)
                    have = max(0, have - used)
                    self._set_goods(p, have)
                    self.bar_to[p] = u16(have * 4)
                yield from self._status_step(me, line)
        # production
        for p in range(self.n - 1, -1, -1):
            have = self._goods(p)
            self.bar_from[p] = u16(have * 4)
            have = min(0xFF, have + production_of(c, p, g))
            self._set_goods(p, have)
            self.bar_to[p] = u16(have * 4)
        yield from self._status_step(me, LINE_PRODUCTION)
        self.status_line = LINE_DONE
        self.status_shown = True            # (only a mod's pace asks: the board is complete)
        if c.round < c.last_round and g < 2:
            if g == 0:
                if (c.round & 3) == 0:
                    c.food_need = u8(c.food_need + 1)
                for p in range(self.n):
                    self.need[p] = c.food_need
                    self.role[p] = u8(self.need[p] * self.n)
            else:
                for p in range(self.n - 1, -1, -1):
                    self.need[p] = u8(energy_users(c, p) + 1)
                    self.role[p] = u8(self.need[p] * self.n)
            shortages = 0
            for p in range(self.n - 1, -1, -1):
                d = self._goods(p) - self.need[p]
                short = d < 0
                if short:
                    shortages += 1
                self.y[p] = 0x0C if short else 0
                self.in_market[p] = u8(-d if short else d)
                self.allowed[p] = 0x0C if short else 0
            self._signal_bars()
            yield
            self.status_line = 0
            self.display_seller_wait += 1
            yield from self._blink_surplus(me)
        yield from self._store_units_then_wait(me)

    def _blink_surplus(self, me: _Job) -> Iterator:
        """SURPLUS and SHORTAGE blink in turn over the players' numbers; a human
        can skip it by pressing a button."""
        self.done_flag[0] = 1           # (the original sets the first player's flag)
        for _ in range(4):
            for _ in range(5):
                count = self._blink_numbers(self.status_line, 0x80)
                if not count:
                    break
                self._emit("picture", "text_shortage" if self.status_line else "text_surplus",
                           8 if self.status_line else 0x0A, 0x1B)
                me.timer = 0x1E
                while True:
                    yield
                    self._read_inputs()
                    if self._humans_skip():
                        self._signal_bars()
                        return
                    if not me.timer:
                        break
                self._blink_numbers(self.status_line, self.status_line)
                self._emit("blank", 2, 0x1B, 30)
                me.timer = 0x1E
                while True:
                    yield
                    self._read_inputs()
                    if self._humans_skip():
                        self._signal_bars()
                        return
                    if not me.timer:
                        break
            self.status_line ^= 0x0C
        self._signal_bars()

    def _blink_numbers(self, group: int, mode: int) -> int:
        count = 0
        for p in range(self.n - 1, -1, -1):
            if self.allowed[p] == group:
                count += 1
                job = self.bar_jobs[p]
                if job is not None:
                    job.arg_b = 1 if mode == self.status_line else 0x81
        return count

    def _humans_skip(self) -> bool:
        if self.humans == 0:
            return False
        for p in range(self.humans - 1, -1, -1):
            if self.ready[p] == 0:
                self.done_flag[p] = 0
        return not any(self.done_flag[p] for p in range(self.humans))

    def _store_units_then_wait(self, me: _Job) -> Iterator:
        self._show_store_units()
        yield
        yield 0x50 if self.level == 0 else 0x28
        if self.computers and self.good == 1:
            for p in self.computers:
                self.need[p] = u8(self.need[p] + 1)
        for p in range(self.n - 1, -1, -1):
            have = self._goods(p)
            self.units[p] = have
            if self.good < 2:
                d = have - self.need[p]
                if d < 0:
                    self.short_count[p] += 1
                self.short_amount[p] = u8(abs(d))
        for p in range(self.n):
            self.jobs.stop(self.bar_jobs[p])
            self.bar_jobs[p] = None

    def _show_store_units(self) -> None:
        self._emit("blank", 2, 0x1B, 30)
        if self.good < 3:
            self._emit("store_units", 6, 0x1B, self._store_stock)

    def _bar(self, job: _Job, p: int) -> Iterator:
        """A status bar: grows or shrinks one pixel a frame, then shows its number."""
        job.arg_c = 0
        height = 0

        def target(v):
            return 0x60 if v >= 0x61 else v

        def animate(to) -> Iterator:
            nonlocal height
            while height != to:
                if to > height:
                    height += 1
                else:
                    height -= 1
                self._emit("bar", p, height)
                yield
            self.seller[p] = True

        yield from animate(target(self.bar_from[p]))
        yield
        while not job.arg_c:
            yield
        self._emit("number", PLAYER_TEXT_COL[p], 0x19, u8(self.bar_from[p] >> 2))
        job.arg_c = 0
        while True:
            yield
            if job.arg_c:
                break
        while True:
            job.arg_c = 0
            yield from animate(target(self.bar_to[p]))
            while True:
                yield
                if job.arg_c:
                    break
            self._emit("number", PLAYER_TEXT_COL[p], 0x19, u8(self.bar_to[p] >> 2))
            job.arg_c = 0
            while True:
                yield
                if job.arg_c:
                    break
            if self.status_line >= 4:
                break
        job.arg_c = 0
        self._emit("need_marker", p, u8(0xA0 - self.role[p]))
        self._emit("number", PLAYER_TEXT_COL[p], 0x17, self.in_market[p])
        job.arg_b = 0
        job.arg_c = 0
        yield
        while not job.arg_c:
            if job.arg_b:
                if job.arg_b & 0x80:
                    self._emit("number", PLAYER_TEXT_COL[p], 0x17, self.in_market[p])
                else:
                    self._emit("blank", PLAYER_TEXT_COL[p], 0x17, 5)
            job.arg_b = 0
            yield 0x1E
            self._emit("number", PLAYER_TEXT_COL[p], 0x17, self.in_market[p])
        yield from _forever()

    # ------------------------------------------------------------ 2. declaring
    def _declare(self, me: _Job) -> Iterator:
        c = self.colony
        g = self.good
        self.phase = "declare"
        self._draw_board(DECLARE_SCREEN_BUILD_FRAMES)
        if not any(self._goods(p) for p in range(self.n)) and not self._store_stock:
            self._emit("message", 10, 0x0B, "NO COMMODITY^  NO AUCTION")
            yield 0x3C
            self.cleanup = 1
            for job in self.trader_jobs:
                self.jobs.stop(job)
            yield 2
            self._finish()
            yield from _forever()
        for p in range(self.n - 1, -1, -1):
            have = self._goods(p)
            sells = bool(have) and (g >= 2 or have > self.need[p])
            self.seller[p] = sells
            self.role[p] = int(sells)
            self.y[p] = SELLER_START_Y if sells else BUYER_START_Y
        for p in range(self.n):
            self._emit("number", PLAYER_TEXT_COL[p], 0x19, self.units[p])
        for p in range(self.n):
            self._emit("number", PLAYER_TEXT_COL[p], 0x18, self._money(p))
        self._show_store_units()
        if self.computers:
            self._set_money_reserve()
        self._set_spendable()
        if self.computers:
            self._plan_trades()
            self._strategies_plan()
            for p in range(self.n - 1, self.humans - 1, -1):
                self.seller[p] = bool(self.role[p])
        self._note("plan", wants=list(self.wants), roles=list(self.role))
        self._emit("message", 6, 0x0C, "PUSH STICK TO DECLARE^      AS BUYER OR SELLER")
        self.allowed = [STILL] * self.n
        self.board_frame = 0
        self.lines_ack = 0
        clock = self.jobs.start("declare_clock", self._declare_clock)
        while True:
            yield
            if clock.arg_b:
                break
        for job in self.trader_jobs:
            job.arg_a = 1
        declaring = self._declaring_seats()
        left = declare_frames(c)
        while True:
            yield
            if not self.jobs.alive(clock):
                break
            for p in range(self.humans):
                b = self._buttons[p]
                if b & 0x08:
                    self.role[p] = 1
                    self.seller[p] = True
                elif b & 0x04:
                    self.role[p] = 0
                    self.seller[p] = False
            left -= 1
            if declaring:
                self._strategies_declare(declaring, max(0, left))
        yield 2
        self._emit("blank", 6, 0x0C, 30)
        yield
        self._emit("blank", 6, 0x0D, 30)
        yield
        self._emit("blank", 2, 0x1B, 30)
        yield
        self._emit("blank", 6, 0x19, 24 + 6 * max(0, self.n - 4))     # (a lane more for each of a mod's players 5-8)
        yield

    def _declare_clock(self, job: _Job) -> Iterator:
        """The declaring clock: a column of 11 blocks drawn, then wiped one by one."""
        job.arg_b = 0
        period = auction_time(self.colony) >> 1
        row = 0x13
        while row >= 9:
            self._emit("tile", 0x1D, row, TIMER_BAR_TILES[8])
            yield
            row -= 1
        row = 8
        job.timer = period
        job.arg_b = 1
        left = 0x0C
        while True:
            yield
            if job.timer:
                continue
            if not left:
                return
            self._emit("tile", 0x1D, row, 0)
            row += 1
            job.timer = period
            left -= 1

    # ------------------------------------------------------------ 3. trading
    def _trade(self, me: _Job) -> Iterator:
        c = self.colony
        g = self.good
        self.ready = [1] * self.n
        self.store_empty = 0
        if not self._store_stock:
            self.store_empty = 1
            if not any(self.seller) or not any(self.seller[p] and self._goods(p) for p in range(self.n)):
                self._emit("message", 5, 0x0B, "NO SELLERS^     NO AUCTION")
                yield 0x3C
                yield from self._cleanup()
                return
        yield
        self.store_side = 0
        self.collusion_on = self.collusion_started = self.collusion_count = self.collusion_timer = 0
        self.marker_shown = 0
        for p in range(self.n):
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
        self.move_limit = MOVE_LIMIT_Y
        self.bottom_y = STORE_BID_Y
        self.board_frame = 0
        self.trade_kind = 0
        self.units_traded = 0
        self.units_this_trade = 0
        self.trade_price_sum = 0
        self.price_step = PRICE_STEP_TABLE[g]
        self._emit("picture", "title_auction", 0x0C, 2)
        self._emit("number_left", 0x14, 2, c.round)
        self._set_price_range()
        self.price_line_top = STORE_ASK_Y
        for p in range(self.n - 1, -1, -1):
            if self.seller[p]:
                self.floor_y[p] = STORE_BID_Y
                have = self._goods(p)
                if not have or (self.level == 0 and g < 2 and have <= self.need[p]):
                    self.out[p] = 1
        self._emit("picture", "label_traded", 2, 0x1A)
        if self.computers:
            n = sum(self.seller)
            self.market_kind = 0xFF if n == 0 else (0 if n == self.n else 1)
            if self.market_kind & 0x80 and self.level == 2:
                self._buy_out_store()
            self._tally_supply_and_demand()
        for p in range(self.n - 1, -1, -1):
            if not self.seller[p]:
                self.y[p] = self.floor_y[p] = BUYER_START_Y
        for p in range(self.n - 1, -1, -1):
            if self.seller[p]:
                self.y[p] = self.top_y[p] = SELLER_START_Y
        self.buyer = self.asker = -1
        self.bid_line = STORE_BID_Y
        self.ask_line = STORE_ASK_Y
        self.clock_period = 0x0C
        self.clock_paused = 1
        self.clock_job = self.jobs.start("clock", self._clock)
        self.timer_shown = [0] * 12
        self._emit("overrun", TRADE_SETUP_OVERRUN_FRAMES)
        yield 2
        self.cleanup = 1
        yield 0x3C
        self._emit("sound", SOUND_GO)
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
            if self.pressers and self.level == 2:
                self._strategies_press()
            if self.humans:
                self._read_inputs()
            self.board_ack = 0
            yield from self._wait_board()
            yield from self._start_goods_collusion()
            yield from self._raise_price_scale()
            self._find_best_bid_and_ask()
            yield from self._wait_lines_after_set()
            self._print_trader_prices()
            kind = yield from self._try_trade()
            if kind:
                yield from self._trading(me)
                yield from self._after_trade()
            # 9D04
            if self.time_left & 0x80:
                if self.collusion_on:
                    yield from self._goods_collusion_over()
                    continue
                break
            if (not self.collusion_on and self.store_empty and self.level and self.buyer >= 0
                    and self.y[self.buyer] == STORE_ASK_Y):
                self.best_trader = self.buyer
                self._set_allowed_moves_money()
                skip_limits = True
        # the auction is over
        if self.units_traded and g < 2:
            set_store_price(c, g, u16(self.trade_price_sum // self.units_traded))
        self._note("end", price=store_price(c, g))
        yield from self._auction_over()
        self.jobs.stop(self.clock_job)
        self.jobs.stop(self.board_job)
        yield from self._cleanup()

    def _cleanup(self) -> Iterator:
        self.cleanup = 1
        for job in self.trader_jobs:
            self.jobs.stop(job)
        yield 2
        self._finish()

    # ------------------------------------------------------------ Tournament collusion
    def _start_goods_collusion(self) -> Iterator:
        """5:A944 collusion (goods): a buyer and a seller who pressed their buttons
        together (see _check_collusion) trade privately. Everybody else is frozen
        (dimmed), the store is out of the market, its lines are erased,
        "COLLUSION" blinks three times and the clock starts again at $32."""
        if not self.collusion_on or self.collusion_started:
            return
        self.collusion_started = 1
        self._reset_allowed()
        self._emit("palette", "collusion")
        self.saved_out = list(self.out)
        self.saved_store_side = self.store_side
        self.saved_store_empty = self.store_empty
        self.saved_time = self.time_left
        for p in range(self.n - 1, -1, -1):
            if not self.done_flag[p]:
                self.out[p] = 1
                self.allowed[p] = STILL
                self._emit("figure_dim", p)
        self.store_empty = 1
        self.store_side = 0xFF
        self._emit("line", "erase", self.bid_line)
        yield
        self._emit("line", "erase", self.ask_line)
        yield
        for _ in range(3):
            self._emit("blank", 2, 0x1B, 30)
            yield
            self._emit("text", 0x0C, 0x1B, "COLLUSION")
            yield
        self.time_left = 0x32
        self._note("collusion", traders=[p for p in range(self.n) if self.done_flag[p]])

    def _goods_collusion_over(self) -> Iterator:
        """5:9D2A the private deal's clock ran out: "COLLUSION IS OVER" (8241),
        then 8404 end_collusion: the colluders go back to their start, the others
        and the store come back, the auction's clock goes on where it was."""
        self._reset_allowed()
        yield from self._wait_ack_plain()
        self._emit("blank", 2, 0x1B, 30)
        self._emit("message", 7, 0x1B, "COLLUSION IS OVER")
        yield 0x32
        self._emit("palette", "auction")
        for p in range(self.n - 1, -1, -1):
            if not self.done_flag[p]:
                self.out[p] = self.saved_out[p]
        self.store_side = self.saved_store_side
        self.store_empty = self.saved_store_empty
        for p in range(self.n - 1, -1, -1):
            if self.done_flag[p]:
                self.y[p] = SELLER_START_Y if self.seller[p] else BUYER_START_Y
        for p in range(self.n):
            self._emit("figure_restore", p)
        self.collusion_on = self.collusion_started = self.collusion_count = self.collusion_timer = 0
        self.done_flag = [0] * self.n
        self.collusion_wait = [0] * self.n
        self.time_left = self.saved_time
        self._emit("blank", 2, 0x1B, 30)
        self.board_frame = 7
        self._note("collusion_over")
        self._humans_to_start()

    def _auction_over(self) -> Iterator:
        self._reset_allowed()
        yield from self._wait_ack_plain()
        self._emit("blank", 2, 0x1B, 30)
        self._emit("message", 8, 0x1B, "AUCTION IS OVER")
        yield 0x32
        yield 0x32

    def _raise_price_scale(self) -> Iterator:
        self.best_trader = 0xFF
        if not self.hold_count:
            return
            yield
        self.base_price = u16(self.base_price + self.price_step)
        self.store_bid = u16(self.store_bid + self.price_step)
        self.store_ask = u16(self.store_ask + self.price_step)
        self.hold_count = 0
        if not self.marker_shown:
            self.marker_shown = 1
            self._emit("picture", "price_marker_blank", 2, 0x13)
            self._emit("blank", 1, 0x14, 5)
            self.store_side = u8(self.store_side - 1)
            if self.store_side == 0xFF:
                self._emit("line", "erase", STORE_BID_Y)

    def _find_best_bid_and_ask(self) -> None:
        self.best_bid = 0
        self.asker = -1
        self.best_ask = u16(self.store_ask + 1)
        self._mark_in_market()
        order = self.colony.turn_order
        for j in range(self.n - 1, -1, -1):
            p = order[j]
            if self.out[p] and (p < self.humans or not self.broke[p]):
                continue
            if not self.in_market[p]:
                continue
            self._update_price(p)
            if not self.seller[p]:
                if self.price[p] > self.best_bid:
                    self.best_bid = self.price[p]
                    self.buyer = p
            elif self.price[p] < self.best_ask:
                self.best_ask = self.price[p]
                self.asker = p
        if self.best_bid < self.store_bid:
            self.best_bid = self.store_bid
            self.buyer = -1
        if not self.store_empty and self.store_ask < self.best_ask:
            self.best_ask = self.store_ask
            self.asker = -1
        if self.store_empty and self.level and self.buyer >= 0 and self.y[self.buyer] == STORE_ASK_Y \
                and self.move[self.buyer] != UP:
            self._set_allowed_moves_money()
            for j in range(self.n - 1, -1, -1):
                p = order[j]
                if p != self.buyer and self.y[p] < 0x55 and (self.move[p] | self.allowed[p]) == UP:
                    self.buyer = p
                    break

    def _wait_lines_after_set(self) -> Iterator:
        self.lines_ack = 0
        yield from self._wait_lines()

    def _print_trader_prices(self) -> None:
        for p in range(self.n):
            col = PLAYER_TEXT_COL[p]
            row = 6 if self.seller[p] else 0x17
            if self.in_market[p]:
                self._emit("number", col, row, self.price[p])
            else:
                self._emit("text", col, row, " SELL" if self.seller[p] else "  BUY")

    def _try_trade(self) -> Iterator:
        """Has the highest bid reached the lowest ask (or a store line)?"""
        if self.buyer >= 0 and self.asker >= 0:
            if self.best_bid >= self.best_ask:
                b, a = self.buyer, self.asker
                self.y[b] = self.y[a]
                self.price[b] = self.price[a]
                self.lines_ack = 0
                yield from self._wait_idle()
                if self._purse(b) < self.price[a]:
                    return 0
                for p in range(self.n - 1, -1, -1):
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
                yield from self._wait_board()
                self._print_trader_prices()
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

    def _trade_start(self) -> int:
        self.trade_speed = 0x0C
        self.trade_tick = max(0x0C // self.trade_pace, 1)
        self.second_ticks = 5
        return 1

    def _trading(self, me: _Job) -> Iterator:
        """Units change hands one at a time while the two stay together."""
        self._reset_allowed()
        yield from self._wait_board()
        self.units_this_trade = 0
        lo = hi = 0
        if self.trade_kind != 0x80:
            self.allowed[self.buyer] = DOWN
            lo = self.y[self.buyer]
        if self.trade_kind != 0xFF:
            self.allowed[self.asker] = UP
            hi = self.y[self.asker]
        self.trade_level = lo | hi
        self._note("trade", kind=self.trade_kind, buyer=self.buyer, seller=self.asker,
                   bid=self.best_bid, ask=self.best_ask, frame=self.frames)
        self._emit("blank", 2, 0x1B, 30)
        self._emit("message", 9, 0x1B, "UNITS TRADED")
        self.trade_hold = 0
        self.seller_wait = 0
        self.buyer_wait = 0
        self._emit("sound", SOUND_UNITS_TRADED)
        while True:
            if self.board_frame & 0x80:
                self._set_allowed_moves_trading()
                if self.computers:
                    self._computer_moves()
                if self.pressers and self.level == 2:
                    self._strategies_press()
                self.board_ack = 0
                while True:
                    if self.humans:
                        self._read_inputs()
                    yield
                    if self.board_busy:
                        continue
                    if self.board_ack:
                        break
                self._mark_in_market()
                for p in range(self.n - 1, -1, -1):
                    if not self.out[p] and self.in_market[p]:
                        self._update_price(p)
                self._print_trader_prices()
            if self.trade_kind != 0x80:
                if self.seller_wait == DOWN:
                    # the buyer pulled back
                    self.y[self.buyer] = u8(self.y[self.buyer] + 2)
                    self._update_price(self.buyer)
                    yield from self._trade_wait()
                    return
            if self.trade_kind != 0xFF:
                if self.buyer_wait == UP:
                    # the seller pulled back
                    self.y[self.asker] = u8(self.y[self.asker] - 2)
                    self._update_price(self.asker)
                    yield from self._trade_wait()
                    return
            self.trade_tick = u8(self.trade_tick - 1)
            if self.trade_tick:
                continue
            self._transfer_unit()
            yield
            self._transfer_money()
            yield 0x2D // self.trade_pace
            if self.trade_log:
                yield from self._stop_messages(me)
                return
            self.trade_tick = max(max(self.trade_speed, 2) // self.trade_pace, 1)
            self.second_ticks = u8(self.second_ticks - 1)
            if self.second_ticks == 0 and self.trade_speed:
                self.trade_speed -= 2
            yield from self._wait_idle()

    def _transfer_unit(self) -> None:
        g = self.good
        if self.trade_kind != 0x80:
            b = self.buyer
            self._set_goods(b, self._goods(b) + 1)
            self.units[b] = u8(self.units[b] + 1)
            if self.total_short:
                self.total_short -= 1
            if b >= self.humans:
                self.wants[b] = u8(self.wants[b] - 1)
            if self.trade_kind == 0xFF:
                self._store_stock = self._store_stock - 1
                if self._store_stock == 0:
                    self.store_empty += 1
                    self.trade_log.append(STOP_STORE_DRY)
                self._after_unit()
                return
        if self.trade_kind == 0x80 and self._store_stock != 0xFF:
            self._store_stock = self._store_stock + 1
        a = self.asker
        left = u8(self._goods(a) - 1)
        self._set_goods(a, left)
        self.units[a] = u8(self.units[a] + 1)
        if self.store_stock_ai:
            self.store_stock_ai -= 1
        if a >= self.humans:
            self.wants[a] = u8(self.wants[a] - 1)
        if left == 0:
            self.out[a] = 1
            self.trade_log.append(STOP_SELLER_DRY)
        elif g < 2 and left == self.need[a]:
            self.trade_log.append(STOP_SELLER_CRITICAL)
        self._after_unit()

    def _after_unit(self) -> None:
        self.units_this_trade += 1
        self._emit("number_left", 0x16, 0x1B, self.units_this_trade)
        for p in range(self.n):
            self._emit("number", PLAYER_TEXT_COL[p], 0x19, self.units[p])

    def _transfer_money(self) -> None:
        if self.trade_kind != 0x80:
            b = self.buyer
            self._set_money(b, self._money(b) - self.price[b])
            self._set_spendable()
            if self.spendable[b] < self.price[b]:
                self.trade_log.append(STOP_BUYER_BROKE)
        if self.trade_kind != 0xFF:
            a = self.asker
            self._set_money(a, self._money(a) + self.price[a])
        payer = self.buyer if self.trade_kind != 0x80 else self.asker
        if self.units_traded != 0xFF:
            self.units_traded += 1
            self.trade_price_sum = u16(self.trade_price_sum + self.price[payer])
        self._note("unit", buyer=self.buyer, seller=self.asker, price=self.price[payer], frame=self.frames)
        for p in range(self.n):
            self._emit("number", PLAYER_TEXT_COL[p], 0x18, self._money(p))

    def _trade_wait(self) -> Iterator:
        self._reset_allowed()
        while True:
            yield
            if self.board_ack:
                break
        self.trade_hold = 0x18
        self._show_all_traders()
        self.trade_log = []

    def _show_all_traders(self) -> None:
        for job in self.trader_jobs:
            job.arg_b = 1

    def _stop_messages(self, me: _Job) -> Iterator:
        self._reset_allowed()
        while True:
            yield
            if self.board_ack:
                break
        for code in reversed(self.trade_log):
            self.trade_hold = 0x14
            self._emit("blank", 1, 0x1B, 30)
            if code == STOP_STORE_DRY:
                self._emit("message", 7, 0x1B, "STORE HAS RUN DRY!")
                self._show_all_traders()
                self._emit("picture", "price_marker_blank", 2, 9)
                self._emit("blank", 1, 7, 5)
            elif code == STOP_BUYER_BROKE:
                b = self.buyer
                if b >= self.humans and not self.broke_as_human[b]:
                    self.wants[b] = 0
                    self.broke[b] = 1
                else:
                    self._emit("message", 3, 0x1B, "BUYER'S STRAPPED FOR CASH!")
                self._show_all_traders()
            elif code == STOP_SELLER_CRITICAL:
                self._emit("message", 4, 0x1B, "SELLER AT CRITICAL LEVEL!")
                if self._out_at_critical_level(self.asker):
                    self.out[self.asker] = 1
            else:
                self._emit("message", 8, 0x1B, "SELLER'S RUN DRY!")
                self._show_all_traders()
            self._reset_allowed()
            while True:
                yield
                if self.board_ack:
                    break
            self.trade_hold = 0x18
            self._show_all_traders()
        b = self.buyer
        if not (b >= 0 and self.broke[b]):
            yield from self._wait_idle()
            me.timer = 0x78
            while True:
                yield
                if self.board_busy:
                    continue
                if not me.timer:
                    break
            self._emit("blank", 2, 0x1B, 30)
        # send the traders who stopped back to their start
        for code in reversed(self.trade_log):
            if code == STOP_STORE_DRY:
                continue
            if code == STOP_BUYER_BROKE:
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

    def _after_trade(self) -> Iterator:
        self.trade_kind = 0
        self.board_ack = 1
        yield from self._wait_idle()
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

    @property
    def fast_clock(self) -> bool:
        """Does the clock tick fast now (the original's 4x while nobody trading
        moves)? (Only a mod's pace asks.)"""
        return (self.phase in ("trade", "bid") and not self.done
                and 0 < self.clock_period < auction_time(self.colony))

    # ------------------------------------------------------------ the auction clock
    def _clock(self, job: _Job) -> Iterator:
        """Ticks down while nobody trades; each tick takes `clock_period` frames."""
        while True:
            if self.trade_kind or self.clock_wait:
                yield
                continue
            self.clock_wait = -(-self.clock_period // self.trade_pace)
            if self.time_left & 0x80:
                yield
                continue
            self._draw_timer()
            self.time_left = u8(self.time_left - 1)
            while True:
                yield
                if not self.clock_paused:
                    break

    def _draw_timer(self) -> None:
        t = self.time_left
        for i in range(11, -1, -1):
            tile = TIMER_BAR_TILES[min(max(t - i * 8, 0), 8)]
            if tile != self.timer_shown[i]:
                self.timer_shown[i] = tile
                self._emit("tile", 0x1D, 0x13 - i, tile)

    # ------------------------------------------------------------ the board
    def _board(self, job: _Job) -> Iterator:
        """Every frame: draws the price lines when asked, moves the traders every
        8 frames, counts the clock down and sets how fast it runs."""
        while True:
            if self.lines_ack == 0:
                if self._drew:
                    yield
                    continue
                yield from self._draw_lines(job)
            else:
                if self.trade_hold == 0 and self.signal_delay == 0:
                    self.signal_delay = 0x15
                    self._blink_trading()
                    self._board_countdown()
                    yield
                    continue
                if not self.board_ack and self.board_frame & 0x80:
                    self.board_frame = u8(self.board_frame + self.board_period)
                    self._apply_moves()
                    self.board_ack = 1
            if (self.trade_kind == 0 and self.clock_wait == 0
                    and (self.time_left & 0x80 or self.time_left == 0)):
                yield
                continue
            self._board_countdown()
            yield

    def _board_countdown(self) -> None:
        self.board_frame = u8(self.board_frame - 1)
        if self.signal_delay:
            self.signal_delay -= 1
        if self.clock_wait:
            self.clock_wait -= 1
        b, a = self.buyer, self.asker
        if b >= 0 and (self.move[b] | self.allowed[b]) != STILL:
            self.seller_wait = self.move[b] | self.allowed[b]
        if a >= 0 and (self.move[a] | self.allowed[a]) != STILL:
            self.buyer_wait = self.move[a] | self.allowed[a]
        a_all = STILL
        for p in range(self.n - 1, -1, -1):
            if self.in_market[p]:
                a_all &= self.move[p]
        a_all |= 0x0C
        t = auction_time(self.colony)
        self.clock_period = t >> 2 if a_all == STILL else t
        if not self.collusion_on:
            self._check_collusion()
        if self.trade_kind:
            if self.asker >= 0:
                if (self.move[self.asker] | 0x0C) != DOWN:
                    self.second_ticks = 5
            elif (self.move[self.buyer] | 0x0C) != UP:
                self.second_ticks = 5

    def _blink_trading(self) -> None:
        """During a trade the two traders blink (the scene shows it)."""
        if u8(self.trade_kind + 1) & 0x80:
            j = self.trader_jobs[self.asker]
            j.arg_b = 0 if j.arg_b else 1
            return
        j = self.trader_jobs[self.buyer]
        j.arg_b = 0 if j.arg_b else 1
        if self.trade_kind & 0x80:
            return
        self.trader_jobs[self.asker].arg_b = j.arg_b

    def _check_collusion(self) -> None:
        """Tournament only: a buyer and a seller who press their buttons at the same
        moment (within 10 frames) start a private deal ("COLLUSION")."""
        if self.level != 2:
            return
        for p in range(self.n - 1, -1, -1):
            w = self.collusion_wait[p]
            if 0 < w < 0x80 and self.ready[p] == 0:
                self.collusion_timer = 0x0A
                self.collusion_count += 1
                self.done_flag[p] = 1
                self.collusion_wait[p] = 0x9C
            self.collusion_wait[p] = u8(self.collusion_wait[p] + 1)
            if not self.collusion_wait[p] & 0x80:
                self.collusion_wait[p] = self.ready[p]
        if not self.collusion_timer:
            self.collusion_count = 0
            self.done_flag = [0] * self.n
            return
        self.collusion_timer -= 1
        if self.collusion_count < 2:
            return
        buyer_in = any(self.done_flag[p] and not self.seller[p] for p in range(self.n))
        seller_in = any(self.done_flag[p] and self.seller[p] for p in range(self.n))
        if buyer_in and seller_in:
            self.collusion_on += 1

    def _draw_lines(self, job: _Job) -> Iterator:
        """Move the price lines to the best bid and ask (the store's lines when it
        is the best). The lines are drawn over a few frames."""
        self.board_busy = 1
        self._emit("line", "erase", self.bid_line)
        b, a = self.buyer, self.asker
        if b >= 0 and a >= 0:
            if self.y[b] < self.y[a]:
                self.y[b] = self.y[a]
        elif b < 0 and a >= 0:
            if self.y[a] > STORE_BID_Y:
                self.y[a] = STORE_BID_Y
        elif a < 0 and b >= 0:
            if self.y[b] < SELLER_START_Y:
                self.y[b] = SELLER_START_Y
        if b >= 0:
            self.bid_line = self.y[b]
            if a < 0:
                if self._store_stock and not self.collusion_on and self.y[b] >> 3 == 0x0A:
                    self._emit("line", "erase", self.ask_line)
                    self.ask_line = STORE_ASK_Y
                    self._emit("line", "pair", self.y[b], STORE_ASK_Y, 1)
                    yield
                    return self._lines_done()
            elif self.y[b] >> 3 == self.y[a] >> 3:
                self._emit("line", "erase", self.ask_line)
                self.ask_line = self.y[a]
                self._emit("line", "pair", self.y[b], self.y[a], 1)
                yield
                return self._lines_done()
            self._emit("line", "low", self.y[b])
            yield
        self._emit("line", "erase", self.ask_line)
        if a >= 0:
            self.ask_line = self.y[a]
            if b < 0 and not self.store_side & 0x80 and self.y[a] >> 3 == 0x13:
                self.bid_line = STORE_BID_Y
                self._emit("line", "pair", self.y[a], STORE_BID_Y, 0)
                yield
                return self._lines_done()
            self._emit("line", "high", self.y[a])
            yield
        if b < 0:
            if not self.store_side & 0x80:
                self.bid_line = STORE_BID_Y
                self._emit("line", "low", STORE_BID_Y)
                yield
        elif a >= 0:
            return self._lines_done()
        if a < 0 and not self.collusion_on and self._store_stock:
            self.ask_line = STORE_ASK_Y
            self._emit("line", "high", STORE_ASK_Y)
            yield
        return self._lines_done()

    def _lines_done(self):
        """(The board goes on with its countdown in the same frame.)"""
        self.board_busy = 0
        self.lines_ack = u8(self.lines_ack + 1)

    # ------------------------------------------------------------ the trader figures
    def _figure(self, job: _Job, p: int) -> Iterator:
        """A player's figure: below the board, then at its role's start, then
        following its height (and blinking while it trades)."""
        t = self.traders[p]
        job.arg_a = 0
        t.y = 0xB8
        t.visible = True
        t.still = True
        while True:
            yield
            if job.arg_a:
                break
        job.arg_a = 0
        while True:
            t.seller = self.seller[p]
            if t.seller:
                self._emit("blank", PLAYER_TEXT_COL[p], 0x17, 5)
                self._emit("text", PLAYER_TEXT_COL[p], 6, " SELL")
                t.y = SELLER_START_Y
            else:
                self._emit("blank", PLAYER_TEXT_COL[p], 6, 5)
                self._emit("text", PLAYER_TEXT_COL[p], 0x17, "  BUY")
                t.y = 0xB8
            yield
            if job.arg_a:
                break
        job.arg_b = 1
        yield
        while True:
            t.y = self.y[p]
            t.seller = self.seller[p]
            t.still = self.move[p] == STILL or (
                bool(self.trade_kind) and p in (self.buyer, self.asker))
            t.visible = bool(job.arg_b)
            yield


# ================================================================ land auction
LAND_BID_Y = 0x91            # a bidder above this line (smaller y) is bidding
LAND_TOP_Y = STORE_ASK_Y     # the highest a bidder can go
LAND_STEP = 4                # dollars per 2 pixels
LAND_SCALE_STEP = LAND_STEP    # the leader holding Up at the top raises the scale one price step ($4) per board step (5:A779 -> raise_price_scale with price_step 4); $16 moves are the seller's (5:A79F)


LAND_PRICE_STEP = PRICE_STEP_TABLE[5]      # 4: the land auction's price step


def land_price_adjusted(price: int, step: int = LAND_PRICE_STEP) -> int:
    """The original's adjust_store_price (7:E15D), run after every colony land sale and
    after the round's sales are averaged: the land price drops by 15 steps ($60), but
    not below 13 steps ($52): bottom = price - 27 steps (at least 1 step), price =
    bottom + 12 steps."""
    bottom = price - 27 * step
    if bottom < step:
        bottom = step
    return u16(bottom + 12 * step)


def land_price_after_sale(start_price: int, winning_bid: int | None) -> int:
    """The land price after the colony auctioned a plot (5:A612): the winning bid, or
    if the plot did not sell half the starting price + $52; then adjusted
    (land_price_adjusted). A plot a player sells does not change the land price."""
    raw = winning_bid if winning_bid is not None else u16((start_price >> 1) + 0x34)
    return land_price_adjusted(raw)


def land_price_average(price: int, total: int, sales: int) -> int:
    """After the colony's land sales (6:AB9B average_price): with a sum and a count of
    sales the land price becomes sum // count, adjusted; otherwise it stays."""
    if total == 0 or sales == 0:
        return price
    return land_price_adjusted(u16(total // sales))




LAND_SCREEN_BUILD_FRAMES = 14              # frames the original takes to build the land auction screen
LAND_FIRST_BASE = LAND_DEFAULT_BASE         # scale bottom the very first time ($112)
LAND_BID_LINE_Y = 0x91                      # a bidder above this line (smaller y) is bidding
LAND_PRIVATE_Y = 0x90                       # private sale: the buyer is put just above it
LAND_NO_BID_LINE = 0x3E                     # (the bid line's position minus $53 when nobody bids)
LAND_SCALE_BOTTOM_MIN = 4                   # the seller can't lower the scale's bottom below $4
LAND_SELLER_STEP = 0x10                     # the seller moves the scale $16 at a time


class LandAuction(GoodsAuction):
    """One plot for sale: by the colony (``seller`` None) or by a player.

    The original runs it through the goods auction's code (``event_id`` 5), so this
    is a GoodsAuction with the land branches: everybody but the selling player is
    a buyer, starting at the bottom ($A8); two pixels up are $4 more. The store's
    lines are the price scale: the lowest bid (``store_bid``, "BIDS START AT") is
    the price 12 steps up, at the bid line ($91); the top of the board ($54) is
    ``store_ask``. A bid counts above the bid line; when the clock runs out the
    highest bid buys the plot.

    * The leading bidder holding Up at the top raises the scale $4 a step (the
      others drift down) - the bid goes up without the leader moving.
    * A selling player (human) pushing Up raises the scale $16 and sends every
      bidder back to the start; Down lowers it $16 (the bottom at least $4).
    * A selling player pressing A or B while somebody can pay the lowest bid
      starts a private sale ("COLLUSION"): the other bidders are frozen and the
      first player who can pay is put at the lowest bid; pressing again passes the
      offer to the next one. When the private clock runs out the plot goes to
      that bidder (at whatever it bid); if nobody was left the public auction
      goes on where it was.
    * Computer bidders (``_land_computer_moves``) push up unless they lead; the
      leader backs down to the lowest bid unless somebody is close below it;
      after the clock is nearly out (and the bid is over $1000) a leader may give
      up when a rival comes close. They spend at most the plot's worth to them
      (``world.ai.land_auction_values``) and keep ai_random + $400 back.

    Afterwards (colony sales) the land price becomes the sale price, or half the
    last lowest bid + $52 if the plot did not sell, then adjusted
    (``land_price_adjusted``). The winner pays; a selling player gets the money.
    """

    def __init__(self, colony: Colony, plot: Plot, seller=None, values: list[int] | None = None,
                 *, trace=None):
        self.plot = plot
        self.selling_player = seller.number if seller is not None else -1
        self.values = list(values) if values is not None else self._plot_values(colony, plot)
        self.winner = -1
        self.sale_price = 0
        self.start_price = 0
        self.message_done = 0           # the auctioneer is printing: the board waits this frame
        self.calc_b = 0                 # (the first step only notes the leader)
        self.trader_scan = 0            # private sale: the player being offered the plot
        self.all_offered = 0            # private sale: nobody left to offer it to
        self.bid_line_old = LAND_NO_BID_LINE
        self.sound_count = 0
        super().__init__(colony, 0, trace=trace)
        self.land = True
        self.phase = "setup"                # setup, then "bid" once the bidders stand on the board

    @staticmethod
    def _plot_values(colony, plot) -> list[int]:
        try:
            from . import ai
            return ai.land_auction_values(colony, plot)
        except Exception:           # (rules not available: computers bid nothing)
            return [0] * max(len(colony.players), ORIGINAL_PLAYERS)

    # ------------------------------------------------------------ money (land branches)
    def _set_money_reserve(self) -> None:
        """A computer keeps ai_random + $400 back."""
        for p in reversed(self.computers):
            self.reserve[p] = u16(self.ai_random + 0x190)

    def _set_spendable(self) -> None:
        """Humans may bid all their money. A computer: money less its reserve; if that
        is short, the lowest bid when that is under $256 and a quarter of its money
        covers it, else $1; and never more than the plot is worth to it."""
        for p in range(self.n - 1, -1, -1):
            if p < self.humans:
                self.spendable[p] = self._purse(p)
                continue
            s = self._purse(p) - self.reserve[p]
            if s < 0:
                if (self.store_bid >> 8) == 0 and (self._money(p) >> 2) >= self.store_bid:
                    s = self.store_bid
                else:
                    s = 1
            if self.values[p] < s:
                s = self.values[p]
            strategy = self.strategies[p] if hasattr(self, "strategies") else None
            if strategy is not None:                # (mods) its own limit
                limit = strategy.land_auction_limit(self, p, s)
                if limit is not None:
                    s = limit
            self.spendable[p] = s

    def _set_buyer_limits(self) -> None:
        """As the goods auction, but a buyer who can pay is let back in (out = 0)."""
        for p in range(self.n - 1, -1, -1):
            if self.seller[p]:
                continue
            if self.spendable[p] >= self.store_ask and self.price_line_top:
                self.top_y[p] = self.price_line_top
                self.out[p] = 0
                continue
            r = self._round_to_step(self.spendable[p])
            if r < self.store_bid:
                self.out[p] = 1
                continue
            self.top_y[p] = self._price_to_y(r)
            self.out[p] = 0

    # ------------------------------------------------------------ the auctioneer
    def _wait_board_land(self) -> Iterator:
        while True:
            self.message_done = 0
            yield
            if self.board_busy:
                continue
            if self.board_ack:
                return

    def _wait_lines_land(self) -> Iterator:
        while True:
            self.message_done = 0
            yield
            if self.board_busy:
                continue
            if self.lines_ack:
                return

    def _wait_ack_land(self) -> Iterator:
        while True:
            self.message_done = 0
            yield
            if self.board_ack:
                return

    def _printing(self) -> Iterator:
        """One frame of printing: the board skips it."""
        self.message_done = 1
        yield
        self.message_done = 0

    def _bids_start_message(self) -> None:
        self._emit("message", 7, 0x1B, f"BIDS START AT ${self.store_bid}  ")

    def _first_non_seller(self) -> None:
        self.all_offered = 0
        self.trader_scan = 1 if self.trade_seller == 0 else 0

    def _auctioneer(self, me: _Job) -> Iterator:
        c = self.colony
        # 5:973F the screen (the original is busy building it for 14 frames)
        self._emit("screen", LAND_SCREEN_BUILD_FRAMES)
        self.ready = [1] * self.n
        self.store_empty = 0
        self.seller = [False] * self.n
        self.role = [0] * self.n
        yield
        self.store_side = 0
        self.collusion_on = self.collusion_started = self.collusion_count = self.collusion_timer = 0
        for p in range(self.n):
            self.out[p] = 0
            self.collusion_wait[p] = 0
            self.done_flag[p] = 0
            self.units[p] = 0
            self.in_market[p] = 0
            self.broke[p] = self.held_out[p] = self.stubborn[p] = 0
        self.board_ack = 0xFF
        self.trade_seller = 0xFF
        self.best_trader = 0xFF
        self.lines_ack = 0xFF
        self.trade_hold = 0xFF
        self.signal_delay = 0
        self.time_left = 0x46
        self.patience = 0xFA
        self.move_limit = MOVE_LIMIT_Y
        self.bottom_y = STORE_BID_Y
        self.board_frame = 0
        self.trade_kind = 0
        self.units_traded = 0
        if self.computers:
            self._set_money_reserve()
        self.price_step = PRICE_STEP_TABLE[5]
        self._emit("picture", "title_land", 9, 2)
        self._emit("number_left", 0x16, 2, c.round)
        # 5:A179
        yield 0x0A
        price = c.store.land_price
        if not price:
            price = c.store.land_price = LAND_DEFAULT_PRICE
        self.start_price = price
        self.store_bid = price                      # the lowest bid
        self.base_price = u16(price - 0x30)         # the scale's bottom (12 steps lower)
        self._set_spendable()
        self._bids_start_message()
        yield
        self._emit("picture", "store_crates", 2, 0x11)
        yield
        self.bid_line = LAND_NO_BID_LINE
        self.bottom_y = LAND_START_Y
        self.move_limit = LAND_START_Y + 1
        for p in range(self.n):
            self.floor_y[p] = self.y[p] = LAND_START_Y
        self.phase = "bid"
        self.buyer = -1
        self.best_trader = 0xFF
        self.trade_seller = 0xFF
        self.calc_b = 0
        self.side_balance = 0
        self.clock_wait = 0
        self.buyer_wait = 0
        self.trade_hold = 0
        self.price_line_top = STORE_ASK_Y
        self.store_ask = self._y_to_price(STORE_ASK_Y)
        s = self.selling_player
        if s >= 0:
            self.seller[s] = True
            self.out[s] = 1
            self.trade_seller = s
            self.y[s] = LAND_SELLER_Y
            self._first_non_seller()
        self._emit("picture", "label_money", 2, 0x18)
        for p in range(self.n):
            self._emit("number", PLAYER_TEXT_COL[p], 0x18, self._money(p))
        self._emit("palette", "auction")
        yield
        self.clock_period = 0x0C
        self.clock_paused = 1
        self.clock_job = self.jobs.start("clock", self._clock)
        self.timer_shown = [0] * 12
        yield 2
        self.cleanup = 0
        self.jobs.start("placeholder", lambda job: self._placeholder())
        for p in range(self.n):
            self.trader_jobs.append(self.jobs.start(f"trader{p}", lambda job, p=p: self._land_figure(job, p)))
        yield 0x3C
        self._emit("sound", SOUND_LAND_GO)
        self.clock_paused = 0
        self.cleanup = 1
        yield
        self.board_job = self.jobs.start("board", self._land_board)
        self.sound_count = 0x0A
        self.ai_first = 1
        self._note("start", values=list(self.values), spendable=list(self.spendable))

        skip_limits = False
        while True:
            if not skip_limits:
                self._set_buyer_limits()
                if self.collusion_on:
                    for p in range(self.n - 1, -1, -1):
                        self.out[p] = 0 if (self.done_flag[p] and p != self.trade_seller) else 1
                self._set_allowed_moves()
            skip_limits = False
            if not self.collusion_on and self.trade_seller < 0x80:
                self.allowed[self.trade_seller] = FREE
            if self.computers:
                if self.ai_first:
                    self.ai_first = 0
                    for p in self.computers:
                        self.move[p] = STILL
                else:
                    self._land_computer_moves()
            self.board_ack = 0
            if self.selling_player in self.pressers:
                self._strategies_press()
            if self.humans:
                self._read_inputs()
            yield from self._wait_board_land()
            scale_moved = yield from self._land_step()
            if scale_moved:
                self._emit("number_left", 0x16, 0x1B, self.store_bid)
                self._emit("blank", 0x16 + len(str(self.store_bid)), 0x1B, 2)
            self._find_highest_bid()
            yield from self._wait_lines_land()
            if self.calc_b == 0:
                self.asker = self.buyer
                self.calc_b = 1
            else:
                self._leader_at_top()
                if self.buyer != self.asker:
                    self.asker = self.buyer
                    self.trade_hold = 0
            self._print_trader_prices()
            yield from self._printing()
            if self.buyer >= 0:
                self._emit("text", 8, 3, "HIGH BID IS $")
                self.message_done = 1
                yield
                self._emit("number_left", 0x15, 3, self.best_bid)
                self._emit("blank", 0x15 + len(str(self.best_bid)), 3, 2)
                yield
                self.message_done = 0
            else:
                self._emit("text", 8, 3, "NO BIDS TENDERED")
                yield from self._printing()
            if self.time_left & 0x80:
                over = yield from self._clock_out()
                if over:
                    break
                continue
            if self.collusion_on:
                over = yield from self._private_sale_step()
                if over is not None:
                    if over:
                        break
                    continue
            if not self.collusion_on and self.buyer >= 0 and self.y[self.buyer] == STORE_ASK_Y:
                self.best_trader = self.buyer
                self._set_allowed_moves_money()
                skip_limits = True
        yield from self._sold()

    def _find_highest_bid(self) -> None:
        """The highest bid above the bid line (from the last leader on, or a random
        player); none if it is under the lowest bid. Then the bid line moves."""
        self._mark_in_market()
        for p in range(self.n - 1, -1, -1):
            if not self.out[p] and self.in_market[p]:
                self._update_price(p)
        self.best_bid = 0
        ts = self.trade_seller
        if ts < 0x80:
            self.price[ts] = 0
        start = self.buyer if self.buyer >= 0 else self._byte() % self.n
        for i in range(self.n):
            p = (start + i) % self.n
            if self.out[p] or p == ts:
                continue
            if self.y[p] < LAND_BID_LINE_Y and self.price[p] > self.best_bid:
                self.best_bid = self.price[p]
                self.buyer = p
        if self.best_bid < self.store_bid:
            self.buyer = -1
        self.bid_line_old = self.bid_line
        self.bid_line = LAND_NO_BID_LINE if self.buyer < 0 else u8(self.y[self.buyer] - 0x53)
        self.lines_ack = 0

    def _leader_at_top(self) -> None:
        """A leader standing at the top without pushing Up: another bidder at the top
        pushing Up (from a random player on) takes the lead."""
        b = self.buyer
        if b < 0 or self.y[b] != STORE_ASK_Y or self.move[b] == UP:
            return
        self._set_allowed_moves_money()
        start = self._byte() % self.n
        for i in range(self.n):
            p = (start + i) % self.n
            if p == b or self.out[p] or self.y[p] >= 0x55:
                continue
            if (self.move[p] | self.allowed[p]) == UP:
                self.buyer = p
                return

    # ------------------------------------------------------------ 5:A6B4 the step after the board moved
    def _land_step(self) -> Iterator:
        """A selling player's button starts a private sale; then the scale moves:
        the leader pushing at the top raises it $4, the seller $16 up or down.
        Returns whether the scale moved (its new lowest bid is shown)."""
        ts = self.trade_seller
        if ts < 0x80 and not self.collusion_on and self.ready[ts] == 0:
            self.ready[ts] = 1
            if any(p != ts and self.spendable[p] >= self.store_bid for p in range(self.n - 1, -1, -1)):
                self.done_flag[ts] = 1
                self.collusion_on += 1
                self.buyer_wait = 1
                yield from self._start_private_sale()
                for p in range(self.n - 1, -1, -1):
                    if not self.seller[p]:
                        self.y[p] = LAND_START_Y
                while True:
                    p = self.trader_scan
                    if p != ts and self.spendable[p] >= self.store_bid:
                        self._offer_to(p)
                        self.buyer_wait = u8(self.buyer_wait - 1)
                        self.sound_count = 5
                        break
                    self.trader_scan += 1
                    if self.trader_scan == self.n:
                        break
        self.best_trader = 0xFF
        if self.collusion_on:
            return False
        yield from self._printing()
        if self.hold_count:
            # (the original jumps to raise_price_scale; its return goes through the
            # task switch, so the auctioneer goes on only next frame)
            self._raise_scale(self.price_step)
            yield
            return True
        if not self.side_balance:
            return False
        for p in range(self.n - 1, -1, -1):
            if not self.seller[p]:
                self.y[p] = LAND_START_Y
        if self.side_balance > 0:
            self._raise_scale(LAND_SELLER_STEP)
        else:
            base = self.base_price - LAND_SELLER_STEP
            if base < LAND_SCALE_BOTTOM_MIN:
                base = LAND_SCALE_BOTTOM_MIN
            self.base_price = base
            self.store_bid = u16(base + 0x30)
            self.store_ask = u16(base + 0xA8)
        return True

    def _raise_scale(self, step: int) -> None:
        self.base_price = u16(self.base_price + step)
        self.store_bid = u16(self.store_bid + step)
        self.store_ask = u16(self.store_ask + step)
        self.hold_count = 0

    def _offer_to(self, p: int) -> None:
        """Private sale: player p may bid, starting at the lowest bid."""
        self.out[p] = 0
        self.done_flag[p] = 1
        self._emit("figure_restore", p)
        self.y[p] = LAND_PRIVATE_Y

    def _start_private_sale(self) -> Iterator:
        """5:A944 collusion: the others are frozen, the clock starts at $32."""
        if not self.collusion_on or self.collusion_started:
            return
        self.collusion_started = 1
        self._reset_allowed()
        self._emit("palette", "collusion")
        self.saved_out = list(self.out)
        self.saved_store_side = self.store_side
        self.saved_store_empty = self.store_empty
        self.saved_time = self.time_left
        for p in range(self.n - 1, -1, -1):
            if not self.done_flag[p]:
                self.out[p] = 1
                self.allowed[p] = STILL
                self._emit("figure_dim", p)
        self.store_empty = 1
        self.store_side = 0xFF
        self._emit("line", "erase", u8(self.bid_line + 0x53))
        yield
        for _ in range(3):
            self._emit("blank", 2, 0x1B, 30)
            yield from self._printing()
            self._emit("text", 0x0C, 0x1B, "COLLUSION")
            yield from self._printing()
        self.time_left = 0x32

    def _private_sale_step(self) -> Iterator:
        """5:A89F the seller pressing again passes the offer on. Returns None to go
        on, True when the auction is over, False to go on with the public auction."""
        self.sound_count = 5
        ts = self.trade_seller
        if self.ready[ts] != 0:
            return None
        p = self.trader_scan
        self.y[p] = LAND_START_Y
        self.buyer = -1
        self._emit("figure_dim", p)
        self.done_flag[p] -= 1
        self.out[p] += 1
        self.trade_hold = 0
        while True:
            self.trader_scan += 1
            if self.trader_scan == ts:
                self.trader_scan += 1
            if self.trader_scan == self.n:
                self.all_offered = 1
                over = yield from self._clock_out()
                return over
            if self.spendable[self.trader_scan] >= self.store_bid:
                break
        p = self.trader_scan
        self._emit("figure_restore", p)
        self.y[p] = LAND_PRIVATE_Y
        self.done_flag[p] += 1
        self.out[p] -= 1
        return None

    def _clock_out(self) -> Iterator:
        """5:A543 the clock ran out. Returns True when the auction is over, False when
        a private sale ended without anyone left (the public auction goes on)."""
        self._reset_allowed()
        yield from self._wait_ack_land()
        if not self.collusion_on:
            return True
        # 8241 msg_auction_over, then 8404 end_collusion
        self._reset_allowed()
        while True:
            yield
            if self.board_ack:
                break
        self._emit("blank", 2, 0x1B, 30)
        self._emit("message", 7, 0x1B, "COLLUSION IS OVER")
        yield 0x32
        self._end_private_sale()
        self._reset_allowed()
        yield from self._wait_ack_land()
        if not self.all_offered:
            return True
        self._first_non_seller()
        self.buyer_wait = 0
        self._bids_start_message()
        return False

    def _end_private_sale(self) -> None:
        self._emit("palette", "auction")
        for p in range(self.n - 1, -1, -1):
            if not self.done_flag[p]:
                self.out[p] = self.saved_out[p]
        for p in range(self.n):
            self._emit("figure_restore", p)
        self.store_side = self.saved_store_side
        self.store_empty = self.saved_store_empty
        self.collusion_on = self.collusion_started = self.collusion_count = self.collusion_timer = 0
        self.done_flag = [0] * self.n
        self.collusion_wait = [0] * self.n
        self.time_left = self.saved_time
        self._emit("blank", 2, 0x1B, 30)
        self.board_frame = 7

    # ------------------------------------------------------------ 5:A585 the end
    def _sold(self) -> Iterator:
        c = self.colony
        w = self.buyer
        self.buyer_wait = u8(self.buyer_wait + 1)
        self._emit("blank", 2, 0x1B, 30)
        if w < 0:
            self._emit("message", 7, 0x1B, "PLOT DIDN'T SELL!")
        else:
            self._emit("message", 9, 0x1B, "PLOT IS SOLD!")
            price = self.price[w]
            self._emit("text", 9 if price < 1000 else 8, 3, f"SALE PRICE: ${price}")
        self.message_done = 0
        if w >= 0:
            yield
            self._emit("sound", SOUND_SOLD)
        else:
            self._emit("sound", SOUND_NO_SALE)
        yield 0x3C
        self.phase = "sold"
        if self.trade_seller >= 0x80:
            # the colony's plot: the land price follows the sale
            raw = self.price[w] if w >= 0 else u16((self.store_bid >> 1) + 0x34)
            c.store.land_price = land_price_adjusted(raw)
        if w >= 0:
            self.winner, self.sale_price = w, self.price[w]
            self._set_money(w, self._money(w) - self.sale_price)
            if self.trade_seller < 0x80:
                ts = self.trade_seller
                self._set_money(ts, self._money(ts) + self.sale_price)
            for p in range(self.n):
                self._emit("number", PLAYER_TEXT_COL[p], 0x18, self._money(p))
        self._note("end", winner=w, price=self.sale_price, land_price=c.store.land_price)
        yield 0x3C
        self.jobs.stop(self.clock_job)
        self.jobs.stop(self.board_job)
        for job in self.trader_jobs:
            self.jobs.stop(job)
        yield                                   # (the original switches back to the map's task)
        if w >= 0:
            self.plot.owner = c.players[w]
        self.done = True
        yield from _forever()

    # ------------------------------------------------------------ 5:A7F5 computer bidders
    def _land_computer_moves(self) -> None:
        """Every player (the humans' moves are read afterwards): push Up, unless
        given up (Down). The leader: Down to the lowest bid, Still there - unless a
        rival stands up to 4 pixels below it: then Up if it is within 2 pixels,
        else Still; a rival pushing Up makes it push Up too. Late in the clock
        (under 4 ticks) with a bid of $1000 or more, a rival coming close may make
        it give up (a coin toss)."""
        rich = self.best_bid >= 1000
        for i in range(self.n - 1, -1, -1):
            if i in self.computers and self._strategy_move(i):
                continue
            if i == self.selling_player and i in self.computers:
                # (mods: only a strategy puts a computer's plot up for sale) a
                # seller its strategy leaves alone stands still
                self.move[i] = STILL | self.allowed[i]
                continue
            move = UP
            if self.held_out[i]:
                move = DOWN
            elif i == self.buyer:
                move = self._land_leader_move(i, rich)
            self.move[i] = move | self.allowed[i]

    def _land_leader_move(self, i: int, rich: bool) -> int:
        my_y = self.y[i]
        nearest, gap = -1, 0xFF
        for x in range(self.n - 1, -1, -1):
            if x == i:
                continue
            d = u8(self.y[x] - my_y)
            if d >= 5:
                continue
            if d < gap:
                gap, nearest = d, x
            if (self.move[x] | self.allowed[x]) == UP:
                if not rich or self.time_left >= 4 or self._byte() & 0x80:
                    return UP
                self.held_out[i] += 1
                return DOWN
        if nearest < 0:
            return STILL if my_y == LAND_PRIVATE_Y else DOWN
        if nearest < self.humans and rich and self.time_left < 4:
            if not self._byte() & 0x80:
                self.held_out[i] += 1
                return DOWN
        return UP if gap < 3 else STILL

    # ------------------------------------------------------------ 5:AF7E the board
    def _land_board(self, job: _Job) -> Iterator:
        """Every frame (except while the auctioneer prints): moves the bid line when
        asked, moves the traders every 8 frames, blinks the leader, runs the clock's
        countdown and sets its speed (4x faster while nobody bidding pushes, unless a
        player sells the plot)."""
        while True:
            if self.message_done:
                yield
                continue
            if self.lines_ack == 0:
                self.board_busy = 1
                self._emit("line", "erase", u8(self.bid_line_old + 0x53))
                yield
                self._emit("line", "low", u8(self.bid_line + 0x53))
                yield
                self.board_busy = 0
                self.lines_ack = u8(self.lines_ack + 1)
            blink = True
            if not self.board_ack:
                if self.board_frame & 0x80:
                    self.board_frame = u8(self.board_frame + self.board_period)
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
            self.board_frame = u8(self.board_frame - 1)
            if self.signal_delay:
                self.signal_delay -= 1
            if self.clock_wait:
                self.clock_wait -= 1
            a_all = STILL
            for p in range(self.n - 1, -1, -1):
                if self.in_market[p]:
                    a_all &= self.move[p]
            a_all |= 0x0C
            t = auction_time(self.colony)
            if a_all == STILL and self.trade_seller & 0x80:
                t >>= 2
            self.clock_period = t
            self.sound_count = u8(self.sound_count - 1)
            yield

    # ------------------------------------------------------------ 5:AC1F the figures
    def _land_figure(self, job: _Job, p: int) -> Iterator:
        t = self.traders[p]
        job.arg_b = 1
        job.arg_a = 0
        while True:
            t.seller = self.seller[p]
            if t.seller:
                self._emit("blank", PLAYER_TEXT_COL[p], 0x17, 5)
                self._emit("text", PLAYER_TEXT_COL[p], 6, " SELL")
                yield
                t.y = SELLER_START_Y
            else:
                self._emit("blank", PLAYER_TEXT_COL[p], 6, 5)
                self._emit("text", PLAYER_TEXT_COL[p], 0x17, "  BUY")
                yield
                t.y = 0xB8
            t.visible = True
            t.still = True
            yield
            if not self.clock_paused:
                break
        while True:
            t.y = self.y[p]
            t.seller = self.seller[p]
            t.still = self.move[p] == STILL
            t.visible = bool(job.arg_b) or p != self.buyer
            yield
