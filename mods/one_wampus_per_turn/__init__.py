"""One wampus a turn: once a player has caught the wampus, it is not seen
again for the rest of that player's turn (no blinking in the mountains, no
second catch). The next player's turn it shows as usual.

The hidden wampus still blinks and moves as it would, unseen, so the game
draws the same random numbers as when the player simply does not catch it
again; only its blink sound is not heard either.
"""
from __future__ import annotations

from mule_game.modding import ModSetup


def wampus_shows(shows: bool, colony, player, catches: int) -> bool:
    return shows and catches == 0


def setup(mod: ModSetup) -> None:
    mod.adjust("wampus_shows", wampus_shows)
