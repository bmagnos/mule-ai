"""The colony's stock: its price, the shares each player holds and the
store's float. Plain world code (no screen).

The price
---------
Once a round, when the share auction begins (the last auction of the
round, after production, the round event and the goods auctions; or at the
round's end if there was none), the price moves:

1. **The colony's fundamental value** ``fundamental(colony)``: what the
   colony is worth per seat (every player's money + land + goods less their
   debts, as on the status screen, *without* the shares) over ``par``, what
   an average colony is worth at that round (measured with ``sim.play_game``,
   by difficulty, and scaled for a bigger colony: more plots a seat),
   squared (``ELASTICITY``), times ``START_PRICE``, times a slow upward
   ``DRIFT`` a round (holding pays a little on average), then a little up
   or down for food and energy to spare or short and the store's M.U.L.E.s.
   A thriving colony's stock is worth more, a struggling one's less - and
   the square makes the good games pay off big.
2. **Lag**: the price's base closes ``LAG`` of its gap to that value.
3. **Shocks**, the round's news (they move the market's mood, below, so
   they fade over a few rounds rather than all at once): the round event (pirates, a store fire, a
   planetquake... down; sunspots, a meteorite's crystite... up: ``EVENT_SHOCK``),
   the colony's output against the round before (a jump up, a slump down) and
   a new food or energy shortage.
4. **Mood and noise** (``VOLATILITY``: low / normal / wild; the shocks are
   scaled with it too): the market's mood, a random walk that keeps
   ``MOOD_MEMORY`` of itself each round, lifts or sinks the price from its
   base (optimism and gloom last a few rounds: swings, not just jitter;
   a dip comes back only slowly), and a smaller random move of the
   round's own. The price is the base x e ** (mood + noise).
5. **The crash** (setting ``crash``: its chance a game, default 50%): in a
   crash game, at a round drawn when the market opens (from the third round
   to the third-last; Beginner from the second), the stock market crashes:
   the price falls to 10-25% of what it was ("STOCK MARKET CRASH!").
   Whether it recovers is decided then, by the colony's health and luck
   (``RECOVERY_*``): a recovering market climbs back over a few rounds to
   50-100% of the colony's value ("MARKET RECOVERING"); a broken one stays
   where the crash left it, or sinks further, for the rest of the game.
   Nobody can tell which it will be.

The random numbers come from the market's own generator (``random.Random``
seeded from the colony's planet, the players' species and the difficulty:
the same game gives the same prices), never ``colony.rng``.

Shares
------
Shares change hands at the share auction (share_auction.py): between
players where they meet, and with the store, which sells from its float
(``FLOAT_PER_SEAT`` shares a seat to start with) at its top line and buys
any back at its bottom line (``BID_BELOW`` under the price; the lines are
the board's 35 steps apart). A player holds at most ``max_shares``. Shares
count at the market price in the player's goods on the status screen (and
so in their total, the ranking and the colony total). The fundamental value
is worked out without them, so the stock never feeds on itself.
"""
from __future__ import annotations

import math
import random
import zlib
from dataclasses import dataclass, field

from mule_game.world import planet, scoring
from mule_game.world.model import ORIGINAL_PLAYERS, Difficulty, Good, RoundEvent

MOD_ID = "colony_stock"
START_PRICE = 100           # $ a share at the start
MIN_PRICE = 2
LAG = 0.6                   # share of the gap to the fundamental value closed each round
HEALTH_CUSHION = 1500       # $ a seat added to the colony's worth and to par (see health)
ELASTICITY = 2.4            # the value goes with (colony worth / par) to this power
DRIFT = 0.035               # the value's slow climb a round (holding pays a little on average)
HISTORY = 13                # prices kept (round 0..12)
FLOAT_PER_SEAT = 6          # the store's shares to start with, a seat
BID_BELOW = 25              # the store buys this far under the price (and sells 35 steps above that: $10 over)

# What an average colony is worth per seat (money + land + goods) after each
# round, by difficulty: the mean colony total / 4 of 40 (Standard), 30
# (Beginner) and 20 (Tournament) games of four original computers
# (sim.play_game, seeds 0..). Rounds past the table go on with its last step.
PAR = {
    Difficulty.BEGINNER: (1250, 1754, 2207, 2873, 3372, 4229, 5206),
    Difficulty.STANDARD: (1250, 1646, 2218, 2968, 3890, 4972, 5950, 6999, 8352, 9670, 10679, 11536, 13325),
    Difficulty.TOURNAMENT: (1250, 1723, 2200, 3024, 3962, 5086, 6254, 7870, 9677, 11683, 13192, 15425, 18124),
}
# A bigger colony (big_colony: more seats, another map) grows more or less a
# seat: the growth over the start (par - 1250) is scaled by (plots a seat /
# the original's 44 / 4) ** PLOTS_POWER x (4 / seats) ** SEATS_POWER
# (measured in simulated games: 6 seats on the huge map, 8 on 13 x 7 and on
# the large map, where a colony of the original computers then rates about 1).
ORIGINAL_PLOTS_A_SEAT = 44 / ORIGINAL_PLAYERS
PLOTS_POWER = 0.15
SEATS_POWER = 0.12

# The round event's news (a share of the price, before the volatility scale).
EVENT_SHOCK = {
    RoundEvent.PEST_ATTACK: -0.06,
    RoundEvent.PIRATE_SHIP: -0.12,
    RoundEvent.ACID_RAIN: -0.02,
    RoundEvent.PLANETQUAKE: -0.07,
    RoundEvent.SUNSPOT: +0.05,
    RoundEvent.METEORITE: +0.08,
    RoundEvent.RADIATION: -0.05,
    RoundEvent.STORE_FIRE: -0.08,
}
EVENT_NEWS = {
    RoundEvent.PEST_ATTACK: "PESTS ATE A CROP",
    RoundEvent.PIRATE_SHIP: "PIRATES RAIDED THE COLONY",
    RoundEvent.ACID_RAIN: "ACID RAIN STORM",
    RoundEvent.PLANETQUAKE: "PLANETQUAKE HITS THE MINES",
    RoundEvent.SUNSPOT: "SUNSPOTS BOOST ENERGY",
    RoundEvent.METEORITE: "METEORITE BRINGS CRYSTITE",
    RoundEvent.RADIATION: "RADIATION: A MULE RAN OFF",
    RoundEvent.STORE_FIRE: "FIRE IN THE STORE",
}
CRASH_NEWS = "STOCK MARKET CRASH!"
RECOVERY_NEWS = "MARKET RECOVERING"
OUTPUT_WEIGHT = 0.15        # shock = this x the output's change (at most +-OUTPUT_LIMIT)
OUTPUT_LIMIT = 0.4
OUTPUT_NEWS = 0.2           # a change this big is news
SHORTAGE_SHOCK = -0.05      # a food or energy shortage the colony did not have before
SUPPLY_WEIGHT = 0.05        # fundamental: +-5% each for food / energy to spare or short
MULE_SHORTAGE = 0.03        # fundamental: -3% when the store has no M.U.L.E.s

# volatility setting -> (mood: standard deviation of the market's mood's
# step (log), noise: of the round's own move (log), shock scale)
VOLATILITY = {"low": (0.05, 0.02, 0.7), "normal": (0.14, 0.04, 1.4), "wild": (0.19, 0.06, 2.0)}
MOOD_MEMORY = 0.75          # how much of the mood stays from round to round

# The crash: the price falls to CRASH_LOW..CRASH_HIGH of itself. It recovers
# with the chance RECOVERY_BASE + RECOVERY_HEALTH x (health - 1) (health: the
# colony's worth / par then), kept within RECOVERY_MIN..RECOVERY_MAX: its value
# climbs back RECOVERY_PACE of the way a round to RECOVERED_LOW..RECOVERED_HIGH
# of the colony's value; a broken market's goes to BROKEN_LOW..BROKEN_HIGH of
# where the crash left it (it may sink further), for good.
CRASH_LOW, CRASH_HIGH = 0.10, 0.25
RECOVERY_BASE, RECOVERY_HEALTH, RECOVERY_MIN, RECOVERY_MAX = 0.55, 1.0, 0.2, 0.85
RECOVERY_PACE = 0.35
RECOVERED_LOW, RECOVERED_HIGH = 0.6, 1.0
BROKEN_LOW, BROKEN_HIGH = 0.6, 1.3
FIRST_CRASH_ROUND = 3       # the crash comes at this round at the earliest (Beginner: 2) ...
CRASH_BEFORE_END = 2        # ... and at least this many rounds before the last


@dataclass
class Loan:
    """A bank loan (bank.py): what is left of it, its rate (% a round, fixed
    when taken), installments left and the installment."""
    balance: int
    rate: int
    rounds: int
    installment: int
    missed: int = 0             # installments not paid in full


@dataclass
class Market:
    """``colony.mod_state["colony_stock"]``."""
    price: int = START_PRICE
    history: list[int] = field(default_factory=lambda: [START_PRICE])
    shares: list[int] = field(default_factory=list)      # by player number
    float: int = 0                  # the store's shares
    value: int = START_PRICE        # the fundamental value at the last update
    news: str = ""                  # the round's main news
    shock: float = 0.0              # the shocks of the last update (before noise)
    base: float = START_PRICE       # the price before the mood: follows the value with a lag
    mood: float = 0.0               # the market's mood (log): the price leans this far off the base
    trades: dict = field(default_factory=dict)          # this round's trades {player number: shares}
    updated_round: int = 0
    quota: dict = field(default_factory=dict)            # the event pool at the last update
    output: int = 0                 # the colony's output value at the last update
    shortages: set = field(default_factory=set)          # food / energy short at the last update
    rng: random.Random | None = None
    # the crash
    crash_round: int = 0            # the round it comes (0: none this game)
    crashed: bool = False
    recovers: bool = False          # (decided at the crash; nobody can see it)
    damage: float = 1.0             # the crash's factor on the value (1: none)
    broken_level: float = 1.0       # the crash's factor in the end (where the damage goes)
    # the bank (bank.py)
    loans: dict = field(default_factory=dict)            # {player number: [Loan]}
    rate: int = 5                   # the bank's interest now (% a round, the shortest loan)
    rate_walk: float = 0.0
    rate_history: list[int] = field(default_factory=list)
    paid: dict = field(default_factory=dict)             # the last round end's installments {player: $}
    interest: dict = field(default_factory=dict)         # ... overdraft interest {player: $}
    overdrawn: dict = field(default_factory=dict)        # the most below $0 this round {player: $}
    charged_round: int = 0
    funds_share: float = 0.25       # the bank's lending pool: this part of the players' worth ...
    funds_cap: int = -1             # ... x the market's strength, set each round's end (-1: not yet)
    earned: int = 0                 # interest the bank has taken (it lends that too)
    funds_history: list[int] = field(default_factory=list)

    @property
    def change(self) -> int:
        """The price's move at the last update."""
        return self.history[-1] - self.history[-2] if len(self.history) > 1 else 0

    def held(self, player) -> int:
        n = player.number
        return self.shares[n] if n < len(self.shares) else 0

    def worth(self, player) -> int:
        """The player's shares at the market price."""
        return self.held(player) * self.price


def market(colony, crash_chance: int = 50, rate_level: int = 5) -> Market:
    """The colony's market (made at the first look: a new game starts afresh;
    the crash, if any, is drawn then)."""
    m = colony.mod_state.get(MOD_ID)
    if m is None:
        seats = len(colony.players)
        m = colony.mod_state[MOD_ID] = Market(shares=[0] * seats, float=FLOAT_PER_SEAT * max(seats, 4),
                                              rate=rate_level, rate_history=[rate_level])
        m.rng = random.Random(market_seed(colony))
        m.quota = {e: planet.EVENT_QUOTA[e] for e in RoundEvent}
        plan_crash(colony, m, crash_chance)
    if len(m.shares) < len(colony.players):
        m.shares += [0] * (len(colony.players) - len(m.shares))
    return m


def plan_crash(colony, m: Market, chance: int) -> None:
    """Does this game have a crash, and when? (Always two draws.)"""
    roll, when = m.rng.random(), m.rng.random()
    first = FIRST_CRASH_ROUND if colony.last_round > 6 else 2
    last = max(first, colony.last_round - CRASH_BEFORE_END)
    m.crash_round = first + int(when * (last - first + 1)) if roll * 100 < chance else 0


def market_seed(colony) -> int:
    """A seed from what the game has made (its planet: terrain and crystite;
    the players' species; the difficulty), without drawing from the game's
    generator."""
    text = "|".join(f"{plot.terrain.name}{plot.mountain_picture}{plot.crystite}" for plot in colony.all_plots())
    text += "|" + ",".join(f"{int(p.species)}{int(p.is_computer)}" for p in colony.players)
    return zlib.crc32(f"{text}|{colony.difficulty.value}".encode())


# ---------------------------------------------------------------- the fundamental value
def size_scale(colony) -> float:
    """How much more (or less) a seat's colony grows than in the original's
    4 seats on 44 plots (and the town)."""
    plots = sum(1 for _ in colony.all_plots()) - 1
    seats = max(len(colony.players), 1)
    return (plots / seats / ORIGINAL_PLOTS_A_SEAT) ** PLOTS_POWER * (ORIGINAL_PLAYERS / seats) ** SEATS_POWER


def par(colony, rnd: int | None = None) -> float:
    """What an average colony is worth per seat after round ``rnd``."""
    table = PAR.get(colony.difficulty, PAR[Difficulty.STANDARD])
    rnd = colony.round if rnd is None else rnd
    if rnd < len(table):
        base = float(table[max(0, rnd)])
    else:
        base = float(table[-1] + (table[-1] - table[-2]) * (rnd - len(table) + 1))
    return table[0] + (base - table[0]) * size_scale(colony)


def colony_worth(colony, m: Market | None = None) -> int:
    """Every player's money + land + goods less their debts (the status
    screen's colony total) without their shares."""
    m = m or market(colony)
    holdings = colony.holdings()
    total = 0
    for player in colony.players:
        total += scoring.player_score(colony, player, holdings).total - m.worth(player)
    return total


def health(colony, m: Market | None = None) -> float:
    """The colony's worth a seat over an average colony's (1: average),
    both with HEALTH_CUSHION added (an early lead counts for less than the
    same share later: a few plots more in round 1 is not a better colony)."""
    worth = colony_worth(colony, m) / max(len(colony.players), 1)
    return max(0.05, (worth + HEALTH_CUSHION) / (par(colony) + HEALTH_CUSHION))


def supply(colony) -> tuple[float, float, set]:
    """(food to spare, energy to spare) as shares of what the colony needs
    (0 = just enough, -1 = none) and the goods short now."""
    holdings = colony.holdings()
    food = colony.store.stock[Good.FOOD] + sum(p.goods[Good.FOOD] for p in colony.players)
    energy = colony.store.stock[Good.ENERGY] + sum(p.goods[Good.ENERGY] for p in colony.players)
    food_need = max(1, colony.per_seat(colony.food_need * 4))
    energy_need = max(1, sum(holdings.energy_users(p) + 1 for p in colony.players))
    short = set()
    if food < food_need:
        short.add(Good.FOOD)
    if energy < energy_need:
        short.add(Good.ENERGY)
    clip = lambda x: max(-1.0, min(1.0, x))     # noqa: E731
    return clip(food / food_need - 1), clip(energy / energy_need - 1), short


def fundamental(colony, m: Market | None = None) -> float:
    """$ a share is worth for the colony's health now, before any crash."""
    food, energy, _ = supply(colony)
    factor = 1 + SUPPLY_WEIGHT * (food + energy)
    if colony.store.mules == 0:
        factor -= MULE_SHORTAGE
    trend = 1 + DRIFT * colony.round
    return max(MIN_PRICE, START_PRICE * health(colony, m) ** ELASTICITY * factor * trend)


def output_value(colony) -> int:
    """The colony's output this round at the store's prices."""
    holdings = colony.holdings()
    return sum(sum(holdings.produced[g]) * colony.store.price[g] for g in Good)


def round_event(colony, m: Market):
    """The round event that happened since the last update (from the event
    pool: the one that went down), or None."""
    for event in RoundEvent:
        if colony.event_quota.get(event, 0) < m.quota.get(event, 0):
            return event
    return None


# ---------------------------------------------------------------- the round's move
def crash_step(colony, m: Market, news: list) -> float | None:
    """The crash's part in this round's move: the factor the price falls by
    now (None: no crash this round). Moves ``m.damage`` (the crash's factor
    on the value) for this round and the ones after."""
    if m.crash_round and colony.round == m.crash_round and not m.crashed:
        m.crashed = True
        fall = CRASH_LOW + (CRASH_HIGH - CRASH_LOW) * m.rng.random()
        chance = RECOVERY_BASE + RECOVERY_HEALTH * (health(colony, m) - 1)
        chance = min(RECOVERY_MAX, max(RECOVERY_MIN, chance))
        m.recovers = m.rng.random() < chance
        level = m.rng.random()
        m.broken_level = (RECOVERED_LOW + (RECOVERED_HIGH - RECOVERED_LOW) * level if m.recovers
                          else fall * (BROKEN_LOW + (BROKEN_HIGH - BROKEN_LOW) * level))
        m.damage = fall
        news.append((-1.0, CRASH_NEWS))
        return fall
    if m.crashed:
        target = m.broken_level
        before = m.damage
        m.damage += RECOVERY_PACE * (target - m.damage)
        if m.recovers and m.damage - before > 0.05:
            news.append((0.3, RECOVERY_NEWS))
    return None


def update(colony, volatility: str = "normal", crash_chance: int = 50) -> Market:
    """The round's new price (once a round)."""
    m = market(colony, crash_chance)
    if m.updated_round == colony.round:
        return m
    swing, noise, scale = VOLATILITY.get(volatility, VOLATILITY["normal"])
    news: list[tuple[float, str]] = []
    fall = crash_step(colony, m, news)
    value = fundamental(colony, m) * m.damage

    event = round_event(colony, m)
    if event is not None:
        news.append((EVENT_SHOCK[event], EVENT_NEWS[event]))
    output = output_value(colony)
    if m.output > 0:
        change = max(-OUTPUT_LIMIT, min(OUTPUT_LIMIT, output / m.output - 1))
        shock = OUTPUT_WEIGHT * change
        news.append((shock, ("OUTPUT JUMPS" if change > 0 else "OUTPUT SLUMPS") if abs(change) >= OUTPUT_NEWS
                     else ""))
    _, _, short = supply(colony)
    for good in sorted(short - m.shortages):
        news.append((SHORTAGE_SHOCK, f"{scoring.GOOD_NAMES[good]} SHORTAGE"))
    shock = sum(s for s, text in news if text not in (CRASH_NEWS, RECOVERY_NEWS))
    if fall is not None:
        m.base *= fall
    else:
        m.base += LAG * (value - m.base)
    m.mood = (MOOD_MEMORY * m.mood + m.rng.gauss(0.0, swing)
              + math.log(max(0.2, 1 + scale * shock)))
    price = m.base * math.exp(m.mood + m.rng.gauss(0.0, noise))
    m.price = max(MIN_PRICE, int(round(price)))
    m.history = (m.history + [m.price])[-HISTORY:]
    m.value = int(round(value))
    m.shock = shock
    headlines = [(abs(s), text) for s, text in news if text]
    m.news = max(headlines)[1] if headlines else ""
    m.quota = dict(colony.event_quota)
    m.output = output
    m.shortages = short
    m.trades = {}
    m.updated_round = colony.round
    return m


# ---------------------------------------------------------------- the store's lines
def store_bid(m: Market) -> int:
    """What the store pays for a share (its bottom line)."""
    return max(1, m.price - BID_BELOW)


def store_ask(m: Market) -> int:
    """What the store sells a share for (its top line: the board's 35 steps up)."""
    return store_bid(m) + 35


def fee(price: int, shares: int, percent: int) -> int:
    """The exchange's fee for trading ``shares`` (either way) at ``price``."""
    if not shares or percent <= 0:
        return 0
    return max(1, math.ceil(abs(shares) * price * percent / 100))
