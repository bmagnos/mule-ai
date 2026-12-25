"""Memos for the computer players' valuations: what a valuation worked out
for one state of the colony, kept with the colony and found again when the
same state comes back (the strategies of mods/smart_ai and
mods/ai_personalities ask the same forecasts thousands of times a game).

A memo entry is keyed by everything its value depends on (see
``outfits``), so it can never be stale: the same key is the same state.
The memo lives as long as the colony (a weak reference: a copied colony
starts its own) and is dropped when the mods change; with a mod that changes
a plot's output (the ``plot_output``, ``plot_production`` or ``max_output``
adjusters, which may read anything) there is none and everything is worked
out every time.

Nothing here changes the colony or draws random numbers.
"""
from __future__ import annotations

import weakref

from .. import modding

_memos: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_OUTPUT_ADJUSTERS = ("plot_output", "plot_production", "max_output")


def colony_memo(colony) -> dict | None:
    """The colony's memo (a dict), or None when nothing may be memoised."""
    active = modding._active
    found = _memos.get(colony)
    if found is None or found[0] is not active:
        adjusters = active.adjusters
        usable = not any(adjusters.get(name) for name in _OUTPUT_ADJUSTERS)
        found = (active, {} if usable else None)
        _memos[colony] = found
    return found[1]


def outfits(colony) -> tuple:
    """Who works what where: (owner number, outfit) of every owned plot with a
    M.U.L.E., 0 for every other plot, in plot-number order. With the planet
    (fixed for a colony) it decides every expected food and energy output:
    the plot's base, the owner's M.U.L.E. count of the good (the learning
    curve) and the neighbour bonus."""
    return tuple([(pl.owner.number, pl.outfit) if pl.outfit is not None and pl.owner is not None else 0
                  for row in colony.plots for pl in row])
