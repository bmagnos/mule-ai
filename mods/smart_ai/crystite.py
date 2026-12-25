"""Where the crystite is: the colony's survey read the way the planet was made.

The planet (world/planet.py ``place_crystite_peaks``) puts three level-3
peaks on three different random plots (any of the 45, river and town
included) and spreads each into a diamond: level 2 one step away, 1 two
steps away, the highest where diamonds overlap; the river column holds
none. A meteorite later gives one plot level 4 (known to all).

So the crystite map is one of C(45, 3) = 14,190 equally likely maps, and
everything the colony has learned (assays, which every player sees, and the
original's own spreading of what is known) rules maps out:

* a plot known to hold 0 or 3: exactly that;
* a plot known to hold 1 or 2: at least that (the colony also writes the
  diamond around a known peak onto its plots as known: a lower bound when
  another, unfound peak is near);
* a meteorite's level 4: that plot only (its old level is lost).

``expected_level(colony, plot)`` is the plot's crystite level averaged over
the maps still possible - an honest estimate from public knowledge (the
hidden levels are never read). Before any assay it already prefers the
middle of the map (more peaks can reach it). The original computers use the
survey alone, guesses at 2/3.

``best_assay(colony, player)`` (used when the core lets a strategy choose
its soil samples): the plot whose assay is worth most - its chance of
being a peak plus how much the answer would move the estimates of the
player's own and still-free plots.
"""
from __future__ import annotations

from itertools import combinations

import numpy as np

from mule_game.world.model import COLUMNS, PLOT_COUNT, RIVER_COLUMN, ROWS

PEAK_LEVEL = 3
METEORITE = 4

_maps: np.ndarray | None = None          # (14190, 45) levels, river zeroed
_cache: dict = {}


def _diamond(index: int) -> np.ndarray:
    levels = np.zeros(PLOT_COUNT, dtype=np.int8)
    row, column = divmod(index, COLUMNS)
    for r in range(ROWS):
        for c in range(COLUMNS):
            value = PEAK_LEVEL - (abs(column - c) + abs(row - r))
            if value > 0:
                levels[r * COLUMNS + c] = value
    return levels


def all_maps() -> np.ndarray:
    """Every possible crystite map (the river column at 0)."""
    global _maps
    if _maps is None:
        single = np.stack([_diamond(i) for i in range(PLOT_COUNT)])
        trios = np.array(list(combinations(range(PLOT_COUNT), 3)), dtype=np.int16)
        maps = np.maximum(np.maximum(single[trios[:, 0]], single[trios[:, 1]]), single[trios[:, 2]])
        river = [r * COLUMNS + RIVER_COLUMN for r in range(ROWS)]
        maps[:, river] = 0
        _maps = maps
    return _maps


def observations(colony) -> tuple:
    """What the colony knows: (plot, level) for every plot known (not a guess)."""
    return tuple([(index, plot.crystite_survey & 0x0F) for index, plot in enumerate(colony.all_plots())
                  if not plot.crystite_guess and plot.column != RIVER_COLUMN])


_possible_cache: dict = {}
_assay_cache: dict = {}


def _possible(obs: tuple) -> np.ndarray:
    """The maps still possible (read-only; memoised by what is known)."""
    found = _possible_cache.get(obs)
    if found is None:
        if len(_possible_cache) > 256:
            _possible_cache.clear()
        found = _possible_cache[obs] = _work_out_possible(obs)
        found.flags.writeable = False
    return found


def _work_out_possible(obs: tuple) -> np.ndarray:
    maps = all_maps()
    keep = np.ones(len(maps), dtype=bool)
    for index, level in obs:
        if level >= METEORITE:
            continue
        column = maps[:, index]
        if level in (0, PEAK_LEVEL):
            keep &= column == level
        else:
            keep &= column >= level
    if not keep.any():                   # (a mod's planet: fall back to the evidence alone)
        return maps.copy()
    return maps[keep]


def posterior(colony) -> np.ndarray:
    """Expected crystite level of each of the 45 plots, from what is known."""
    obs = observations(colony)
    found = _cache.get(obs)
    if found is None:
        if len(_cache) > 256:
            _cache.clear()
        possible = _possible(obs)
        found = possible.mean(axis=0).astype(float)
        for index, level in obs:
            if level >= METEORITE:
                found[index] = level
        _cache[obs] = found
    return found


def expected_level(colony, plot) -> float:
    if not colony.shape.is_original:     # (another map: no table of its maps; what is known or guessed)
        return 0.0 if plot.is_river else float(plot.crystite_survey & 0x0F)
    if plot.column == RIVER_COLUMN:
        return 0.0
    if not plot.crystite_guess:
        known = plot.crystite_survey & 0x0F
        if known in (0, PEAK_LEVEL) or known >= METEORITE:
            return float(known)
    return float(posterior(colony)[plot.index])


ASSAY_MIN_GAIN = 0.05             # an assay must move the estimates this much (sum of squares)


def best_assay(colony, player):
    """The plot whose soil sample tells the player most (see the module docstring),
    or None when nothing worth knowing is left: the expected squared change
    of the estimates of the player's own and the free plots."""
    if not colony.shape.is_original:     # (another map: the table of maps is the original's)
        return None
    obs = observations(colony)
    possible = _possible(obs)
    if len(possible) <= 1:
        return None
    known = {index for index, _level in obs}
    plots = colony.all_plots()
    mine = [p.index for p in plots
            if (p.owner is player or p.owner is None) and not p.is_town and p.column != RIVER_COLUMN]
    cands = [p for p in plots if p.index not in known and not p.is_town and p.column != RIVER_COLUMN
             and (p.owner is None or p.owner is player)]
    if not mine or not cands:
        return None
    key = (obs, tuple(mine), tuple(p.index for p in cands), ASSAY_MIN_GAIN)
    best = _assay_cache.get(key)
    if best is None:
        if len(_assay_cache) > 1024:
            _assay_cache.clear()
        best = _assay_cache[key] = _best_assay(possible, mine, cands)
    return cands[best] if best >= 0 else None


def _best_assay(possible: np.ndarray, mine: list, cands: list) -> int:
    """Which of ``cands`` best_assay takes (its position), -1 for none."""
    sub = possible[:, mine].astype(np.float32)
    mean = sub.mean(axis=0)
    levels = possible[:, [p.index for p in cands]]
    n = float(len(possible))
    gain = np.zeros(len(cands))
    for level in range(PEAK_LEVEL + 1):
        mask = (levels == level).astype(np.float32)          # (maps, candidates)
        count = mask.sum(axis=0)
        sums = mask.T @ sub                                   # (candidates, plots)
        with np.errstate(invalid="ignore", divide="ignore"):
            means = sums / count[:, None]
        diff = np.where(count[:, None] > 0, means - mean[None, :], 0.0)
        gain += count / n * (diff ** 2).sum(axis=1)
    best = int(np.argmax(gain))
    return best if gain[best] >= ASSAY_MIN_GAIN else -1
