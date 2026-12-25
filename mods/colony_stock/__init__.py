"""Colony stock: shares of the colony, traded at a share auction - the last
auction of every round - and a BANK in town that lends over a few rounds.

* The price (market.py) follows the colony's health with a lag, the round's
  news, noise, and - in about half the games (setting ``crash``) - a stock
  market crash that the colony may or may not recover from. It moves once
  a round, when the share auction begins.
* The share auction (share_auction.py, shown by scenes.py): the standard
  goods auction with shares as the good. Players declare, walk up and down
  and trade with each other where they meet; the store sells from its
  float at its top line and buys back at its bottom line, both from the
  price. The computers that trade (traders.py) bid from what they think a
  share is worth. Shares count at the price in each player's goods on the
  status screen (and so in their total, the ranking and the colony total).
* The bank (bank.py; the BANK door in town, scenes.py): loans over 2, 4 or
  6 rounds at the bank's rate, which moves each round (dearer for a weak
  colony), from a pool of funds that follows the market (it tightens
  after a crash); installments are taken at each round's end (an unpaid one rolls
  over with a penalty); repaying early at the bank. What is left of the
  loans is a DEBT line taken off the total. With the overdraft a human's
  money may go below $0 up to their credit (the core's ``credit``
  adjuster), at the overdraft rate on the most it was below $0 in the round.

Settings: ``volatility`` (low / normal / wild), ``crash`` (% of games with
a crash), ``fee`` (% of each share's price, each side of a trade),
``max_shares`` (the most one player holds), ``computers`` (off / ai: the
cunning computer and the personalities / all: the original computers too),
``loans`` (the bank on / off), ``rates`` (low / normal / high), ``funds``
(the bank's lending pool: low / normal / high), ``credit``
(the most debt, % of the player's total), ``overdraft`` (on / off),
``overdraft_rate``.
"""
from __future__ import annotations

from mule_game.modding import ModSetup

from . import bank as B
from . import market as M
from . import traders

MOD_ID = M.MOD_ID


def setup(mod: ModSetup) -> None:
    s = mod.settings
    percent, overdraft_rate = int(s["credit"]), int(s["overdraft_rate"])
    level = B.RATE_LEVELS.get(s["rates"], 5)
    crash = int(s["crash"])
    volatility = s["volatility"]
    funds = B.FUNDS_SHARES.get(s.get("funds", "normal"), B.FUNDS_SHARES["normal"])

    def market(colony):
        m = M.market(colony, crash, level)
        m.funds_share = funds
        return m

    def share_auction(colony):
        from .share_auction import ShareAuction
        market(colony)
        M.update(colony, volatility, crash)
        return ShareAuction(colony, s, rate=market(colony).rate if s["loans"] else None)

    def share_scene(app, auction, on_done):
        from .scenes import ShareAuctionScene
        return ShareAuctionScene(app, auction, on_done)

    def round_end(colony) -> None:
        m = market(colony)
        M.update(colony, volatility, crash)          # (when there was no share auction)
        B.settle(colony, m, overdraft_rate)
        B.move_rate(colony, m, level)
        if s["loans"]:
            traders.bank_all(colony, s["computers"], percent)   # (from what the humans left)
        B.set_funds(colony, m, funds)                 # (the next round's pool)

    def goods_score(goods: int, colony, player) -> int:
        m = colony.mod_state.get(MOD_ID)           # (no market yet: no shares)
        if m is None:
            return goods
        if player.money < 0:
            B.note_overdraft(colony, m)
        return goods + m.worth(player)

    def debt_score(debt: int, colony, player) -> int:
        return debt + B.owed(colony.mod_state.get(MOD_ID), player)

    def credit(value: int, colony, player) -> int:
        if player.is_computer:
            return value                            # (computers never overdraw)
        m = colony.mod_state.get(MOD_ID)
        if player.money < 0:
            B.note_overdraft(colony, m)             # (the overdraft's interest goes on the most below $0)
        return value + B.overdraft_credit(colony, m, player, percent)

    def status_message(message: str, colony) -> str:
        m = colony.mod_state.get(MOD_ID)
        if m is None:
            return message
        news = f"SHARES ${m.price}" + (f"  BANK RATE {m.rate}%  BANK FUNDS ${B.funds_left(colony, m)}"
                                         if s["loans"] else "")
        return f"{message}   {news}" if message else news

    mod.add_auction(share_auction, share_scene)
    mod.at_round_end(round_end)
    mod.adjust("goods_score", goods_score)
    mod.adjust("debt_score", debt_score)
    mod.adjust("status_message", status_message)
    if s["overdraft"]:
        mod.adjust("credit", credit)
    if s["loans"]:
        from .scenes import BankDoor
        mod.add_town_door(BankDoor(s))
