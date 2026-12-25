"""Random events: the personal event at the start of each development turn, the
colony's round event after production, the pub, the wampus.

Who is lucky (the original's rule): turn_order ranks the players by score,
leader first. Bad events never hit the two players at the bottom (ranks 2 and
3); good personal events never go to the leader (rank 0), unless the leader is
a Flapper.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from .model import Colony, Good, Plot, RoundEvent, Species
from . import production
from .planet import random_free_plot
from .. import config, modding

__all__ = ["RoundEvent", "PersonalEvent", "personal_event", "pick_round_event", "apply_round_event",
           "pub_winnings", "gamble", "wampus_reward", "catch_wampus", "place_wampus", "WampusSpot"]

PERSONAL_EVENT_CHANCE = 0x50        # an event happens when random_below(80) < 22
PERSONAL_EVENT_COUNT = 22
PERSONAL_EVENT_TRIES = 20
# Size of each personal event: +good / -bad, in units of $25 x (round // 4 + 1).
EVENT_AMOUNTS = tuple(config.rules()["events"]["personal_event_amounts"])   # 7:C742 (config/rules.toml)
# = (1, 1, -1, 2, -3, 4, -2, -1, 2, 4, 8, 2, 3, 6, 4, 2, -6, -4, -4, -4, -1, 1)
EVENT_MONEY_UNIT = 25
PACKAGE_FOOD, PACKAGE_ENERGY = 3, 2      # event 0
TRAVELER_SMITHORE = 2                    # event 1

# Personal events by number (the text is the original's, config/text.toml).
PACKAGE_FROM_HOME = 0
SMITHORE_GIFT = 1
FOOD_STOLEN = 2
MULE_EVENTS = (3, 4, 5)                  # need at least one M.U.L.E.
MINING_REPAIRS = 6                       # x number of smithore and crystite M.U.L.E.s
ENERGY_CLEANING = 7                      # x number of energy M.U.L.E.s
FOOD_GRANT = 8                           # x number of food M.U.L.E.s
LOST_PLOT = 20
EXTRA_PLOT = 21

PUB_ROUND_BONUS = tuple(config.rules()["events"]["pub_round_bonus"])   # 6:8F61: 50 100 150 200, by round // 4
PUB_MAX = 250
WAMPUS_REWARD = tuple(config.rules()["events"]["wampus_reward"])   # 7:C532: 100 200 300 400, by round // 4
QUAKE_GOODS = (Good.SMITHORE, Good.CRYSTITE)
PEST_BITES = 5
ACID_RAIN_FOOD_IN_ROW, ACID_RAIN_ENERGY_IN_ROW = 3, -1
ACID_RAIN_FOOD, ACID_RAIN_ENERGY = 1, -1
SUNSPOT_ENERGY = 3
METEORITE_CRYSTITE = 4


@lru_cache(maxsize=None)
def _texts() -> tuple[list[str], str]:
    strings = config.text("personal_events")
    return strings[:PERSONAL_EVENT_COUNT], strings[PERSONAL_EVENT_COUNT]


def event_money(colony: Colony, event: int) -> int:
    """$ of a personal event: its size x 25 x (round // 4 + 1)."""
    return abs(EVENT_AMOUNTS[event]) * EVENT_MONEY_UNIT * (colony.round // 4 + 1)


def personal_money(colony: Colony, player, event: int, byte: bool = False) -> int:
    """``event_money`` for this player (a mod may change it). ``byte``: the
    original keeps the amount in one byte (the per-M.U.L.E. events; it is
    never more than $200 there): a mod's change is made after that, so a
    larger amount is not wrapped round."""
    money = event_money(colony, event)
    if byte:
        money &= 0xFF
    return modding.adjusted("personal_event_money", money, colony, player, event, is_bad(event))


def is_bad(event: int) -> bool:
    return EVENT_AMOUNTS[event] < 0


@dataclass
class PersonalEvent:
    """What happened to the player at the start of the turn."""
    number: int                 # 0..21
    text: str                   # the message as it scrolls, framed by "   ***   "
    money: int = 0              # change of money (negative = paid)
    plot: Plot | None = None    # the plot lost or given (events 20 and 21)


def _message(number: int, *amounts: int) -> str:
    """The event text with its amounts after the "$" signs, framed by "   ***   ".
    A "$$" marks where the total goes after a per-unit amount."""
    texts, frame = _texts()
    text, out = texts[number], ""
    for amount in amounts:
        i = text.index("$")
        out += text[:i + 1] + str(amount)
        text = text[i + 1:]
        if text.startswith("$"):
            text = text[1:]
    return frame + out + text + frame


def _allowed(colony: Colony, player, event: int) -> bool:
    """Not seen this game; bad events not for the bottom two, good ones not for the
    leader (unless a Flapper)."""
    if event in colony.personal_events_seen:
        return False
    if is_bad(event):
        return player.number not in (colony.turn_order[-1], colony.turn_order[-2])
    return player.species is Species.FLAPPER or player.number != colony.turn_order[0]


def personal_event(colony: Colony, player) -> PersonalEvent | None:
    """The event at the start of a player's development turn, if any (and apply it).

    A random number 0..79 picks event 0..21 (22 or more: nothing). If that event
    has happened this game, or may not happen to this player (see the module
    docstring), the next lower one is tried (wrapping from 0 to 21), 20 tries in
    all. Each event happens at most once per game. A player other than the leader
    who has no food gets the package from home instead of their event. Events that
    need M.U.L.E.s (3-8, 20) or a free plot (21) are passed over when there are
    none; a cost the player cannot pay cancels the event."""
    money = player.money
    result = _personal_event(colony, player)
    if result is not None:
        colony.shown.setdefault("personal", {})[player.number] = (colony.round, result.number, player.money - money)
    return result


def _personal_event(colony: Colony, player) -> PersonalEvent | None:
    roll = colony.rng.below(PERSONAL_EVENT_CHANCE)
    if roll >= PERSONAL_EVENT_COUNT:
        return None
    holdings = colony.holdings()
    event = roll
    for _ in range(PERSONAL_EVENT_TRIES):
        if _allowed(colony, player, event):
            result = _try_event(colony, player, event, holdings)
            if result is not None:
                return result if result.number >= 0 else None
        event = PERSONAL_EVENT_COUNT - 1 if event == 0 else event - 1
    return None


def _try_event(colony: Colony, player, event: int, holdings) -> PersonalEvent | None:
    """Apply `event` if it can happen; None to try the next one; number -1 when it
    was cancelled (cost not affordable: no event at all)."""
    p = player.number
    if event != PACKAGE_FROM_HOME and colony.turn_order[0] != p and player.goods[Good.FOOD] == 0:
        event = PACKAGE_FROM_HOME
    if event == PACKAGE_FROM_HOME:
        player.goods[Good.FOOD] = (player.goods[Good.FOOD] + PACKAGE_FOOD) & 0xFF
        player.goods[Good.ENERGY] = (player.goods[Good.ENERGY] + PACKAGE_ENERGY) & 0xFF
        return _happened(colony, PersonalEvent(event, _message(event)))
    if event == SMITHORE_GIFT:
        player.goods[Good.SMITHORE] = (player.goods[Good.SMITHORE] + TRAVELER_SMITHORE) & 0xFF
        return _happened(colony, PersonalEvent(event, _message(event)))
    if event == FOOD_STOLEN:
        player.goods[Good.FOOD] >>= 1
        return _happened(colony, PersonalEvent(event, _message(event)))
    if event in MULE_EVENTS and holdings.mule_total[p] == 0:
        return None
    count = None
    if event == MINING_REPAIRS:
        count = holdings.mules[Good.SMITHORE][p] + holdings.mules[Good.CRYSTITE][p]
    elif event == ENERGY_CLEANING:
        count = holdings.mules[Good.ENERGY][p]
    elif event == FOOD_GRANT:
        count = holdings.mules[Good.FOOD][p]
    if count is not None:
        if count == 0:
            return None
        each = personal_money(colony, player, event, byte=True)
        total = count * each
        if not _pay(player, event, total):
            return PersonalEvent(-1, "")
        money = -total if is_bad(event) else total
        return _happened(colony, PersonalEvent(event, _message(event, each, total), money))
    if event < LOST_PLOT:
        amount = personal_money(colony, player, event)
        if not _pay(player, event, amount):
            return PersonalEvent(-1, "")
        money = -amount if is_bad(event) else amount
        return _happened(colony, PersonalEvent(event, _message(event, amount), money))
    if event == LOST_PLOT:
        if holdings.mule_total[p] == 0:
            return None
        owned = [plot for plot in colony.all_plots() if plot.owner is player]
        if not owned:
            return None
        plot = owned[-1]                # the highest-numbered plot
        plot.owner = None
        plot.outfit = None
        return _happened(colony, PersonalEvent(event, _message(event), plot=plot))
    plot = random_free_plot(colony)     # EXTRA_PLOT
    if plot is None:
        return None
    plot.owner = player
    return _happened(colony, PersonalEvent(event, _message(event), plot=plot))


def _pay(player, event: int, amount: int) -> bool:
    """Add or take the event's money; False if the player cannot pay a cost."""
    if is_bad(event):
        if player.money < amount:
            return False
        player.money -= amount
    else:
        player.money = paid(player.money, amount)
    return True


# (Mods) The original keeps money in 16 bits: past $65,535 it wraps round to
# about $0. Its prices and rewards never get a player near that; a mod's can
# (prices without the $250 cap, the golden wampus, factories), so with a mod
# on money stops at MOD_MONEY_LIMIT instead (the auction board shows 5 digits).
MOD_MONEY_LIMIT = 99_999


def wrapped_money(total: int) -> int:
    """Money of ``total`` as kept: 16 bits, as the original's (with no mods);
    with a mod on, more than $65,535 stops at MOD_MONEY_LIMIT instead."""
    if total > 0xFFFF and modding.enabled():
        return min(total, MOD_MONEY_LIMIT)
    return total & 0xFFFF


def paid(money: int, amount: int) -> int:
    """``money`` after ``amount`` is paid in: 16 bits, as the original's (a
    mod on: see ``wrapped_money``); a mod's overdraft (money below $0, see
    ``store.spendable_money``) as is."""
    total = money + amount
    return wrapped_money(total) if total >= 0 else total


def _happened(colony: Colony, event: PersonalEvent) -> PersonalEvent:
    colony.personal_events_seen.add(event.number)
    return event


# --------------------------------------------------------------------------- round events
def pick_round_event(colony: Colony) -> RoundEvent | None:
    """After production (not in the last round): one of the eight events, each as
    likely as the times it may still happen (3 pest attacks, 2 pirate ships, 3 acid
    rain storms, 3 planetquakes, 3 sunspot activities, 2 meteorites, 2 radiations,
    2 store fires a game). Uses one random number."""
    pool = [event for event in sorted(RoundEvent, reverse=True)
            for _ in range(colony.event_quota.get(event, 0))]
    pick = colony.rng.below(len(pool))
    if not pool:
        return None
    event = pool[pick]
    colony.event_quota[event] -= 1
    return event


def _hit_scan(colony: Colony, start: int, hits) -> Plot | None:
    """From plot `start` towards plot 0, wrapping to 44, the first plot `hits` accepts;
    None if a full circle finds none."""
    index = start
    while True:
        plot = colony.plot(index)
        if hits(plot):
            return plot
        index = colony.plot_count - 1 if index == 0 else index - 1
        if index == start:
            return None


def _not_bottom_two(colony: Colony, plot: Plot) -> bool:
    n = plot.owner.number if plot.owner is not None else 0xFF
    return n != colony.turn_order[-1] and n != colony.turn_order[-2]


def _most_output(colony: Colony, plot: Plot) -> int:
    """The most the plot's M.U.L.E. makes in a round: 8, or a mod's."""
    return modding.adjusted("max_output", production.max_output(), colony, plot)


def acid_rain(colony: Colony) -> int:
    """Acid rain storm: on a random map row, food M.U.L.E.s make 3 more and energy
    M.U.L.E.s 1 less; then everywhere food is +1 and energy -1 (output kept 0..8, or a mod's most for the
    plot).
    Returns the row."""
    row = colony.rng.below(colony.shape.rows)
    for plot in colony.plots[row]:
        if plot.outfit is Good.FOOD:
            plot.production = (plot.production + ACID_RAIN_FOOD_IN_ROW) & 0xFF
        elif plot.outfit is Good.ENERGY:
            plot.production = (plot.production + ACID_RAIN_ENERGY_IN_ROW) & 0xFF
    for plot in colony.all_plots():
        if plot.outfit in (Good.FOOD, Good.ENERGY):
            change = ACID_RAIN_FOOD if plot.outfit is Good.FOOD else ACID_RAIN_ENERGY
            value = (plot.production + change) & 0xFF
            plot.production = 0 if value & 0x80 else min(value, _most_output(colony, plot))
    return row


def radiation(colony: Colony) -> Plot | None:
    """Radiation: a M.U.L.E. on a random plot (not one of the bottom two players')
    goes crazy and runs away; its output is lost. Returns the plot (None: no M.U.L.E.
    could be hit). Display: the original draws 2 x 15 more random numbers for the
    sparkle (below(16), below(24) every 5 frames)."""
    start = colony.rng.below(colony.plot_count)
    plot = _hit_scan(colony, start, lambda p: p.outfit is not None and _not_bottom_two(colony, p))
    if plot is not None:
        plot.outfit = None
    return plot


def store_fire(colony: Colony) -> None:
    """Fire in store: all the store's food, energy and smithore is lost."""
    for good in (Good.FOOD, Good.ENERGY, Good.SMITHORE):
        colony.store.stock[good] = 0


def meteorite(colony: Colony) -> Plot:
    """Meteorite strike: a random land plot (not a river's column, not the town) whose crystite is below 3
    gets a level-4 crystite deposit, known to all; a M.U.L.E. there is destroyed."""
    while True:
        plot = colony.plot(colony.rng.below(colony.plot_count))
        if plot.column not in colony.shape.river_columns and not plot.is_town and plot.crystite < 3:
            break
    plot.crystite = METEORITE_CRYSTITE
    plot.crystite_survey, plot.crystite_guess = METEORITE_CRYSTITE, False
    plot.outfit = None
    plot.production = 0
    return plot


def pirate_ship(colony: Colony) -> Good:
    """Pirate ship: pirates take all the crystite (Tournament) or all the smithore
    (otherwise, the store's too) of every player, and this round's output of it."""
    good = Good.CRYSTITE if colony.level == 2 else Good.SMITHORE
    if good is Good.SMITHORE:
        colony.store.stock[Good.SMITHORE] = 0
    for player in colony.players:
        player.goods[good] = 0
    for plot in colony.all_plots():
        if plot.outfit is good:
            plot.production = 0
    return good


def planetquake(colony: Colony) -> None:
    """Planetquake: mining (smithore and crystite) output is halved."""
    for plot in colony.all_plots():
        if plot.outfit in QUAKE_GOODS:
            plot.production >>= 1


def sunspot_activity(colony: Colony) -> None:
    """Sunspot activity: energy M.U.L.E.s make 3 more (at most 8, or a mod's most
    for the plot). Display: two
    sunspot sprites each draw below(5) and then 36 x (below(216), below(144))."""
    for plot in colony.all_plots():
        if plot.outfit is Good.ENERGY:
            plot.production = min(plot.production + SUNSPOT_ENERGY, _most_output(colony, plot))


def pest_attack(colony: Colony) -> Plot | None:
    """Pest attack: from a random plot, the first food plot with output that is not
    one of the bottom two players' loses up to 5 units. Returns it (or None)."""
    start = colony.rng.below(colony.plot_count)
    plot = _hit_scan(colony, start, lambda p: p.outfit is Good.FOOD and p.production > 0
                     and _not_bottom_two(colony, p))
    if plot is not None:
        plot.production -= min(PEST_BITES, plot.production)
    return plot


def apply_round_event(colony: Colony, event: RoundEvent):
    """Do the event's effect. Returns what was hit for the animation: the Plot
    (meteorite, radiation, pest attack; None if nothing could be hit), the map row
    (acid rain), the Good taken (pirates), or None."""
    hit = _apply_round_event(colony, event)
    colony.shown["event"] = (colony.round, event, hit.index if isinstance(hit, Plot) else hit)
    return hit


def _apply_round_event(colony: Colony, event: RoundEvent):
    if event is RoundEvent.ACID_RAIN:
        return acid_rain(colony)
    if event is RoundEvent.RADIATION:
        return radiation(colony)
    if event is RoundEvent.STORE_FIRE:
        return store_fire(colony)
    if event is RoundEvent.METEORITE:
        return meteorite(colony)
    if event is RoundEvent.PIRATE_SHIP:
        return pirate_ship(colony)
    if event is RoundEvent.PLANETQUAKE:
        return planetquake(colony)
    if event is RoundEvent.SUNSPOT:
        return sunspot_activity(colony)
    if event is RoundEvent.PEST_ATTACK:
        return pest_attack(colony)
    raise ValueError(event)


# --------------------------------------------------------------------------- pub and wampus
def pub_winnings(colony: Colony, time_left: int) -> int:
    """Gambling at the pub (ends the turn): random 0 .. 2 x time left - 1, plus 50,
    100, 150 or 200 by round // 4; a total above 255 pays 250."""
    win = colony.rng.below((time_left * 2) & 0xFF) + PUB_ROUND_BONUS[min(colony.round // 4, 3)]
    return PUB_MAX if win > 0xFF else win


def gamble(colony: Colony, player, time_left: int) -> int:
    """Pay the pub winnings to the player; returns them ("WON $n GAMBLING!")."""
    win = modding.adjusted("pub_winnings", pub_winnings(colony, time_left), colony, player)
    player.money = paid(player.money, win)
    return win


def wampus_reward(colony: Colony) -> int:
    """The mountain wampus's treasure chest: $100, 200, 300 or 400 by round // 4."""
    return WAMPUS_REWARD[min(colony.round // 4, 3)]


def catch_wampus(colony: Colony, player) -> int:
    """The player caught the wampus: pay the reward and return it."""
    reward = modding.adjusted("wampus_reward", wampus_reward(colony), colony, player)
    player.money = paid(player.money, reward)
    return reward


# Where the wampus can hide in each mountain picture: (dx, dy) from the mountain's
# top-left pixel (the original's table).
WAMPUS_SPOTS = (((0x0E, -0x18), (0x0A, -0x11)),
                ((0x09, -0x19), (0x0E, -0x01)),
                ((0x0F, -0x10),),
                ((0x0A, -0x19), (0x0A, -0x09), (0x09, -0x01)),
                ((0x10, -0x10), (0x0B, -0x09)))
# A plot's left edge and its bottom row's bottom line (pixels): column 0 at
# 0x10, row 0 at 0x50, 0x18 and 0x20 apart (the original's 9 and 5 entries).
COLUMN_X0, COLUMN_DX = 0x10, 0x18
MOUNTAIN_ROW_Y0, MOUNTAIN_ROW_DY = 0x50, 0x20


@dataclass
class WampusSpot:
    mountain: int               # 0..9: which mountain (two per row; more on a bigger map)
    x: int                      # screen position (pixels)
    y: int


def _mountains(colony: Colony) -> list:
    """The mountain plots in plot-number order: the original's ten, two a row
    (mountain k is row k // 2's k % 2-th); any map's mountains likewise."""
    return [p for p in colony.all_plots() if p.mountain_picture is not None]


def _mountain_count(colony: Colony) -> int:
    """10 in the original: two in every row."""
    return len(_mountains(colony))


def _mountain_plot(colony: Colony, mountain: int):
    """The plot of mountain 0..9 (two per row, in plot-number order)."""
    return _mountains(colony)[mountain]


def _spot_at(mountain: int, plot, spot: int) -> WampusSpot:
    dx, dy = WAMPUS_SPOTS[plot.mountain_picture][spot]
    return WampusSpot(mountain, COLUMN_X0 + COLUMN_DX * plot.column + dx,
                      MOUNTAIN_ROW_Y0 + MOUNTAIN_ROW_DY * plot.row + dy)


def place_wampus(colony: Colony) -> WampusSpot:
    """Hide the wampus on a random mountain, at one of the hiding spots of its picture
    (drawn at the start of every development turn, before the personal event)."""
    mountain = colony.rng.below(_mountain_count(colony))
    plot = _mountain_plot(colony, mountain)
    spots = WAMPUS_SPOTS[plot.mountain_picture]
    spot = 0 if len(spots) == 1 else colony.rng.below(len(spots))
    return modding.adjusted("wampus_spot", _spot_at(mountain, plot, spot), colony)


def wampus_spots(colony: Colony) -> list[WampusSpot]:
    """Every place the wampus can hide (each mountain's spots, each place once;
    no random numbers): for mods that pick the wampus's hiding place themselves."""
    seen, out = set(), []
    for mountain in range(_mountain_count(colony)):
        plot = _mountain_plot(colony, mountain)
        for i in range(len(WAMPUS_SPOTS[plot.mountain_picture])):
            spot = _spot_at(mountain, plot, i)
            if (spot.x, spot.y) not in seen:
                seen.add((spot.x, spot.y))
                out.append(spot)
    return out


def describe_personal_events() -> list[str]:
    """The 22 personal event texts (for display tests)."""
    return list(_texts()[0])
