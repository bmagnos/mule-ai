"""The approximate goods auction: the exact set-up, a coarse trading.

``ApproxGoodsAuction(colony, good).run()`` changes the colony as the exact
auction does (goods used, spoiled and produced, the food need, the
computers' plans, units and money changing hands, the store's stock and
price) and has the attributes the game and its record read (``units_traded``,
``trade_price_sum``, ``trade_kind`` on each traced ``"unit"``).

What is exact (the core's own code): the status screen's changes (usage,
spoilage, production, the need), the declaring (sellers and buyers, the
original computers' reserves, spendable money and plans, the strategies'
``plan_goods``), the trading's set-up (the store's lines, who is out, the
eagerness, Tournament's buy-out).

What is approximate: the trading. The board is run one **board cycle** (8
frames, one 2-pixel step) at a time on a price ladder (0 = the store's bid
line, 35 = its ask line), without the frames in between:

* the original computers step with the original's rules (buyers up with
  chance/patience, sellers down, minerals straight to the store's lines,
  stubbornness, the patience running down, scarcity);
* the strategies walk towards the target price of their own ``Plan`` (from
  their ``plan_goods``), as their ``goods_move`` does: a seller from the top
  down to its floor as the clock runs (``f ** sell_patience``), a buyer from
  the store's bid up to the most it pays (``(1 - f) ** buy_patience``),
  straight to the store when it may run dry, the shortage squeeze;
* when the best bid meets the best ask (or a store line) units change hands
  at the seller's price until one side has had enough (wants, money, the
  seller at its need, the store dry) - the clock stands still meanwhile, as
  in the game;
* the store out of stock and a buyer pushing at the top raises the whole
  scale (and the store stops buying);
* the clock: 70 ticks of ``auction_time`` frames (4x faster while nobody
  moves).

Random numbers come from the approximate auctions' own generator (kept on
the colony, seeded from the game's), never from the game's: an approximate
game is not the exact game of its seed (it is its own game, the same each
time for the same seed and entrants).

Model numbers (``MODEL``) are fitted to exact games by
``tools/check_approx.py fit``; see docs/AI_LEAGUE.md "Hybrid simulation".
"""
from __future__ import annotations

import random

from ... import modding
from ...world import auction as A
from ...world.auction import GoodsAuction, u8, STILL, SELLER_START_Y, BUYER_START_Y
from ...world.model import Good
from .model import MODEL

TOP = 35                    # the ask line, in steps above the bid line
SELLER_START = 36
BUYER_START = -10
FULL_CLOCK = 0x46


def approx_rng(colony) -> random.Random:
    """The approximate auctions' own random generator (one per game), seeded
    from the game's generator state when first asked: its whole numbers (by
    attribute name) and its table - plain integers, so every process makes
    the same one (no ``hash()``: a string's hash differs between processes)."""
    r = colony.__dict__.get("_approx_rng")
    if r is None:
        st = colony.rng
        parts = [v for _k, v in sorted(vars(st).items()) if isinstance(v, int)]
        parts.extend(int(b) for b in getattr(st, "table", ()))
        r = colony.__dict__["_approx_rng"] = random.Random(",".join(map(str, parts)))
    return r


def trader_style(strategy):
    """(sell_patience, buy_patience, squeeze_premium, ruthless) of a strategy's goods_move."""
    g = getattr(strategy, "g", None)
    if isinstance(g, dict) and "sell_patience" in g:
        return (float(g["sell_patience"]), float(g["buy_patience"]), float(g.get("squeeze_premium", 35)), False)
    level = getattr(strategy, "level", "sharp")
    return (2.0, 0.5, 70.0 if level == "ruthless" else 35.0, level == "ruthless")


class ApproxGoodsAuction(GoodsAuction):
    """See the module docstring."""

    def __init__(self, colony, good, *, trace=None):
        super().__init__(colony, good, trace=trace)
        for p, strategy in enumerate(self.strategies):
            used = modding.human_options(strategy)
            if used:
                raise ValueError(
                    f"the approximate goods auction does not model {', '.join(used)} "
                    f"(seat {p}, {type(strategy).__name__}): play these games exact (--sim exact)")
        self._good_key = Good(good)
        self.rand = approx_rng(colony)

    # ------------------------------------------------------------ the colony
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

    def _emit(self, kind, *args):
        pass

    # ------------------------------------------------------------ the exact set-up
    def _status_at_once(self) -> None:
        """GoodsAuction._status and _store_units_then_wait without frames (as
        sim.fast_auction): the same changes to goods, food need and auction."""
        c = self.colony
        g = self.good
        good = self._good_key
        players = c.players
        self._draw_board(0)
        if g >= 2:
            for p in range(4):
                if players[p].goods[good] >= 0x33:
                    players[p].goods[good] = 0x32
        else:
            for p in range(3, -1, -1):
                have = players[p].goods[good]
                used = c.food_need if g == 0 else A.energy_users(c, p)
                players[p].goods[good] = u8(max(0, have - used))
            for p in range(3, -1, -1):
                have = players[p].goods[good]
                players[p].goods[good] = u8(max(0, have - (have >> (1 if g == 0 else 2))))
        for p in range(3, -1, -1):
            have = players[p].goods[good]
            players[p].goods[good] = u8(min(0xFF, have + A.production_of(c, p, g)))
        self.seller = [False] * 4
        if c.round < c.last_round and g < 2:
            if g == 0:
                if (c.round & 3) == 0:
                    c.food_need = u8(c.food_need + 1)
                for p in range(4):
                    self.need[p] = c.food_need
            else:
                for p in range(3, -1, -1):
                    self.need[p] = u8(A.energy_users(c, p) + 1)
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

    def _declare_at_once(self) -> bool:
        """GoodsAuction._declare's decisions; False: no commodity, no auction."""
        g = self.good
        self._draw_board(0)
        if not any(self._goods(p) for p in range(4)) and not self._store_stock:
            return False
        for p in range(3, -1, -1):
            have = self._goods(p)
            sells = bool(have) and (g >= 2 or have > self.need[p])
            self.seller[p] = sells
            self.role[p] = int(sells)
        self._set_money_reserve()
        self._set_spendable()
        self._plan_trades()
        self._strategies_plan()
        for p in range(3, -1, -1):
            self.seller[p] = bool(self.role[p])
        self._note("plan", wants=list(self.wants), roles=list(self.role))
        return True

    def _trade_setup(self) -> bool:
        """The start of GoodsAuction._trade; False: no sellers, no auction."""
        g = self.good
        self.store_empty = 0
        if not self._store_stock:
            self.store_empty = 1
            if not any(self.seller) or not any(self.seller[p] and self._goods(p) for p in range(4)):
                return False
        for p in range(4):
            self.out[p] = 0
            self.units[p] = 0
            self.broke[p] = self.held_out[p] = self.stubborn[p] = 0
        self.phase = "trade"
        self.time_left = 0x46
        self.patience = 0xFA
        self.price_step = A.PRICE_STEP_TABLE[g]
        self._set_price_range()
        for p in range(3, -1, -1):
            if self.seller[p]:
                have = self._goods(p)
                if not have or (self.level == 0 and g < 2 and have <= self.need[p]):
                    self.out[p] = 1
        if self.computers:
            n = sum(self.seller)
            self.market_kind = 0xFF if n == 0 else (0 if n == 4 else 1)
            if self.market_kind & 0x80 and self.level == 2:
                self._buy_out_store()
            self._tally_supply_and_demand()
        self._note("start", wants=list(self.wants), chance=list(self.chance), seller=list(self.seller),
                   out=list(self.out))
        return True

    def run(self):
        if A.needs_auction(self.colony, self.good):
            self._status_at_once()
            self.phase = "declare"
            if self._declare_at_once() and self._trade_setup():
                self._trading_approx()
                if self.units_traded and self.good < 2:
                    A.set_store_price(self.colony, self.good, (self.trade_price_sum // self.units_traded) & 0xFFFF)
                self._note("end", price=A.store_price(self.colony, self.good))
        if self.good == 3:
            self.colony.store.stock[Good.CRYSTITE] = 0
        self.done = True
        return self

    # ------------------------------------------------------------ the coarse trading
    def _trading_approx(self) -> None:
        """The board, ``K`` board cycles a step (``MODEL["cycles_per_step"]``):
        each trader moves up to K steps (the original's random steps: as many
        as K rolls of its chance would give, on average), then units change
        hands where a bid meets an ask (see the module docstring)."""
        from .book import strategy_plan
        c = self.colony
        g = self.good
        food_energy = g < 2
        step = self.price_step
        rand = self.rand.random
        seller = list(self.seller)
        out = self.out
        last = c.round >= c.last_round
        K = int(MODEL["cycles_per_step"])
        period = A.auction_time(c)
        per_cycle = 8.0 / max(1, period) / MODEL["clock_scale"]
        idle_tick = 4 * per_cycle                     # nobody moved: one cycle of the 4x faster clock
        plans = [None] * 4
        for p in range(4):
            s = self.strategies[p]
            if s is not None:
                pl = strategy_plan(self, p)
                if pl is not None:
                    plans[p] = (pl, trader_style(s))
        pos = [SELLER_START if seller[p] else BUYER_START for p in range(4)]
        start_ask = self.store_ask
        # where the board's cycles fall in the clock's ticks: a random phase
        clock = FULL_CLOCK - rand() * idle_tick
        store_buys = True
        stall = 0
        order = range(3, -1, -1)
        while clock > 0:
            tl = int(clock)                            # time_left while this tick runs: 69 .. 0
            if tl == clock:
                tl -= 1
            f = tl / FULL_CLOCK
            self.time_left = tl
            moved = False
            base = self.base_price
            push_top = push_n = -1
            cycles = 0                                 # board cycles this step takes
            for p in order:
                y = pos[p]
                plan = plans[p]
                if seller[p]:
                    if plan is None:
                        d, q, lim = self._orig_seller(p, y, food_energy, last)
                    else:
                        d, q, lim = self._strategy_seller(p, y, base + y * step, plan, f, start_ask)
                    if not d:
                        continue
                    if q >= 1.0:
                        n = K if lim > K else lim
                        if n > cycles:
                            cycles = n
                    else:
                        n = int(K * q + rand())
                        if n > lim:
                            n = lim
                        cycles = K
                    ny = y + d * n
                    if ny < 0:
                        ny = 0
                    elif ny > SELLER_START:
                        ny = SELLER_START
                else:
                    if out[p] and plan is None:
                        d, q, lim = (-1, 1.0, y - BUYER_START) if y > BUYER_START else (0, 0, 0)
                    elif plan is None:
                        d, q, lim = self._orig_buyer(p, y, food_energy)
                    else:
                        d, q, lim = self._strategy_buyer(p, y, base + y * step, plan, f)
                    if not d:
                        continue
                    if q >= 1.0:
                        n = K if lim > K else lim
                        if n > cycles:
                            cycles = n
                    else:
                        n = int(K * q + rand())
                        if n > lim:
                            n = lim
                        cycles = K
                    ny = y + d * n
                    if d > 0:
                        top = self._buyer_top(p)
                        if ny > top:
                            ny = max(y, top)
                            if n and self.store_empty and y >= TOP and self.level:
                                push_top, push_n = p, n
                    if ny < BUYER_START:
                        ny = BUYER_START
                if ny != y:
                    pos[p] = ny
                    moved = True
            traded = self._match(pos, plans, seller, store_buys, f)
            if traded:
                stall = -8                             # (the clock runs on as the traders stand)
            elif push_top >= 0:
                # the store is out and a buyer stands pushing at the top: the scale
                # goes up a step a cycle, the others drift down, the store stops buying
                rise = push_n * step
                self.base_price += rise
                self.store_bid += rise
                self.store_ask += rise
                store_buys = False
                for p in range(4):
                    if not seller[p] and p != push_top and pos[p] > BUYER_START:
                        pos[p] = max(BUYER_START, pos[p] - push_n)
                moved = True
            if not cycles:
                cycles = 1
            pt = self.patience
            for _ in range(cycles):                    # the patience runs down every cycle
                pt = pt - 2 if pt >= 0x80 else (pt - 3 if pt >= 3 else 5)
            self.patience = pt
            if moved:
                clock -= cycles * per_cycle
                stall = 0
            else:
                clock -= idle_tick
                stall += 1
                if stall > 4 and self._settled(pos, plans, seller):
                    break
        self.time_left = 0xFF

    def _settled(self, pos, plans, seller) -> bool:
        """Nobody will move or trade again (everybody back at the start or out)."""
        for p in range(4):
            if seller[p]:
                if pos[p] != SELLER_START:
                    return False
                if not self.out[p] and self.wants[p] and plans[p] is None:
                    return False
                if plans[p] is not None and self.units[p] < plans[p][0][1] and not self.out[p]:
                    return False
            else:
                if pos[p] != BUYER_START:
                    return False
                if plans[p] is None and self.wants[p] and not self.out[p] and not self.broke[p]:
                    return False
                if plans[p] is not None and self.units[p] < plans[p][0][1] and not self.out[p] \
                        and not self.broke[p]:
                    return False
        return True

    # ------------------------------------------------------------ moves: (direction, chance a cycle, most steps)
    def _buyer_top(self, p: int) -> int:
        s = self.spendable[p]
        if s >= self.store_ask:
            return TOP
        r = self._round_to_step(s)
        if r < self.store_bid:
            return -1
        return (r - self.base_price) // self.price_step

    def _orig_buyer(self, p: int, y: int, food_energy: bool):
        wants = self.wants[p]
        if self.market_kind & 0x80:                       # nobody sells
            if not food_energy:
                return 0, 0, 0
            if wants == 0:
                return (-1, 1.0, y - BUYER_START) if y > BUYER_START else (0, 0, 0)
            return (1, 1.0, TOP - y) if y < TOP else (0, 0, 0)
        if not food_energy:
            if wants:
                return (1, 1.0, -y) if y < 0 else (0, 0, 0)
            return (-1, 1.0, y - BUYER_START) if y > BUYER_START else (0, 0, 0)
        if self.store_empty and all(self.out[s] for s in range(4) if self.seller[s]):
            return 0, 0, 0
        if wants == 0 or self.broke[p]:
            return (-1, 1.0, y - BUYER_START) if y > BUYER_START else (0, 0, 0)
        if self.stubborn[p]:
            return 0, 0, 0
        if self.store_side and getattr(self.colony, "ai_random", 0) < 5:
            self.stubborn[p] += 1
            return 0, 0, 0
        if y < 0:
            return 1, 1.0, -y
        return 1, self.chance[p] / max(1, self.patience), 99

    def _orig_seller(self, p: int, y: int, food_energy: bool, last: bool):
        if self.market_kind == 0:                         # nobody buys
            if self.out[p]:
                return 0, 0, 0
            if self.wants[p]:
                return -1, 1.0, 99
            return (1, 1.0, SELLER_START - y) if y < SELLER_START else (0, 0, 0)
        if not self.out[p] and not food_energy:
            return (-1, 1.0, 99) if self.wants[p] else self._back_up(p, y, last)
        if self.out[p] or self.wants[p] == 0:
            return self._back_up(p, y, last)
        if self.stubborn[p]:
            return 0, 0, 0
        if not self.scarce:
            if y > TOP:
                return -1, 1.0, y - TOP
        elif self.patience >= 0x80:
            if (self.time_left & 0xFF) >= 0x10:
                return 0, 0, 0
            if self.rand.random() < 0.5:
                self.patience = 0x32
            return 0, 0, 0
        return -1, self.chance[p] / max(1, self.patience), 99

    def _back_up(self, p: int, y: int, last: bool):
        if y != SELLER_START:
            return 1, 1.0, SELLER_START - y
        if (self.good < 2 and not last and self.short_amount[p] != self.units[p] and self.best_bid >= 0xC8):
            w = u8(self.short_amount[p] - self.units[p])
            if w:
                self.wants[p] = w
                return 0, 0, 0
        self.out[p] = 1
        return 0, 0, 0

    def _strategy_seller(self, p, y, here, plan, f, start_ask):
        (sell, n, store_units, reservation, mode), (sp, _bp, premium, ruthless) = plan
        traded = self.units[p]
        if self.out[p] or traded >= n or n == 0:
            return (1, 1.0, SELLER_START - y) if y < SELLER_START else (0, 0, 0)
        step = self.price_step
        floor = self.store_bid if traded < store_units else max(reservation, self.store_bid)
        if mode == "squeeze" and self.store_empty:
            target = max(floor, int(start_ask + premium * f))
            target = min(target, self.base_price + TOP * step)
        else:
            top = self.base_price + SELLER_START * step
            target = floor + (top - floor) * f ** sp
        if here > target + step - 1 and y > 0:
            return -1, 1.0, max(1, int((here - target) // step))
        if here < target and y < SELLER_START:
            return 1, 1.0, max(1, int(-(-(target - here) // step)))
        return 0, 0, 0

    def _strategy_buyer(self, p, y, here, plan, f):
        (sell, n, _su, reservation, mode), (_sp, bp, _premium, _r) = plan
        traded = self.units[p]
        if self.out[p] or self.broke[p] or traded >= n or n == 0:
            return (-1, 1.0, y - BUYER_START) if y > BUYER_START else (0, 0, 0)
        step = self.price_step
        most = min(reservation, self.spendable[p])
        sellers = any(self.seller[r] and not self.out[r] for r in range(4) if r != p)
        store_has = not self.store_empty
        if mode == "corner" or (store_has and not sellers):
            target = most
        elif store_has and self._store_stock <= self.total_short + n:
            target = most
        else:
            target = self.store_bid + (most - self.store_bid) * (1 - f) ** bp
        if here + step <= target and (y < TOP or self.store_empty):
            return 1, 1.0, max(1, int((target - here) // step))
        if here > most:
            return -1, 1.0, max(1, int(-(-(here - most) // step)))
        return 0, 0, 0

    # ------------------------------------------------------------ trades
    def _buyer_keeps(self, p, price, plans) -> bool:
        if self.broke[p] or self.out[p]:
            return False
        if self._money(p) < price or self.spendable[p] < price:
            return False
        plan = plans[p]
        if plan is None:
            return self.wants[p] > 0
        pl = plan[0]
        return self.units[p] < pl[1] and price <= min(pl[3], self.spendable[p])

    def _seller_keeps(self, p, price, plans) -> bool:
        if self.out[p] or self._goods(p) == 0:
            return False
        plan = plans[p]
        if plan is None:
            return self.wants[p] > 0
        pl = plan[0]
        if self.units[p] >= pl[1]:
            return False
        floor = self.store_bid if self.units[p] < pl[2] else max(pl[3], self.store_bid)
        return price >= floor

    def _match(self, pos, plans, seller, store_buys, f) -> bool:
        """Units change hands if the best bid meets the best ask (or a line)."""
        base = self.base_price
        step = self.price_step
        buyer = asker = -1
        best_bid = -1
        best_ask = 1 << 30
        order = self.colony.turn_order
        for j in range(3, -1, -1):
            p = order[j]
            y = pos[p]
            if seller[p]:
                if self.out[p] or y > TOP:
                    continue
                price = base + y * step
                if price < best_ask:
                    best_ask, asker = price, p
            else:
                if self.out[p] or self.broke[p] or y < 0:
                    continue
                price = base + y * step
                if price > best_bid:
                    best_bid, buyer = price, p
        self.best_bid = max(best_bid, self.store_bid)
        if buyer >= 0 and asker >= 0 and best_bid >= best_ask:
            price = best_ask
            if self._money(buyer) < price:
                return False
            return self._run_trade(1, buyer, asker, price, plans, pos) > 0
        if buyer >= 0 and not self.store_empty and best_bid >= self.store_ask:
            return self._run_trade(0xFF, buyer, -1, self.store_ask, plans, pos) > 0
        if asker >= 0 and store_buys and self.store_bid >= best_ask:
            return self._run_trade(0x80, -1, asker, self.store_bid, plans, pos) > 0
        return False

    def _run_trade(self, kind, b, a, price, plans, pos) -> int:
        c = self.colony
        g = self.good
        n = 0
        self.trade_kind = kind
        self.buyer, self.asker = b, a
        while True:
            if b >= 0 and not self._buyer_keeps(b, price, plans):
                break
            if a >= 0 and not self._seller_keeps(a, price, plans):
                break
            if kind == 0xFF and self._store_stock == 0:
                break
            # one unit
            if b >= 0:
                self._set_goods(b, self._goods(b) + 1)
                self.units[b] += 1
                if self.total_short:
                    self.total_short -= 1
                self.wants[b] = u8(self.wants[b] - 1)
                self._set_money(b, self._money(b) - price)
            if kind == 0xFF:
                self._store_stock = self._store_stock - 1
                if self._store_stock == 0:
                    self.store_empty += 1
            if a >= 0:
                if kind == 0x80 and self._store_stock != 0xFF:
                    self._store_stock = self._store_stock + 1
                left = self._goods(a) - 1
                self._set_goods(a, left)
                self.units[a] += 1
                if self.store_stock_ai:
                    self.store_stock_ai -= 1
                self.wants[a] = u8(self.wants[a] - 1)
                self._set_money(a, self._money(a) + price)
                if left == 0:
                    self.out[a] = 1
                elif g < 2 and left == self.need[a] and (self.level == 0 or plans[a] is None):
                    self.out[a] = 1
            self._set_spendable()
            if b >= 0 and self.spendable[b] < price:
                self.wants[b] = 0
                self.broke[b] = 1
            if self.units_traded != 0xFF:
                self.units_traded += 1
                self.trade_price_sum = (self.trade_price_sum + price) & 0xFFFF
            self._note("unit", buyer=b, seller=a, price=price, frame=0)
            n += 1
            if kind == 0xFF and self._store_stock == 0:
                break
            if n > 300:
                break
        # after the trade (GoodsAuction._after_trade)
        if n:
            self.trade_kind = 0
            if self.computers and g < 2:
                self._set_eagerness(3)
                if a >= 0 and plans[a] is None and self.wants[a] and not self.stubborn[a]:
                    m = 0x41 - (self.best_bid >> 1)
                    if m >= 0 and self.rand.randrange(100) < m:
                        self.stubborn[a] += 1
            # the traders who stopped go back to their start
            if a >= 0 and (self.out[a] or (plans[a] is None and self.wants[a] == 0)):
                pos[a] = SELLER_START
            if b >= 0 and (self.broke[b] or (plans[b] is None and self.wants[b] == 0)):
                pos[b] = BUYER_START
        else:
            # nobody would trade at this price: the one who cannot steps back
            if a >= 0 and not self._seller_keeps(a, price, plans):
                pos[a] = min(SELLER_START, pos[a] + 1)
                if plans[a] is None and self.wants[a] == 0:
                    self.out[a] = self.out[a] or 0
            if b >= 0 and not self._buyer_keeps(b, price, plans):
                pos[b] = max(BUYER_START, pos[b] - 1)
                if plans[b] is None and (self.wants[b] == 0 or self._money(b) < price):
                    self.broke[b] = 1 if self._money(b) < price else self.broke[b]
        self.trade_kind = 0
        return n
