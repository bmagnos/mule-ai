"""What each trader brings to an auction, read off an auction object that is
set up for its trading (the computers' plans made): the "order book" the
approximate auctions clear, and the features of the training data.

Works on the exact auctions (at their ``"start"`` trace note) and on the
approximate ones alike, and reads only: no random numbers, no strategy is
asked anything."""
from __future__ import annotations

from ...world.model import Good

KINDS = ("orig", "smart", "genome", "spoiler", "helper", "other")


def kind_of(strategy) -> str:
    if strategy is None:
        return "orig"
    name = type(strategy).__name__
    if name == "SmartComputer":
        return "smart"
    if name == "GenomeStrategy":
        return "genome"
    if name == "SpoilerStrategy":
        return "spoiler"
    if name == "HelperStrategy":
        return "helper"
    return "other"


def strategy_plan(a, p: int):
    """The Plan (sell, units, store_units, reservation, mode) a strategy made
    for this auction, or None."""
    s = a.strategies[p]
    if s is None:
        return None
    state = a.__dict__.get("_strategy_state", {}).get(id(s))
    if not state:
        return None
    plan = None
    if "trade" in state:
        plan = state["trade"][0]
    elif "trader" in state:
        plan = getattr(state["trader"], "plan", None)
    if plan is None:
        return None
    return (bool(plan.sell), int(plan.units), int(plan.store_units), int(plan.reservation), str(plan.mode))


def goods_book(a) -> dict:
    """The auction's market at the start of its trading."""
    c = a.colony
    g = a.good
    players = []
    for p in range(4):
        pl = c.players[p]
        players.append({
            "kind": kind_of(a.strategies[p]),
            "seller": bool(a.seller[p]), "out": int(a.out[p]), "wants": int(a.wants[p]),
            "have": int(pl.goods[Good(g)]), "need": int(a.need[p]), "money": int(pl.money),
            "spendable": int(a.spendable[p]), "chance": int(a.chance[p]),
            "short": int(a.short_amount[p]), "short_count": int(a.short_count[p]),
            "plan": strategy_plan(a, p),
        })
    return {
        "good": g, "level": int(a.level), "round": int(c.round), "last_round": int(c.last_round),
        "stock": int(c.store.stock[Good(g)]), "price": int(c.store.price[Good(g)]),
        "bid": int(a.store_bid), "ask": int(a.store_ask), "step": int(a.price_step),
        "empty": int(a.store_empty), "scarce": int(a.scarce), "total_short": int(a.total_short),
        "market_kind": int(a.market_kind), "players": players,
    }


def land_book(a) -> dict:
    c = a.colony
    players = []
    for p in range(4):
        s = a.strategies[p]
        limit = None
        if s is not None:
            state = a.__dict__.get("_strategy_state", {}).get(id(s), {})
            if "land" in state:
                limit = int(state["land"][0])
            elif "bluff" in state:
                limit = int(state["bluff"].limit)
        players.append({"kind": kind_of(s), "money": int(c.players[p].money), "value": int(a.values[p]),
                        "spendable": int(a.spendable[p]), "limit": limit})
    return {"level": int(a.level), "round": int(c.round), "last_round": int(c.last_round),
            "start": int(a.store_bid), "players": players}
