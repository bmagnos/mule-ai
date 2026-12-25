"""The approximate simulation (mule_game/sim/approx): it loads, plays whole
games quickly and plausibly, and leaves the exact path alone."""
from __future__ import annotations

import os

import pytest

from mule_game.sim import game as G
from mule_game.sim import play_game
from mule_game.sim.approx import hybrid, model
from mule_game.sim.approx.goods import ApproxGoodsAuction
from mule_game.world.model import Difficulty, Good


def test_model_loads():
    m = model.load()
    for key in model.DEFAULTS:
        assert key in m
    assert m["cycles_per_step"] >= 1


def test_approx_game_runs_and_is_its_own_game():
    a = play_game(1234, "standard", ["original"] * 4, mode="approx")
    b = play_game(1234, "standard", ["original"] * 4, mode="approx")
    assert a.scores == b.scores                      # the same seed: the same approximate game
    assert a.record["sim"] == "approx"
    assert a.rounds >= 12 or a.starved
    assert all(s > 0 for s in a.scores)
    assert all(m >= 0 for m in a.money)


def test_approx_with_strategies():
    r = play_game(77, "tournament", ["original", "cunning", "p:champion", "p:spoiler"], mode="approx")
    assert len(r.scores) == 4 and all(s > 0 for s in r.scores)
    trades = r.record["trades"]
    assert sum(sum(trades[g]["bought"]) + sum(trades[g]["sold"]) for g in trades) > 0


def test_approx_auctions_keep_the_books():
    """Every unit traded moves money from buyer to seller (or the store) at its
    price, goods stay in range, and the store's stock never goes negative."""
    checked = []

    def observer(stage, colony, info=None):
        pass

    real = G.run_goods_auction

    def goods(colony, good, fast=True, trace=None):
        before = [(pl.money, pl.goods[good]) for pl in colony.players]
        units = []

        def tr(a, what, data):
            if what == "unit":
                units.append((data["buyer"], data["seller"], data["price"]))
            if trace is not None:
                trace(a, what, data)
        a = ApproxGoodsAuction(colony, good, trace=tr).run()
        for p, pl in enumerate(colony.players):
            paid = sum(pr for b, s, pr in units if b == p) - sum(pr for b, s, pr in units if s == p)
            assert pl.money == before[p][0] - paid
            assert 0 <= pl.goods[good] <= 255
        assert colony.store.stock[good] >= 0
        assert a.units_traded == len(units)
        checked.append(good)
        return a

    G.run_goods_auction = goods
    try:
        play_game(4321, "standard", ["original", "p:trader", "cunning", "p:baron"], mode="approx",
                  observer=observer)
    finally:
        G.run_goods_auction = real
    assert len(checked) >= 40


def test_approx_land_auction_winner_pays_at_most_its_limit():
    rows = []
    real = G.run_land_auction

    def land(colony, plot, fast=True, trace=None):
        a = real(colony, plot, "approx", trace)
        if a.winner >= 0:
            rows.append((a.sale_price, a.spendable[a.winner], a.start_price))
        return a

    G.run_land_auction = land
    try:
        play_game(99, "tournament", ["original"] * 4, mode="fast")
    finally:
        G.run_land_auction = real
    for price, spendable, start in rows:
        assert start <= price <= max(start, spendable)


def test_exact_path_unchanged(monkeypatch):
    """The default (no mode, no MULE_SIM) is the exact fast path - the same game
    as the core's auctions."""
    monkeypatch.delenv(hybrid.ENV, raising=False)
    a = play_game(5, "beginner", ["original"] * 4)
    b = play_game(5, "beginner", ["original"] * 4, mode="fast")
    c = play_game(5, "beginner", ["original"] * 4, fast=False)
    assert a.scores == b.scores == c.scores
    assert "sim" not in a.record


def test_env_mode_and_hybrid_helpers(monkeypatch):
    monkeypatch.setenv(hybrid.ENV, "approx")
    r = play_game(6, "beginner", ["original"] * 4)
    assert r.record.get("sim") == "approx"
    monkeypatch.delenv(hybrid.ENV)
    assert hybrid.game_mode("hybrid") == "approx" and hybrid.game_mode("exact") == "fast"
    rb = hybrid.Rebase("hybrid", every=3, top=2)
    assert [g for g in range(10) if rb.due(g)] == [3, 6, 9]
    assert not hybrid.Rebase("approx").due(5)
    row = rb.note([(1.0, 0.8), (0.5, 0.6), (0.2, 0.1)])
    assert row["n"] == 3 and row["rank_corr"] == 1.0
    assert hybrid.is_exact({}) and not hybrid.is_exact({"sim": "approx"})
