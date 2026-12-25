"""Smart computer players against the original ones: plays whole games with
four computer players, headless and without screens (the world rules, the
land grant, the colony's land auctions, the development turns, production
and events, the real goods auctions), with the ``smart_ai`` mod on for one
seat (or more), and reports how often the smart players win and by how much.

    python tools/ai_duel.py [--games 40] [--difficulty standard|tournament|beginner]
                            [--smart 1] [--level sharp|ruthless] [--mods other_mod,...]
    python tools/ai_duel.py --baseline        (no smart player: the seats' own spread)
    python tools/ai_duel.py --set goods_auction.SPECULATE=False   (a constant changed: ablations)
    python tools/ai_duel.py --slow            (the core's auction classes instead of mule_game/sim's)

The smart seat rotates with the game number (game n: seat n mod 4, the next
ones after it if --smart is more), so no seat's advantage counts. Game n
starts the random generator n x 37 + 11 steps after power-on, as
tools/balance.py does, so the same command gives the same games. Runs at
low priority; run one at a time.

Win: the highest total score after the last round (a tie counts as half).
Margin: the smart player's total minus the best original player's total.
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
from dataclasses import dataclass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mule_game import modding                                           # noqa: E402
from mule_game.world import ai, auction, events, planet, production, scoring, store, turn  # noqa: E402
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species  # noqa: E402
from mule_game.world.rng import Random                                  # noqa: E402
from mule_game.sim import game as sim                                   # noqa: E402

# The auctions: mule_game/sim's fast ones (the same games, many times faster)
# run by the C engine (mule_game/sim/c_engine; the Python fast path with a
# notice if it is not built) unless --engine python (MULE_SIM_ENGINE=python),
# or the core's with --slow (MULE_SIM_SLOW=1); worker processes inherit both.
ENGINE = os.environ.get("MULE_SIM_ENGINE", "c")
FAST = False if os.environ.get("MULE_SIM_SLOW") == "1" else ("c" if ENGINE == "c" else True)


def use_sim(sim: str) -> None:
    """--sim exact|approx|hybrid (mule_game/sim/approx/hybrid.py): "approx" plays
    the approximate auctions (not the exact game); "hybrid" plays the duel
    approximately and then every --rebase-every-th game again exact (main)."""
    global FAST
    from mule_game.sim.approx import hybrid
    mode = hybrid.set_mode(sim)
    FAST = "approx" if mode == "approx" else FAST


def use_slow_auctions(slow: bool = True) -> None:
    """--slow: play with the core's auction classes (also in worker processes)."""
    global FAST
    FAST = False if slow else ("c" if ENGINE == "c" else True)
    os.environ["MULE_SIM_SLOW"] = "1" if slow else "0"


def use_engine(engine: str) -> None:
    """--engine c|python: who runs the fast auctions (also in worker processes)."""
    global ENGINE, FAST
    ENGINE = engine
    os.environ["MULE_SIM_ENGINE"] = engine
    if FAST:
        FAST = "c" if engine == "c" else True


AUCTIONED = (Good.SMITHORE, Good.CRYSTITE, Good.FOOD, Good.ENERGY)
COLOURS = ("blue", "green", "magenta", "red")


def low_priority(level: str = "below") -> None:
    """This process at below-normal (or idle) priority (mule_game/sim/priority.py)."""
    from mule_game.sim.priority import set_priority
    set_priority(level)


def new_colony(seed: int, difficulty: Difficulty) -> Colony:
    players = [Player(PlayerColor(i), Species.MECHTRON, True) for i in range(4)]
    rng = Random.power_on()
    rng.skip(seed * 37 + 11)
    colony = Colony(difficulty, players, rng=rng)
    planet.new_game(colony)
    return colony


def run_to_end(a, limit: int = 80000):
    frames = 0
    while not a.done and frames < limit:
        a.frame([0, 0, 0, 0])
        a.events.clear()
        frames += 1
    return a


def land_grant(colony: Colony) -> None:
    """The cursor sweeps the plots in number order; a computer claims its target
    when the cursor gets there; one whose target is gone picks again after it."""
    targets = dict(ai.land_grant_targets(colony))
    claimed: set[int] = set()
    for plot in colony.all_plots():
        if not plot.is_free:
            continue
        for number in list(colony.turn_order)[::-1]:
            if number in claimed or number not in targets:
                continue
            target = targets[number]
            if target is not None and target.index < plot.index:
                targets[number] = target = ai.pick_best_plot(colony, number, plot)
            if target is plot:
                plot.owner = colony.players[number]
                claimed.add(number)
                break


def land_auctions(colony: Colony, log: list | None = None) -> None:
    """The colony's plots for sale after the land grant (Standard, Tournament)."""
    sim.land_auctions(colony, log, FAST)


def goods_auction(colony: Colony, good, trace=None):
    """One goods auction to its end (fast unless --slow)."""
    return sim.run_goods_auction(colony, good, FAST, trace)


@dataclass
class GameResult:
    seed: int
    smart: tuple[int, ...]
    scores: list[int]
    land_bought: dict                   # player -> [(round, price)]

    @property
    def best_smart(self) -> int:
        return max(self.scores[p] for p in self.smart) if self.smart else 0

    @property
    def best_other(self) -> int:
        return max(s for p, s in enumerate(self.scores) if p not in self.smart)


def play_game(seed: int, difficulty: Difficulty) -> list[int]:
    """One whole game (mule_game/sim's round); the mods must be on already."""
    colony = new_colony(seed, difficulty)
    rec = sim.new_record(seed, difficulty.value, ["?"] * 4)
    with sim.c_strategy_kernels(ENGINE == "c" and FAST == "approx"):     # (FAST "c": play_colony's own)
        scores = sim.play_colony(colony, FAST, rec)
    bought: dict = {}
    for p, plots in enumerate(rec["land_bought"]):
        if plots:
            bought[p] = [tuple(x) for x in plots]
    return [s.total for s in scores.players], bought


def smart_seats(game: int, count: int) -> tuple[int, ...]:
    return tuple((game + i) % 4 for i in range(count))


def play(games: int, difficulty: Difficulty, smart: int, level: str, other_mods=(), other_settings=None,
         first: int = 0, verbose: bool = False) -> list[GameResult]:
    results = []
    for game in range(first, first + games):
        seats = smart_seats(game, smart)
        ids = list(other_mods)
        settings = dict(other_settings or {})
        if seats:
            ids.append("smart_ai")
            settings["smart_ai"] = dict(settings.get("smart_ai", {}), level=level,
                                        computers=COLOURS[seats[0]] if len(seats) == 1 else "all")
        modding.activate(ids, settings)
        try:
            scores, bought = play_game(game, difficulty)
        finally:
            modding.deactivate()
        result = GameResult(game, seats, scores, bought)
        results.append(result)
        if verbose:
            mark = "".join("S" if p in seats else "." for p in range(4))
            print(f"  game {game:3d} {mark} " + " ".join(f"{s:6d}" for s in scores), flush=True)
    return results


def report(results: list[GameResult], title: str) -> dict:
    n = len(results)
    if results[0].smart:
        wins = 0.0
        for r in results:
            top = max(r.scores)
            leaders = [p for p, s in enumerate(r.scores) if s == top]
            wins += sum(1 for p in leaders if p in r.smart) / len(leaders)
        margins = [r.best_smart - r.best_other for r in results]
        smart_avg = statistics.mean(r.scores[p] for r in results for p in r.smart)
        other_avg = statistics.mean(s for r in results for p, s in enumerate(r.scores) if p not in r.smart)
        expected = len(results[0].smart) / 4
        print(f"\n{title}: {n} games")
        print(f"  smart wins {wins / n * 100:5.1f}%  (a seat's fair share: {expected * 100:.0f}%)")
        print(f"  margin over the best original player: mean {statistics.mean(margins):+8.0f}, "
              f"median {statistics.median(margins):+8.0f}")
        print(f"  average score: smart {smart_avg:8.0f}, original {other_avg:8.0f} "
              f"({(smart_avg / other_avg - 1) * 100:+.0f}%)")
        land = [len(r.land_bought.get(p, [])) for r in results for p in r.smart]
        print(f"  plots bought at land auctions per smart player: {statistics.mean(land):.2f}")
        return dict(wins=wins / n, margin=statistics.mean(margins), smart=smart_avg, other=other_avg)
    seat_wins = [0.0] * 4
    for r in results:
        top = max(r.scores)
        leaders = [p for p, s in enumerate(r.scores) if s == top]
        for p in leaders:
            seat_wins[p] += 1 / len(leaders)
    print(f"\n{title}: {n} games, all original")
    print("  wins by seat: " + "  ".join(f"{COLOURS[p]} {w / n * 100:4.1f}%" for p, w in enumerate(seat_wins)))
    print(f"  average score {statistics.mean(s for r in results for s in r.scores):8.0f}")
    return dict(seat_wins=seat_wins)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--games", type=int, default=40)
    ap.add_argument("--first", type=int, default=0)
    ap.add_argument("--difficulty", default="standard", choices=[d.value for d in Difficulty])
    ap.add_argument("--smart", type=int, default=1, choices=[1, 4], help="smart players per game")
    ap.add_argument("--level", default="sharp", choices=["sharp", "ruthless"])
    ap.add_argument("--baseline", action="store_true", help="no smart player")
    ap.add_argument("--mods", default="", help="other mods, as main.py --mods")
    ap.add_argument("--set", action="append", default=[], metavar="MODULE.CONSTANT=VALUE",
                    help="change one of the cunning computers' constants (mods/smart_ai), "
                         "e.g. --set goods_auction.SPECULATE=False (for ablations)")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--slow", action="store_true", help="the core's auction classes (frame by frame)")
    ap.add_argument("--engine", choices=("c", "python"), default=ENGINE, help="who runs the fast auctions: c (default; mule_game/sim/c_engine, the same games) or python")
    from mule_game.sim.approx import hybrid
    hybrid.add_arguments(ap)
    args = ap.parse_args(argv)
    use_engine(args.engine)
    if args.slow:
        use_slow_auctions()
    if args.sim != "exact":
        use_sim(args.sim)
    low_priority()
    ids, settings = modding.parse_mods_arg(args.mods) if args.mods else ([], {})
    for change in args.set:
        import ast
        import importlib
        key, _eq, value = change.partition("=")
        name, attr = key.split(".")
        module = importlib.import_module("mods.smart_ai." + name)
        if not hasattr(module, attr):
            raise SystemExit(f"--set: mods.smart_ai.{name} has no {attr}")
        setattr(module, attr, ast.literal_eval(value))
    difficulty = Difficulty(args.difficulty)
    smart = 0 if args.baseline else args.smart
    t = time.time()
    results = play(args.games, difficulty, smart, args.level, ids, settings, args.first, args.verbose)
    title = f"{difficulty.value}, {'baseline' if not smart else f'{smart} {args.level} vs {4 - smart} original'}"
    if args.sim != "exact":
        title += f" [{args.sim}: approximate auctions]"
    report(results, title)
    print(f"  ({time.time() - t:.0f} s)")
    if args.sim == "hybrid":
        # the rebase: every rebase_every-th game again, exact (the numbers to quote)
        global FAST
        FAST = "c" if ENGINE == "c" else True
        t = time.time()
        exact = []
        for game in range(args.first, args.first + args.games, max(1, args.rebase_every)):
            exact += play(1, difficulty, smart, args.level, ids, settings, game, args.verbose)
        report(exact, title.split(" [")[0] + f" [exact rebase: every {args.rebase_every}th game]")
        print(f"  ({time.time() - t:.0f} s)")


if __name__ == "__main__":
    main()
