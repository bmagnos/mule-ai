"""Whole games between four computer players, headless, as the tools play them.

The round is the core's (world/): land grant (the cursor sweeps the plots in
number order), the colony's land auctions (Standard, Tournament), each
player's development turn (``ai.development_turn``: the turn time from the
food, walking and installing charged to the turn clock, the pub with what
time is left), production and the round event, the four goods auctions,
M.U.L.E. building and scores. Only the auctions are run by the fast classes
(``fast=True``) or the core's (``fast=False``); everything else is the same
code either way.

Entrants (one per seat, players 0-3):

* ``None`` / ``"original"`` - the original computer player;
* ``"cunning"`` / ``"cunning:sharp"`` / ``"cunning:ruthless"`` - the
  ``smart_ai`` mod's player (through the mod's own setup);
* ``"p:<id>"`` - a personality of ``mods/ai_personalities/personalities/``;
  ``"g:<path>"`` - a genome file; ``{"genes": {...}, "label": ...}`` - a genome
  in memory (``GenomeStrategy`` of the ai_personalities mod);
* a ``modding.ComputerStrategy`` object, or a callable ``fn(colony, player)``
  returning one (or None for the original).
"""
from __future__ import annotations

import contextlib
import sys

import time
from dataclasses import dataclass, field

from .. import modding
from ..world import ai, auction, events, maps, planet, production, scoring, store, turn, wampus
from ..world.model import ORIGINAL_MAP, Colony, Difficulty, Good, MapShape, Player, PlayerColor, Species
from ..world.rng import Random
from .fast_auction import FastGoodsAuction, FastLandAuction
from . import fast_ai

AUCTIONED = (Good.SMITHORE, Good.CRYSTITE, Good.FOOD, Good.ENERGY)
GOOD_NAMES = ("food", "energy", "smithore", "crystite")


# ---------------------------------------------------------------- the pieces of a round
def new_colony(seed: int, difficulty: Difficulty, species=None, players: int = 4,
               shape: MapShape = ORIGINAL_MAP, planet_map=None) -> Colony:
    """Four computer players (Mechtrons unless ``species`` gives one per seat);
    game ``seed`` starts the random generator seed x 37 + 11 steps after
    power-on (as tools/ai_duel.py and balance.py always did). ``players`` and
    ``shape``: a bigger colony (the ``big_colony`` mod's 5-8 seats, bigger map:
    the original's generator); ``planet_map``: any map (world/maps.py)."""
    kinds = [Species.MECHTRON] * players
    if species is not None:
        kinds = [Species[s.upper()] if isinstance(s, str) else (s if s is not None else Species.MECHTRON)
                 for s in species]
    seats = [Player(PlayerColor(i), kinds[i], True) for i in range(players)]
    rng = Random.power_on()
    rng.skip(seed * 37 + 11)
    if planet_map is not None:
        shape = planet_map.shape
    colony = Colony(difficulty, seats, rng=rng, shape=shape, planet_map=planet_map)
    planet.new_game(colony)
    return colony


def run_goods_auction(colony: Colony, good, fast: bool = True, trace=None):
    """One goods auction to its end (all players computers). ``fast="approx"``:
    the approximate auction (sim.approx: not the exact game)."""
    if fast and has_credit(colony):
        fast = False                # (the fast auctions know no credit)
    if fast and colony.level == 2 and _presses(colony):
        fast = False                # (mods: collusion is played by the core's auction)
    if fast == "approx":
        from .approx.goods import ApproxGoodsAuction
        return ApproxGoodsAuction(colony, good, trace=trace).run()
    if fast == "c" and _c_classes() and _c_money_fits(colony, good):
        return _c_classes()[0](colony, good, trace=trace).run()
    if fast:
        return FastGoodsAuction(colony, good, trace=trace).run()
    return _run_slow(auction.GoodsAuction(colony, good, trace=trace))


def _c_money_fits(colony: Colony, good=None) -> bool:
    """Can the C engine's auction play it: no player's money is or can get
    past $65,535 in it (the C engine keeps money in 16 bits, as the
    original; with a mod on the core stops it at events.MOD_MONEY_LIMIT
    instead). ``good``: a goods auction's (None: a land auction, where
    only the winner pays)."""
    if not modding.enabled():
        return True
    most = max(p.money for p in colony.players)
    if good is None:
        return most <= 0xFFFF
    good = Good(good)
    units = sum(p.goods[good] for p in colony.players) + colony.store.stock[good]
    return most + units * (2 * colony.store.price[good] + 0x100) <= 0xFFFF


def run_land_auction(colony: Colony, plot, fast: bool = True, trace=None, seller=None):
    """The colony's plot (or ``seller``'s: a mod's strategy put it up for
    sale) auctioned to its end (all players computers)."""
    if fast and has_credit(colony):
        fast = False
    if fast == "approx" and seller is None:
        from .approx.land import ApproxLandAuction
        return ApproxLandAuction(colony, plot, None, trace=trace).run()
    if fast == "c" and _c_classes() and _c_money_fits(colony):
        return _c_classes()[1](colony, plot, seller, trace=trace).run()
    if fast:
        return FastLandAuction(colony, plot, seller, trace=trace).run()
    return _run_slow(auction.LandAuction(colony, plot, seller, trace=trace))


def _presses(colony: Colony) -> bool:
    """Does a computer's strategy press A/B in the goods auctions
    (``ComputerStrategy.button_press``: Tournament collusion)? The fast and
    C auctions have no collusion: the core's auction plays those."""
    return any(modding.overrides(modding.computer_strategy(colony, player), "button_press")
               for player in colony.players if player.is_computer)


def has_credit(colony: Colony) -> bool:
    """Does a mod let somebody's money go below $0 (``credit``, e.g.
    colony_stock's overdraft)? The fast, approximate and C auctions keep the
    original's money, so the core's auctions play that auction (colony_stock
    gives computers no credit: its simulations stay fast)."""
    return any(modding.adjusted("credit", 0, colony, player) for player in colony.players)


_c_engine_classes = False           # (not looked up yet)


def _c_classes():
    """The C engine's auction classes (``fast="c"``: sim/c_engine), or None
    when its library is not built - then the Python fast path plays (said once)."""
    global _c_engine_classes
    if _c_engine_classes is False:
        from . import c_engine
        _c_engine_classes = c_engine.auction_classes()
        if _c_engine_classes is None:
            import sys
            print(f"note: {c_engine.unavailable_reason()} - using the Python fast path", file=sys.stderr)
    return _c_engine_classes


def _run_slow(a, limit: int = 80000):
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


def land_auctions(colony: Colony, log: list | None = None, fast: bool = True, keep: list | None = None) -> None:
    """The colony's plots for sale after the land grant (Standard, Tournament).
    ``log`` gets (round, winner, price) for each; ``keep`` the auctions (see
    play_colony)."""
    if colony.land_for_sale:
        # (mods) the plots a strategy put up for sale at the land office, first
        # (as scenes/auction.py LandAuctionsScene; every level)
        for plot in list(colony.land_for_sale):
            a = run_land_auction(colony, plot, fast, seller=plot.owner)
            if keep is not None:
                keep.append(a)
            if log is not None:
                log.append((colony.round, a.winner, a.sale_price))
        colony.land_for_sale = []
    if colony.difficulty is Difficulty.BEGINNER:
        return
    free = len(colony.free_plots())
    planet.random_free_plot(colony)
    count = colony.rng.spread(1, colony.level) if free else 0
    if count == 0 or count >= 0x80:
        return
    for _ in range(min(count, free)):
        plot = planet.random_free_plot(colony)
        if plot is None:
            break
        a = run_land_auction(colony, plot, fast)
        if keep is not None:
            keep.append(a)
        if log is not None:
            log.append((colony.round, a.winner, a.sale_price))
        if a.winner < 0:
            break


def reveal_draws(colony: Colony) -> None:
    """The random numbers ``production.reveal_steps`` draws (the units appearing
    on the map one at a time on random plots), without the display: the same
    loop, keeping count of the units still to show instead of looking at
    every plot again for each one."""
    if colony.round == 0:
        return
    rng = colony.rng
    left = [pl.production if pl.outfit is not None and pl.production > 0 else 0
            for pl in colony.all_plots()]
    plots_left = sum(1 for v in left if v)
    count = len(left)
    first = True
    while first or plots_left:
        first = False
        while True:
            index = rng.below(count)
            if left[index]:
                break
            if not plots_left:
                return
        left[index] -= 1
        if not left[index]:
            plots_left -= 1
        rng.next_byte()


def clock_frames(clock: turn.TurnClock, frames: int) -> None:
    """``clock.tick()`` ``frames`` times, at once: the time drops by 2 on the
    frame after frames_to_tick reaches 0, then every 61 frames, while above 0."""
    wait = clock.frames_to_tick
    if frames <= wait:
        clock.frames_to_tick = wait - frames
        return
    frames -= wait + 1
    drops = 1 + frames // (turn.FRAMES_PER_TICK + 1)
    clock.frames_to_tick = turn.FRAMES_PER_TICK - frames % (turn.FRAMES_PER_TICK + 1)
    while drops and clock.time > 0:
        clock.time -= turn.UNITS_PER_TICK
        drops -= 1


_CORE_DEVELOPMENT_TURN = ai.development_turn


def development_turn(colony: Colony, player, clock: turn.TurnClock) -> list:
    """ai.development_turn without its waiting frames: the same moves on the same
    turn time (the clock's ticks of each wait at once, ``clock_frames``);
    returns its steps (the Nones left out)."""
    steps = []
    ai.start_computer_turn(colony, player)
    clock_frames(clock, ai.START_WAIT)
    while True:
        action = ai.next_development_action(colony, player, clock.time)
        if action is None:
            break
        if action.kind == "install":
            clock.charge(action.time_cost)
            steps.append(ai.InstallMule(action.plot, action.outfit, action.bought_mule))
            wait = ai.INSTALL_WAIT
        elif action.kind == "build":
            clock.charge(action.time_cost)
            steps.append(ai.BuildOnPlot(action.plot, action.plot.building, action.cost))
            wait = ai.INSTALL_WAIT
        elif action.kind in ("move", "sell", "land_sale"):          # (mods)
            clock.charge(action.time_cost)
            steps.append(ai.mule_errand_step(action))
            wait = ai.INSTALL_WAIT
        else:
            steps.append(ai.AssayPlot(action.plot))
            wait = ai.ASSAY_WAIT
        clock_frames(clock, wait)
        if action.kind == "assay":
            clock.charge(action.time_cost)
    hunt = wampus.start_hunt(colony, player)                # (mods) the wampus
    while hunt is not None and clock.time > 0:
        step = hunt.step(clock.time)
        if step.over:
            break
        clock.charge(step.charge)
        clock.tick()
        if step.reward is not None:
            steps.append(wampus.WampusCaught(step.mountain, step.reward))
    if clock.time < 0:
        steps.append(ai.TimeUp())
    else:
        steps.append(ai.Gamble(ai.gamble(colony, player, clock.time)))
    return steps


# ---------------------------------------------------------------- a whole game
def _new_trades(n: int = 4):
    return {g: [0] * n for g in ("bought", "sold", "spent", "earned")}


def new_record(seed: int, difficulty: str, labels: list[str]) -> dict:
    """An empty record of what everybody does (filled by play_colony)."""
    n = max(4, len(labels))
    return {
        "seed": seed, "difficulty": difficulty, "entrants": list(labels),
        "grant": [[] for _ in range(n)], "land_bought": [[] for _ in range(n)],
        "mule_rounds": [[0] * 4 for _ in range(n)], "mules_by_round": [],
        "trades": {name: _new_trades(n) for name in GOOD_NAMES}, "pub": [0] * n,
        "events": [], "starved": False,
    }


def ranks(scores: list[int]) -> list[float]:
    """1 = best; ties share the average place."""
    out = []
    for s in scores:
        above = sum(1 for o in scores if o > s)
        same = sum(1 for o in scores if o == s)
        out.append(above + (same + 1) / 2)
    return out


def is_original_size(colony: Colony) -> bool:
    """Four players on the 9 x 5 map: the fast auctions and valuations (made for
    the original's sizes) can play it; a bigger colony plays with the core's."""
    return (len(colony.players) == 4 and colony.shape.is_original
            and getattr(colony, "planet_map", None) in (None, maps.ORIGINAL))


def play_colony(colony: Colony, fast: bool = True, rec: dict | None = None, observer=None,
                time_limit: float | None = None):
    """Play the colony's game to its end; returns the last ``ScoreBoard``.

    ``rec`` (a dict, see ``play_game``) is filled with what everybody did;
    ``observer(stage, colony, info)`` is called after each step ("grant",
    "land_auction", "turn", "production", "auction", "round") - the
    identity check compares the colony there. ``fast``: also the original
    computers' valuations of ``sim.fast_ai``. A bigger colony (``is_original_size``
    false) always plays the core's way."""
    c_kernels = fast == "c"
    if not is_original_size(colony) or modding.adjusted("trade_pace", 1, colony, 0) != 1:
        fast = False                # (the fast auctions keep the original's trading pace)
    with c_strategy_kernels(c_kernels):
        if fast:
            with fast_ai.installed():
                return _play_colony(colony, fast, rec, observer, time_limit)
        return _play_colony(colony, fast, rec, observer, time_limit)


def c_production(colony) -> bool:
    """With the C engine (c_engine/kernels.py active) and no mod adjusting the
    output: production.run_production and reveal_draws in C (ai.c; the same
    production and draws). False: not done."""
    kernels = sys.modules.get("mule_game.sim.c_engine.kernels")
    if kernels is None or kernels.active is None or not fast_ai._plain():
        return False
    return kernels.ai_produce(colony, fast_ai)


def c_strategy_kernels(on: bool):
    """With the C engine: the mods' strategies' valuations it has in C
    (c_engine/kernels.py; the same results) on for the game."""
    if not on:
        return contextlib.nullcontext()
    from .c_engine import kernels
    return kernels.kernels_on()


def _play_colony(colony: Colony, fast: bool, rec, observer, time_limit):
    t0 = time.time()
    n = len(colony.players)
    land_log: list = []
    # Every auction is kept until the game ends: some strategies keep their
    # state for an auction by id(auction), and a new auction must never get the
    # id of a finished one (the game would then depend on where Python puts
    # objects in memory, and the fast and the core's auctions would differ).
    keep: list = []
    scores = None
    note = observer or (lambda stage, colony, info=None: None)
    trace_of = {}
    if rec is not None:
        for good in AUCTIONED:
            t = rec["trades"][GOOD_NAMES[int(good)]]

            def on_unit(a, what, data, t=t):
                if what != "unit":
                    return
                b, s, price = data["buyer"], data["seller"], data["price"]
                if 0 <= b < n and a.trade_kind != 0x80:
                    t["bought"][b] += 1
                    t["spent"][b] += price
                if 0 <= s < n and a.trade_kind != 0xFF:
                    t["sold"][s] += 1
                    t["earned"][s] += price
            trace_of[good] = on_unit
    while not colony.is_last_round:
        if time_limit and time.time() - t0 > time_limit:
            raise TimeoutError(f"game took over {time_limit} s (round {colony.round})")
        planet.start_round(colony)
        if colony.free_plots():
            before = {pl.index for pl in colony.all_plots() if not pl.is_free}
            land_grant(colony)
            if rec is not None:
                for pl in colony.all_plots():
                    if pl.owner is not None and pl.index not in before:
                        rec["grant"][pl.owner.number].append([colony.round, pl.index, pl.terrain.name.lower()])
        note("grant", colony, None)
        land_log.clear()
        land_auctions(colony, land_log, fast, keep)
        if rec is not None:
            for rnd, winner, price in land_log:
                if winner >= 0:
                    rec["land_bought"][winner].append([rnd, price])
        note("land_auction", colony, list(land_log))
        store.prepare_development(colony)
        for number in colony.turn_order:
            player = colony.players[number]
            spot = events.place_wampus(colony)
            events.personal_event(colony, player)
            wampus.begin_turn(colony, player, spot, colony.rng.below(64))
            clock = turn.TurnClock(turn.development_time(colony, player))
            if fast and ai.development_turn is _CORE_DEVELOPMENT_TURN:
                steps = development_turn(colony, player, clock)
            else:
                steps = [step for step in ai.development_turn(colony, player, clock) if step is not None]
            if rec is not None:
                for step in steps:
                    if isinstance(step, ai.Gamble):
                        rec["pub"][number] += step.winnings
            note("turn", colony, (number, clock.time, steps))
        if rec is not None:
            holdings = colony.holdings()
            rec["mules_by_round"].append([[holdings.mules[g][p] for g in Good] for p in range(n)])
            for p in range(n):
                for g in Good:
                    rec["mule_rounds"][p][int(g)] += holdings.mules[g][p]
        if fast and c_production(colony):
            pass                    # (the production and its draws in C: ai.c)
        else:
            production.run_production(colony)
            if fast:
                reveal_draws(colony)
            else:
                list(production.reveal_steps(colony))
        event = None
        if not colony.is_last_round:
            event = events.pick_round_event(colony)
            if event is not None:
                events.apply_round_event(colony, event)
                if rec is not None:
                    rec["events"].append([colony.round, event.name.lower()])
        store.settle_production(colony)
        note("production", colony, event)
        for good in AUCTIONED:
            a = run_goods_auction(colony, good, fast, trace_of.get(good))
            keep.append(a)
            note("auction", colony, (good, a.units_traded, a.trade_price_sum))
            # (the food auction itself raises the food need in rounds 4 and 8, as the original)
        for a, _ in modding.mod_auctions(colony):          # (a mod's own auctions; none with no mods)
            keep.append(_run_slow(a))
        if not colony.is_last_round:
            store.build_mules(colony)
        modding.round_ended(colony)
        scores = scoring.compute_scores(colony)
        note("round", colony, scores)
        if colony.starved is not None:
            if rec is not None:
                rec["starved"] = True
            break
    return scores


@dataclass
class GameResult:
    seed: int
    difficulty: str
    entrants: list[str]
    scores: list[int]                   # total score of each player (seat 0-3)
    money: list[int]
    land: list[int]
    goods: list[int]
    ranks: list[float]                  # 1 = best (ties share)
    rounds: int
    starved: bool
    seconds: float
    record: dict = field(default_factory=dict)   # what everybody did (tools/ai_league.py's record)

    @property
    def winner(self) -> int:
        return max(range(len(self.scores)), key=lambda p: self.scores[p])


def play_game(seed: int, difficulty="standard", entrants=None, *, species=None, mods=(),
              settings=None, fast: bool = True, observer=None, time_limit: float | None = None,
              mode: str | None = None, engine: str = "python", players: int | None = None,
              shape: MapShape = ORIGINAL_MAP, planet_map=None,
              computers_hunt_wampus: bool = False) -> GameResult:
    """One whole game between four computer players (see the module docstring
    for ``entrants``; default four original players). ``species``: one per
    seat (``Species`` or its name), else Mechtrons - a strategy may still pick
    its own (``ComputerStrategy.species``). ``mods`` / ``settings``: other mods
    on for the game (as ``modding.activate``). ``fast=False`` uses the core's
    auction classes (the reference the fast ones are checked against).
    ``mode``: "fast" (the default: exact, fast auctions), "slow" (exact, the
    core's auctions) or "approx" (approximate auctions, sim.approx: many
    times faster, not the exact game - see docs/AI_LEAGUE.md "Hybrid
    simulation"); it overrides ``fast``. ``engine="c"``: the exact fast path
    with its auctions run by the C engine (sim/c_engine; the same game, falls
    back to Python with a notice if the library is not built). ``players``
    (default: one per entrant, else 4) and ``shape``: a bigger colony (5-8
    seats, a bigger map: the ``big_colony`` mod) or ``planet_map`` (any map,
    world/maps.py), always played the core's way. ``computers_hunt_wampus``:
    the computers whose strategy hunts the wampus (``ComputerStrategy.hunts_wampus``)
    may (world/wampus.py; off: nobody hunts, as the original)."""
    from .seats import Seats, label
    c_kernels = engine == "c" or fast == "c"          # (also in approximate games)
    if mode is None and fast is True:
        from .approx.hybrid import env_mode          # the tools' --sim (MULE_SIM), also in workers
        mode = env_mode()
    if mode is not None:
        if mode in ("fast", "exact"):                # (exact: keep the C engine if asked for)
            fast = fast if fast in (True, "c") else True
        else:
            fast = {"slow": False, "approx": "approx"}[mode]
    if engine == "c" and fast is True:
        fast = "c"
    t0 = time.time()
    diff = difficulty if isinstance(difficulty, Difficulty) else Difficulty(difficulty)
    n = players or (len(entrants) if entrants is not None else 4)
    specs = list(entrants) if entrants is not None else ["original"] * n
    specs += ["original"] * (n - len(specs))
    seats = Seats(specs, seed, mods, settings)
    rec = new_record(seed, diff.value, [label(s) for s in specs])
    try:
        colony = new_colony(seed, diff, species, n, shape, planet_map)
        if computers_hunt_wampus:
            colony.computers_hunt_wampus = True
        with c_strategy_kernels(c_kernels):
            scores = play_colony(colony, fast, rec, observer, time_limit)
        holdings = colony.holdings()
        rec["scores"] = [s.total for s in scores.players]
        rec["money"] = [s.money for s in scores.players]
        rec["land"] = [s.land for s in scores.players]
        rec["goods"] = [s.goods for s in scores.players]
        rec["plots"] = [holdings.plots[p] for p in range(n)]
        rec["held"] = [[pl.goods[g] for g in Good] for pl in colony.players]
        rec["species"] = [pl.species.name.lower() for pl in colony.players]
        rec["rounds"] = colony.round
        rec["ranks"] = ranks(rec["scores"])
    finally:
        seats.close()
    rec["seconds"] = round(time.time() - t0, 3)
    if fast == "approx":
        rec["sim"] = "approx"
    return GameResult(seed, diff.value, rec["entrants"], rec["scores"], rec["money"], rec["land"],
                      rec["goods"], rec["ranks"], rec["rounds"], rec["starved"], rec["seconds"], rec)
