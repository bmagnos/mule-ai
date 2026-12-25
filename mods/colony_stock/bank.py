"""The colony bank: loans and overdrafts (plain world code; the BANK door
in town is scenes.py). Its state lives in the ``Market``
(``colony.mod_state["colony_stock"]``).

Loans
-----
In town a player walks up into the BANK (a building in the row after the
pub) and picks an amount and a term: 2, 4 or 6 rounds
(``TERMS``; never past the game's last round). The rate is the bank's
rate now (% a round) plus ``TERM_PREMIUM`` for each longer term, fixed for
the loan; the installment pays the loan off in equal parts over the term
(an annuity: a longer term costs more interest in all). The money is paid
out at once. Each round's end (``settle``) takes every installment; one the
player cannot pay in full takes what money they have, and the rest is
rolled over with a ``PENALTY`` (the term runs one round longer) - and
while a loan is behind, the bank lends that player nothing more. At the
bank a player may also repay early: the balance (no interest to come),
oldest loan first, as far as their money goes.

The rate
--------
Each player borrows at their own rate (``player_rate``): the bank's rate
plus a risk premium - lower for a player worth more than the others,
higher for a poor or indebted one (about -2 to +8 points). The bank's rate
moves each round's end: around the setting's level (low
3%, normal 5%, high 8%), dearer for a weak colony (its worth below an
average colony's: ``market.health``) and cheaper for a strong one, plus a
random walk (``RATE_WALK``); always 1-20%.

Overdraft (setting ``overdraft``)
---------------------------------
A **human** may spend below $0 up to their credit left (the core's
``credit`` adjuster): money below $0 costs ``overdraft_rate`` percent each
round's end (rounded up) - on the most the player was below $0 that round
(``note_overdraft``, at every look at what they may spend and every
status total), not just at its end: going below $0 in the development
turn and selling back above it at the auction is not a free loan.

The bank's funds
----------------
The bank lends from a pool (``funds_left``): each round's end it may have
``funds`` (low 10%, normal 25%, high 40%: ``FUNDS_SHARES``) of the
players' total worth out on loan, times the market's strength - the
colony's health and the share price against its start (``strength``,
0.25-1.5): a strong market lends more, after a crash the bank tightens.
What is out on loan uses the pool; repayments and installments refill it,
and the interest the bank has taken is lent too. Within a round it is
first come, first served: the humans at the bank in their turns, then the
computers at the round's end in turn order. A player may borrow at most
the funds left (the menu shows BANK FUNDS when they are what limits).

The credit limit
----------------
A player's debts (loans + overdraft) may be at most ``credit`` percent of
their total on the status screen (net of debts). Past it nothing more is
lent or overdrawn; nothing is called in.

The score
---------
What is left of the loans is a DEBT line on the status screen, taken off
the player's total (``debt_score``). Nothing need be repaid at the end.
"""
from __future__ import annotations

import math

from mule_game.world import scoring

from . import market as M

STEP = 50                   # $ amounts move by at the bank
TERMS = (2, 4, 6)           # rounds a loan may run
TERM_PREMIUM = 1            # % a round more for each longer term
PENALTY = 10                # % of an unpaid installment added to the loan
RATE_LEVELS = {"low": 3, "normal": 5, "high": 8}
MIN_RATE, MAX_RATE = 1, 20
RATE_WALK = 0.18            # standard deviation of the rate's random walk (log)
RATE_MEMORY = 0.6           # how much of the walk stays from round to round
HEALTH_POWER = 0.5          # the rate goes with (1 / health) to this power ...
HEALTH_RANGE = (0.6, 1.8)   # ... within this
RISK_WORTH = 3.0            # a player's premium: this x (1 - their worth / the average) ...
RISK_DEBT = 10.0            # ... plus this x their debts / (worth + debts) ...
RISK_RANGE = (-2, 8)        # ... within this (points of %)
FUNDS_SHARES = {"low": 0.10, "normal": 0.25, "high": 0.40}   # the pool: part of the players' worth ...
STRENGTH_RANGE = (0.25, 1.5)                                  # ... x the market's strength, within this


# ---------------------------------------------------------------- looking
def loans(m, player) -> list:
    if m is None:
        return []
    return m.loans.get(player.number, [])


def owed(m, player) -> int:
    """What is left of the player's loans (``m`` None: no market yet)."""
    return sum(loan.balance for loan in loans(m, player))


def behind(m, player) -> bool:
    """Is a loan of the player's behind with its installments?"""
    return any(loan.missed for loan in loans(m, player))


def net_worth(colony, player) -> int:
    """The player's total on the status screen (net of debts)."""
    return scoring.player_score(colony, player).total


def credit_limit(colony, player, percent: int) -> int:
    """The most a player may owe (loans + overdraft)."""
    return max(0, net_worth(colony, player)) * percent // 100


def credit_room(colony, m, player, percent: int) -> int:
    """How much more the player's credit allows (none while a loan is behind)."""
    if behind(m, player):
        return 0
    return max(0, credit_limit(colony, player, percent) - owed(m, player) - max(0, -player.money))


def headroom(colony, m, player, percent: int) -> int:
    """How much more the player may borrow: their credit, at most the
    bank's funds left."""
    room = credit_room(colony, m, player, percent)
    return min(room, funds_left(colony, m)) if room and m is not None else room


# ---------------------------------------------------------------- the bank's funds
def strength(colony, m) -> float:
    """The market's strength: (the colony's health x the share price
    against its start) ** 0.5, within STRENGTH_RANGE."""
    lo, hi = STRENGTH_RANGE
    return min(hi, max(lo, (M.health(colony, m) * m.price / M.START_PRICE) ** 0.5))


def outstanding(m) -> int:
    """Everything out on loan."""
    return sum(loan.balance for held in m.loans.values() for loan in held)


def set_funds(colony, m, share: float | None = None) -> int:
    """The bank's pool for the next round (each round's end; at the first look)."""
    if share is not None:
        m.funds_share = share
    total = sum(max(0, net_worth(colony, q)) for q in colony.players)
    m.funds_cap = int(m.funds_share * total * strength(colony, m)) // STEP * STEP
    m.funds_history.append(m.funds_cap)
    return m.funds_cap


def funds_left(colony, m) -> int:
    """What the bank can still lend this round."""
    if m.funds_cap < 0:
        set_funds(colony, m)
    return max(0, m.funds_cap + m.earned - outstanding(m))


def overdraft_credit(colony, m, player, percent: int) -> int:
    """How far below $0 a human's money may go (the ``credit`` adjuster)."""
    if player.is_computer:
        return 0
    return max(0, credit_limit(colony, player, percent) - owed(m, player))


def rounds_left(colony) -> int:
    """Round ends still to come, this one too (a loan's installments)."""
    return max(0, colony.last_round - colony.round + 1)


def terms(colony) -> list[int]:
    """The terms the bank offers now (cut to the round ends left)."""
    left = rounds_left(colony)
    return sorted({min(t, left) for t in TERMS}) if left else []


def player_rate(colony, m, player) -> int:
    """The bank's rate for this player now (% a round, the shortest loan):
    the colony's rate plus a risk premium. The premium falls as the
    player's net worth rises against the players' average and rises with
    their debt against their worth: the richest pay about the rate - 2, the
    poorest or most indebted up to the rate + 8 (``RISK_RANGE``)."""
    worths = [net_worth(colony, q) for q in colony.players]
    mean = max(1, sum(worths) / max(1, len(worths)))
    mine = net_worth(colony, player)
    debt = owed(m, player) + max(0, -player.money)
    ratio = debt / max(1, mine + debt)
    premium = RISK_WORTH * (1 - mine / mean) + RISK_DEBT * ratio
    lo, hi = RISK_RANGE
    return int(min(MAX_RATE, max(MIN_RATE, m.rate + round(min(hi, max(lo, premium))))))


def term_rate(m, term: int, base: int | None = None) -> int:
    """% a round for a loan of ``term`` rounds now (``base``: the player's
    rate, ``player_rate``; by default the colony's)."""
    longer = sum(1 for t in TERMS if t < term)
    return min(MAX_RATE, (m.rate if base is None else base) + TERM_PREMIUM * longer)


def installment(amount: int, rate: int, rounds: int) -> int:
    """The equal installment that pays ``amount`` off in ``rounds`` at
    ``rate`` % a round (rounded up)."""
    if amount <= 0:
        return 0
    rounds = max(1, rounds)
    if rate <= 0:
        return math.ceil(amount / rounds)
    i = rate / 100
    return math.ceil(amount * i / (1 - (1 + i) ** -rounds))


def interest(amount: int, percent: int) -> int:
    """Interest on ``amount`` (rounded up; none on nothing)."""
    return math.ceil(amount * percent / 100) if amount > 0 and percent > 0 else 0


# ---------------------------------------------------------------- borrowing and repaying
def borrow(colony, m, player, amount: int, term: int, percent: int, ends_left: int | None = None):
    """Take a loan of ``amount`` (cut to the headroom, in $STEPs) over
    ``term`` rounds (cut to the round ends left: ``ends_left``, by default
    this round's and the ones after); returns the Loan or None."""
    amount = min(amount, headroom(colony, m, player, percent)) // STEP * STEP
    term = min(term, rounds_left(colony) if ends_left is None else ends_left)
    if amount <= 0 or term <= 0:
        return None
    rate = term_rate(m, term, player_rate(colony, m, player))
    loan = M.Loan(amount, rate, term, installment(amount, rate, term))
    m.loans.setdefault(player.number, []).append(loan)
    player.money += amount
    return loan


def repay(m, player, amount: int | None = None) -> int:
    """Pay off loans early (oldest first) with up to ``amount`` (None: all
    owed) of the player's money; returns what was paid. A loan paid in
    part keeps its term: its installment shrinks."""
    want = owed(m, player) if amount is None else amount
    pay = min(want, max(0, player.money), owed(m, player))
    left = pay
    for loan in loans(m, player):
        part = min(left, loan.balance)
        loan.balance -= part
        left -= part
        if loan.balance:
            loan.installment = installment(loan.balance, loan.rate, loan.rounds)
        if part:
            loan.missed = 0                     # (paying in catches up)
        if not left:
            break
    player.money -= pay
    _drop_paid(m, player)
    return pay


def _drop_paid(m, player) -> None:
    n = player.number
    if n in m.loans:
        m.loans[n] = [loan for loan in m.loans[n] if loan.balance > 0]
        if not m.loans[n]:
            del m.loans[n]


def note_overdraft(colony, m) -> None:
    """Keep the most each player has been below $0 this round (the
    overdraft's interest is charged on it at the round's end)."""
    if m is None:
        return
    for player in colony.players:
        if player.money < 0:
            n = player.number
            m.overdrawn[n] = max(m.overdrawn.get(n, 0), -player.money)


# ---------------------------------------------------------------- the round's end
def settle(colony, m, overdraft_rate: int) -> dict[int, int]:
    """The round's installments and overdraft interest (once a round).
    Returns {player: installments paid}."""
    if m.charged_round == colony.round:
        return m.paid
    m.paid, m.interest = {}, {}
    for player in colony.players:
        n = player.number
        paid = 0
        for loan in loans(m, player):
            charge = interest(loan.balance, loan.rate)
            due = min(loan.installment, loan.balance + charge)
            if loan.rounds <= 1:
                due = loan.balance + charge             # the last one: everything
            pay = min(due, max(0, player.money))
            player.money -= pay
            paid += pay
            m.earned += min(charge, pay)                # (the bank's interest: lent again)
            loan.balance += charge - pay
            if pay < due:
                loan.missed += 1
                loan.balance += interest(due - pay, PENALTY)
                loan.rounds = max(1, loan.rounds)       # (rolled over: one round more)
            else:
                loan.missed = 0
                loan.rounds -= 1
            if loan.balance > 0:
                loan.rounds = max(1, loan.rounds)
                loan.installment = installment(loan.balance, loan.rate, loan.rounds)
        _drop_paid(m, player)
        if paid:
            m.paid[n] = paid
        over = interest(max(-player.money, m.overdrawn.get(n, 0)), overdraft_rate)
        if over:
            player.money -= over
            m.interest[n] = over
    m.overdrawn = {}
    m.charged_round = colony.round
    return m.paid


def move_rate(colony, m, level: int) -> int:
    """The bank's new rate for the next round (once a round, after ``settle``)."""
    walk = RATE_MEMORY * m.rate_walk + m.rng.gauss(0.0, RATE_WALK)
    m.rate_walk = walk
    lo, hi = HEALTH_RANGE
    weak = min(hi, max(lo, (1 / M.health(colony, m)) ** HEALTH_POWER))
    m.rate = int(min(MAX_RATE, max(MIN_RATE, round(level * weak * math.exp(walk)))))
    m.rate_history.append(m.rate)
    return m.rate
