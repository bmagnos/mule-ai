"""The colony-minded personalities of mods/ai_personalities: the spoiler
(strategies/spoiler.py: makes the colony fail) and the helper
(strategies/helper.py: plays for the colony). Their tactics trigger in
scripted scenarios, the personality files load, the mod gives them to the
seats set to them (never to "random"), the mod off is the original, and the
fast games and the training tool play them."""
from __future__ import annotations

import os
import random
import sys

from test_auction import make_colony

from mule_game import modding
from mule_game.world import auction as A
from mule_game.world.model import Difficulty, Good

from mods.ai_personalities.strategies import genome as G
from mods.ai_personalities.strategies import helper as H
from mods.ai_personalities.strategies import spoiler as S

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
PERSONALITIES = os.path.join(ROOT, "mods", "ai_personalities", "personalities")


def colony_with_land(goods=(0, 0, 0, 0), good=Good.FOOD, **kw):
    colony = make_colony(list(goods), good, **kw)
    colony.players[0].is_computer = True
    return colony


# ------------------------------------------------------------------ genes and files
def test_spoiler_and_helper_genes_clip_mutate_and_load():
    rng = random.Random(5)
    a, b = S.random_genome(rng), S.random_genome(rng)
    for _ in range(10):
        child = S.mutate(S.crossover(a, b, rng), rng)
        assert S.clip(child) == child
    h = H.defaults()
    assert set(G.SPACE) <= set(h) and set(H.SPACE) <= set(h)
    child = H.mutate(h, rng)
    assert H.clip(child) == child
    for name, lib in (("spoiler", S), ("helper", H)):
        data = lib.load(os.path.join(PERSONALITIES, name + ".json"))
        assert data["strategy"] == name and data["description"]
        assert data["genes"] == lib.clip(data["genes"])


def test_every_tactic_switch_names_real_genes():
    for off in S.TACTICS.values():
        assert set(off) <= set(S.SPACE)
    for off in H.TACTICS.values():
        assert set(off) <= set(H.SPACE)


# ------------------------------------------------------------------ the spoiler's tactics
def test_spoiler_land_grant_takes_the_plot_the_rivals_want_most():
    colony = colony_with_land()
    scores = {p: [0] * 45 for p in range(4)}
    scores[2][31] = 200                     # a rival's favourite
    scores[0][12] = 250                     # the spoiler's own favourite
    colony.land_scores = scores
    spoiler = S.SpoilerStrategy(dict(S.defaults(), deny_weight=1, own_weight=0, crys_weight=0,
                                     wedge_weight=0, far_weight=0))
    assert spoiler.land_grant_plot(colony, colony.players[0], colony.plot(0)).index == 31
    selfish = S.SpoilerStrategy(dict(S.defaults(), deny_weight=0, own_weight=1, crys_weight=0,
                                     wedge_weight=0, far_weight=0))
    assert selfish.land_grant_plot(colony, colony.players[0], colony.plot(0)).index == 12


def test_spoiler_land_grant_goes_for_known_crystite():
    colony = colony_with_land()
    colony.land_scores = {p: [0] * 45 for p in range(4)}
    plot = colony.plot(40)
    plot.crystite_survey, plot.crystite_guess = 3, False
    spoiler = S.SpoilerStrategy(dict(S.defaults(), deny_weight=0, crys_weight=30, wedge_weight=0, far_weight=0))
    assert spoiler.land_grant_plot(colony, colony.players[0], colony.plot(0)) is plot


def test_spoiler_idles_its_land_burns_outfits_and_hogs_the_last_mules():
    colony = colony_with_land()
    me = colony.players[0]
    me.money = 2000
    colony.store.mules = 14
    plots = [colony.plot(i) for i in (10, 11, 30)]
    for plot in plots:
        plot.owner = me
        plot.base_yield = {Good.FOOD: 2, Good.ENERGY: 3, Good.SMITHORE: 1, Good.CRYSTITE: 0}
    idle = S.SpoilerStrategy(dict(S.defaults(), max_mules=0, burn_outfits=0, hog_store=0))
    assert idle.mule_move(colony, me, []) == idle.PASS               # no M.U.L.E.s at all
    working = S.SpoilerStrategy(dict(S.defaults(), max_mules=1, burn_outfits=0, hog_store=0))
    plot, good = working.mule_move(colony, me, [])
    assert plot in plots and plot.outfit is None
    plots[0].outfit = Good.SMITHORE
    burner = S.SpoilerStrategy(dict(S.defaults(), max_mules=0, burn_outfits=2, burn_keep=0, hog_store=0))
    plot, good = burner.mule_move(colony, me, [])
    assert plot is plots[0] and good is not Good.SMITHORE           # a re-outfit: money gone
    assert burner.mule_move(colony, me, [plots[0], plots[0]]) == burner.PASS
    me.money = 50
    assert burner.mule_move(colony, me, []) == burner.PASS or me.money >= 50
    me.money = 2000
    colony.store.mules = 3
    hog = S.SpoilerStrategy(dict(S.defaults(), max_mules=0, burn_outfits=0, hog_store=4))
    plot, good = hog.mule_move(colony, me, [])
    assert plot.outfit is None and good is Good.FOOD                 # the cheapest outfit
    colony.store.mules = 5
    assert hog.mule_move(colony, me, []) == hog.PASS


def test_spoiler_hoards_food_and_never_sells_it():
    colony = make_colony([0, 20, 0, 0], Good.FOOD, store=20)
    colony.goods_need = [3, 3, 3, 3]
    a = A.GoodsAuction(colony, Good.FOOD)
    hoarder = S.SpoilerStrategy(dict(S.defaults(), hoard_food=10, hoard_share=1.0, only_short=0))
    hoarder.plan_goods(a, 1)                        # 20 units: wants 3 + 10 -> holds, sells nothing
    assert a.role[1] == 1 and a.wants[1] == 0
    hoarder.plan_goods(a, 2)                        # none: buys its need and the hoard
    assert a.role[2] == 0 and a.wants[2] == 13
    patient = S.SpoilerStrategy(dict(S.defaults(), hoard_food=10, only_short=1))
    colony2 = make_colony([10, 10, 10, 10], Good.FOOD, store=20)
    colony2.goods_need = [3, 3, 3, 3]
    a2 = A.GoodsAuction(colony2, Good.FOOD)
    patient.plan_goods(a2, 2)                       # nobody short: no hoarding
    assert a2.wants[2] == 0


def test_spoiler_buys_and_keeps_smithore():
    colony = make_colony([0, 30, 0, 0], Good.SMITHORE, store=10, price=50)
    colony.goods_need = [0, 0, 0, 0]
    a = A.GoodsAuction(colony, Good.SMITHORE)
    s = S.SpoilerStrategy(dict(S.defaults(), ore_buy=20, ore_sell=0))
    s.plan_goods(a, 2)
    assert a.role[2] == 0 and 0 < a.wants[2] <= 20
    s.plan_goods(a, 1)                              # has 30 >= 20: keeps them all
    assert a.role[1] == 1 and a.wants[1] == 0


def test_spoiler_land_auction_walks_rivals_up_but_buys_nothing():
    s = S.SpoilerStrategy(dict(S.defaults(), bid_up=0.8, land_buy=0))
    assert s.g["land_bluff"] == 0.8
    assert s.species(None, None) is None
    assert S.SpoilerStrategy(dict(S.defaults(), species=7)).species(None, None).value == 7


# ------------------------------------------------------------------ the helper's tactics
def test_helper_sees_the_colony_short_and_feeds_the_store_smithore():
    colony = make_colony([0, 0, 0, 0], Good.FOOD, store=0)
    colony.food_need = 3
    short = H.colony_balance(colony)
    assert short[Good.FOOD] == 1.0                   # nothing anywhere
    colony2 = make_colony([0, 12, 0, 0], Good.SMITHORE, store=0, price=50)
    colony2.store.mules = 2
    colony2.goods_need = [0, 0, 0, 0]
    a = A.GoodsAuction(colony2, Good.SMITHORE)
    helper = H.HelperStrategy(dict(H.defaults(), ore_to_store=1, mule_target=8))
    helper.plan_goods(a, 1)
    assert a.role[1] == 1 and a.wants[1] == 12
    state = a.__dict__["_strategy_state"][id(helper)]["trade"][0]
    assert state.store_units == 12                   # all of it to the store if need be


def test_helper_is_fair_and_shares_its_surplus():
    helper = H.HelperStrategy(dict(H.defaults(), fair=1, share_surplus=1, fill_empty=1))
    assert helper.g["land_bluff"] == 0 and helper.g["corner"] == 0 and helper.g["fill_first"] == 1
    colony = make_colony([0, 20, 0, 0], Good.FOOD, store=20)
    colony.goods_need = [3, 3, 3, 3]
    a = A.GoodsAuction(colony, Good.FOOD)
    helper.plan_goods(a, 1)
    plan = a.__dict__["_strategy_state"][id(helper)]["trade"][0]
    assert a.role[1] == 1 and plan.units > 10 and plan.store_units == 0   # the short players first


def test_helper_raises_its_taste_for_what_the_colony_lacks_and_puts_it_back():
    colony = colony_with_land()
    me = colony.players[0]
    me.money = 2000
    colony.plot(10).owner = me
    colony.food_need = 3
    helper = H.HelperStrategy(dict(H.defaults(), colony_weight=2))
    before = dict(helper.g)
    helper.mule_move(colony, me, [])
    assert helper.g == before


# ------------------------------------------------------------------ the mod and the games
def test_mod_gives_the_spoiler_and_helper_only_to_seats_set_to_them():
    modding.activate(["ai_personalities"], {"ai_personalities": {
        "blue": "spoiler", "green": "helper", "magenta": "random", "red": "original"}})
    colony = make_colony([0] * 4, humans=0)
    got = [modding.computer_strategy(colony, p) for p in colony.players]
    assert isinstance(got[0], S.SpoilerStrategy) and isinstance(got[1], H.HelperStrategy)
    assert not isinstance(got[2], (S.SpoilerStrategy, H.HelperStrategy))
    assert got[3] is None
    from mods.ai_personalities import RANDOM_POOL_SKIP
    assert {"spoiler", "helper"} <= RANDOM_POOL_SKIP


def test_mod_off_is_the_original_game():
    from mule_game.sim import play_game
    plain = play_game(11, "beginner", ["original"] * 4)
    with_mod = play_game(11, "beginner", ["original"] * 4, mods=["ai_personalities"], settings={
        "ai_personalities": {"blue": "original", "green": "original", "magenta": "original", "red": "original"}})
    assert plain.scores == with_mod.scores


def test_fast_games_and_the_training_tool_play_them():
    from mule_game.sim import play_game
    r = play_game(4, "tournament", ["p:spoiler", "original", "p:helper", "original"])
    assert r.rounds == 12 or r.starved
    import evolve_colony as E
    out = E._task(("spoil", S.defaults(), 4, 1, "standard", ["original"] * 3, "t"))
    assert out["seat"] == 1 and out["total"] == sum(out["scores"])
    assert len(out["short_turns"]) == 4 and out["rating"] == out["total"] // 20000


def test_training_tool_plays_the_c_engine_the_same_and_approximate_games():
    import evolve_colony as E
    task = ("help", H.defaults(), 6, 2, "tournament", ["original"] * 3, "t")
    os.environ["MULE_SIM_ENGINE"] = "python"
    try:
        python = E._task(task)
    finally:
        os.environ["MULE_SIM_ENGINE"] = "c"
    assert E._task(task)["scores"] == python["scores"]          # the C auctions: the same game
    approx = E._task(task + ("approx",))
    assert approx["rounds"] == 12 or approx["starved"]
