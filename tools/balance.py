"""Balance measurements for the economy mods: plays many whole games with four
computer players, headless and without screens (the rules in mule_game/world,
the real goods auctions, the computer players' real decisions), and reports
what investments return.

    python tools/balance.py crystite [--games 60] [--mods crystite_market:anchor=120,...]
    python tools/balance.py factory  [--games 60] [--mods factory:cost=600]
    python tools/balance.py sweep    [--games 30]      (crystite price settings)

crystite  Smithore against crystite, per M.U.L.E.: for every plot that holds
          crystite and every round of every game, what one more M.U.L.E. there
          would have earned if outfitted for smithore or for crystite, to the end
          of the game, at the prices the store paid in that game's auctions
          (smithore: its price that round; crystite: the price rounded down to
          the $4 steps), minus the outfit. Both get the same learning-curve and
          neighbour bonus: the average the computer players' smithore M.U.L.E.s
          got that round (so a crystite miner is assumed to be as good at it as
          they are at smithore), and the difficulty's random spread. Reports
          mean, standard deviation, how often crystite beats smithore, and the
          prices' mean and round-to-round volatility.
factory   With the factory mod on (the computer players buy factories): each
          factory's extra units each round x the store price of its good that
          round; payback = rounds until the extra income covers its cost.
sweep     The crystite table for a grid of crystite_market settings.

The goods auctions are mule_game/sim's fast ones (the same games as the
core's auction classes, many times faster); --slow uses the core's.

Seeds: game n starts the random generator n x 37 + 11 steps after power-on
(the title screen's wait), so the same --games gives the same games. Runs at
low priority (one process).
"""
from __future__ import annotations

import argparse
import os
import random
import statistics
import sys
from dataclasses import dataclass, field

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mule_game import modding                                           # noqa: E402
from mule_game.world import ai, auction, events, planet, production, scoring, store, turn  # noqa: E402
from mule_game.world.model import (Colony, Difficulty, Good, Player, PlayerColor,  # noqa: E402
                                   Species)
from mule_game.world.rng import Random                                  # noqa: E402

from mule_game.sim.fast_auction import FastGoodsAuction             # noqa: E402

AUCTIONED = (Good.SMITHORE, Good.CRYSTITE, Good.FOOD, Good.ENERGY)
FAST = True             # mule_game/sim's fast goods auctions (the same games); --slow: the core's


def low_priority() -> None:
    """Be nice to the machine: below-normal priority (mule_game/sim/priority.py)."""
    from mule_game.sim.priority import set_priority
    set_priority("below")


# ---------------------------------------------------------------- one game
@dataclass
class RoundRecord:
    round: int
    price: dict                         # store price of each good at its auction
    traded: dict                        # average price paid in the auction (None: no trade)
    smithore_bonus: float               # average units per working smithore M.U.L.E. above its plot's base
    production: dict                    # plot index -> (good, units) this round
    factories: dict                     # plot index -> (good, units, units without the factory)


@dataclass
class GameRecord:
    seed: int
    difficulty: Difficulty
    crystite: list[int]                 # crystite level of each plot at the end
    river: list[bool]
    smithore_base: list[int] = field(default_factory=list)   # smithore per M.U.L.E. before bonuses
    rounds: list[RoundRecord] = field(default_factory=list)
    factories_built: list = field(default_factory=list)   # (round, plot index, cost)
    scores: list[int] = field(default_factory=list)


def new_colony(seed: int, difficulty: Difficulty) -> Colony:
    players = [Player(PlayerColor(i), Species.MECHTRON, True) for i in range(4)]
    rng = Random.power_on()
    rng.skip(seed * 37 + 11)
    colony = Colony(difficulty, players, rng=rng)
    planet.new_game(colony)
    return colony


def run_auction(colony: Colony, good: Good) -> float | None:
    if FAST:
        a = FastGoodsAuction(colony, good).run()
    else:
        a = auction.GoodsAuction(colony, good)
        frames = 0
        while not a.done and frames < 60000:
            a.frame([0, 0, 0, 0])
            a.events.clear()
            frames += 1
    return a.trade_price_sum / a.units_traded if a.units_traded and a.units_traded != 0xFF else None


def unboosted(colony: Colony, plot, units: int) -> int:
    """What a plot would have made without its factory (for the payback)."""
    fn = getattr(sys.modules.get("mods.factory"), "units_without_factory", None)
    return fn(colony, plot, units) if fn else units


def play_game(seed: int, difficulty: Difficulty) -> GameRecord:
    colony = new_colony(seed, difficulty)
    record = GameRecord(seed, difficulty, [], [])
    while not colony.is_last_round:
        planet.start_round(colony)
        if colony.free_plots():
            for number, target in ai.land_grant_targets(colony).items():
                if target is not None and target.owner is None:
                    target.owner = colony.players[number]
        store.prepare_development(colony)
        for number in colony.turn_order:
            player = colony.players[number]
            events.place_wampus(colony)
            events.personal_event(colony, player)
            colony.rng.below(64)
            clock = turn.TurnClock(turn.development_time(colony, player))
            for step in ai.development_turn(colony, player, clock):
                if step is not None and type(step).__name__ == "BuildOnPlot":
                    record.factories_built.append((colony.round, step.plot.index, step.cost))
        production.run_production(colony)
        list(production.reveal_steps(colony))
        if not colony.is_last_round:
            event = events.pick_round_event(colony)
            if event is not None:
                events.apply_round_event(colony, event)
        store.settle_production(colony)
        holdings = colony.holdings()
        mules = holdings.mules[Good.SMITHORE]
        working = sum(1 for p in colony.all_plots() if p.outfit is Good.SMITHORE and p.production > 0)
        made = sum(p.production - p.base_yield[Good.SMITHORE] for p in colony.all_plots()
                   if p.outfit is Good.SMITHORE and p.production > 0)
        bonus = (made / working) if working else 1.0
        prod = {p.index: (p.outfit, p.production) for p in colony.all_plots() if p.outfit is not None}
        facts = {p.index: (p.outfit, p.production, unboosted(colony, p, p.production))
                 for p in colony.all_plots() if getattr(p, "building", None) and p.outfit is not None}
        price = {g: colony.store.price[g] for g in Good}
        traded = {}
        for good in AUCTIONED:
            traded[good] = run_auction(colony, good)      # (the food auction raises the food need itself)
        record.rounds.append(RoundRecord(colony.round, price, traded, max(0.0, bonus), prod, facts))
        if not colony.is_last_round:
            store.build_mules(colony)
        scores = scoring.compute_scores(colony)
        if colony.starved is not None:
            break
    record.scores = [s.total for s in scores.players]
    record.crystite = [colony.plot(i).crystite for i in range(45)]
    record.river = [colony.plot(i).is_river or colony.plot(i).is_town for i in range(45)]
    record.smithore_base = [colony.plot(i).base_yield[Good.SMITHORE] for i in range(45)]
    del mules
    return record


def play_games(n: int, difficulty: Difficulty, mod_ids=(), settings=None) -> list[GameRecord]:
    modding.activate(mod_ids, settings or {})
    try:
        return [play_game(seed, difficulty) for seed in range(n)]
    finally:
        modding.deactivate()


# ---------------------------------------------------------------- crystite against smithore
def spread(rng: random.Random, units: int, width: int) -> int:
    """The difficulty's random spread, roughly as production.produce draws it."""
    if width == 0:
        return units
    return units + round(rng.gauss(0, width / 2))       # bell-shaped, std width/2 units


@dataclass
class Investment:
    level: int
    start: int
    smithore: float
    crystite: float


def investments(record: GameRecord, max_output: int = 8) -> list[Investment]:
    """Every crystite plot (level >= 1) x every start round: one more M.U.L.E.
    there until the end of the game, smithore or crystite (see the module
    docstring). Profit = sales - outfit."""
    rng = random.Random(record.seed)
    width = record.difficulty.level
    out = []
    rounds = record.rounds
    outfit_s, outfit_c = 75, 100
    for index in range(45):
        level = record.crystite[index]
        if record.river[index] or level < 1:
            continue
        # the units each round (the same spread draws for both goods)
        units_s, units_c = [], []
        for r in rounds:
            b = r.smithore_bonus
            whole = int(b)
            extra = 1 if rng.random() < b - whole else 0
            d = spread(rng, 0, width)
            units_s.append(max(0, min(max_output, record.smithore_base[index] + whole + extra + d)))
            units_c.append(max(0, min(max_output, level + whole + extra + d)))
        for start in range(len(rounds)):
            s = sum(units_s[t] * rounds[t].price[Good.SMITHORE] for t in range(start, len(rounds))) - outfit_s
            c = sum(units_c[t] * (rounds[t].price[Good.CRYSTITE] & ~3) for t in range(start, len(rounds))) - outfit_c
            out.append(Investment(level, start + 1, s, c))
    return out


def price_stats(records: list[GameRecord], good: Good) -> tuple[float, float, float]:
    """Mean price, its standard deviation, and the mean size of a round-to-round
    change relative to the price (volatility)."""
    prices, moves = [], []
    for rec in records:
        ps = [r.price[good] for r in rec.rounds]
        prices += ps
        moves += [abs(b - a) / a for a, b in zip(ps, ps[1:]) if a]
    return statistics.mean(prices), statistics.pstdev(prices), statistics.mean(moves) if moves else 0.0


def crystite_report(records: list[GameRecord], title: str = "") -> dict:
    inv = [i for rec in records for i in investments(rec)]
    rows = {}
    for name, keep in (("level 1", lambda i: i.level == 1), ("level 2", lambda i: i.level == 2),
                       ("level 3+", lambda i: i.level >= 3), ("level 2+", lambda i: i.level >= 2),
                       ("all crystite plots", lambda i: True)):
        sel = [i for i in inv if keep(i)]
        if not sel:
            continue
        # per round held, so early and late starts weigh the same
        n_rounds = [len(records[0].rounds) - i.start + 1 for i in sel]
        s = [i.smithore / n for i, n in zip(sel, n_rounds)]
        c = [i.crystite / n for i, n in zip(sel, n_rounds)]
        wins = sum(1 for i in sel if i.crystite > i.smithore) / len(sel)
        rows[name] = dict(n=len(sel), s_mean=statistics.mean(s), s_std=statistics.pstdev(s),
                          c_mean=statistics.mean(c), c_std=statistics.pstdev(c), wins=wins)
    sp, cp = price_stats(records, Good.SMITHORE), price_stats(records, Good.CRYSTITE)
    rows["prices"] = dict(smithore=sp, crystite=cp)
    if title:
        print(f"\n{title}")
    print(f"  smithore price {sp[0]:6.1f} +- {sp[1]:5.1f}, moves {sp[2] * 100:4.0f}% a round")
    print(f"  crystite price {cp[0]:6.1f} +- {cp[1]:5.1f}, moves {cp[2] * 100:4.0f}% a round")
    print(f"  {'plots':20s} {'n':>6s}  {'smithore $/round':>17s}  {'crystite $/round':>17s}  crystite wins")
    for name, r in rows.items():
        if name == "prices":
            continue
        print(f"  {name:20s} {r['n']:6d}  {r['s_mean']:8.1f} +- {r['s_std']:5.1f}  "
              f"{r['c_mean']:8.1f} +- {r['c_std']:5.1f}  {r['wins'] * 100:5.1f}%")
    return rows


# ---------------------------------------------------------------- factories
def factory_report(records: list[GameRecord], cost_of=lambda rec: None) -> dict:
    """Each factory's extra income per round (extra units x the store price of
    its good that round) and its payback in rounds."""
    paybacks, extras, unpaid, built = [], [], 0, 0
    for rec in records:
        for (rnd, index, cost) in rec.factories_built:
            built += 1
            total, payback = 0, None
            for r in rec.rounds[rnd - 1:]:
                if index in r.factories:
                    good, units, plain = r.factories[index]
                    extra = (units - plain) * r.price[good]
                    total += extra
                    extras.append(extra)
                if payback is None and total >= cost:
                    payback = r.round - rnd + 1
            if payback is None:
                unpaid += 1
            else:
                paybacks.append(payback)
    games = len(records)
    out = dict(built=built, per_game=built / games if games else 0,
               extra=statistics.mean(extras) if extras else 0.0,
               payback=statistics.mean(paybacks) if paybacks else None,
               median=statistics.median(paybacks) if paybacks else None,
               unpaid=unpaid)
    print(f"  factories {built} ({out['per_game']:.1f} a game), extra income "
          f"${out['extra']:.0f} a round, payback mean "
          f"{out['payback'] if out['payback'] is None else round(out['payback'], 1)} rounds, median "
          f"{out['median']}, never paid back {unpaid}")
    return out


def average_scores(records: list[GameRecord]) -> float:
    return statistics.mean(sum(r.scores) / 4 for r in records)


# ---------------------------------------------------------------- command line
def parse_mods(text: str | None):
    if not text:
        return [], {}
    return modding.parse_mods_arg(text)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["crystite", "factory", "sweep"])
    ap.add_argument("--games", type=int, default=60)
    ap.add_argument("--difficulty", default="all", help="beginner, standard, tournament or all")
    ap.add_argument("--mods", default=None, help="as main.py --mods, e.g. crystite_market:anchor=120")
    ap.add_argument("--slow", action="store_true", help="the core's auction classes (frame by frame)")
    args = ap.parse_args(argv)
    global FAST
    FAST = not args.slow
    low_priority()
    levels = list(Difficulty) if args.difficulty == "all" else [Difficulty(args.difficulty)]
    ids, settings = parse_mods(args.mods)
    if args.what == "crystite":
        for d in levels:
            crystite_report(play_games(args.games, d, ids, settings),
                            f"{d.value}, {args.games} games, mods: {args.mods or 'none'}")
    elif args.what == "factory":
        ids = ids or ["factory"]
        for d in levels:
            print(f"\n{d.value}, {args.games} games, mods: {','.join(ids)} {settings or ''}")
            recs = play_games(args.games, d, ids, settings)
            factory_report(recs)
            base = play_games(args.games, d, [i for i in ids if i != "factory"], settings)
            print(f"  average player score {average_scores(recs):.0f} (without factories {average_scores(base):.0f})")
    else:
        sweep(args.games, levels)


def sweep(games: int, levels) -> None:
    grid = [dict(anchor=a, swing=s, shocks=k)
            for a in (40, 45, 50, 55) for s, k in ((50, 20), (70, 25))]
    for d in levels:
        for g in grid:
            crystite_report(play_games(games, d, ["crystite_market"], {"crystite_market": g}),
                            f"{d.value} {g}")


if __name__ == "__main__":
    main()
