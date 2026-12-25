"""The game's settings, read from the TOML files in this folder (mule_game/config).

They hold the original game's numbers (rules, palettes, sprite animations),
named and commented; editing them changes the game.

    rules()["start"]["money"]            1000
    by_good(rules()["store"]["outfit_price"])   {Good.FOOD: 25, Good.ENERGY: 50, ...}
    by_difficulty(rules()["land_grant"]["speed"])
    palette("title_screen")              PaletteSet: first palette entry + NES colours
    player_colors()                      the four player colours
    animation()["town"]["mule"]["down"]  frame numbers of a graphic
    text("corral_buy")                   ["BUY A MULE"]: the strings of a text
    text_position("corral_buy")          (11, 25): column and row it is printed at
    get("rules", "store", "price_cap")   any value by file and key path

Everything is read once and cached.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from functools import lru_cache

CONFIG_DIR = os.path.dirname(os.path.abspath(__file__))


_modding = None
# name -> (the active mods, their config version, the file with their changes):
# kept until the mods change, so reading a value costs a dictionary lookup
# (the simulations read the rules ~100,000 times a game).
_loaded: dict = {}


def load(name: str) -> dict:
    """The whole of ``config/<name>.toml``, with the changes of the mods that
    are on (``modding.ModSetup.override_config``; none: the file as it is).
    A value a mod may change takes effect where it is read when used, not
    where it is kept in a constant at import."""
    global _modding
    modding = _modding
    if modding is None:
        from .. import modding
        _modding = modding
    active = modding._active
    found = _loaded.get(name)
    if found is not None and found[0] is active and found[1] == active.config_version:
        return found[2]
    data = modding.apply_config_overrides(name, _read(name))
    _loaded[name] = (active, active.config_version, data)
    return data


@lru_cache(maxsize=None)
def _read(name: str) -> dict:
    with open(os.path.join(CONFIG_DIR, f"{name}.toml"), "rb") as f:
        return tomllib.load(f)


def rules() -> dict:
    return load("rules")


def animation() -> dict:
    return load("animation")


def get(file: str, *keys: str):
    """One value by file name and key path, e.g. get("rules", "store", "price_cap")."""
    value = load(file)
    for key in keys:
        value = value[key]
    return value


def by_good(values: dict) -> dict:
    """{"food": ..., "energy": ...} -> {Good.FOOD: ..., Good.ENERGY: ...}."""
    from ..world.model import Good
    return {good: values[good.name.lower()] for good in Good}


def by_difficulty(values: dict) -> dict:
    """{"beginner": ..., ...} -> {Difficulty.BEGINNER: ..., ...}."""
    from ..world.model import Difficulty
    return {d: values[d.value] for d in Difficulty}


# ---------------------------------------------------------------- palettes
@dataclass(frozen=True)
class PaletteSet:
    """Colours written to palette memory from entry ``first`` on (0-15
    background, 16-31 sprites), as set_palette does in the original."""
    name: str
    first: int
    colors: tuple[int, ...]


@lru_cache(maxsize=None)
def palette(name: str) -> PaletteSet:
    """A palette set from palettes.toml."""
    entry = load("palettes").get(name)
    if not isinstance(entry, dict):
        raise KeyError(f"no palette set called {name!r} in palettes.toml")
    return PaletteSet(name, entry["first"], tuple(entry["colors"]))


def player_colors() -> tuple[int, ...]:
    """The four player colours (blue, green, magenta, red)."""
    return tuple(load("palettes")["player_colors"])


def player_color(color: int) -> int:
    """The NES colour of player colour 0-7: the original's four, then players
    5-8 of a mod's bigger colony (yellow, cyan, orange, purple)."""
    data = load("palettes")
    return (data["player_colors"] + data["more_player_colors"])[color]


# ---------------------------------------------------------------- text
def text(name: str) -> list[str]:
    """The strings of a text in text.toml. '^' is the game's line break;
    {XX} writes font tile XX."""
    return list(load("text")[name]["strings"])


def text_position(name: str) -> tuple[int, int] | None:
    """(column, row) where a fixed text is printed, if it has one."""
    entry = load("text")[name]
    return (entry["column"], entry["row"]) if "column" in entry else None
