"""Training data for the approximate auctions, from exact games.

    from mule_game.sim.approx import data
    rows = data.collect_game(seed, "tournament", ["original", "cunning", "p:champion", "p:spoiler"])

Plays one exact (fast-path) game and returns one row per auction: the market
at the start of its trading (``book.goods_book`` / ``land_book``) and what
happened (every unit: buyer, seller, price; the land auction's winner and
price). ``collect(...)`` plays many (resumable JSON lines file) - see
``tools/check_approx.py fit``."""
from __future__ import annotations

import json
import os
import random

from .. import game as G
from . import book as B

DEFAULT_POOL = ["original", "original", "cunning", "cunning:ruthless", "p:champion", "p:trader",
                "p:baron", "p:shark", "p:miner", "p:hoarder", "p:broker", "p:spoiler", "p:helper",
                "p:gambler", "p:homestead", "p:dynamo"]


class _Recorder:
    def __init__(self):
        self.rows: list[dict] = []

    def goods(self, colony, good, fast=True, trace=None):
        row = {"type": "goods", "good": int(good), "book": None, "units": []}
        before = [(pl.money, pl.goods[good]) for pl in colony.players]

        def tr(a, what, data, row=row, inner=trace):
            if what == "start":
                row["book"] = B.goods_book(a)
            elif what == "unit":
                row["units"].append([data["buyer"], data["seller"], data["price"]])
            if inner is not None:
                inner(a, what, data)
        a = _ORIG_GOODS(colony, good, fast, tr)
        row["after"] = [[pl.money, pl.goods[good]] for pl in colony.players]
        row["before"] = [list(b) for b in before]
        row["stock_after"] = colony.store.stock[good]
        row["price_after"] = colony.store.price[good]
        self.rows.append(row)
        return a

    def land(self, colony, plot, fast=True, trace=None):
        row = {"type": "land", "book": None}

        def tr(a, what, data, row=row, inner=trace):
            if what == "start":
                row["book"] = B.land_book(a)
            if inner is not None:
                inner(a, what, data)
        a = _ORIG_LAND(colony, plot, fast, tr)
        row["winner"], row["price"] = a.winner, a.sale_price
        row["land_price_after"] = colony.store.land_price
        self.rows.append(row)
        return a


_ORIG_GOODS = G.run_goods_auction
_ORIG_LAND = G.run_land_auction


def collect_game(seed: int, difficulty: str, entrants, **kw) -> list[dict]:
    """One exact game's auctions (see the module docstring)."""
    rec = _Recorder()
    G.run_goods_auction, G.run_land_auction = rec.goods, rec.land
    try:
        r = G.play_game(seed, difficulty, entrants, **kw)
    finally:
        G.run_goods_auction, G.run_land_auction = _ORIG_GOODS, _ORIG_LAND
    for row in rec.rows:
        row["seed"], row["difficulty"] = seed, difficulty
    return rec.rows


def tables(n: int, seed0: int = 0, pool=None, difficulties=("beginner", "standard", "tournament")):
    """``n`` (seed, difficulty, entrants) drawn from the pool."""
    pool = pool or DEFAULT_POOL
    rnd = random.Random(seed0)
    out = []
    for i in range(n):
        seed = 50000 + seed0 * 10000 + i
        out.append((seed, difficulties[i % len(difficulties)], [rnd.choice(pool) for _ in range(4)]))
    return out


def _one(job):
    seed, diff, ents = job
    try:
        return collect_game(seed, diff, ents)
    except Exception as e:                     # (a strategy failing: skip the game)
        return [{"type": "error", "seed": seed, "error": repr(e)}]


def collect(path: str, jobs, workers: int = 1) -> int:
    """Plays the tables (``tables()``) and appends their rows to ``path``
    (JSON lines); seeds already in the file are skipped. Returns rows written."""
    done = set()
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                try:
                    done.add(json.loads(line).get("seed"))
                except ValueError:
                    pass
    todo = [j for j in jobs if j[0] not in done]
    written = 0
    with open(path, "a") as out:
        if workers > 1:
            from concurrent.futures import ProcessPoolExecutor
            with ProcessPoolExecutor(workers, initializer=low_priority) as ex:
                for rows in ex.map(_one, todo):
                    for row in rows:
                        out.write(json.dumps(row) + "\n")
                    written += len(rows)
                    out.flush()
        else:
            for job in todo:
                for row in _one(job):
                    out.write(json.dumps(row) + "\n")
                    written += 1
    return written


def low_priority() -> None:
    """This process at idle priority (the tools never take the machine)."""
    from ..priority import set_priority
    set_priority("idle")


def load(path: str) -> list[dict]:
    with open(path) as f:
        return [r for r in (json.loads(line) for line in f) if r.get("type") in ("goods", "land")]
