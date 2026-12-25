"""The mods' goods traders the C engine moves itself (traders.c): which seats
qualify, their plan and parameters into the C state before an auction's
trading, and what the traders keep between moves back afterwards.

A seat qualifies when its strategy's ``goods_move`` (and the methods it
calls) are exactly the ones mirrored in traders.c:

* ai_personalities ``GenomeStrategy.goods_move`` / ``_sell`` / ``_buy``
  (``SpoilerStrategy`` inherits them; ``HelperStrategy._sell`` is mirrored);
* smart_ai ``SmartComputer.goods_move`` with a ``GoodsTrader`` (and its
  ``ShortageSqueeze``);
* for both their ``motion.Walker`` and ``goods_auction.BidWatch`` (what they
  keep is copied in and back).

Any other strategy - or one of these with a method overridden - is asked in
Python through the callback, as before. The mods are looked up in
``sys.modules`` only (this module imports none of them): a strategy object
of theirs exists only once its module is loaded.
"""
from __future__ import annotations

import sys

from . import mirrors

TRADER_PYTHON, TRADER_GENOME, TRADER_CUNNING, TRADER_NONE = 0, 1, 2, 3
MODES = {"trade": 0, "corner": 1, "squeeze": 2, "speculate": 3}

_GENOME_MOD = "mods.ai_personalities.strategies.strategy"
_HELPER_MOD = "mods.ai_personalities.strategies.helper"
_SMART_MOD = "mods.smart_ai"
_SMART_GOODS_MOD = "mods.smart_ai.goods_auction"

enabled = True          # (tests: False sends every strategy seat to Python)


def _genome_classes():
    m = sys.modules.get(_GENOME_MOD)
    if m is None:
        return None
    h = sys.modules.get(_HELPER_MOD)
    return m, (h.HelperStrategy if h is not None else None)


def _describe(strategy, a):
    """(kind, the Python state object the trader keeps (shared by seats with one
    strategy object), fill(t), read_back(t)) of a strategy's goods trader."""
    cls = type(strategy)
    found = _genome_classes()
    if found is not None:
        m, helper = found
        gs = m.GenomeStrategy
        if isinstance(strategy, gs) and cls.goods_move is gs.goods_move and cls._buy is gs._buy:
            helper_sell = helper is not None and cls._sell is helper._sell
            if (cls._sell is gs._sell or helper_sell) and mirrors.unchanged("genome_goods"):
                return _genome(strategy, a, m, helper_sell)
            return None
    smart = sys.modules.get(_SMART_MOD)
    goods = sys.modules.get(_SMART_GOODS_MOD)
    if smart is not None and goods is not None and isinstance(strategy, smart.SmartComputer):
        if cls.goods_move is not smart.SmartComputer.goods_move or not mirrors.unchanged("cunning_goods"):
            return None
        return _cunning(strategy, a, smart, goods)
    return None


_MOTION_MOD = "mods.smart_ai.motion"
BIDS_ROOM = 4096        # bids a BidWatch can see in one auction before its buffer runs round


def _walk_parts(walker, watch, goods):
    """(fill(t), read_back(t)) of a trader's Walker and BidWatch (either may be
    None), or None when they are not the mirrored classes."""
    motion = sys.modules.get(_MOTION_MOD)
    if walker is not None:
        if motion is None or type(walker) is not motion.Walker or type(walker.t) is not motion.Temperament:
            return None
        tm = walker.t
        key = walker.key
        if (len(key) != 4 or any(type(k) is not int for k in key)
                or type(tm.reaction) is not int or type(tm.pause_steps) is not int or type(tm.commit) is not int
                or type(walker.steps) is not int or type(walker.held) is not int
                or type(walker.turn_wanted) is not int or type(walker.pause) is not int
                or walker.last not in (0, 0x0D, 0x0E) or (motion.HURRY, motion.LIMIT) != (1, 2)):
            return None
    if watch is not None:
        if type(watch) is not goods.BidWatch or any(type(b) is not int for b in watch.bids):
            return None
    bids = None

    def fill(t):
        nonlocal bids
        t.has_walker = int(walker is not None)
        if walker is not None:
            tm = walker.t
            t.w_reaction, t.w_pace, t.w_pause_chance = tm.reaction, tm.pace, tm.pause_chance
            t.w_pause_steps, t.w_commit, t.w_lean = tm.pause_steps, tm.commit, tm.lean
            t.w_key = list(walker.key)
            t.w_steps, t.w_last, t.w_turn_wanted = walker.steps, walker.last, walker.turn_wanted
            t.w_pause, t.w_held, t.w_walked = walker.pause, walker.held, walker.walked
            t.urgent_ticks = motion.URGENT_TICKS
        t.has_watch = int(watch is not None)
        if watch is not None:
            from . import ffi
            t.bw_rise, t.bw_window, t.bw_margin = goods.BID_WAIT_RISE, goods.BID_WAIT_WINDOW, goods.BID_WAIT_MARGIN
            cap = len(watch.bids) + BIDS_ROOM
            bids = ffi.new("int[]", cap)
            bids[0:len(watch.bids)] = watch.bids
            t.bids, t.bids_n, t.bids_cap = bids, len(watch.bids), cap

    def read_back(t):
        if walker is not None:
            walker.steps, walker.last, walker.turn_wanted = t.w_steps, t.w_last, t.w_turn_wanted
            walker.pause, walker.held, walker.walked = t.w_pause, t.w_held, t.w_walked
        if watch is not None:
            n, cap = t.bids_n, t.bids_cap
            if n <= cap:
                watch.bids[:] = list(bids[0:n])
            else:       # (ran round: the last cap bids, all holds() looks at)
                watch.bids[:] = [bids[i % cap] for i in range(n - cap, n)]
    return fill, read_back


def _plain_plan(plan) -> bool:
    return all(type(x) is int and -2 ** 31 < x < 2 ** 31
               for x in (plan.units, plan.store_units, plan.reservation)) and isinstance(plan.sell, (bool, int))


def _genome(strategy, a, m, helper_sell: bool):
    state = m.auction_state(a, strategy).get("trade")
    if state is None:
        return TRADER_NONE, ("none", id(strategy)), None, None
    plan = state[0]
    g = strategy.g
    if type(plan) is not m.Plan or plan.mode not in MODES:
        return None
    if not _plain_plan(plan):
        return None
    share = bool(helper_sell and strategy.h["share_surplus"] > 0.5)
    if len(state) != 7:
        return None
    walk = _walk_parts(state[4], state[5], sys.modules.get(_SMART_GOODS_MOD))
    if walk is None:
        return None
    walk_fill, walk_back = walk

    def fill(t):
        t.sell, t.units, t.store_units, t.reservation = int(bool(plan.sell)), plan.units, plan.store_units, \
            plan.reservation
        t.mode = MODES[plan.mode]
        t.helper_share = int(share)
        t.push_patience = m.PUSH_PATIENCE
        t.start_ask, t.last_base, t.last_rise = state[1], state[2], state[3]
        t.full_clock = m.FULL_CLOCK
        t.sell_patience, t.buy_patience = g["sell_patience"], g["buy_patience"]
        t.squeeze_premium = g["squeeze_premium"]
        t.urgent = state[6]
        walk_fill(t)

    def read_back(t):
        state[1], state[2], state[3] = t.start_ask, t.last_base, t.last_rise
        state[6] = t.urgent
        walk_back(t)
    return TRADER_GENOME, state, fill, read_back


def _cunning(strategy, a, smart, goods):
    trader = smart._auction_state(a, strategy).get("trader")
    if trader is None:
        return TRADER_NONE, ("none", id(strategy)), None, None
    gt = goods.GoodsTrader
    plan = trader.plan
    if (type(trader) is not gt or plan is None or type(plan) is not goods.Plan or plan.mode not in MODES
            or (trader.squeeze is not None and type(trader.squeeze) is not goods.ShortageSqueeze)
            or not _plain_plan(plan)):
        return None
    premium = goods.SQUEEZE_PREMIUM.get(trader.level) if trader.squeeze is not None else 0
    if premium is None:
        return None
    walk = _walk_parts(trader.walker, trader.watch, goods)
    if walk is None:
        return None
    walk_fill, walk_back = walk

    def fill(t):
        t.sell, t.units, t.store_units, t.reservation = int(bool(plan.sell)), plan.units, plan.store_units, \
            plan.reservation
        t.mode = MODES[plan.mode]
        t.has_squeeze = int(trader.squeeze is not None)
        t.ruthless = int(trader.level == "ruthless")
        t.push_patience = goods.PUSH_PATIENCE
        t.start_ask, t.last_base, t.last_rise = trader.start_ask, trader.last_base, trader.last_rise
        t.full_clock = goods.FULL_CLOCK
        t.squeeze_premium = premium
        t.urgent = trader.urgent
        walk_fill(t)

    def read_back(t):
        trader.start_ask, trader.last_base, trader.last_rise = t.start_ask, t.last_base, t.last_rise
        trader.urgent = t.urgent
        walk_back(t)
    return TRADER_CUNNING, trader, fill, read_back


def fill(a, st) -> list:
    """The C traders of the auction's strategy seats into the C state; returns
    what to copy back after the run (``read_back``). A seat left to Python
    gets a slot of kind 0 (the callback)."""
    slots: dict[int, int] = {}
    backs = []
    for p, strategy in enumerate(a.strategies):
        if strategy is None:
            continue
        d = _describe(strategy, a) if enabled else None
        if d is None:
            slot = len(slots)
            slots[("python", p)] = slot
            st.trader[slot].kind = TRADER_PYTHON
            st.trader_slot[p] = slot
            continue
        kind, obj, fill_t, read_back = d
        key = id(obj) if kind != TRADER_NONE else obj
        slot = slots.get(key)
        if slot is None:
            slot = slots[key] = len(slots)
            t = st.trader[slot]
            t.kind = kind
            if fill_t is not None:
                fill_t(t)
                backs.append((read_back, t))
        st.trader_slot[p] = slot
    return backs


def needs_python(st, strategies) -> bool:
    """Whether a strategy seat is left to Python (the callback)."""
    return any(s is not None and st.trader[st.trader_slot[p]].kind == TRADER_PYTHON
               for p, s in enumerate(strategies))


def read_back(backs) -> None:
    for fn, t in backs:
        fn(t)


# ---------------------------------------------------------------- land auctions
TRADER_GENOME_LAND, TRADER_CUNNING_LAND = 4, 5
_SMART_LAND_MOD = "mods.smart_ai.land_auction"


def land_slots(a, st) -> None:
    """Each strategy seat's slot in a land auction: seats with one strategy
    object share one (as they share its state in Python); every slot asks
    Python until the seat's ``land_auction_limit`` has run (``fill_land``)."""
    first: dict = {}
    for p, strategy in enumerate(a.strategies):
        if strategy is None:
            continue
        slot = first.setdefault(id(strategy), p)
        st.trader_slot[p] = slot
        st.trader[slot].kind = TRADER_PYTHON


def fill_land(a, p: int, st) -> None:
    """After seat p's ``land_auction_limit`` (called from C): its land moves
    into C if its strategy's ``land_auction_move`` is one traders.c mirrors."""
    t = st.trader[st.trader_slot[p]]
    t.kind = TRADER_PYTHON
    if not enabled:
        return
    strategy = a.strategies[p]
    if any(not pl.is_computer for pl in a.colony.players):
        return
    cls = type(strategy)
    found = _genome_classes()
    from mule_game.world import auction as A
    if found is not None and isinstance(strategy, found[0].GenomeStrategy):
        m = found[0]
        if cls.land_auction_move is not m.GenomeStrategy.land_auction_move \
                or cls._rival_limit is not m.GenomeStrategy._rival_limit or not mirrors.unchanged("genome_land"):
            return
        state = m.auction_state(a, strategy)
        land = state.get("land")
        if land is None:
            return
        limit = land[0]
        rivals = state.get("rivals", {})
        kind, bluff = TRADER_GENOME_LAND, strategy.g["land_bluff"]
        safe = m.SAFE_TICKS
    else:
        smart = sys.modules.get(_SMART_MOD)
        la = sys.modules.get(_SMART_LAND_MOD)
        if smart is None or la is None or not isinstance(strategy, smart.SmartComputer) \
                or cls.land_auction_move is not smart.SmartComputer.land_auction_move \
                or not mirrors.unchanged("cunning_land"):
            return
        b = smart._auction_state(a, strategy).get("bluff")
        if b is None or type(b) is not la.LandBluff or not strategy.land:
            return
        limit = b.limit
        rivals = b.__dict__.get("_limits", {})
        kind, bluff = TRADER_CUNNING_LAND, 1.0 if b.bluff else 0.0
        safe = la.SAFE_TICKS
    if type(limit) is not int or not -2 ** 31 < limit < 2 ** 31:
        return
    for r in range(4):
        x = rivals.get(r)
        ok = type(x) is int and -2 ** 31 < x < 2 ** 31
        t.rival_known[r] = int(ok)
        t.rival_limit[r] = x if ok else 0
    t.land_limit = limit
    t.land_bluff = bluff
    t.safe_ticks = safe
    t.land_private_y, t.land_bid_line_y = A.LAND_PRIVATE_Y, A.LAND_BID_LINE_Y
    t.kind = kind
