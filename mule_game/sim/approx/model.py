"""The approximate auctions' fitted numbers (``tools/check_approx.py fit``
writes ``model.json`` next to this file; these are the defaults)."""
from __future__ import annotations

import json
import os

PATH = os.path.join(os.path.dirname(__file__), "model.json")

DEFAULTS = {
    "cycles_per_step": 4,        # goods: board cycles run as one step of the coarse board
    "clock_scale": 1.0,          # goods: the board cycles a clock tick lasts, times this
    "land_clock_scale": 1.0,     # land: the clock's cycles, times this
    "land_bluff_effect": 0.25,   # land: the share of a bluffer's push above its own limit that shows in the price
    "land_cycles": {},           # land: the most $4 steps the bid climbs in the time, per difficulty level
}

MODEL = dict(DEFAULTS)


def load(path: str = PATH) -> dict:
    MODEL.clear()
    MODEL.update(DEFAULTS)
    if os.path.exists(path):
        with open(path) as f:
            MODEL.update(json.load(f))
    return MODEL


def save(values: dict, path: str = PATH) -> None:
    with open(path, "w") as f:
        json.dump(values, f, indent=1, sort_keys=True)
    load(path)


load()
