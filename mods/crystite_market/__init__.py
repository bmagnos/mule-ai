"""Crystite market: the store's crystite price wanders around an anchor
instead of the original's fresh random 50..149 every round, and now and then
booms or busts.

Each round (when the store sets its prices after production):

    price = anchor + half of how far the last price was from the anchor
            + a random move of up to +-swing % of the anchor
    then, with a chance of ``shocks`` %, a boom (x2) or a bust (/2), even odds,
    kept to $8..$248 (crystite is traded in $4 steps)

so a high price tends to stay high for a round or two before it drifts back.
The computer players expect the anchor (shifted by the original's +4 a round).

The defaults come from tools/balance.py (see README, Mods): with them
crystite earns about what smithore does per M.U.L.E. on land that holds
crystite, beats it in about half the cases, and swings much more.
"""
from __future__ import annotations

from mule_game.modding import ModSetup
from mule_game.world.model import Colony

MOD_ID = "crystite_market"
PERSISTENCE = 50            # % of the last price's distance from the anchor kept
LOWEST, HIGHEST = 8, 248
ORIGINAL_FORECAST_BASE = 100     # the computer players' original guess: 100 + 4 x round


def next_price(rng, last: int, anchor: int, swing: int, shocks: int) -> tuple[int, str | None]:
    """The new crystite price and what happened ("boom", "bust" or None)."""
    price = anchor + (last - anchor) * PERSISTENCE // 100
    width = anchor * swing // 100
    if width:
        price += (rng.next_byte() * (2 * width + 1)) >> 8
        price -= width
    shock = None
    if shocks and rng.below(100) < shocks:
        shock = "boom" if rng.below(2) else "bust"
        price = price * 2 if shock == "boom" else price // 2
    return max(LOWEST, min(HIGHEST, price)), shock


def setup(mod: ModSetup) -> None:
    s = mod.settings
    anchor, swing, shocks = s["anchor"], s["swing"], s["shocks"]

    def crystite_price(price: int, colony: Colony) -> int:
        state = colony.mod_state.setdefault(MOD_ID, {"last": anchor, "history": []})
        price, shock = next_price(colony.rng, state["last"], anchor, swing, shocks)
        state["last"] = price
        state["shock"] = shock
        state["history"].append(price)
        return price

    def crystite_forecast(price: int, colony: Colony) -> int:
        return max(LOWEST, min(HIGHEST, price - ORIGINAL_FORECAST_BASE + anchor))

    mod.adjust("crystite_price", crystite_price)
    mod.adjust("crystite_forecast", crystite_forecast)
