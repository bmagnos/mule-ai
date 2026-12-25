"""Making the planet Irata, and starting a new game, exactly as the original does.

The map is 9 columns x 5 rows. The river runs down the middle column (the town
sits in it, in the middle row). Every random number comes from colony.rng, in
the original's order:

1. three crystite peaks on random plots (a plot is drawn again if it already
   has a peak);
2. for each row, the columns of its two mountain pictures: one in columns 0-3,
   then one in columns 5-8;
3. which of the five mountain pictures each of the ten mountains shows;
4. which of the three background row sets the map is drawn with.

Mountains are scenery and slow walking; on the NES they do not change what a
plot produces (every plot's smithore yield is 1; the yields are in rules.toml
production.base_yield, read when a planet is made).

The map is made by the colony's planet map (world/maps.py: by default
``NesPlanet``, which uses the functions below). A bigger map (``colony.shape``,
the ``big_colony`` mod) is made the same way: more crystite peaks (3 for every
45 plots), and in each row one mountain for every four or so columns on each
side of the river (the original's 9 columns: one each side, in columns 0-3 and
5-8).
"""
from __future__ import annotations

import sys

from .model import (ORIGINAL_MAP, ORIGINAL_PLAYERS, PLOT_COUNT, Colony, Difficulty, Good, MapShape,
                    Plot, RoundEvent, Species, Terrain)
from .rng import Random
from .. import config, modding

CRYSTITE_PEAKS = 3
PEAK_LEVEL = 3
MOUNTAIN_PICTURES = 5
MAP_VARIANTS = 3
# Peaks in each of the five mountain pictures (also the wampus's hiding spots there).
PEAKS_IN_PICTURE = (2, 2, 1, 3, 2)
MOUNTAIN_TERRAIN = {1: Terrain.MOUNTAIN_1, 2: Terrain.MOUNTAIN_2, 3: Terrain.MOUNTAIN_3}

# The numbers below are the original's, kept in config/rules.toml.
_START, _STORE = config.rules()["start"], config.rules()["store"]
STARTING_MONEY = _START["money"]
HUMANOID_MONEY = _START["humanoid_money"]       # "start with $400 less because they are too smart"
FLAPPER_MONEY = _START["flapper_money"]         # "all flappers receive an extra $600 in their nest egg"
TOURNAMENT_COMPUTER_MONEY = _START["tournament_computer_money"]
STARTING_FOOD, STARTING_ENERGY = _START["food"], _START["energy"]       # doubled on Beginner
STORE_START_STOCK = _STORE["start_stock"]       # food, energy and smithore (food and energy doubled on Beginner)
STORE_START_MULES = _STORE["start_mules"]
STORE_MULE_CAPACITY = _STORE["mule_capacity"]
OUTFIT_PRICE = config.by_good(_STORE["outfit_price"])
START_MULE_PRICE = _STORE["start_mule_price"]
START_PRICE = config.by_good(_STORE["start_price"])
START_PRICE_FLOOR = config.by_good(_STORE["start_price_floor"])
MULE_SCORE_VALUE = config.rules()["scoring"]["mule_value"]     # 35, the 5th price entry ($6103)
START_FOOD_NEED = _START["food_need"]
# How often each round event may happen in a game (in RoundEvent order).
EVENT_QUOTA = tuple(config.rules()["events"]["round_event_quota"])     # 3 2 3 3 3 2 2 2
LAST_ROUND = config.by_difficulty(_START["last_round"])
# Land grant: frames the cursor stays on each plot are 4x this (8x after a claim).
GRANT_SPEED = config.by_difficulty(config.rules()["land_grant"]["speed"])     # 8 4 3
# Length of an auction (the auction scenes count it down); doubled on Beginner.
# (Beginner's is doubled at the start of the game, for the first round only: see
# world/auction.auction_time.)
AUCTION_TIME = config.by_difficulty(config.rules()["auction"]["time"])      # $26 $17 $13


# --------------------------------------------------------------------------- the map
def crystite_diamonds(peaks: dict[int, int], shape: MapShape = ORIGINAL_MAP) -> list[int]:
    """Spread crystite levels out from peaks: a peak of level v gives v-1 to the plots
    one step away (counting along rows and columns), v-2 two steps away, and so on.
    Where diamonds overlap the higher level wins. `peaks` maps plot number to level;
    returns a level for each of the 45 plots (each plot of ``shape``)."""
    columns, rows = shape.columns, shape.rows
    levels = [0] * shape.plot_count
    for index in range(shape.plot_count):     # the original scans the map row by row
        level = peaks.get(index, 0)
        if level == 0:
            continue
        row, column = divmod(index, columns)
        reach = level - 1
        for c in range(max(0, column - reach), min(columns - 1, column + reach) + 1):
            for r in range(max(0, row - reach), min(rows - 1, row + reach) + 1):
                value = level - (abs(column - c) + abs(row - r))
                if value > 0:
                    i = r * columns + c
                    levels[i] = max(levels[i], value)
    return levels


def crystite_peaks(shape: MapShape, per_45: int = CRYSTITE_PEAKS) -> int:
    """Three crystite peaks on the original's 45 plots; a bigger map has 3 for
    every 45 plots (a map's own ``per_45``: that many for every 45)."""
    return max(per_45, round(per_45 * shape.plot_count / PLOT_COUNT))


def place_crystite_peaks(rng: Random, shape: MapShape = ORIGINAL_MAP,
                         per_45: int = CRYSTITE_PEAKS) -> list[int]:
    """Three peaks of level 3 on random plots (any plot, river and town included;
    a plot already holding a peak is drawn again)."""
    peaks: dict[int, int] = {}
    count = min(crystite_peaks(shape, per_45), shape.plot_count)
    while len(peaks) < count:
        index = rng.below(shape.plot_count)
        if index not in peaks:
            peaks[index] = PEAK_LEVEL
    return crystite_diamonds(peaks, shape)


def mountain_ranges(shape: MapShape) -> list[tuple[int, int]]:
    """The column ranges (first column, width) that get one mountain each in every
    row, left of the river then right of it: the original's 9 columns have
    (0, 4) and (5, 4); a wider map splits each side into parts about 4 wide.
    (Every river's column, and the town's, part the ranges.)"""
    def parts_of(first: int, width: int) -> list[tuple[int, int]]:
        if width <= 0:
            return []
        parts = max(1, (width + 2) // 4)
        starts = [first + width * k // parts for k in range(parts + 1)]
        return [(starts[k], starts[k + 1] - starts[k]) for k in range(parts)]
    ranges, first = [], 0
    for wall in sorted({*shape.river_columns, shape.town_column}):
        ranges += parts_of(first, wall - first)
        first = wall + 1
    return ranges + parts_of(first, shape.columns - first)


def place_mountains(rng: Random, shape: MapShape = ORIGINAL_MAP, per_range: int = 1,
                    pictures: tuple[int, ...] | None = None) -> list[tuple[int, int]]:
    """Two mountain pictures per row: one in columns 0-3 and one in columns 5-8
    (on a bigger map one in each of ``mountain_ranges``; ``per_range``: that
    many, on different columns). Returns (column, picture) for the 10
    mountains, two per row, top row first. ``pictures``: the pictures drawn
    from (picture numbers 0-4, repeats weigh more; None: all five)."""
    ranges = mountain_ranges(shape)
    columns = []
    for _row in range(shape.rows):
        for first, width in ranges:
            chosen: list[int] = []
            while len(chosen) < min(per_range, width):
                column = first + rng.below(width)
                if column not in chosen:
                    chosen.append(column)
            columns += sorted(chosen) if per_range > 1 else chosen
    if pictures is None:
        drawn = [rng.below(MOUNTAIN_PICTURES) for _ in range(len(columns))]
    else:
        drawn = [pictures[rng.below(len(pictures))] for _ in range(len(columns))]
    return list(zip(columns, drawn))


def make_planet(rng: Random, shape: MapShape = ORIGINAL_MAP) -> tuple[list[list[Plot]], int]:
    """The 45 plots of a new planet (``shape``'s plots) and the background variant
    (0-2): the original's generator (world/maps.py ``NesPlanet``)."""
    from .maps import NesPlanet
    return NesPlanet("", shape).make(rng)


def mountain_terrain(picture: int) -> Terrain:
    """The terrain of a mountain drawn with picture 0-4 (by its peaks)."""
    return MOUNTAIN_TERRAIN[PEAKS_IN_PICTURE[picture]]


def plot_base_yield(terrain: Terrain) -> dict[Good, int]:
    """What one M.U.L.E. makes on this land before bonuses (rules.toml): plains and
    mountains give food 2, energy 3, smithore 1; the river valley gives food 4,
    energy 2, smithore 1 (but no mining is allowed there)."""
    land = Terrain.RIVER if terrain is Terrain.TOWN else terrain
    yields = config.rules()["production"]["base_yield"][land.value]
    return {Good.FOOD: yields["food"], Good.ENERGY: yields["energy"], Good.SMITHORE: yields["smithore"],
            Good.CRYSTITE: 0}


# --------------------------------------------------------------------------- a new game
def starting_money(colony: Colony, player) -> int:
    """$1000, Humanoids $600, Flappers $1600; computer players on Tournament $1200."""
    if colony.difficulty is Difficulty.TOURNAMENT and player.is_computer:
        return TOURNAMENT_COMPUTER_MONEY
    if player.species is Species.HUMANOID:
        return HUMANOID_MONEY
    if player.species is Species.FLAPPER:
        return FLAPPER_MONEY
    return STARTING_MONEY


def new_game(colony: Colony) -> None:
    """Start a game for the colony's players: make the planet (drawing from
    colony.rng), and set the starting money, goods, store and prices."""
    if colony.rng is None:
        colony.rng = Random.power_on()
    beginner = colony.difficulty is Difficulty.BEGINNER
    from .maps import planet_map_of
    planet_map = planet_map_of(colony)          # (the original's generator unless a mod says)
    colony.shape = planet_map.shape
    colony.plots, colony.map_variant = planet_map.make(colony.rng)
    colony.round = 0
    colony.last_round = LAST_ROUND[colony.difficulty]
    colony.food_need = START_FOOD_NEED
    colony.goods_need = [0] * max(len(colony.players), ORIGINAL_PLAYERS)
    colony.event_quota = {event: EVENT_QUOTA[event] for event in RoundEvent}
    colony.personal_events_seen = set()
    colony.mod_state = modding.kept_state(colony.mod_state)   # ({} with no mods)
    colony.shortage_marks = set()
    colony.mule_shortage = False
    colony.land_for_sale = []
    colony.colony_total = 0
    colony.rating = None
    colony.starved = None
    colony.turn_order = [p.number for p in colony.players]

    store = colony.store
    stock = colony.per_seat(STORE_START_STOCK)      # (a mod's bigger colony: more, see Colony.per_seat)
    store.stock = {Good.FOOD: stock, Good.ENERGY: stock, Good.SMITHORE: stock, Good.CRYSTITE: 0}
    if beginner:
        store.stock[Good.FOOD] *= 2
        store.stock[Good.ENERGY] *= 2
    store.mules = colony.per_seat(STORE_START_MULES)
    store.mule_price = START_MULE_PRICE
    store.outfit_price = dict(OUTFIT_PRICE)
    store.price = dict(START_PRICE)
    store.price_floor = dict(START_PRICE_FLOOR)
    store.mule_value = MULE_SCORE_VALUE
    store.land_price = 0

    factor = 2 if beginner else 1
    for player in colony.players:
        chosen = modding.computer_species(colony, player)     # (mods) a computer's own pick
        if chosen is not None:
            player.species = chosen
        player.goods = {Good.FOOD: STARTING_FOOD * factor, Good.ENERGY: STARTING_ENERGY * factor,
                        Good.SMITHORE: 0, Good.CRYSTITE: 0}
        player.money = starting_money(colony, player)
        player.has_mule = None
        player.leading_mule = False
        player.rank = 0


# --------------------------------------------------------------------------- each round
def random_free_plot(colony: Colony) -> Plot | None:
    """A random unowned plot (never the town), or None when all land is taken.
    Draws one random number, only when there is a free plot."""
    free = colony.free_plots()
    if not free:
        return None
    return free[colony.rng.below(len(free))]


def spread_crystite(colony: Colony) -> None:
    """Start of a round: the colony's knowledge of crystite spreads (the computer
    players use it to choose plots to assay). Around every plot known to hold
    level 2, its neighbours are guessed at 1; around every known level-3 plot the
    guesses are 2 next to it and 1 two steps away. Plots that are still guesses take
    the new guess, except where a firm value from a level-3 find is not above what
    they already guess. (A firm value written onto a guess makes it count as known,
    as in the original.)"""
    kernels = sys.modules.get("mule_game.sim.c_engine.kernels")      # (a C-engine simulation: ai.c)
    if kernels is not None and kernels.active is not None and kernels.spread_crystite(colony):
        return
    plots = colony.all_plots()
    known = lambda level: {p.index: level for p in plots  # noqa: E731
                           if not p.crystite_guess and p.crystite_survey == level}
    # (level, still_a_guess) for every plot
    hint = [(0, True)] * colony.plot_count
    from_twos = known(2)
    if from_twos:
        levels = crystite_diamonds(from_twos, colony.shape)
        hint = [(v, v != 2) for v in levels]
    from_threes = known(3)
    if from_threes:
        levels = crystite_diamonds(from_threes, colony.shape)
        hint = [(v, False) if v > 0 and v >= old[0] else old for v, old in zip(levels, hint)]
    for plot, (level, guess) in zip(plots, hint):
        if plot.crystite_guess and (guess or plot.crystite_survey < level):
            plot.crystite_survey, plot.crystite_guess = level, guess


def start_round(colony: Colony) -> Plot | None:
    """Begin the next round: count it, spread crystite knowledge, and draw the random
    free plot the original draws here (returned; None means no land is left, so
    there is no land grant)."""
    colony.round += 1
    spread_crystite(colony)
    return random_free_plot(colony)
