"""Goods auctions: what to trade (``plan``) and how to move on the board
(``GoodsTrader.move``), with the two market tactics.

How the board works (world/auction.py ``GoodsAuction``): sellers stand at the
top and walk down (cheaper), buyers stand at the bottom and walk up (dearer);
a unit changes hands while the highest buyer stands at or above the lowest
seller, at the seller's price, one unit after another until one of them
steps back. The store buys at its bottom line and sells at its top line
while it has stock. When the store is out of a good, a buyer pushing at the
top raises the whole price scale.

Each smart trader has a **target price** and walks towards it, one step per
board step. A seller's target starts high and comes down over the auction
clock to its **reservation** (the least it takes); a buyer's starts at the
store's bid and rises to the most it pays. So it never sells cheaper or buys
dearer than it has to, and buyers who want the units have to come to it.

**Market corner** (``MarketCorner``). Food and energy: when the store has
only a little left and the rivals are short of it (more so when its price is
rising), the smart player turns buyer and buys the store out first thing -
even with a surplus of its own - so the rivals cannot buy it here (an energy
shortage switches their M.U.L.E.s off, a food shortage cuts their turn) and
have to buy from it next round. Humans are left short first: the corner is
weighed by how short the humans are, then the computers.

**Shortage squeeze** (``ShortageSqueeze``). Food and energy, the store out of
it, a buyer short: the smart seller stands at the top while the buyers walk
the price scale up, comes down to them only at a high price (the price at the
start plus a premium that shrinks as the clock runs down), and keeps selling
there unit after unit. Smart sellers never undercut each other: they all aim
at the same price (on ``ruthless`` only the one with most to sell comes down;
the others wait above it).

Minerals: smithore and crystite held count in the score at the store's
price, so selling to the store at its price gains nothing. A smart player
sells them to players only above that, to the store only what it needs for
cash (or what would spoil above 50 units) - all of it once the store pays
a fair price (money now buys M.U.L.E.s and land), crystite when the store
pays more than crystite usually fetches. On ``ruthless`` it keeps its smithore
from the store while the store is short of M.U.L.E.s (no smithore, no new
M.U.L.E.s for the humans). In the last round it sells nothing below the price
the score counts and buys nothing.
"""
from __future__ import annotations

from dataclasses import dataclass

from mule_game.world import auction as A
from mule_game.world.model import Good

from . import market
from . import motion
from . import valuation as v

FULL_CLOCK = 0x46
PUSH_PATIENCE = 120            # squeeze: frames to wait for the next push up the scale
CASH_TARGET = 500              # money a smart player likes to have after the auctions
SQUEEZE_PREMIUM = {"sharp": 35, "ruthless": 70}
CORNER_BUDGET = {"sharp": 0.30, "ruthless": 0.45}   # share of money a corner may cost
CORNER_STOCK_SLACK = 4         # corner when the store has at most the rivals' shortage + this
PLAYER_MARKUP = 6              # minerals: sell to players at least this above the store's price
SMITHORE_CASH_IN = 45         # sell all smithore to the store from this price
FEW_MULES = 6                  # ruthless: the store is short of M.U.L.E.s below this
MINERAL_TIMING = True          # sell minerals when the store pays what keeping them is worth (market.py)
SELL_RATIO = 0.95              # ... sell from this share of the keep value
SPECULATE = True               # buy minerals to hold when they are worth more later
SPEC_EDGE = 12                 # ... at least this much below their worth
SPEC_BUDGET = 0.5              # ... with at most this share of the money above CASH_TARGET
ORE_CORNER = False             # smithore safe from the pirates: buy it up so the store builds no M.U.L.E.s
ORE_CORNER_EDGE = 4            # ... paying at most this above the store's bid
ORE_CORNER_KEEP = 600          # ... keeping this money (M.U.L.E.s of its own)
ORE_CORNER_FROM = 2            # ... from this round on
BID_WAIT = True                # bids climbing: hold back and sell late (BidWatch)
BID_WAIT_RISE = 3              # ... the best bid has risen this many steps
BID_WAIT_WINDOW = 12           # ... over this many board steps
BID_WAIT_MARGIN = 6            # ... clock ticks spare beyond the walk down


@dataclass
class Plan:
    """What a smart computer wants from one goods auction."""
    sell: bool
    units: int = 0             # units to trade
    store_units: int = 0       # (seller) of those, how many it would sell to the store
    reservation: int = 0       # seller: the least it takes; buyer: the most it pays
    mode: str = "trade"        # "trade", "corner", "squeeze"


def store_lines(auction) -> tuple[int, int]:
    """The store's buying and selling price for this auction (as the auction
    will set them; known before the trading starts)."""
    price = auction.colony.store.price[Good(auction.good)]
    step = A.PRICE_STEP_TABLE[auction.good]
    if auction.good >= 2:
        bid = price & 0xFFFC if step != 1 else price
        bid = max(bid, step * 4)
    else:
        bid = price - 15
    return bid, bid + 35 * step


def shortfall(auction, r: int, extra: int = 0) -> int:
    return max(0, auction.need[r] + extra - auction._goods(r))


def price_at(auction, y: int) -> int:
    """The price a trader standing at `y` offers (below the store's bid line, a
    buyer is not in the market: counted as bidding less than the store)."""
    if y > auction.bottom_y:
        return auction.store_bid - ((y - auction.bottom_y + 1) // 2) * auction.price_step
    return auction._y_to_price(y)


class MarketCorner:
    """Buy the store out of food or energy the rivals need (see the module docstring)."""

    def __init__(self, level: str):
        self.level = level

    def units(self, auction, p: int) -> int:
        colony = auction.colony
        if auction.good >= 2 or colony.round >= colony.last_round:
            return 0
        stock = colony.store.stock[Good(auction.good)]
        if stock == 0:
            return 0
        rivals = [r for r in range(auction.n) if r != p]
        humans_short = sum(shortfall(auction, r) for r in rivals if not colony.players[r].is_computer)
        rivals_short = sum(shortfall(auction, r) for r in rivals)
        before = v.memory(colony).get(("price", auction.good, colony.round - 1))
        rising = before is not None and colony.store.price[Good(auction.good)] > before
        slack = CORNER_STOCK_SLACK + (4 if rising else 0) + (4 if humans_short else 0)
        if rivals_short == 0 or stock > rivals_short + slack:
            return 0
        _bid, ask = store_lines(auction)
        if stock * ask > CORNER_BUDGET[self.level] * colony.players[p].money:
            return 0
        return stock


class ShortageSqueeze:
    """The seller's price when the store is out and buyers are short."""

    def __init__(self, level: str):
        self.level = level

    @staticmethod
    def applies(auction, p: int) -> bool:
        colony = auction.colony
        if auction.good >= 2 or colony.store.stock[Good(auction.good)]:
            return False
        return any(shortfall(auction, r) for r in range(auction.n) if r != p)

    def target(self, auction, start_ask: int, f: float) -> int:
        return int(start_ask + SQUEEZE_PREMIUM[self.level] * f)


def plan(auction, p: int, level: str, corner: MarketCorner | None) -> Plan:
    """What player p trades in this auction (see the module docstring)."""
    colony = auction.colony
    player = colony.players[p]
    good = Good(auction.good)
    have = auction._goods(p)
    last = colony.round >= colony.last_round
    bid, ask = store_lines(auction)
    price = colony.store.price[good]
    if good < 2:
        keep = auction.need[p] + 1
        if good is Good.FOOD and colony.round % 4 == 0:
            keep += 1                                   # the food need goes up after this auction
        surplus = have - keep
        bought_out = corner.units(auction, p) if corner is not None else 0
        if bought_out:
            return Plan(False, bought_out + max(0, -surplus), reservation=ask, mode="corner")
        if surplus > 0:
            if last:
                return Plan(True, surplus, 0, reservation=price + 1)
            mode = "squeeze" if ShortageSqueeze.applies(auction, p) else "trade"
            return Plan(True, surplus, surplus, reservation=bid, mode=mode)
        if surplus < 0 and not last:
            # a shortage costs more than the store's price: food cuts the next turn (no
            # M.U.L.E.s installed), energy switches M.U.L.E.s off - pay up to that
            premium = v.SHORT_FOOD_PREMIUM if good is Good.FOOD else v.SHORT_ENERGY_PREMIUM
            return Plan(False, -surplus, reservation=max(ask, price + premium))
        return Plan(True, 0)
    # smithore and crystite
    if last:
        if have == 0:
            return Plan(False, 0)
        return Plan(True, have, 0, reservation=price + PLAYER_MARKUP)
    if (ORE_CORNER and good is Good.SMITHORE and market.pirate_good(colony) is not good
            and colony.round >= ORE_CORNER_FROM):
        # the store makes M.U.L.E.s of the smithore it gets: buy it at about its bid
        # (held smithore scores at the store's price, which rises when M.U.L.E.s run short)
        most = bid + ORE_CORNER_EDGE
        units = min(50 - have, max(0, player.money - ORE_CORNER_KEEP) // max(1, most))
        if units > 0:
            return Plan(False, units, reservation=most, mode="speculate")
    hold = market.mineral_hold_value(colony, good) if MINERAL_TIMING else 0.0
    spare = player.money - CASH_TARGET
    if SPECULATE and hold > bid + SPEC_EDGE and spare > 0:
        # cheap now, worth more later (pirates counted): buy to hold, below that worth
        most = int(hold - SPEC_EDGE)
        units = min(50 - have, int(spare * SPEC_BUDGET) // max(1, most))
        if units > 0:
            return Plan(False, units, reservation=most, mode="speculate")
    if have == 0:
        return Plan(False, 0)
    cash_units = -(-(CASH_TARGET - player.money) // max(1, bid)) if player.money < CASH_TARGET else 0
    store_units = max(cash_units, have - 50, 0)
    if MINERAL_TIMING:
        if bid >= hold * SELL_RATIO:
            store_units = have                      # the store pays what keeping it is worth
    else:
        if good is Good.CRYSTITE and bid >= v.expected_price(colony, good):
            store_units = have
        if good is Good.SMITHORE and bid >= SMITHORE_CASH_IN:
            store_units = have                      # money now buys M.U.L.E.s and land
    if (level == "ruthless" and good is Good.SMITHORE and colony.store.mules < FEW_MULES
            and any(not q.is_computer for q in colony.players)):
        store_units = max(0, have - 50) if player.money >= CASH_TARGET // 2 else store_units
    reservation = bid + PLAYER_MARKUP
    if MINERAL_TIMING:
        reservation = max(reservation, int(hold * SELL_RATIO))
    return Plan(True, have, min(have, store_units), reservation=reservation)


def seller_step(auction, y: int, here: int, target: float, floor: int, step: int, trader=None) -> int:
    """A seller's step towards its target price: it stands at the board position
    just at or below the target - down while above it (never below ``floor``,
    the least it takes), up while a step up is still at or below it. Exactly
    one position lies in that band, so it never steps to and fro (it did, up
    one down one, while the target lay between two positions). Below
    ``floor`` the step up is urgent (``trader.urgent``: motion.LIMIT)."""
    if here > target and here - step >= floor and y < A.STORE_BID_Y:
        return A.DOWN
    if here + step <= target and y > A.SELLER_START_Y:
        if trader is not None and here < floor:
            trader.urgent = motion.LIMIT
        return A.UP
    return A.STILL


def buyer_step(auction, y: int, here: int, target: float, most: int, step: int, trader=None) -> int:
    """A buyer's step: up while the next step up is at or below its target, down
    (urgent) when above the most it pays, else it stands."""
    if here + step <= target and (y > A.STORE_ASK_Y or auction.store_empty):
        return A.UP
    if here > most:
        if trader is not None:
            trader.urgent = motion.LIMIT
        return A.DOWN
    return A.STILL


class BidWatch:
    """**Wait for the last minute while the bids climb** (``BID_WAIT``): a seller
    of food or energy (smithore with the store out of it) with units left, when
    the best player's bid has risen at least ``BID_WAIT_RISE`` steps over the
    last ``BID_WAIT_WINDOW`` board steps and not fallen since, and the buyers
    still on the board are short of more than the other sellers and the store
    can give them, stays where it is (above the bids) and lets them climb. It
    comes down once the bids stop rising, or when the clock has only the
    ticks left it takes to walk down to the best bidder (at its pace) plus a
    margin (``BID_WAIT_MARGIN``, twice that with other sellers about)."""

    def __init__(self):
        self.bids: list[int] = []

    def observe(self, auction) -> None:
        self.bids.append(auction.best_bid if auction.buyer >= 0 else 0)

    def holds(self, auction, p: int, left: int, walker=None) -> bool:
        good = auction.good
        if left <= 0 or good == Good.CRYSTITE or (good == Good.SMITHORE and not auction.store_empty):
            return False
        b = self.bids
        buyer = auction.buyer
        if len(b) < 2 or buyer < 0 or not b[-1]:
            return False
        recent = b[-BID_WAIT_WINDOW:]
        if b[-1] < max(recent) or b[-1] - recent[0] < BID_WAIT_RISE * auction.price_step:
            return False
        demand = sum(shortfall(auction, r) for r in range(auction.n)
                     if not auction.seller[r] and not auction.out[r]) if good < 2 else 0
        others = [r for r in range(auction.n) if r != p and auction.seller[r] and not auction.out[r]]
        supply = sum(max(0, auction._goods(r) - (auction.need[r] if good < 2 else 0)) for r in others)
        stock = 0 if auction.store_empty else auction.colony.store.stock[Good(good)]
        if good < 2 and demand <= supply + stock:
            return False
        pace = walker.t.pace if walker is not None else 1.0
        walk = max(0, auction.y[buyer] - auction.y[p]) // 2
        tick = max(1, A.auction_time(auction.colony))
        need = walk * 8 / max(0.3, pace) / tick + BID_WAIT_MARGIN * (2 if others else 1)
        ticks = auction.time_left if not auction.time_left & 0x80 else 0
        return ticks > need


class GoodsTrader:
    """One smart computer's moves in one goods auction."""

    def __init__(self, level: str, squeeze: ShortageSqueeze | None):
        self.level = level
        self.squeeze = squeeze
        self.plan: Plan | None = None
        self.start_ask = 0
        self.last_base = self.last_rise = 0       # the squeeze: when the scale last rose
        self.walker: motion.Walker | None = None  # how it walks (motion.py); None: as the strategy says
        self.watch = BidWatch() if BID_WAIT else None
        self.urgent = 0                           # (motion.HURRY / LIMIT, for the walker)

    def move(self, auction, p: int) -> int:
        plan = self.plan
        if plan is None:
            return A.STILL
        if not self.start_ask:
            self.start_ask = auction.store_ask
            self.last_base, self.last_rise = auction.base_price, auction.frames
        f = max(0.0, min(1.0, (auction.time_left if not auction.time_left & 0x80 else 0) / FULL_CLOCK))
        traded = auction.units[p]
        if self.watch is not None:
            self.watch.observe(auction)
        self.urgent = 0
        if plan.sell:
            want = self._sell(auction, p, plan, traded, f)
        else:
            want = self._buy(auction, p, plan, traded, f)
        if self.walker is None:
            return want
        return self.walker.step(auction, p, want, self.urgent)

    def _lean(self, auction, f: float) -> float:
        return self.walker.lean(auction, f) if self.walker is not None else 0.0

    # ------------------------------------------------------------ selling
    def _sell(self, auction, p: int, plan: Plan, traded: int, f: float) -> int:
        y = auction.y[p]
        if auction.out[p] or traded >= plan.units or plan.units == 0:
            return A.UP if y > A.SELLER_START_Y else A.STILL
        step = auction.price_step
        to_store = traded < plan.store_units
        floor = auction.store_bid if to_store else max(plan.reservation, auction.store_bid)
        if plan.mode == "squeeze" and self.squeeze is not None and auction.store_empty:
            target = max(floor, self.squeeze.target(auction, self.start_ask, f))
            # buyers can go no higher than the top line: while one of them pushes the
            # scale up there, wait; once nobody pushes, sell at the top line
            top_line = auction._y_to_price(A.STORE_ASK_Y)
            if auction.base_price != self.last_base:
                self.last_base, self.last_rise = auction.base_price, auction.frames
            pushing = auction.frames - self.last_rise < PUSH_PATIENCE
            if top_line >= target or not pushing:
                target = min(target, top_line)
            if self.level == "ruthless" and not self._first_squeezer(auction, p):
                target = max(target, auction._y_to_price(A.SELLER_START_Y))    # wait above the other
        else:
            top = auction._y_to_price(A.SELLER_START_Y)
            target = max(floor, floor + (top - floor) * f * f + self._lean(auction, f))
        here = price_at(auction, y)
        if p == auction.asker and auction.trade_kind in (1, 0x80) and here >= floor:
            return A.STILL                                  # units are changing hands: keep selling
        if (plan.mode == "trade" and self.watch is not None
                and self.watch.holds(auction, p, plan.units - traded, self.walker)):
            target = max(target, here)                      # bids climbing: let them (BidWatch)
        return seller_step(auction, y, here, target, floor, step, self)

    @staticmethod
    def _first_squeezer(auction, p: int) -> bool:
        """Ruthless collusion: among the smart sellers squeezing, the one with the
        most to sell comes down first."""
        best = max((r for r in auction.computers if auction.strategies[r] is not None and auction.seller[r]
                    and not auction.out[r]), key=lambda r: (auction._goods(r), r), default=p)
        return best == p

    # ------------------------------------------------------------ buying
    def _buy(self, auction, p: int, plan: Plan, traded: int, f: float) -> int:
        y = auction.y[p]
        if auction.out[p] or auction.broke[p] or traded >= plan.units or plan.units == 0:
            if auction.out[p]:
                auction.allowed[p] = A.DOWN         # (as the original's buyer: an out buyer leaves)
            return A.DOWN if y < A.BUYER_START_Y else A.STILL
        step = auction.price_step
        most = min(plan.reservation, auction.spendable[p])
        sellers = any(auction.seller[r] and not auction.out[r] for r in range(auction.n) if r != p)
        store_has = not auction.store_empty
        if plan.mode == "corner" or (store_has and not sellers):
            target = most                                   # straight to the store
        elif store_has and auction.colony.store.stock[Good(auction.good)] <= auction.total_short + plan.units:
            target = most                                   # it may run out: buy now
        else:
            target = auction.store_bid + (most - auction.store_bid) * (1 - f) ** 0.5
            target = min(most, target - self._lean(auction, f))
        if plan.mode == "corner":
            self.urgent = motion.HURRY                      # buy the store out first thing
        here = price_at(auction, y)
        if p == auction.buyer and auction.trade_kind in (1, 0xFF):
            return A.STILL if here <= most else A.DOWN
        return buyer_step(auction, y, here, target, most, step, self)
