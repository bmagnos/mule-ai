"""Watch the computers: a 0 PLAYERS choice on the player menu.

With 0 players every seat is a computer (the original computers, or with
the Opponents mod whatever is chosen for each seat on the opponent screen,
the personalities and the Neural Champion included) and the whole game
plays itself, from the landing to the final scores, through the game's own
screens and rules. The difficulty is still chosen on the menu.

The original's player menu has no 0 (1-4 players), which is why this is a
mod: with it off the menu and every game are the original's. With it on,
0 PLAYERS is the menu's only choice.

A watched game has every speed-up of the fast_game mod (its settings when
it is on too, its defaults otherwise; once either way): the land grant,
auctions and walking at 2x, the status boards and summaries and the
production marks at once, the events at 4x, the computers' turns at 2x
(fast_game's own instant computer turns are for games with humans). The
watcher's speed multiplies that. Its screens already go on by themselves
when no human is seated (the computers' turns, the auctions, the land
grant); the core does the rest when a mod asks
(``ModSetup.offer_zero_players``):

* each status summary (after every round's auctions, and the final scores)
  waits once the scores are up for the watcher's A or B (Enter or Space);
* + and - (or the gamepad's shoulder buttons) change the speed on top of
  the fast game's: 1x, 2x, 4x or 8x (``speed``: the first), shown at the top
  of the picture for a moment. Faster runs several whole frames of the game for each one shown,
  so the game goes exactly as at 1x;
* Tab (Select) or P (Start) pauses on any screen; Enter, Space, Tab or P
  goes on. Escape quits.
"""
from __future__ import annotations

from mule_game.modding import ModSetup


def setup(mod: ModSetup) -> None:
    if not mod.is_on("fast_game"):          # (on: it installs itself, with its settings)
        from mods import fast_game
        fast_game.install(mod, fast_game.default_settings())
    mod.offer_zero_players(speed=int(mod.settings["speed"]))
