"""The C engine: the fast simulation's hot loops in C (an option beside the
Python fast path; ``play_game(..., engine="c")``, the tools' ``--engine c``).

What runs in C: each goods auction's trading - GoodsAuction._trade as
``sim.fast_auction.FastGoodsAuction._trade_flat`` runs it (the auctioneer,
the board, the clock, the original computer traders, every frame) in
``auction.c``. Everything else - the status and declaring steps
before it, the land auctions, the development turns, the strategies' plans -
is the Python code as it is. The Python code stays the reference: the C code
is the same statements in the same order (each C function names the Python
method it is), and ``tools/check_fastsim.py --engine c`` plays games both ways
and compares them step by step.

The random generator is shared: its table, positions and count go into C and
come back, so Python and C continue the same sequence.

The mods' strategies the C code knows move in C too (traders.c, filled in by
traders.py): the ai_personalities genome trader (GenomeStrategy, Spoiler,
Helper) and the cunning computer's GoodsTrader in the goods auctions, their
land-auction moves (GenomeStrategy.land_auction_move, LandBluff.move) once
their ``land_auction_limit`` has run in Python. Any other computer seat with
a strategy of its own (the mods' ``ComputerStrategy``) still decides in
Python, at the same frames: on its move the C loop calls back, the auction's
state is copied onto the Python auction object (and the colony), the
strategy's ``goods_move`` runs, and what it changed is copied back. During a
C-engine game the cunning computer's development planner runs in C as well
(kernels.py, planner.c). ``strategies_in_c(False)`` leaves all of them to
Python (the reference; ``tools/check_fastsim.py --py-strategies``).

Build the library with ``tools/build_c_engine.ps1`` (GCC); without it
``available()`` is False and ``unavailable_reason()`` says why (play_game falls
back to the Python fast path with a message).
"""
from __future__ import annotations

import operator
import os
import sys

from ..fast_auction import FastGoodsAuction, FastLandAuction
from . import traders
from ... import modding
from ...world import auction as A
from ...world.model import Good

_DIR = os.path.dirname(os.path.abspath(__file__))
_LIB_NAMES = ("mule_engine.dll", "libmule_engine.so", "mule_engine.so", "libmule_engine.dylib")
VERSION = 6
_LAYOUT = ("AuctionState", "TraderState", "FarmIn", "GenomeCtx", "MuleRng", "AiWorld")

ffi = None
lib = None
_reason = None


def _cdef() -> str:
    with open(os.path.join(_DIR, "mule_engine.h")) as f:
        text = f.read()
    return text.split("/* CDEF-START */", 1)[1].split("/* CDEF-END */", 1)[0]


def _load() -> None:
    global ffi, lib, _reason
    if lib is not None or _reason is not None:
        return
    try:
        import cffi
    except ImportError:
        _reason = "cffi is not installed (pip install cffi)"
        return
    path = next((os.path.join(_DIR, n) for n in _LIB_NAMES if os.path.exists(os.path.join(_DIR, n))), None)
    if path is None:
        _reason = ("the C engine is not built (run tools/build_c_engine.ps1; "
                   f"no {_LIB_NAMES[0]} in {_DIR})")
        return
    try:
        f = cffi.FFI()
        f.cdef(_cdef())
        loaded = f.dlopen(path)
        if loaded.mule_engine_version() != VERSION:
            _reason = f"{path} is out of date (rebuild it with tools/build_c_engine.ps1)"
            return
        wrong = [name for i, name in enumerate(_LAYOUT) if loaded.mule_engine_layout(i) != f.sizeof(name)]
        if wrong:
            _reason = (f"{path} does not match mule_engine.h ({', '.join(wrong)}): "
                       "rebuild it with tools/build_c_engine.ps1")
            return
    except Exception as exc:                            # noqa: BLE001
        _reason = f"the C engine could not be loaded: {exc!r}"
        return
    ffi, lib = f, loaded


def strategies_in_c(on: bool) -> None:
    """Whether the C engine also runs the mods' strategies it knows in C (the
    goods traders, traders.c; the default) or leaves every strategy to Python
    (the reference: tools/check_fastsim.py --py-strategies compares the two)."""
    from . import kernels
    traders.enabled = kernels.enabled = bool(on)


def library():
    """The loaded library, or None when it is not built."""
    _load()
    return lib


def available() -> bool:
    """Whether the C library is built and loads."""
    _load()
    return lib is not None


def unavailable_reason() -> str | None:
    _load()
    return _reason


# ---------------------------------------------------------------- the random generator
def rng_to_c(rng, c) -> None:
    ffi.memmove(c.table, bytes(rng.table), 55)
    c.first, c.second, c.draws = rng.first, rng.second, rng.draws


def rng_from_c(c, rng) -> None:
    rng.table[:] = ffi.unpack(c.table, 55)
    rng.first, rng.second, rng.draws = c.first, c.second, c.draws


# ---------------------------------------------------------------- the auction's state
# GoodsAuction's attributes the C code changes (the same names in AuctionState)
_ARRAYS = ("y", "out", "top_y", "floor_y", "in_market", "price", "move", "allowed", "units", "wants",
           "chance", "stubborn", "broke", "held_out", "spendable", "reserve", "collusion_wait", "done_flag",
           "ready")
_SCALARS = ("store_empty", "store_side", "best_bid", "best_ask", "buyer", "asker", "trade_kind",
            "market_kind", "patience", "total_short", "store_stock_ai", "scarce", "price_line_top",
            "bottom_y", "move_limit", "hold_count", "side_balance", "best_trader", "marker_shown",
            "collusion_on", "collusion_started", "collusion_count", "collusion_timer", "trade_seller",
            "time_left", "clock_period", "clock_wait", "clock_paused", "board_frame", "board_ack",
            "lines_ack", "board_busy", "signal_delay", "trade_hold", "seller_wait", "buyer_wait",
            "trade_speed", "trade_tick", "second_ticks", "units_traded", "trade_price_sum",
            "units_this_trade", "trade_level", "bid_line", "ask_line", "cleanup", "ai_first",
            "price_step", "base_price", "store_bid", "store_ask", "frames")
# LandAuction's own
_LAND_SCALARS = ("message_done", "calc_b", "bid_line_old", "sound_count", "winner", "sale_price", "start_price")
_PHASES = ("setup", "bid", "sold")
# the fast path's own (Python name, C name)
_PRIVATE = (("_lines_left", "lines_left"), ("_clock_inner", "clock_inner"), ("_drew", "drew"),
            ("_wait_kind", "wait_kind"))


_index = None


def _fields():
    """Where each copied int field of AuctionState is (an index into the struct
    as ints): (attribute names, their indexes; the arrays (name, first
    index); the private (Python, index) pairs)."""
    global _index
    if _index is None:
        scalars = [n for n in _SCALARS if n != "frames"]
        types = dict(ffi.typeof("AuctionState").fields)
        if any(types[n].type.cname != "int" for n in scalars + [cn for _py, cn in _PRIVATE]) \
                or any(types[n].type.cname != "int[4]" for n in _ARRAYS):
            raise RuntimeError("AuctionState: a copied field is not an int")
        _index = (tuple(scalars), tuple(ffi.offsetof("AuctionState", n) // 4 for n in scalars),
                  tuple((n, ffi.offsetof("AuctionState", n) // 4) for n in _ARRAYS),
                  tuple((py, ffi.offsetof("AuctionState", cn) // 4) for py, cn in _PRIVATE),
                  operator.attrgetter(*scalars), operator.attrgetter(*_ARRAYS))
    return _index


def _ints(st):
    """The state as a writable array of ints (the struct's own memory)."""
    return memoryview(ffi.buffer(st)).cast("B").cast("i")


def _to_c(a, st, land: bool) -> None:
    """The auction (and the colony) into the C state (all but the fixed inputs)."""
    c = a.colony
    names, where, arrays, private, get_scalars, get_arrays = _fields()
    mv = _ints(st)
    for i, v in zip(where, get_scalars(a)):
        mv[i] = v
    for (name, i), lst in zip(arrays, get_arrays(a)):
        mv[i], mv[i + 1], mv[i + 2], mv[i + 3] = lst[0], lst[1], lst[2], lst[3]
    for py, i in private:
        mv[i] = getattr(a, py)
    st.frames = a.frames
    log = a.trade_log
    st.trade_log_len = min(len(log), 8)
    for i, code in enumerate(log[:8]):
        st.trade_log[i] = code
    me = a._me
    st.me_timer, st.me_sleeping = me.timer, int(me.sleeping)
    st.money = [pl.money for pl in c.players]
    if land:
        for name in _LAND_SCALARS:
            setattr(st, name, int(getattr(a, name)))
        st.phase = _PHASES.index(a.phase)
        st.land_price = c.store.land_price
    else:
        key = a._good_key
        st.goods = [pl.goods[key] for pl in c.players]
        st.stock = c.store.stock[key]
        st.store_price = c.store.price[key]
    rng_to_c(c.rng, st.rng)


def _colony_from_c(st, a) -> None:
    """What the C code changes in the colony: money; goods and the store's stock
    (goods), the land price (land)."""
    c = a.colony
    money = st.money
    for p, pl in enumerate(c.players):
        pl.money = money[p]
    if st.land:
        c.store.land_price = st.land_price
    else:
        key = a._good_key
        goods = st.goods
        for p, pl in enumerate(c.players):
            pl.goods[key] = goods[p]
        c.store.stock[key] = st.stock


def _from_c(st, a) -> None:
    """The C state onto the auction (and the colony), as the Python fast path
    would have it at this point."""
    c = a.colony
    names, where, arrays, private, _gs, _ga = _fields()
    mv = _ints(st)
    for name, i in arrays:
        getattr(a, name)[:] = mv[i:i + 4].tolist()
    d = a.__dict__
    for name, i in zip(names, where):
        d[name] = mv[i]
    a.frames = st.frames
    for py, i in private:
        d[py] = mv[i]
    a._clock_inner = bool(a._clock_inner)
    a._drew = bool(a._drew)
    a.trade_log = list(st.trade_log)[:st.trade_log_len]
    me = a._me
    me.timer, me.sleeping = st.me_timer, bool(st.me_sleeping)
    _colony_from_c(st, a)
    if st.land:
        for name in _LAND_SCALARS:
            setattr(a, name, getattr(st, name))
        a.phase = _PHASES[st.phase]
    else:
        c.store.price[a._good_key] = st.store_price
    rng_from_c(st.rng, c.rng)


# While an auction runs in C with a strategy seat, the auction object is a
# "live" one (its class is swapped to a subclass): its scalar attributes read
# and write the C state directly, and an array (auction.y, .allowed ...) is
# copied into a Python list the first time a strategy looks at it during its
# call and copied back after the call - a strategy's call costs only what it
# looks at. The colony's money, goods, stock and land price are copied to
# Python when the C code changed them, the random generator when it drew.
def _scalar(name):
    return property(operator.attrgetter("_c_st." + name),
                    lambda self, v: setattr(self._c_st, name, int(v)))


def _array(name):
    def get(self):
        lists = self._c_lists
        lst = lists.get(name)
        if lst is None:
            lst = lists[name] = list(getattr(self._c_st, name))
        return lst

    def put(self, v):
        self._c_lists[name] = list(v)
    return property(get, put)


def _live_namespace(land: bool) -> dict:
    ns = {name: _scalar(name) for name in _SCALARS}
    ns.update({py: _scalar(cn) for py, cn in _PRIVATE})
    ns.update({name: _array(name) for name in _ARRAYS})
    ns["trade_log"] = property(lambda self: list(self._c_st.trade_log)[:self._c_st.trade_log_len])
    if land:
        ns.update({name: _scalar(name) for name in _LAND_SCALARS})
        ns["phase"] = property(lambda self: _PHASES[self._c_st.phase])
    return ns


_LIVE: dict = {}


def _live_class(cls, land: bool):
    live = _LIVE.get(cls)
    if live is None:
        live = _LIVE[cls] = type("Live" + cls.__name__, (cls,), _live_namespace(land))
    return live


_active: list = []          # the auctions running in C (innermost last), for the callback
_callback = None


def _ask(st, p, kind):
    """The strategy of seat p, called from C at the same point as in Python:
    kind 0 ``goods_move`` (GoodsAuction._strategy_move), 1
    ``land_auction_move``, 2 ``land_auction_limit`` (LandAuction._set_spendable).
    The strategy sees the auction (and the colony) as the Python fast path has
    them then."""
    a = _active[-1]
    try:
        if st.colony_changed:
            _colony_from_c(st, a)
            st.colony_changed = 0
        rng = a.colony.rng
        crng = st.rng
        if crng.draws != rng.draws:
            rng_from_c(crng, rng)
        strategy = a.strategies[p]
        if kind == 0:
            answer = strategy.goods_move(a, p)
        elif kind == 1:
            answer = strategy.land_auction_move(a, p)
        else:
            answer = strategy.land_auction_limit(a, p, st.cb_arg)
            traders.fill_land(a, p, st)         # (its moves in C from here, if traders.c has them)
        lists = a._c_lists
        if lists:
            for name, lst in lists.items():
                setattr(st, name, lst)
            a._c_lists = {}
        if rng.draws != crng.draws:          # (a strategy drew random numbers)
            rng_to_c(rng, crng)
        if answer is None:
            return 0
        st.cb_value = int(answer)
        return 1
    except BaseException:                               # noqa: BLE001
        a._c_error = sys.exc_info()
        return -2


def _new_state(a, land: bool):
    c = a.colony
    if a.humans:
        raise ValueError("the C engine is for computer players only")
    st = ffi.new("AuctionState *")
    st.land = int(land)
    st.good, st.level, st.round, st.last_round = a.good, a.level, c.round, c.last_round
    st.ai_random = a.ai_random
    st.period = a._period
    st.has_strategy = [int(s is not None) | (2 if modding.strategy_flag(s, "human_critical_level") else 0)
                       | (4 if modding.strategy_flag(s, "human_broke_rule") else 0) for s in a.strategies]
    st.seller = [int(bool(x)) for x in a.seller]
    st.need = [int(x) for x in a.need]
    st.short_amount = [int(x) for x in a.short_amount]
    st.short_count = [int(x) for x in a.short_count]
    st.turn_order = list(c.turn_order)
    return st


def _run(a, st, land: bool, fn) -> None:
    """Run the C function on the state, with the strategies' callback and the
    live auction object if a seat has a strategy; then the state back onto
    the auction and the colony."""
    global _callback
    a._c_error = None
    cls = a.__class__
    if traders.needs_python(st, a.strategies) if not land else any(st.has_strategy):
        if _callback is None:
            _callback = ffi.callback("int(AuctionState *, int, int)", _ask)
        st.strategy_move = _callback
        a._c_st, a._c_lists = st, {}
        a.__class__ = _live_class(cls, land)
    _active.append(a)
    try:
        err = fn(st)
    finally:
        _active.pop()
        a.__class__ = cls
        a._c_st = a._c_lists = None
    _from_c(st, a)
    if err == 1 and a._c_error is not None:
        raise a._c_error[1].with_traceback(a._c_error[2])
    if err:
        raise RuntimeError({2: "the auction does not end", 3: "too many units for the C engine's log"}.get(
            err, f"C engine error {err}"))
    # the jobs the Python path would have stopped by now
    places = a.jobs.places
    for i in range(1, len(places)):
        places[i] = None
    a.clock_job = a.board_job = None


def _fits(a) -> bool:
    """The C engine's auctions have the original's four seats, all computers."""
    return getattr(a, "n", 4) == 4 and len(a.colony.players) == 4 and not a.humans


# ---------------------------------------------------------------- the goods auction
def run_goods_trade(a) -> None:
    """FastGoodsAuction._trade_flat in C (to the end of its cleanup, then _finish)."""
    _load()
    if lib is None:
        raise RuntimeError(_reason)
    st = _new_state(a, False)
    st.reserve = [int(x) for x in a.reserve]
    a.price_step = A.PRICE_STEP_TABLE[a.good]
    a.phase = "trade"
    _to_c(a, st, False)
    backs = traders.fill(a, st)
    _run(a, st, False, lib.mule_goods_trade)
    traders.read_back(backs)
    if a.trace:
        # (only the "unit" notes, the ones the sim's records use)
        kind = a.trade_kind
        log = st.unit_log
        for i in range(st.unit_count):
            b, s, price, a.trade_kind = log[4 * i], log[4 * i + 1], log[4 * i + 2], log[4 * i + 3]
            a.trace(a, "unit", {"buyer": b, "seller": s, "price": price})
        a.trade_kind = kind
    a._finish()


class CGoodsAuction(FastGoodsAuction):
    """FastGoodsAuction with its trading in C (``run_goods_trade``)."""

    def _trade_flat(self, me) -> None:
        if not _fits(self):
            return super()._trade_flat(me)
        run_goods_trade(self)


# ---------------------------------------------------------------- the land auction
def run_land_auction(a) -> None:
    """A whole land auction of the colony's plot in C (LandAuction._auctioneer,
    as FastLandAuction runs it): the plot's new owner, the money, the land
    price."""
    _load()
    if lib is None:
        raise RuntimeError(_reason)
    a.seller = [False] * 4              # (the auctioneer's first frame; no selling player)
    a.role = [0] * 4
    st = _new_state(a, True)
    st.values = [int(v) for v in a.values]
    st.land_default_price = A.LAND_DEFAULT_PRICE
    st.land_price_step = A.PRICE_STEP_TABLE[5]
    traders.land_slots(a, st)
    _to_c(a, st, True)
    _run(a, st, True, lib.mule_land_auction)
    w = a.winner
    if w >= 0:
        a.plot.owner = a.colony.players[w]
    a.done = True
    a.frames += 1


class CLandAuction(FastLandAuction):
    """FastLandAuction run in C (``run_land_auction``); a plot a player sells (or
    a trace) runs the Python way."""

    def run(self, limit: int = 200000):
        if self.selling_player >= 0 or self.trace is not None or self.frames or not _fits(self):
            return super().run(limit)
        run_land_auction(self)
        return self


def auction_classes():
    """(goods auction class, land auction class) of the C engine, or None if it
    is not available."""
    return (CGoodsAuction, CLandAuction) if available() else None
