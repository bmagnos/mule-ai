"""The computer players and the colony stock: what they think a share is
worth at the share auction, and their loans.

At the share auction
--------------------
A computer that trades (setting ``computers``) knows what a player could
know: the price, the colony's worth (the status screen's totals), its food
and energy, and the round events still to come (each happens a fixed number
of times a game, so the ones already seen tell what is left). It expects
the price ``HORIZON`` rounds on (at most the game's end)

    expected = price x (value / price) ** (1 - (1 - GAP_CLOSED) ** rounds)
               x (1 + the expected event shock, x its ``fear`` for bad news)

(value: the fundamental x the crash's damage x the drift till then; the
price closes only part of its gap to it a round: the market's mood lasts)

(after the last round: the price now, the game ends on it), with its own
bit of noise (``NOISE``: computers disagree, so they trade with each other).
It bids up to ``expected x (1 - edge)`` (less the fee) when that is above
the store's buying line, with up to ``budget`` of the money it has beyond
``reserve``; holding shares it sells, asking down to ``expected x (1 +
edge)``, when it expects them to fall. It knows nothing of a crash to come;
after one it sees the damage like everyone.

Who trades (setting ``computers``): ``off``; ``ai`` (the default): the
computers of the AI mods - the cunning computer (``smart_ai``) with a
steady style, each personality (``ai_personalities``) with a style from its
own genes (``spec_budget``: how much it puts in, ``spec_edge``: the gain
it wants, ``pirate_aversion``: its fear of bad news, ``cash_target``: what
it keeps); ``all``: the original computers too, cautiously.

The bank
--------
Only the computers of the AI mods borrow (the original computers know no
bank), once a round at its end (for the next round). A M.U.L.E. on an empty
plot earns, a round, about the colony's output per M.U.L.E. at the store's
prices; when that return, over the M.U.L.E.'s price and an average outfit,
beats the rate by the computer's margin, and at least two rounds are left,
it borrows what it lacks for a M.U.L.E. on each empty plot and the next
land grant's (over 4 rounds, or what fits). It repays early out of the
money beyond that need and its reserve. The spoiler borrows all it may
over the longest term every round (its debt sinks the colony's total).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from mule_game import modding
from mule_game.world.model import Good
from . import bank as B
from . import market as M

NOISE = 0.10                # each computer's own error on the expected price (log)
GAP_CLOSED = 0.35           # the share of the (log) gap to the value the price closes in a round
                            # (measured: 60 Standard games of the original computers, no crash)
HORIZON = 3                 # rounds ahead it looks (it holds a share a while)


@dataclass(frozen=True)
class Style:
    budget: float           # share of the money beyond the reserve it may put in
    edge: float             # expected gain (share of the price) it wants beyond the fee
    fear: float             # x the expected shock when that is bad news
    reserve: int            # money it keeps


CUNNING = Style(budget=0.4, edge=0.04, fear=1.0, reserve=300)
ORIGINAL = Style(budget=0.2, edge=0.08, fear=1.5, reserve=500)


def style_of(colony, player, who: str) -> Style | None:
    """How this computer trades, or None: it does not."""
    if not player.is_computer or who == "off":
        return None
    strategy = modding.computer_strategy(colony, player)
    if strategy is None:
        return ORIGINAL if who == "all" else None
    genes = getattr(strategy, "g", None)
    if isinstance(genes, dict):
        return Style(budget=0.1 + 0.6 * float(genes.get("spec_budget", 0.3)),
                     edge=0.02 + float(genes.get("spec_edge", 12)) / 400,
                     fear=0.5 + float(genes.get("pirate_aversion", 1.0)),
                     reserve=int(150 + 0.4 * float(genes.get("cash_target", 500))))
    return CUNNING


def expected_shock(colony) -> tuple[float, float]:
    """The round event shock to expect at the next update, (good news, bad
    news): every event left in the pool equally likely; none when the next
    round is the last."""
    if colony.round + 1 >= colony.last_round:
        return 0.0, 0.0
    pool = {e: n for e, n in colony.event_quota.items() if n > 0}
    total = sum(pool.values())
    if not total:
        return 0.0, 0.0
    good = sum(M.EVENT_SHOCK[e] * n for e, n in pool.items() if M.EVENT_SHOCK[e] > 0) / total
    bad = sum(M.EVENT_SHOCK[e] * n for e, n in pool.items() if M.EVENT_SHOCK[e] < 0) / total
    return good, bad


def expected_price(colony, m: M.Market, style: Style, volatility: str) -> float:
    """The price this computer expects a few rounds on (``HORIZON``, at most
    the game's end: a share is held a while; after the last round: the
    price now, the game ends on it)."""
    if colony.round >= colony.last_round:
        return float(m.price)
    scale = M.VOLATILITY.get(volatility, M.VOLATILITY["normal"])[-1]
    ahead = max(1, min(HORIZON, colony.last_round - colony.round))
    drift = (1 + M.DRIFT * (colony.round + ahead)) / (1 + M.DRIFT * colony.round)   # (the climb till then)
    value = max(1.0, M.fundamental(colony, m) * m.damage * drift)
    good, bad = expected_shock(colony)
    # (the price closes about GAP_CLOSED of its gap to the value a round)
    closed = 1 - (1 - GAP_CLOSED) ** ahead
    return m.price * (value / max(1, m.price)) ** closed * (1 + scale * (good + style.fear * bad))


def limits(colony, m: M.Market, style: Style, volatility: str, percent: int) -> tuple[int, int]:
    """(the most it pays, the least it takes) for a share now, with its own noise."""
    expected = expected_price(colony, m, style, volatility) * math.exp(m.rng.gauss(0.0, NOISE))
    cost = percent / 100
    return int(expected * (1 - style.edge - cost)), int(expected * (1 + style.edge + cost)) + 1


# ---------------------------------------------------------------- the bank
DEFAULT_RETURN = 0.33       # a M.U.L.E.'s output a round over its cost, before any output
MIN_ROUNDS_LEFT = 2         # it borrows only with this many rounds still to play


def mule_cost(colony) -> int:
    """A M.U.L.E. and an average outfit."""
    store = colony.store
    return store.mule_price + sum(store.outfit_price[g] for g in Good) // len(Good)


def mule_return(colony) -> float:
    """What a M.U.L.E. earns a round, as a share of its cost: the colony's
    output at the store's prices per installed M.U.L.E."""
    holdings = colony.holdings()
    mules = sum(holdings.mule_total)
    if not mules or not M.output_value(colony):
        return DEFAULT_RETURN
    return M.output_value(colony) / mules / max(1, mule_cost(colony))


def margin(colony, player) -> float | None:
    """How many times the interest a M.U.L.E. must earn for this computer
    to borrow; 0: the spoiler (borrows all it may); None: never borrows."""
    if not player.is_computer:
        return None
    strategy = modding.computer_strategy(colony, player)
    if strategy is None:
        return None                     # the original computers know no bank
    if type(strategy).__name__ == "SpoilerStrategy":
        return 0.0
    if type(strategy).__name__ == "HelperStrategy":
        return 3.0                      # careful with the colony's money
    genes = getattr(strategy, "g", None)
    if isinstance(genes, dict):
        return 3.0 - 2.0 * float(genes.get("spec_budget", 0.3))
    return 1.5


def loan_decision(colony, player, style: Style, percent: int) -> tuple[int, int]:
    """At the round's end: ($ to borrow, term), (-$ to repay, 0) or (0, 0)."""
    m = M.market(colony)
    want = margin(colony, player)
    if want is None:
        return 0, 0
    left = colony.last_round - colony.round        # round ends to come after this one
    terms = [t for t in B.TERMS if t <= left] or ([left] if left > 0 else [])
    if want == 0:                                   # the spoiler
        if terms:
            return B.headroom(colony, m, player, percent), terms[-1]
        return 0, 0
    empty = sum(1 for plot in player.plots if plot.outfit is None and plot.building is None)
    invest = (empty + 1) * mule_cost(colony)
    term = terms[min(1, len(terms) - 1)] if terms else 0          # 4 rounds (or what fits)
    pays = bool(left >= MIN_ROUNDS_LEFT and term
                and mule_return(colony) * 100 > B.term_rate(m, term, B.player_rate(colony, m, player)) * want)
    if pays and player.money < invest:              # (only what it lacks: no money to sit on)
        amount = -(-(invest - player.money) // B.STEP) * B.STEP
        return min(amount, B.headroom(colony, m, player, percent)), term
    owed = B.owed(m, player)
    if owed:
        spare = player.money - (invest + style.reserve if pays else style.reserve)
        if spare > 0:
            return -min(owed, spare), 0
    return 0, 0


def bank_all(colony, who: str, percent: int) -> dict[int, int]:
    """Every borrowing computer's loan move this round (at its end, for the
    next round), in turn order; {player: + borrowed / - repaid}."""
    done: dict[int, int] = {}
    if who == "off":
        return done
    m = M.market(colony)
    for number in colony.turn_order:
        player = colony.players[number]
        style = style_of(colony, player, "ai")
        if style is None:
            continue
        amount, term = loan_decision(colony, player, style, percent)
        if amount > 0:
            # (at the round's end: its first installment comes at the next one)
            loan = B.borrow(colony, m, player, amount, term, percent, ends_left=B.rounds_left(colony) - 1)
            if loan is not None:
                done[number] = loan.balance
        elif amount < 0:
            done[number] = -B.repay(m, player, -amount)
    return done
