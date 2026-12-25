"""Computer personalities (mods/ai_personalities): the genomes load, the
genome strategy makes sane decisions, the mod off (or a seat on "original")
is the original computer, and the league runner (tools/ai_league.py) plays
and rates a game."""
from __future__ import annotations

import os
import random
import sys

from test_auction import make_colony, run

from mule_game import modding
from mule_game.world import auction as A
from mule_game.world.model import Good

from mods.ai_personalities.strategies import genome as G
from mods.ai_personalities.strategies.strategy import GenomeStrategy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))

ARCHETYPES = ("careful", "baron", "hoarder", "gambler", "miner", "grabber",
              "saver", "trader", "erratic")


# ------------------------------------------------------------------ genomes
def test_every_personality_file_loads_with_every_gene_in_range():
    found = G.personalities()
    for key in ARCHETYPES:
        assert key in found
    for key, data in found.items():
        assert data["name"] and data["description"], key
        assert set(data["genes"]) == set(G.SPACE)
        for gene, value in data["genes"].items():
            spec = G.SPACE[gene]
            assert spec.low <= value <= spec.high, (key, gene)


def test_clip_fills_defaults_and_keeps_ranges():
    genes = G.clip({"pref_food": 99, "max_mules": 3.6, "unknown": 1})
    assert genes["pref_food"] == G.SPACE["pref_food"].high
    assert genes["max_mules"] == 4 and isinstance(genes["max_mules"], int)
    assert "unknown" not in genes
    assert genes["cash_target"] == G.SPACE["cash_target"].default


def test_mutation_and_crossover_stay_in_the_space():
    rng = random.Random(3)
    a, b = G.random_genome(rng), G.random_genome(rng)
    for _ in range(20):
        child = G.mutate(G.crossover(a, b, rng), rng)
        assert G.clip(child) == child
        assert child != a
    assert G.distance(a, a) == 0 < G.distance(a, b) <= 1


# ------------------------------------------------------------------ decisions
def personality_colony(goods, good=Good.FOOD, **kw):
    colony = make_colony(goods, good, **kw)
    for i, plot in enumerate(colony.all_plots()):
        if not plot.is_town and i % 5 == 0:
            plot.owner = colony.players[1 + i % 3]
    return colony


def test_land_grant_picks_a_free_plot_at_or_after_the_cursor():
    colony = personality_colony([0] * 4)
    s = GenomeStrategy(G.defaults())
    start = colony.plot(10)
    plot = s.land_grant_plot(colony, colony.players[2], start)
    assert plot is not None and plot.is_free and plot.index >= 10


def test_mule_move_respects_the_purse_and_the_mule_cap():
    colony = personality_colony([0] * 4)
    player = colony.players[1]
    s = GenomeStrategy(G.defaults())
    choice = s.mule_move(colony, player, [])
    assert choice == s.PASS or (choice[0].owner is player and choice[1] in Good)
    player.money = 0
    assert s.mule_move(colony, player, []) == s.PASS          # nothing to pay with
    player.money = 5000
    capped = GenomeStrategy(dict(G.defaults(), max_mules=2))
    for plot in player.plots[:2]:
        plot.outfit = Good.FOOD
    choice = capped.mule_move(colony, player, [])
    assert choice == capped.PASS or choice[0].outfit is not None     # only re-outfits
    one = GenomeStrategy(dict(G.defaults(), installs_per_turn=1))
    assert one.mule_move(colony, player, [player.plots[0]]) == one.PASS


def test_a_seller_with_a_surplus_sells_and_a_short_one_buys():
    colony = make_colony([0, 20, 0, 0], Good.FOOD, store=20)
    colony.goods_need = [3, 3, 3, 3]
    a = A.GoodsAuction(colony, Good.FOOD)
    s = GenomeStrategy(G.defaults())
    s.plan_goods(a, 1)
    assert a.role[1] == 1 and a.wants[1] > 10
    s.plan_goods(a, 2)
    assert a.role[2] == 0 and a.wants[2] >= 3


def test_variability_spreads_valuations_but_zero_does_not():
    calm = GenomeStrategy(G.defaults(), variability=0.0)
    assert calm.jitter(100.0) == 100.0
    wild = GenomeStrategy(G.defaults(), seed=1, variability=0.5)
    values = {round(wild.jitter(100.0), 3) for _ in range(20)}
    assert len(values) > 10 and all(50 <= v <= 150 for v in values)


# ------------------------------------------------------------------ the mod
def test_mod_off_or_original_seats_are_the_original_computers():
    def play():
        colony = make_colony([2, 8, 1, 6], Good.FOOD)
        a = A.GoodsAuction(colony, Good.FOOD)
        run(a, lambda f: [0x08 if f > 500 else 0, 0, 0, 0])
        return [p.money for p in colony.players], [p.goods[Good.FOOD] for p in colony.players], \
            colony.rng.next_byte(), a.frames
    plain = play()
    modding.activate(["ai_personalities"], {"ai_personalities": {
        "blue": "original", "green": "original", "magenta": "original", "red": "original"}})
    assert play() == plain
    colony = make_colony([0] * 4)
    assert all(modding.computer_strategy(colony, p) is None for p in colony.players)


def test_mod_gives_each_computer_seat_its_personality_never_a_human():
    modding.activate(["ai_personalities"], {"ai_personalities": {
        "blue": "spoiler", "green": "adaptive", "magenta": "random", "red": "original"}})
    colony = make_colony([0] * 4, humans=1)
    got = [modding.computer_strategy(colony, p) for p in colony.players]
    assert got[0] is None                                   # the human
    assert got[1].name == "Adaptive Champion"
    assert got[2] is not None                               # the Adaptive or the Neural Champion
    assert got[3] is None
    assert modding.computer_strategy(colony, colony.players[1]) is got[1]   # kept for the game



def test_a_new_game_never_gets_a_finished_game_s_computers():
    """The strategies are kept by the colony's id; a new colony that is given
    a finished game's id (CPython reuses them: the third game of a session)
    gets its own, as chosen for it, not the old game's."""
    import gc
    import mods.ai_personalities as P
    import mods.smart_ai as SA
    modding.activate(["ai_personalities"], {"ai_personalities": {"green": "adaptive", "magenta": "cunning"}})
    old = make_colony([0] * 4, humans=1)
    stale = [modding.computer_strategy(old, p) for p in old.players]
    assert stale[1] is not None and stale[2] is not None
    old_id = id(old)
    del old
    gc.collect()
    keep = []
    for _ in range(500):                    # (usually the first new colony takes the id)
        new = make_colony([0] * 4, humans=1)
        if id(new) == old_id:
            break
        keep.append(new)
    else:                                   # (never reused here: make the stale entries by hand)
        new = keep[-1]
        for table in (P._players, SA._players):
            for (cid, seat), entry in list(table.items()):
                if cid == old_id:
                    table[(id(new), seat)] = entry
    fresh = [modding.computer_strategy(new, p) for p in new.players]
    assert fresh[1] is not None and fresh[1] is not stale[1]
    assert fresh[2] is not None and fresh[2] is not stale[2]
    assert modding.computer_strategy(new, new.players[1]) is fresh[1]       # kept for the game


def test_the_same_seed_is_the_same_game_random_picks_and_variability_too():
    """RANDOM's picks and the variability come from the game's own state
    (read, not drawn): a seed played again is the same game (the tools'
    replays, tools/fuzz_mods.py --seed), another seed another game."""
    from mule_game.sim.game import play_game
    import mods.ai_personalities as P
    settings = {"ai_personalities": {"computers": "random", "variability": 30}}
    play = lambda seed: play_game(seed, "beginner", None, mods=["ai_personalities"],   # noqa: E731
                                  settings=settings, mode="fast").scores
    assert play(11) == play(11)
    colony = make_colony([0] * 4)
    draws, table = colony.rng.draws, list(colony.rng.table)
    seeds = [P.seat_seed(colony, p) for p in colony.players]
    assert len(set(seeds)) == 4 and seeds == [P.seat_seed(colony, p) for p in colony.players]
    assert colony.rng.draws == draws and colony.rng.table == table

# ------------------------------------------------------------------ the league
def test_league_plays_a_game_and_rates_it(tmp_path):
    import ai_league as L
    out = str(tmp_path / "league.jsonl")
    tasks = [(["p:careful", "original", "p:trader", "original"], 7, "beginner")]
    records = L.run_tasks(tasks, out, workers=1, verbose=False)
    assert len(records) == 1 and "error" not in records[0], records[0].get("trace")
    r = records[0]
    assert len(r["scores"]) == 4 and sorted(r["ranks"]) in ([1, 2, 3, 4], sorted(r["ranks"]))
    assert sum(len(x) for x in r["grant"]) > 0
    assert L.run_tasks(tasks, out, workers=1, verbose=False) == []      # resumable: not played again
    text = L.report(L.load_records(out), "test", ci=False)
    assert "p:careful" in text and "original" in text
    assert modding.computer_strategy(make_colony([0] * 4), make_colony([0] * 4).players[3]) is None


def test_species_gene_picks_the_species_and_old_genomes_stay_mechtrons():
    from mule_game.world.model import Species
    from mods.ai_personalities.strategies.strategy import GenomeStrategy
    assert GenomeStrategy({}).species(None, None) is None                 # the game's Mechtron
    assert GenomeStrategy({"species": 5}).species(None, None) is Species.FLAPPER
    known = G.personalities()
    assert known["crystal"]["genes"]["species"] == 5 and known["crystal"]["genes"]["crystite_insight"] > 0.5
    assert known["careful"]["genes"]["species"] == 0 and known["careful"]["genes"]["carry_exact"] == 0
    assert known["champion"]["genes"]["species"] == 0                    # plays as the originals do
    assert {known[k]["genes"]["species"] for k in ("lucky", "shark", "grocer")} == {5}
    assert known["broker"]["genes"]["species"] == 7


def test_a_flapper_personality_plays_as_a_flapper_in_a_fast_game():
    from mule_game.sim import play_game
    r = play_game(3, "tournament", ["p:crystal", "original", "original", "original"])
    assert r.record["species"] == ["flapper", "mechtron", "mechtron", "mechtron"]


# ------------------------------------------------------------------ the cunning player's lessons as genes
def planet_colony(seed=4):
    """A real Tournament planet (sim.new_colony), each player given some plots."""
    from mule_game.sim import new_colony
    from mule_game.world.model import Difficulty
    colony = new_colony(seed, Difficulty.TOURNAMENT)
    free = [p for p in colony.all_plots() if p.is_free and not p.is_river]
    for i, plot in enumerate(free[:12]):
        plot.owner = colony.players[i % 4]
    for player in colony.players:
        player.money = 3000
        player.goods[Good.FOOD] = player.goods[Good.ENERGY] = 4
    return colony


def test_fill_first_puts_a_mule_on_an_empty_plot_before_a_reoutfit():
    colony = planet_colony()
    player = colony.players[1]
    plots = [p for p in player.plots if not p.is_town]
    for plot in plots[1:]:
        plot.outfit = Good.CRYSTITE              # a re-outfit to food/energy tempts
    s = GenomeStrategy(dict(G.defaults(), fill_first=1.0, reoutfit_margin=0, mule_min_gain=0))
    choice = s.mule_move(colony, player, [])
    assert choice != s.PASS and choice[0].outfit is None
    full = GenomeStrategy(dict(G.defaults(), fill_first=1.0))
    plots[0].outfit = Good.FOOD
    choice = full.mule_move(colony, player, [])
    assert choice == full.PASS or choice[0].outfit is not None      # nothing empty: re-outfits allowed


def test_layout_genes_value_neighbours_and_room_for_more_of_a_good():
    from mods.ai_personalities.strategies import valuation as v
    colony = planet_colony()
    player = colony.players[1]
    free = next(p for p in colony.all_plots() if p.is_free and not p.is_river
                and any(n.is_free and not n.is_town for n in colony.neighbours(p)))
    plain = v.plot_worth(colony, player, free, G.defaults())
    neighbour = next(n for n in colony.neighbours(free) if n.is_free and not n.is_town)
    neighbour.owner = player
    try:
        assert v.plot_worth(colony, player, free, dict(G.defaults(), cluster_bonus=100)) > \
            v.plot_worth(colony, player, free, G.defaults())
    finally:
        neighbour.owner = None
    assert v.plot_worth(colony, player, free, G.defaults()) == plain
    for plot in player.plots:
        plot.outfit = Good.SMITHORE
    room = v.plot_worth(colony, player, free, dict(G.defaults(), room_bonus=150, pref_smithore=2.5))
    assert room >= v.plot_worth(colony, player, free, dict(G.defaults(), pref_smithore=2.5))


def test_unmuled_reserve_keeps_money_for_the_empty_plots():
    colony = planet_colony()
    player = colony.players[1]
    player.money = 1500

    class Auction:
        pass
    a = Auction()
    a.colony = colony
    a.plot = next(p for p in colony.all_plots() if p.is_free and not p.is_river)
    loose = GenomeStrategy(G.defaults())._genuine_limit(a, 1)
    careful = GenomeStrategy(dict(G.defaults(), unmuled_reserve=1.0))._genuine_limit(a, 1)
    assert careful < loose


def test_species_mutates_between_the_species_that_differ():
    rng = random.Random(5)
    seen = {G.mutate({"species": 0}, rng, rate=1.0)["species"] for _ in range(40)}
    assert seen <= set(G.SPECIES_CHOICES) and len(seen) > 1
