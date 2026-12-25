"""Wampus difficulty: the wampus is easier or harder to catch.

A preset (EASY / NORMAL / HARD / VERY HARD; NORMAL is the original) sets five
things, and each can also be set on its own ("preset": keep the preset's):

* ``shows``  how long it stays in sight each time it blinks in (% of the
             original's 1-4 wampus steps of 12 frames; at least one step)
* ``hides``  how long it stays hidden before it may blink in again (% of the
             original's 4-7 steps, and of the 0-63 at the start of a turn and
             after a catch)
* ``catch``  the size of the area where the player touches (catches) it, %
             of the original's 12 x 5 pixels, around the same middle
* ``where``  where it hides each time it moves: any mountain (the game's
             pick, the original), a spot near the player or far from them
* ``slips``  the chance, each wampus step the player is within
             ``SLIP_RADIUS`` pixels, that it slips away to a spot far off

Everything random the mod decides (rounding the times, the near / far spot,
slipping away) comes from its own random numbers, so the game draws exactly
the original's; with every setting at the original's value nothing changes.
Works with the golden wampus (a wampus that slips away stays golden) and
one wampus a turn.
"""
from __future__ import annotations

import math
import random

from mule_game.modding import ModSetup
from mule_game.world import events

ORIGINAL = {"shows": 100, "hides": 100, "catch": 100, "where": "anywhere", "slips": 0}
PRESETS = {
    "easy":      {"shows": 200, "hides": 50,  "catch": 150, "where": "near",     "slips": 0},
    "normal":    ORIGINAL,
    "hard":      {"shows": 50,  "hides": 150, "catch": 75,  "where": "far",      "slips": 25},
    "very hard": {"shows": 25,  "hides": 200, "catch": 50,  "where": "far",      "slips": 50},
}
ORIGINAL_AREA = (-4, 8, 0, 5)       # development.WAMPUS_CATCH_AREA
TOWN_XY = (0x80, 0x80)              # where the player is when not on the map (in town)
NEAR = 72                           # pixels: "near" spots are this close to the player
FAR = 96                            # pixels: "far" spots are at least this far
FALLBACK = 3                        # none near / far enough: the 3 nearest / farthest
SLIP_RADIUS = 24                    # pixels: it may slip away when the player is this close


def chosen(settings: dict) -> dict:
    """The five values: the preset's, with any setting not "preset" instead."""
    values = dict(PRESETS[settings.get("preset", "normal")])
    for key in ORIGINAL:
        value = settings.get(key, "preset")
        if value != "preset":
            values[key] = value
    return values


def distance(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


class WampusDifficulty:
    def __init__(self, values: dict, rng: random.Random | None = None):
        self.shows = values["shows"]
        self.hides = values["hides"]
        self.catch = values["catch"]
        self.where = values["where"]
        self.slips = values["slips"]
        self.rng = rng or random.Random()

    def scaled(self, steps: int, percent: int) -> int:
        """steps x percent, a fraction rounded up as often as it is big."""
        if percent == 100:
            return steps
        exact = steps * percent / 100
        whole = int(exact)
        return whole + (self.rng.random() < exact - whole)

    def far_spot(self, colony, player_xy):
        return self.pick(colony, player_xy, far=True)

    def pick(self, colony, player_xy, far: bool):
        here = player_xy or TOWN_XY
        spots = sorted(events.wampus_spots(colony), key=lambda s: distance((s.x, s.y), here))
        if far:
            good = [s for s in spots if distance((s.x, s.y), here) >= FAR] or spots[-FALLBACK:]
        else:
            good = [s for s in spots if distance((s.x, s.y), here) <= NEAR] or spots[:FALLBACK]
        return self.rng.choice(good)

    # --- the adjust functions (see modding.ADJUSTABLE)
    def wampus_visible_time(self, steps, colony):
        return self.scaled(steps, self.shows)

    def wampus_hidden_time(self, steps, colony):
        return self.scaled(steps, self.hides)

    def wampus_catch_area(self, area, colony):
        if self.catch == 100:
            return area
        left, right, top, bottom = area
        s = self.catch / 100
        mx, my, hx, hy = (left + right) / 2, (top + bottom) / 2, (right - left) / 2, (bottom - top) / 2
        r = lambda v: math.floor(v + 0.5)
        return (r(mx - hx * s), max(r(mx - hx * s) + 1, r(mx + hx * s)),
                r(my - hy * s), max(r(my - hy * s) + 1, r(my + hy * s)))

    def wampus_hiding_place(self, spot, colony, player_xy):
        if self.where == "anywhere":
            return spot
        new = self.pick(colony, player_xy, far=self.where == "far")
        return events.WampusSpot(new.mountain, new.x, new.y)

    def wampus_dodge(self, dodge, colony, wampus_xy, player_xy, seen):
        if dodge is not None or not self.slips or player_xy is None:
            return dodge
        if distance(wampus_xy, player_xy) > SLIP_RADIUS or self.rng.randrange(100) >= self.slips:
            return None
        return self.far_spot(colony, player_xy)


ADJUSTS = ("wampus_visible_time", "wampus_hidden_time", "wampus_catch_area",
           "wampus_hiding_place", "wampus_dodge")


def setup(mod: ModSetup) -> None:
    wampus = WampusDifficulty(chosen(mod.settings))
    for name in ADJUSTS:
        mod.adjust(name, getattr(wampus, name))
