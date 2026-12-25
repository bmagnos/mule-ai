"""How close the approximate auctions come to the exact ones.

``paired_auctions(seed, difficulty, entrants)`` plays one exact game; before
each auction it copies the colony and runs the approximate auction on the
copy, so both start from the same market. Returns one row per auction with
both outcomes (units, average price, each player's change of money and
goods; the land auction's winner and price). ``summary(rows)`` sums them up.
"""
from __future__ import annotations

import copy

from .. import game as G
from .goods import ApproxGoodsAuction
from .land import ApproxLandAuction
from .book import goods_book

_EXACT_GOODS = G.run_goods_auction
_EXACT_LAND = G.run_land_auction


def _snap(colony, good):
    return [(pl.money, pl.goods[good]) for pl in colony.players], colony.store.stock[good], colony.store.price[good]


def _copy(colony):
    # the copy keeps no approximate generator of the real game's
    memo = {}
    c2 = copy.deepcopy(colony, memo)
    c2.__dict__.pop("_approx_rng", None)
    return c2


def paired_auctions(seed: int, difficulty: str, entrants, **kw) -> list[dict]:
    rows: list[dict] = []

    def goods(colony, good, fast=True, trace=None):
        twin = _copy(colony)
        twin.__dict__["_approx_rng"] = __import__("random").Random(seed * 1000 + len(rows))
        before, _, _ = _snap(colony, good)
        logs = {"exact": [None, []], "approx": [None, []]}

        def tracer(log, inner=None):
            def tr(a, what, data):
                if what == "start":
                    log[0] = goods_book(a)
                elif what == "unit":
                    log[1].append((data["buyer"], data["seller"], data["price"]))
                if inner is not None:
                    inner(a, what, data)
            return tr
        a = _EXACT_GOODS(colony, good, fast, tracer(logs["exact"], trace))
        after, stock, price = _snap(colony, good)
        b = ApproxGoodsAuction(twin, good, trace=tracer(logs["approx"])).run()
        after2, stock2, price2 = _snap(twin, good)
        rows.append({"type": "goods", "good": int(good), "round": colony.round, "difficulty": difficulty,
                     "book": logs["exact"][0], "book_approx": logs["approx"][0],
                     "trades": logs["exact"][1], "trades_approx": logs["approx"][1],
                     "kinds": [_kind(a, p) for p in range(4)],
                     "exact": {"units": a.units_traded, "sum": a.trade_price_sum, "stock": stock, "price": price,
                               "dm": [after[p][0] - before[p][0] for p in range(4)],
                               "dg": [after[p][1] - before[p][1] for p in range(4)]},
                     "approx": {"units": b.units_traded, "sum": b.trade_price_sum, "stock": stock2, "price": price2,
                                "dm": [after2[p][0] - before[p][0] for p in range(4)],
                                "dg": [after2[p][1] - before[p][1] for p in range(4)]}})
        return a

    def land(colony, plot, fast=True, trace=None):
        twin = _copy(colony)
        twin.__dict__["_approx_rng"] = __import__("random").Random(seed * 1000 + len(rows))
        plot2 = next(pl for pl in twin.all_plots() if pl.index == plot.index)
        start = colony.store.land_price
        a = _EXACT_LAND(colony, plot, fast, trace)
        b = ApproxLandAuction(twin, plot2).run()
        rows.append({"type": "land", "round": colony.round, "difficulty": difficulty, "start": start,
                     "kinds": [_kind(a, p) for p in range(4)],
                     "exact": {"winner": a.winner, "price": a.sale_price},
                     "approx": {"winner": b.winner, "price": b.sale_price},
                     "model": {**getattr(b, "debug", {}), "level": b.level}})
        return a

    G.run_goods_auction, G.run_land_auction = goods, land
    try:
        G.play_game(seed, difficulty, entrants, **kw)
    finally:
        G.run_goods_auction, G.run_land_auction = _EXACT_GOODS, _EXACT_LAND
    return rows


def _kind(a, p):
    from .book import kind_of
    return kind_of(a.strategies[p])


def summary(rows: list[dict]) -> dict:
    """Per good and for land: mean units / price both ways, mean absolute
    per-player error of money and goods, land: winner agreement, price error."""
    out = {}
    names = ("food", "energy", "smithore", "crystite")
    for g in range(4):
        rs = [r for r in rows if r["type"] == "goods" and r["good"] == g]
        if not rs:
            continue
        n = len(rs)
        eu = sum(r["exact"]["units"] for r in rs) / n
        au = sum(r["approx"]["units"] for r in rs) / n
        ep = [r["exact"]["sum"] / r["exact"]["units"] for r in rs if r["exact"]["units"]]
        ap = [r["approx"]["sum"] / r["approx"]["units"] for r in rs if r["approx"]["units"]]
        dm = sum(abs(r["exact"]["dm"][p] - r["approx"]["dm"][p]) for r in rs for p in range(4)) / (4 * n)
        dg = sum(abs(r["exact"]["dg"][p] - r["approx"]["dg"][p]) for r in rs for p in range(4)) / (4 * n)
        sm = sum(abs(r["exact"]["dm"][p]) for r in rs for p in range(4)) / (4 * n)
        sg = sum(abs(r["exact"]["dg"][p]) for r in rs for p in range(4)) / (4 * n)
        # by kind: mean money and goods change
        by_kind = {}
        for r in rs:
            for p in range(4):
                k = r["kinds"][p]
                e = by_kind.setdefault(k, [0, 0, 0, 0, 0])
                e[0] += 1
                e[1] += r["exact"]["dm"][p]
                e[2] += r["approx"]["dm"][p]
                e[3] += r["exact"]["dg"][p]
                e[4] += r["approx"]["dg"][p]
        out[names[g]] = {
            "auctions": n, "units": (round(eu, 2), round(au, 2)),
            "price": (round(sum(ep) / max(1, len(ep)), 1), round(sum(ap) / max(1, len(ap)), 1)),
            "store_price_after": (round(sum(r["exact"]["price"] for r in rs) / n, 1),
                                  round(sum(r["approx"]["price"] for r in rs) / n, 1)),
            "money_err": round(dm, 1), "money_moved": round(sm, 1),
            "goods_err": round(dg, 2), "goods_moved": round(sg, 2),
            "by_kind": {k: {"n": e[0], "money": (round(e[1] / e[0], 1), round(e[2] / e[0], 1)),
                            "goods": (round(e[3] / e[0], 2), round(e[4] / e[0], 2))} for k, e in by_kind.items()},
        }
    ls = [r for r in rows if r["type"] == "land"]
    if ls:
        n = len(ls)
        same = sum(1 for r in ls if r["exact"]["winner"] == r["approx"]["winner"]) / n
        both = [r for r in ls if r["exact"]["winner"] >= 0 and r["approx"]["winner"] >= 0]
        perr = sum(abs(r["exact"]["price"] - r["approx"]["price"]) for r in both) / max(1, len(both))
        out["land"] = {"auctions": n, "same_winner": round(same, 3),
                       "sold": (sum(1 for r in ls if r["exact"]["winner"] >= 0) / n,
                                sum(1 for r in ls if r["approx"]["winner"] >= 0) / n),
                       "price": (round(sum(r["exact"]["price"] for r in both) / max(1, len(both))),
                                 round(sum(r["approx"]["price"] for r in both) / max(1, len(both)))),
                       "price_abs_err": round(perr, 1)}
    return out
