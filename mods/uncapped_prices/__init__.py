"""Uncapped prices: the store's prices are no longer held at $250
(rules.toml ``store.price_cap``). ``cap`` is a higher cap, or "none".

Food and energy follow supply and demand as high as they go. Smithore and
crystite prices are one byte in the original's auctions, so they stay at
most $255 (and smithore so the M.U.L.E. price at most $510). The computer
players' forecasts look at most at $2047.
"""
from __future__ import annotations

from mule_game.modding import ModSetup

NO_CAP = 0          # rules.toml: a price_cap of 0 is no cap


def setup(mod: ModSetup) -> None:
    cap = mod.settings["cap"]
    mod.override_config("rules", {"store": {"price_cap": NO_CAP if cap == "none" else int(cap)}})
