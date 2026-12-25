"""Fast whole games between computer players, without screens.

    from mule_game.sim import play_game
    result = play_game(seed=1000, difficulty="tournament",
                       entrants=["original", "cunning", "p:champion", "original"])
    result.scores, result.ranks, result.record      # record: what everybody did

``play_game`` plays the same game as the core does with four computer
players (the land grant, the colony's land auctions, the development turns,
production and events, the goods auctions), but with the auctions of
``sim.fast_auction``: the same rules code with the drawing and the idle
frames taken out, so it gives exactly the same game for the same seed
(``tools/check_fastsim.py`` checks it), many times faster. ``fast=False``
plays it with the core's own auction classes.
"""
from .game import GameResult, new_colony, play_colony, play_game, run_goods_auction, run_land_auction  # noqa: F401
from .fast_auction import FastGoodsAuction, FastLandAuction                                            # noqa: F401
