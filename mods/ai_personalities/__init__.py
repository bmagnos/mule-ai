"""Computer personalities: each computer seat plays with a personality of its
own - a genome (strategies/genome.py) driving the genome strategy
(strategies/strategy.py) through the core's computer-strategy hook. With the
mod off (or a seat set to ``original``) that seat is the original computer.

The game offers four personalities (the files in ``personalities/``
without "training_only"): the Neural Champion (strategies/neural_full.py),
the Adaptive Champion (bred in the league of the advanced computers,
tools/evolve_ai.py, docs/AI_LEAGUE.md), the Spoiler and the Helper. The
other files - the league's earlier personalities (Champion, Contender,
Power Lord, Lucky Champion, Energy Baron, ...) and the hand-designed
archetypes (Food Hoarder, Crystite Gambler, Cautious Saver, Erratic, ...) -
are marked ``"training_only": true``: the game never offers, seats or draws
them, but the tools still play them as ``p:<id>`` entrants (the fast sim,
the league, the neural training's opponent pools; ``in_game()``).

On the mods screen this is "Opponents", the one page for the computer
players: it also offers the cunning computer (mods/smart_ai, CUNNING; that
mod is hidden from the list but still turned on by itself by the tools,
and then offers it with its own settings). A on COMPUTERS shows each
opponent (name, strength, species, what it does: ``catalogue()``).

Settings: ``computers`` - what every computer seat starts as (``random``: a
personality drawn at the start of the game, ``original``, ``cunning`` or one
by name); ``level`` - the cunning computer's (sharp / ruthless);
``variability`` - how much randomness in their play (0: each valuation
exactly by its genome; 50: off by up to half). Hidden (tools, tests, the
command line): ``blue``, ``green``, ``magenta``, ``red`` and ``others``
(seats 5-8) - a seat's own, ``default`` meaning ``computers``. Humans are
never affected.

The opponent screen (scenes/opponents.py, before the game starts) is where
the player chooses what plays each computer seat (all 4-8): every
personality, CUNNING, ORIGINAL and RANDOM; a seat chosen there overrides
these settings (see ``modding.opponent_choice``). Seats are matched by
colour.

Two personalities do not play to win: ``spoiler`` (strategies/spoiler.py)
tries to make the colony fail, ``helper`` (strategies/helper.py) plays for the
colony as a whole (docs/AI_LEAGUE.md, "Spoiler and helper"). "random" never
draws them.

A personality draws no random numbers from the game (its own generator for
``random`` and the variability, seeded from the game's generator's state:
``seat_seed``, so the same game played again is the same), but its decisions
differ from the original computer's, so the game goes differently from its
first decision on.
"""
from __future__ import annotations

import os
import random
import weakref

from mule_game import modding
from mule_game.modding import ModSetup, Opponent

from mods.smart_ai import motion

from .strategies import genome as G
from .strategies.strategy import GenomeStrategy

COLOURS = ("blue", "green", "magenta", "red")
MORE_COLOURS = ("yellow", "cyan", "orange", "purple")     # seats 5-8: the ``others`` setting
# what "random" draws from: the ones that play to win (not the spoiler and the
# helper, which do not)
RANDOM_POOL_SKIP = {"spoiler", "helper", "colony", "director", "central"}

# (id(colony), seat) -> (the colony, weakly, its strategy). The weak
# reference tells a new colony that got a finished game's id from it.
_players: dict[tuple[int, int], tuple] = {}


def in_game(known: dict[str, dict]) -> dict[str, dict]:
    """The personalities the game offers: all but the "training_only" files
    (kept for the tools' ``p:<id>`` entrants)."""
    return {k: v for k, v in known.items() if not v.get("training_only")}


def strategy_for(personality: str, seed: int = 0, variability: float = 0.0) -> GenomeStrategy | None:
    """A fresh strategy for a personality id (None for "original")."""
    if personality == "original":
        return None
    data = G.personalities()[personality]
    if data.get("strategy") in ("spoiler", "helper"):         # strategies/spoiler.py, helper.py
        return colony_strategy(os.path.join(G.PERSONALITIES_DIR, personality + ".json"), seed, variability)
    if data.get("strategy") == "central":                     # strategies/central.py (the Colony Director)
        from .strategies import central
        return central.strategy_from_file(os.path.join(G.PERSONALITIES_DIR, personality + ".json"), seed,
                                          variability)
    if data.get("strategy") == "neural_full" and data.get("hunt_weights"):   # the Colony Builder (colony_net.py)
        from .strategies import colony_net
        return colony_net.strategy_from_file(os.path.join(G.PERSONALITIES_DIR, personality + ".json"), seed,
                                             variability)
    if data.get("strategy") == "neural_full":                 # strategies/neural_full.py
        from .strategies import neural_full
        return neural_full.strategy_from_file(os.path.join(G.PERSONALITIES_DIR, personality + ".json"), seed,
                                              variability)
    if data.get("strategy") == "neural":                      # strategies/neural.py
        from .strategies import neural
        return neural.strategy_from_file(os.path.join(G.PERSONALITIES_DIR, personality + ".json"), seed,
                                         variability)
    return GenomeStrategy(data["genes"], seed=seed, variability=variability, name=data["name"])


def colony_strategy(path: str, seed: int = 0, variability: float = 0.0):
    """The spoiler or helper of a personality file with "strategy": "spoiler" / "helper"."""
    import json
    with open(path) as f:
        kind = json.load(f).get("strategy")
    if kind == "spoiler":
        from .strategies import spoiler
        return spoiler.strategy_from_file(path, seed, variability)
    from .strategies import helper
    return helper.strategy_from_file(path, seed, variability)


def opponent_options(known: dict[str, dict], listed: tuple = ()) -> list[Opponent]:
    """The personalities as the opponent screen lists them (opponents.py):
    in the order of the settings' choices, then any others; RANDOM last."""
    from mule_game.world.model import Species
    from . import opponents as O
    ids = [k for k in listed if k in known] + [k for k in known if k not in listed]
    out = []
    for n, pid in enumerate(ids):
        data = known[pid]
        stars = O.FLAVOUR[pid][0] if pid in O.FLAVOUR else int(data.get("stars", 0) or 0)
        text = O.description(pid, data)
        species = Species(int(data.get("genes", {}).get("species", 0) or 0))
        out.append(Opponent(pid, data.get("name", pid), text, stars,
                            None if species is Species.MECHTRON else species.name.lower(),
                            O.NOTE_LINE.get(pid, ""), order=10 + n))
    out.append(Opponent(modding.RANDOM_OPPONENT, "Random", O.RANDOM_TEXT, 0, "?", order=1000))
    return out


def seat_seed(colony, player) -> int:
    """A computer seat's own random numbers for the game (RANDOM's pick, the
    variability): from the state of the game's random generator when the
    computers are first asked - read, not drawn, so the game's draws are
    untouched - so the same game played again (a seed of the tools) is the
    same game, and every new game draws anew."""
    seed = colony.__dict__.get("_personality_seed")
    if seed is None:
        rng = colony.rng
        seed = colony.__dict__["_personality_seed"] = motion.hash_of(rng.first, rng.second, rng.draws, *rng.table)
    return motion.hash_of(seed, player.number)


def setup(mod: ModSetup) -> None:
    s = mod.settings
    variability = s["variability"] / 100
    motion.configure(s.get("temperament"))          # how they walk at the goods auctions
    everyone = s.get("computers", "random")
    seat = lambda key: everyone if s.get(key, "default") == "default" else s[key]    # noqa: E731
    chosen = {c: seat(c) for c in COLOURS}
    chosen.update({c: seat("others") for c in MORE_COLOURS})     # (big_colony's seats 5-8)
    known = in_game(G.personalities())
    # RANDOM: the ones that play to win (the Adaptive and the Neural Champion)
    pool = [k for k in known if k not in RANDOM_POOL_SKIP and known[k].get("strategy") not in RANDOM_POOL_SKIP]
    _players.clear()

    def strategy(colony, player):
        key = (id(colony), player.number)
        found = _players.get(key)
        if found is not None and found[0]() is colony:
            return found[1]
        if len(_players) > 64:
            _players.clear()
        name = modding.opponent_choice(colony, player)    # (the opponent screen's)
        if name is None:
            name = chosen.get(modding.player_colour(player), "original")
        elif name != "random" and name not in known:
            name = "original"                              # ORIGINAL, CUNNING: not ours
        seat = random.Random(seat_seed(colony, player))
        if name == "random":
            name = seat.choice(pool) if pool else "original"
        if name != "original" and name not in known:
            name = "original"
        made = strategy_for(name, seat.randrange(1 << 30), variability)
        _players[key] = (weakref.ref(colony), made)
        return made

    mod.computer_strategy(strategy)
    if s.get("wampus"):
        # WAMPUS HUNT: computers whose strategy hunts may (world/wampus.py)
        mod.adjust("computers_hunt_wampus", lambda value, colony: True)
    mod.offer_opponents(*opponent_options(known, listed_order(mod.info)),
                        default=lambda colour: None if chosen.get(colour, "original") in ("original", CUNNING)
                        else chosen[colour])
    if not mod.is_on("smart_ai"):
        # the cunning computer is one of ours (smart_ai, turned on by itself,
        # offers it with its own settings instead)
        from mods import smart_ai
        smart_ai.install(mod, {"level": s.get("level", "sharp")},
                         lambda colour: chosen.get(colour, "original") == CUNNING)


CUNNING = "cunning"           # the cunning computer (mods/smart_ai), offered here too


def listed_order(info) -> tuple:
    """The personalities in the order the ``computers`` setting lists them."""
    for key in ("computers", "blue"):
        try:
            return tuple(info.setting(key).choices)
        except KeyError:
            continue
    return ()


def catalogue() -> list[Opponent]:
    """Every opponent this mod offers, for the mods screen's opponent page:
    ORIGINAL, CUNNING, each personality, RANDOM (``modding.catalogue``)."""
    from mule_game.scenes.opponents import ORIGINAL
    from mods import smart_ai
    info = next((m for m in modding.discover() if m.id == __name__.rsplit(".", 1)[-1]), None)
    listed = listed_order(info) if info is not None else ()
    from dataclasses import replace
    from . import opponents as O
    out = [replace(ORIGINAL, description=O.ORIGINAL_TEXT), smart_ai.opponent()]
    return out + opponent_options(in_game(G.personalities()), listed)


