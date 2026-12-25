"""How a mod computer walks on the goods-auction board: its **temperament**.

The strategies (goods_auction.GoodsTrader, the ai_personalities genome
trader) decide *where* a computer wants to stand - a target price, never
beyond its limits; this module decides *how* it gets there, so the mod
computers do not all walk alike:

* **reaction** - board steps it waits after the start before its first move;
* **pace** - the share of board steps it walks (a slow walker skips some);
* **pauses** - now and then it stops for a few steps;
* **commitment** - having walked one way it turns round only after wanting
  to for ``commit`` steps in a row (no up-one-down-one);
* **lean** - a personal offset, in price steps, to the target *path* (a
  seller asks a little more or less on the way down; a buyer bids a little
  less or more on the way up). It fades out as the clock runs down and
  never moves a limit: the least a seller takes and the most a buyer pays
  stay the strategy's.
* **no lockstep** - a computer standing level with another trader on its own
  side, both about to step the same way, lets the other go first (one step).

Nothing of this applies when it matters: a trader whose price is beyond its
limit (a buyer above the most it pays, a seller below the least it takes:
``LIMIT``) or in a trade (the buyer or seller units are changing hands with)
moves exactly as the strategy says; one in a hurry (``HURRY``: a corner
buying the store out, and everybody in the last ``URGENT_TICKS`` of the
clock, and whoever is within two steps of the other side's best price: a
trade in reach) skips the reaction, pace, pauses and commitment, and only
lets a level neighbour stepping the same way go first (one step).

Randomness: a computer's temperament is drawn at the first goods auction of
a game from a stream of its own - a hash of the game's random generator's
state at that moment (read, never drawn from: the game's random sequence is
unchanged) and the seat - so a game replays exactly, and each auction's
reaction and pauses hash (game, seat, round, good, step). The hash
(``mix32``) is a few integer operations so the C engine can mirror it.

``LIVELINESS`` (0-100, the mods' ``temperament`` setting): how far the
temperaments spread; 0 is a plain walker (no reaction delay, full pace, no
pauses, no lean - only the commitment and the lockstep rule).
"""
from __future__ import annotations

from dataclasses import dataclass

from mule_game.world import auction as A

LIVELINESS = 50                 # (0-100) default spread of the temperaments
URGENT_TICKS = 12               # clock ticks left from which everybody walks as its strategy says
LEAN_STEPS = 1                  # the most a lean moves the target path (price steps, at liveliness 100)
COMMIT_STEPS = 2                # steps a reversal must be wanted (at liveliness 0)
MASK = 0xFFFFFFFF
HURRY, LIMIT = 1, 2             # Walker.step's ``urgent``: no dawdling / exactly as the strategy says


def configure(liveliness) -> None:
    """The mods' ``temperament`` setting (None: keep the default)."""
    global LIVELINESS
    if liveliness is not None:
        LIVELINESS = int(liveliness)


def mix32(x: int) -> int:
    """A 32-bit integer hash (lowbias32): the temperaments' random numbers."""
    x &= MASK
    x ^= x >> 16
    x = (x * 0x7FEB352D) & MASK
    x ^= x >> 15
    x = (x * 0x846CA68B) & MASK
    x ^= x >> 16
    return x


def hash_of(*parts: int) -> int:
    h = 0x9E3779B9
    for v in parts:
        h = mix32(h ^ (v & MASK))
    return h


def unit(*parts: int) -> float:
    """A number in [0, 1) from the parts."""
    return hash_of(*parts) / 4294967296.0


def game_seed(colony) -> int:
    """The game's temperament seed: set once, at the first goods auction a mod
    computer plans, from the game's random generator's state (not drawn)."""
    seed = colony.__dict__.get("_motion_seed")
    if seed is None:
        rng = colony.rng
        seed = hash_of(rng.first, rng.second, rng.draws, *rng.table)
        colony.__dict__["_motion_seed"] = seed
    return seed


@dataclass
class Temperament:
    reaction: int = 0           # board steps before its first move (0-12)
    pace: float = 1.0           # share of steps it walks (0.55-1)
    pause_chance: float = 0.0   # chance a step starts a pause
    pause_steps: int = 0        # how long a pause lasts (steps)
    commit: int = COMMIT_STEPS  # steps a reversal must be wanted
    lean: float = 0.0           # price steps added to the target path (fades with the clock)


def temperament(seed: int, seat: int, liveliness: float, calm: float = 0.5, greed: float = 0.5) -> Temperament:
    """A computer's temperament for one game. ``calm`` (0-1, from its genes:
    patience) makes it slower to react and walk; ``greed`` (0-1) leans its
    prices its own way. ``liveliness`` (0-100) spreads them."""
    s = max(0.0, min(1.0, liveliness / 100))
    if s <= 0:
        return Temperament()

    def draw(k):
        return unit(seed, seat, 0x7E4, k)

    calm = max(0.0, min(1.0, 0.5 * calm + 0.5 * draw(1)))
    greed = max(0.0, min(1.0, 0.5 * greed + 0.5 * draw(2)))
    return Temperament(
        reaction=int(round(s * (1 + 9 * calm + 3 * draw(3)))),
        pace=1.0 - s * 0.45 * (0.3 * draw(4) + 0.7 * calm),
        pause_chance=s * 0.05 * draw(5),
        pause_steps=1 + int(s * 4 * draw(6)),
        commit=COMMIT_STEPS + int(round(s * 2 * draw(7))),
        lean=s * LEAN_STEPS * (2 * greed - 1),
    )


class Walker:
    """One computer's walk in one goods auction (kept in its auction state)."""

    def __init__(self, auction, p: int, temper: Temperament, seed: int):
        self.t = temper
        self.key = (seed, p, auction.colony.round, auction.good)
        self.steps = 0
        self.last = 0               # the last way it walked: A.UP, A.DOWN or 0
        self.turn_wanted = 0
        self.pause = 0
        self.walked = 0.0
        self.held = 0               # steps in a row it let a level neighbour go first

    def lean(self, auction, f: float) -> float:
        """The temperament's offset to the target path in $ (fades with the clock)."""
        return self.t.lean * auction.price_step * f

    def ticks_left(self, auction) -> int:
        return auction.time_left if not auction.time_left & 0x80 else 0

    def step(self, auction, p: int, want: int, urgent: bool) -> int:
        """The move this board step, given what the strategy wants."""
        self.steps += 1
        if want not in (A.UP, A.DOWN):
            self.turn_wanted = 0
            return want
        in_trade = auction.trade_kind and p in (auction.buyer, auction.asker)
        if urgent == LIMIT or in_trade:
            self.last, self.turn_wanted = want, 0
            return want
        if urgent or self.ticks_left(auction) < URGENT_TICKS or self._trade_in_reach(auction, p, want):
            self.turn_wanted = 0
            return self._stagger(auction, p, want)
        t = self.t
        if self.steps <= t.reaction:
            return A.STILL
        if self.last and want != self.last:
            self.turn_wanted += 1
            if self.turn_wanted < t.commit:
                return A.STILL
        self.turn_wanted = 0
        if self.pause:
            self.pause -= 1
            return A.STILL
        if t.pause_chance and unit(*self.key, self.steps, 1) < t.pause_chance:
            self.pause = t.pause_steps - 1
            return A.STILL
        self.walked += t.pace
        if self.walked < 1:
            return A.STILL
        self.walked -= 1
        move = self._stagger(auction, p, want)
        if move != want:
            self.walked += 1            # (it walks the step later)
        return move

    def _stagger(self, auction, p: int, want: int) -> int:
        """Lets a level neighbour stepping the same way go first (one step)."""
        if self.held < 1 and self._level_neighbour_moves(auction, p, want):
            self.held += 1
            return A.STILL
        self.held = 0
        self.last = want
        return want

    @staticmethod
    def _trade_in_reach(auction, p: int, want: int) -> bool:
        """A step this way meets the other side's best price (or comes within a
        step of it): a trade is there to be had - no dawdling."""
        step = auction.price_step
        if auction.seller[p]:
            if want != A.DOWN or auction.buyer < 0:
                return False
            return auction._y_to_price(auction.y[p]) - 2 * step <= auction.best_bid
        if want != A.UP:
            return False
        ask = auction.best_ask
        return auction._y_to_price(auction.y[p]) + 2 * step >= ask

    @staticmethod
    def _level_neighbour_moves(auction, p: int, want: int) -> bool:
        """Another trader on its side, level with it, steps the same way this step
        (the computers decide from the last seat down: those above p already have)."""
        y = auction.y[p]
        for q in range(p + 1, auction.n):
            if auction.seller[q] != auction.seller[p] or auction.out[q] or auction.y[q] != y:
                continue
            if (auction.move[q] | auction.allowed[q]) == want:
                return True
        return False
