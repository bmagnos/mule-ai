"""Scores, ranking, the colony's status message and the end-of-game verdict.

A player's score (the original's status screen):
    money  the player's cash
    land   $500 per plot + the outfit price of every installed energy, smithore
           and crystite M.U.L.E. (food M.U.L.E.s add nothing: the original's sum
           drops its last term, the food outfits, in its floating-point code)
    goods  $35 per installed M.U.L.E. + each good held x the store's price of it
    total  money + land + goods
(A mod may add debts - ``debt_score``, e.g. colony_stock's loans - taken
off the total; the original has none.)
The colony total is the four totals added up. After round 12 the colony is
rated by colony total // 20000: below 3 it failed, 3-4 it survived barely,
5 or more it succeeded (Beginner's 6-round game gets no verdict).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .model import Colony, Good
from .store import mules_wanted
from .. import config, modding

LAND_VALUE = config.rules()["scoring"]["land_value"]      # 500 (config/rules.toml)
LAND_SCORE_OUTFITS = (Good.ENERGY, Good.SMITHORE, Good.CRYSTITE)   # not food (see above)
RATING_DIVISOR = 20000
RATED_ROUND = 12
FAILED_BELOW, SUCCEEDED_FROM = 3, 5

VERDICT_START = "*** OVERALL, THE COLONY "
VERDICT_SURVIVED = "SURVIVED...BARELY.  YOU WILL BE LIVING IN TENTS.  FEW TRADING SHIPS WILL COME YOUR WAY! ***"
VERDICT_FAILED = "FAILED.  THE FEDERATION WILL NO LONGER SEND TRADE SHIPS.  YOU ARE ON YOUR OWN! ***"
VERDICT_SUCCEEDED = "SUCCEEDED.  THE FEDERATION IS PLEASED BY YOUR EFFORTS.  YOU WILL LIVE COMFORTABLY! ***"
SHORTAGE_START = "THE COLONY HAS A SHORTAGE OF "
SHORTAGE_AND = " AND "
STARVED_START = "THE COLONY FAILED BECAUSE OF A TOTAL LACK OF "
SENTENCE_BREAK = "!    "
MULE_SHORTAGE = "THE STORE HAS A SHORTAGE OF SMITHORE FOR MULES"
MESSAGE_END = "! "
GOOD_NAMES = {Good.FOOD: "FOOD", Good.ENERGY: "ENERGY", Good.SMITHORE: "SMITHORE", Good.CRYSTITE: "CRYSTITE"}


@dataclass
class PlayerScore:
    money: int
    land: int
    goods: int
    debt: int = 0               # (mods) owed, taken off the total

    @property
    def total(self) -> int:
        return self.money + self.land + self.goods - self.debt


@dataclass
class ColonyScores:
    """What the status screen shows. players[n] is player n's score (by number);
    colony.turn_order gives the ranking."""
    players: list[PlayerScore] = field(default_factory=list)
    colony_total: int = 0
    message: str = ""
    rating: int | None = None
    first_founder: bool = False        # the status screen shows FIRST FOUNDER (rated 3 or more)


def player_score(colony: Colony, player, holdings=None) -> PlayerScore:
    """Money, land and goods of one player (see the module docstring)."""
    holdings = holdings or colony.holdings()
    store = colony.store
    p = player.number
    land = LAND_VALUE * holdings.plots[p]
    for good in LAND_SCORE_OUTFITS:
        land += holdings.mules[good][p] * store.outfit_price[good]
    land = modding.adjusted("land_score", land, colony, player)
    goods = holdings.mule_total[p] * store.mule_value
    for good in Good:
        goods += player.goods[good] * store.price[good]
    goods = modding.adjusted("goods_score", goods, colony, player)
    return PlayerScore(player.money, land, goods, modding.adjusted("debt_score", 0, colony, player))


def rank_players(colony: Colony, totals: list[int]) -> list[int]:
    """Players by total, highest first. A player whose total equals the best found
    so far takes the place if a random byte has its top bit set (the players are
    looked at from number 3 down to 0, the best starting at 0)."""
    order: list[int] = []
    for _rank in range(len(totals)):
        best, best_total = None, 0
        for p in range(len(totals) - 1, -1, -1):
            if p in order:
                continue
            if totals[p] > best_total or (totals[p] == best_total and colony.rng.next_byte() & 0x80):
                best, best_total = p, totals[p]
        if best is None:                # only possible with a total of 0
            best = next(p for p in range(len(totals) - 1, -1, -1) if p not in order)
        order.append(best)
    return order


def compute_scores(colony: Colony) -> ColonyScores:
    """Score every player, rank them (sets colony.turn_order and each player's rank),
    and write the colony's status message. Called at the status screens."""
    holdings = colony.holdings()
    scores = [player_score(colony, player, holdings) for player in colony.players]
    totals = [s.total for s in scores]
    result = ColonyScores(scores, sum(totals))
    colony.colony_total = result.colony_total
    if colony.round == RATED_ROUND:
        colony.rating = result.colony_total // colony.per_seat(RATING_DIVISOR)
        result.rating = colony.rating
        result.first_founder = colony.rating >= FAILED_BELOW
    colony.turn_order = rank_players(colony, totals)
    for rank, number in enumerate(colony.turn_order):
        colony.players[number].rank = rank
    result.message = modding.adjusted("status_message", status_message(colony, holdings), colony)
    return result


def verdict(rating: int) -> str:
    """The end-of-game verdict after round 12."""
    if rating < FAILED_BELOW:
        text = VERDICT_FAILED
    elif rating < SUCCEEDED_FROM:
        text = VERDICT_SURVIVED
    else:
        text = VERDICT_SUCCEEDED
    return VERDICT_START + text + " "


def status_message(colony: Colony, holdings=None) -> str:
    """The message under the status screen (and the shortages the computer players
    remember): after round 12 the verdict; otherwise a colony that has no food (or
    no energy) at all and no M.U.L.E. making it has failed; else the shortages of
    food (less than 4 x the food need around), energy (less than every player's
    M.U.L.E.s use, plus 1 each) and M.U.L.E.s (fewer in the store than the colony
    wants). Draws the random free plot the original draws when counting the
    M.U.L.E.s wanted."""
    holdings = holdings or colony.holdings()
    if colony.round == RATED_ROUND:
        return verdict(colony.rating if colony.rating is not None else 0)
    colony.shortage_marks = set()
    colony.mule_shortage = False
    store = colony.store
    n = len(colony.players)

    def total(good: Good) -> int:
        amount = store.stock[good]
        for player in reversed(colony.players):
            amount = min(0xFF, amount + player.goods[good])
        return amount

    food = total(Good.FOOD)
    if food == 0 and not any(holdings.mules[Good.FOOD][p] for p in range(n)):
        return _starved(colony, Good.FOOD)
    energy = total(Good.ENERGY)
    if energy == 0 and not any(holdings.mules[Good.ENERGY][p] for p in range(n)):
        return _starved(colony, Good.ENERGY)
    message = ""
    if colony.per_seat(colony.food_need * 4) & 0xFF > food:
        colony.shortage_marks.add(Good.FOOD)
        message = SHORTAGE_START + GOOD_NAMES[Good.FOOD]
    energy_wanted = sum(holdings.energy_users(p) + 1 for p in colony.players) & 0xFF
    if energy_wanted > energy:
        colony.shortage_marks.add(Good.ENERGY)
        message += (SHORTAGE_AND if message else SHORTAGE_START) + GOOD_NAMES[Good.ENERGY]
    if mules_wanted(colony) > store.mules:
        colony.mule_shortage = True
        if message:
            message += SENTENCE_BREAK
        return message + MULE_SHORTAGE + MESSAGE_END
    return message + MESSAGE_END if message else ""


def _starved(colony: Colony, good: Good) -> str:
    colony.starved = good
    return STARVED_START + GOOD_NAMES[good] + MESSAGE_END


def game_over(colony: Colony) -> bool:
    """The game ends after the last round, or at once when the colony starved (the
    original then starts a new game)."""
    return colony.starved is not None or colony.round >= colony.last_round
