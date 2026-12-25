"""M.U.L.E. output: the most one M.U.L.E. makes in a round goes from the
original's 8 to ``max_output`` (default 12), so energy, terrain, neighbours
and good luck can push a plot further. The map still shows at most 8
production marks on a plot (there is no room for more); the auction counts
every unit.
"""
from __future__ import annotations

from mule_game.modding import ModSetup


def setup(mod: ModSetup) -> None:
    mod.override_config("rules", {"production": {"max_output": mod.settings["max_output"]}})
