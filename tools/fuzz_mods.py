"""Mod-combination fuzzing: whole headless games between computer players with
a random set of mods and random settings each (4-8 players, every preset
map, random species), to find crashes that only show when mods meet.

    python tools/fuzz_mods.py --games 80 --workers 2
    python tools/fuzz_mods.py --games 1 --seed 1234      (one game again)
    python tools/fuzz_mods.py --mods colony_stock,species_abilities --games 10

Each game is ``sim.game.play_game`` (the core's rounds, the mods' strategies
for the computer seats, as the mods' settings say). Any exception is printed
with the game's seed, mods and settings, which replay it exactly
(``--seed``). Exit status 1 if any game failed.
"""
from __future__ import annotations

import argparse
import os
import random
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Mods never drawn at random: none so far (every mod should survive any company).
NEVER: set[str] = set()
DIFFICULTIES = ("beginner", "standard", "tournament")
SPECIES = ("mechtron", "gollumer", "packer", "bonzoid", "spheroid", "flapper", "leggite", "humanoid")


def draw_game(seed: int, only: list[str] | None = None) -> dict:
    """The game ``seed`` stands for: mods, settings, difficulty, species."""
    from mule_game import modding
    rng = random.Random(seed)
    known = [m for m in modding.discover() if m.id not in NEVER]
    if only:
        chosen = [m for m in known if m.id in only]
    else:
        chosen = [m for m in known if rng.random() < 0.45]
    settings = {}
    for m in chosen:
        values = {}
        for s in m.settings:
            if s.type == "bool":
                values[s.key] = rng.random() < 0.5
            elif s.type == "int":
                values[s.key] = rng.randrange(s.min, s.max + 1, s.step)
            else:
                values[s.key] = rng.choice(list(s.options))
        settings[m.id] = values
    return {"seed": seed, "mods": [m.id for m in chosen], "settings": settings,
            "difficulty": rng.choice(DIFFICULTIES),
            "species": [rng.choice(SPECIES) for _ in range(8)]}


def play(game: dict) -> dict:
    """Play one drawn game; returns it with "error" (a traceback) or "scores"."""
    from mule_game import modding
    from mule_game.sim.game import play_game
    from mule_game.world import maps
    t0 = time.time()
    try:
        modding.activate(game["mods"], game["settings"])
        players, planet_map = modding.colony_players(), modding.planet_map()
        modding.deactivate()
        if planet_map is maps.ORIGINAL:
            planet_map = None
        r = play_game(game["seed"], game["difficulty"], None, species=game["species"][:players],
                      mods=game["mods"], settings=game["settings"], mode="fast",
                      players=players, planet_map=planet_map)
        out = dict(game, scores=r.scores, players=players)
    except Exception:
        out = dict(game, error=traceback.format_exc())
    finally:
        modding.deactivate()
    out["seconds"] = round(time.time() - t0, 1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--games", type=int, default=50)
    ap.add_argument("--seed", type=int, default=None, help="first game seed (default: from the clock)")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--mods", help="always exactly these mods (comma-separated), random settings")
    a = ap.parse_args(argv)
    first = a.seed if a.seed is not None else int(time.time()) % 1_000_000
    only = a.mods.split(",") if a.mods else None
    games = [draw_game(first + i, only) for i in range(a.games)]
    failed = 0
    run = map if a.workers <= 1 else ProcessPoolExecutor(a.workers).map
    for r in run(play, games):
        tag = f"seed {r['seed']} {r['difficulty']} {','.join(r['mods']) or '(no mods)'}"
        if "error" in r:
            failed += 1
            print(f"FAIL {tag}\n  settings {r['settings']}\n  species {r['species']}\n{r['error']}", flush=True)
        else:
            print(f"ok   {tag}: {r['players']} players, {r['seconds']}s", flush=True)
    print(f"{a.games - failed}/{a.games} games ran without an error (seeds {first}..{first + a.games - 1})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
