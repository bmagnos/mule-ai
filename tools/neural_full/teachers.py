"""Land teachers for the neural player.

block_pick: the cunning computer's land choice (plot worth + layout worth -
walk) plus a block bonus: ``bonus`` $ for every plot of my own blocks the new
plot joins (so it grows one big block rather than scattering) and ``frontier``
$ for each free plot beside it (room to keep growing). bonus 0 = cunning.
"""
from __future__ import annotations


def block_pick(colony, player, from_plot, bonus: float = 150.0, frontier: float = 30.0):
    from mods.smart_ai import development as SD
    from mods.smart_ai import valuation as v
    from mule_game.world.turn import distance_to_town
    holdings = colony.holdings()
    cache: dict = {}
    me = player.number
    mine = {pl.index for pl in player.plots if not pl.is_town}
    comp = {}
    sizes = []
    for i in mine:
        if i in comp:
            continue
        k, stack = len(sizes), [i]
        comp[i] = k
        n = 0
        while stack:
            x = stack.pop()
            n += 1
            for nb in colony.neighbours(colony.all_plots()[x]):
                if nb.index in mine and nb.index not in comp:
                    comp[nb.index] = k
                    stack.append(nb.index)
        sizes.append(n)
    left = max(1, v.rounds_left(colony)) if hasattr(v, "rounds_left") else 6
    scale = min(1.0, left / 6.0)
    best, choice = -1e18, None
    for plot in colony.all_plots()[from_plot.index:]:
        if not plot.is_free:
            continue
        worth = v.plot_worth(colony, player, plot, holdings) - SD.WALK_PENALTY * distance_to_town(plot)
        worth += v.cluster_worth(colony, player, plot, holdings, cache)
        nbs = colony.neighbours(plot)
        joined = {comp[nb.index] for nb in nbs if nb.index in comp}
        worth += scale * (bonus * sum(sizes[k] for k in joined)
                          + frontier * sum(1 for nb in nbs if nb.is_free and not nb.is_town))
        if worth > best:
            best, choice = worth, plot
    return choice
