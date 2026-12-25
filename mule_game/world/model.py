"""The game world: the colony, its players, the planet's plots and the store.

Plain data with descriptive names; rules that change it live in the other
world/ modules (planet.py, production.py, events.py, store.py, scoring.py,
ai.py, ...). Scenes read and change the world through these classes and the
rule functions; the World section of README.md lists the API.

THIS IS THE SHARED CONTRACT. Owner: rules agent. Other agents may read any
field; adding a field is fine (tell the rules agent in your report); renaming
or removing one is not.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from functools import lru_cache

from .rng import Random

# The original's map: 9 x 5 plots, the river down the middle column, the town
# in its middle. (A mod may make a bigger planet: see MapShape.)
COLUMNS = 9
ROWS = 5
PLOT_COUNT = COLUMNS * ROWS
RIVER_COLUMN = 4
TOWN_COLUMN, TOWN_ROW = 4, 2
TOWN_INDEX = TOWN_ROW * COLUMNS + TOWN_COLUMN       # plot 22
# The original has four players; a mod may seat up to eight.
ORIGINAL_PLAYERS = 4
MAX_PLAYERS = 8


@dataclass(frozen=True)
class MapShape:
    """The geometry of the planet map: ``columns`` x ``rows`` plots, numbered row
    by row (left to right, top row first); the river runs down ``river`` (a
    column) and the town stands at ``town`` (column, row). By default both are
    in the middle. A map may have more rivers (``more_rivers``: their columns;
    ``river_columns`` lists them all, ``river`` first). The original's is 9 x 5, river and town in column 4, the
    town in row 2 (``ORIGINAL_MAP``). What stands on each plot is made by a
    planet map (world/maps.py); this is only where things are."""
    columns: int = COLUMNS
    rows: int = ROWS
    town: tuple[int, int] | None = None     # (column, row); None: the middle
    river: int | None = None                # the river's column; None: the middle
    more_rivers: tuple[int, ...] = ()       # (a mod's map) more rivers' columns

    @property
    def plot_count(self) -> int:
        return self.columns * self.rows

    @property
    def river_column(self) -> int:
        return self.columns // 2 if self.river is None else self.river

    @property
    def river_columns(self) -> tuple[int, ...]:
        """Every river's column, the main river's (``river_column``) first."""
        return (self.river_column, *self.more_rivers)

    @property
    def town_column(self) -> int:
        return self.columns // 2 if self.town is None else self.town[0]

    @property
    def town_row(self) -> int:
        return self.rows // 2 if self.town is None else self.town[1]

    def contains(self, column: int, row: int) -> bool:
        return 0 <= column < self.columns and 0 <= row < self.rows

    @property
    def town_index(self) -> int:
        return self.town_row * self.columns + self.town_column

    @property
    def is_original(self) -> bool:
        """The original's map geometry (what the fast simulation assumes)."""
        return ((self.columns, self.rows, self.town_column, self.town_row, self.river_column)
                == (COLUMNS, ROWS, TOWN_COLUMN, TOWN_ROW, RIVER_COLUMN)) and not self.more_rivers

    @property
    def neighbour_cells(self) -> tuple:
        """(column, row) of each plot's neighbours, in the order the original
        checks them (left, above, below, right)."""
        return _neighbour_cells(self.columns, self.rows)


@lru_cache(maxsize=None)
def _neighbour_cells(columns: int, rows: int) -> tuple:
    return tuple(
        tuple((c + dc, r + dr) for dc, dr in ((-1, 0), (0, -1), (0, 1), (1, 0))
              if 0 <= c + dc < columns and 0 <= r + dr < rows)
        for r in range(rows) for c in range(columns))


ORIGINAL_MAP = MapShape()


class Good(IntEnum):
    """The four goods, in the original's order."""
    FOOD = 0
    ENERGY = 1
    SMITHORE = 2
    CRYSTITE = 3


class Species(IntEnum):
    """The original's eight playable species (order as in its tables).
    Mods can add more (``modding.ModSpecies``, numbered from 8)."""
    MECHTRON = 0
    GOLLUMER = 1
    PACKER = 2
    BONZOID = 3
    SPHEROID = 4
    FLAPPER = 5
    LEGGITE = 6
    HUMANOID = 7


class PlayerColor(IntEnum):
    """The players' colours: the original's four, then four more for the
    seats a mod adds (players 5-8, ``big_colony``; their NES colours are in
    config/palettes.toml)."""
    BLUE = 0
    GREEN = 1
    MAGENTA = 2
    RED = 3
    YELLOW = 4
    CYAN = 5
    ORANGE = 6
    PURPLE = 7

    @classmethod
    def original(cls) -> tuple["PlayerColor", ...]:
        """The original's four colours, in its order."""
        return (cls.BLUE, cls.GREEN, cls.MAGENTA, cls.RED)


class Difficulty(Enum):
    BEGINNER = "beginner"
    STANDARD = "standard"
    TOURNAMENT = "tournament"

    @property
    def level(self) -> int:
        """0 Beginner, 1 Standard, 2 Tournament (the original's numbering)."""
        return {"beginner": 0, "standard": 1, "tournament": 2}[self.value]


class Terrain(Enum):
    PLAINS = "plains"
    RIVER = "river"
    MOUNTAIN_1 = "mountain_1"       # a mountain picture with 1 peak
    MOUNTAIN_2 = "mountain_2"       # ... 2 peaks
    MOUNTAIN_3 = "mountain_3"       # ... 3 peaks
    TOWN = "town"

    @property
    def is_mountain(self) -> bool:
        return self in (Terrain.MOUNTAIN_1, Terrain.MOUNTAIN_2, Terrain.MOUNTAIN_3)


@dataclass(eq=False)
class Plot:
    """One square of the planet map (9 x 5 in the original)."""
    column: int
    row: int
    terrain: Terrain
    owner: "Player | None" = None
    outfit: Good | None = None          # the M.U.L.E. installed here, if any
    crystite: int = 0                   # hidden crystite level (0..3; 4 after a meteorite)
    production: int = 0                 # units produced last round
    # Output of one M.U.L.E. here before the learning curve and neighbours, for food,
    # energy and smithore (crystite output is the crystite level).
    base_yield: dict[Good, int] = field(default_factory=lambda: {g: 0 for g in Good})
    mountain_picture: int | None = None  # which of the 5 mountain pictures is drawn here
    # What the colony knows about the crystite here (assay office, mining, and the
    # computer players' guesses from neighbouring finds): a level and whether it is
    # only a guess. Every plot starts as a guess of 0.
    crystite_survey: int = 0
    crystite_guess: bool = True
    # A building a mod put on the plot (its id, e.g. "factory"); None in the original.
    building: str | None = None
    # The map the plot is on (its size numbers the plots).
    shape: MapShape = field(default=ORIGINAL_MAP, repr=False)

    @property
    def index(self) -> int:
        """Plot number, row by row: 0..44 on the original's map (the town is 22)."""
        return self.row * self.shape.columns + self.column

    @property
    def is_town(self) -> bool:
        return self.terrain is Terrain.TOWN

    @property
    def is_river(self) -> bool:
        return self.terrain is Terrain.RIVER

    @property
    def is_free(self) -> bool:
        """Unowned land that can be granted, bought or given away (not the town)."""
        return self.owner is None and not self.is_town

    def output_per_mule(self, good: Good) -> int:
        """Units one M.U.L.E. of `good` makes here before bonuses."""
        return self.crystite if good is Good.CRYSTITE else self.base_yield[good]


@dataclass(eq=False)
class Player:
    color: PlayerColor
    species: Species = Species.HUMANOID
    is_computer: bool = True
    money: int = 0
    goods: dict[Good, int] = field(default_factory=lambda: {g: 0 for g in Good})
    has_mule: Good | None = None        # None = no M.U.L.E. in tow; else its outfit (or the bare M.U.L.E.)
    leading_mule: bool = False
    number: int = -1                    # 0..3 (0..7 with a mod), the player's slot (set by Colony)
    rank: int = 0                       # 0 = leading the colony (set by scoring)
    _colony: "Colony | None" = field(default=None, repr=False, compare=False)

    @property
    def plots(self) -> list[Plot]:
        """The plots this player owns, in plot-number order."""
        if self._colony is None:
            return []
        return [p for p in self._colony.all_plots() if p.owner is self]

    @property
    def mules(self) -> list[Plot]:
        """The player's plots that have a M.U.L.E. installed."""
        return [p for p in self.plots if p.outfit is not None]


@dataclass
class Store:
    """The colony store: its stock of each good and of M.U.L.E.s, and prices."""
    stock: dict[Good, int] = field(default_factory=lambda: {g: 0 for g in Good})
    mules: int = 0
    mule_price: int = 0
    buy_price: dict[Good, int] = field(default_factory=lambda: {g: 0 for g in Good})
    sell_price: dict[Good, int] = field(default_factory=lambda: {g: 0 for g in Good})
    # The store's base price of each good (the auction scales its buy and sell prices
    # from it), and the lowest it may fall to.
    price: dict[Good, int] = field(default_factory=lambda: {g: 0 for g in Good})
    price_floor: dict[Good, int] = field(default_factory=lambda: {g: 0 for g in Good})
    # Cost of outfitting a M.U.L.E. for each good: 25 food, 50 energy, 75 smithore, 100 crystite.
    outfit_price: dict[Good, int] = field(default_factory=lambda: {g: 0 for g in Good})
    mule_value: int = 35                # what one installed M.U.L.E. adds to the goods score
    land_price: int = 0                 # average price of the land sold at auction


class RoundEvent(IntEnum):
    """The colony-wide events after production, in the original's table order."""
    PEST_ATTACK = 0
    PIRATE_SHIP = 1
    ACID_RAIN = 2
    PLANETQUAKE = 3
    SUNSPOT = 4             # sunspot activity
    METEORITE = 5
    RADIATION = 6
    STORE_FIRE = 7          # fire in the store


@dataclass
class Holdings:
    """What each player has on the map, counted from the plots.

    mules[good][player]: M.U.L.E.s outfitted for the good; produced[good][player]:
    units those M.U.L.E.s made at the last production; plots[player];
    mule_total[player].
    """
    mules: dict[Good, list[int]]
    produced: dict[Good, list[int]]
    plots: list[int]
    mule_total: list[int]

    def energy_users(self, player: "Player") -> int:
        """M.U.L.E.s that each need one unit of energy to work: all but energy M.U.L.E.s."""
        p = player.number
        return self.mules[Good.FOOD][p] + self.mules[Good.SMITHORE][p] + self.mules[Good.CRYSTITE][p]


@dataclass(eq=False)
class Colony:
    """Everything about one game in progress."""
    difficulty: Difficulty
    players: list[Player]
    plots: list[list[Plot]] = field(default_factory=list)   # plots[row][column], 5 x 9
    shape: MapShape = ORIGINAL_MAP      # the map's size (the original's 9 x 5 unless a mod says)
    # What makes the planet for a new game (world/maps.py: a PlanetMap); None: the
    # original's generator on ``shape`` (planet.new_game sets shape from it).
    planet_map: object = None
    store: Store = field(default_factory=Store)
    round: int = 0
    last_round: int = 6                 # 6 on Beginner, 12 otherwise
    rng: "Random | None" = None         # world.rng.Random, the original's generator
    food_need: int = 3                  # food each player needs per round (+1 every 4 rounds)
    # Units of the good being auctioned each player needs to keep (the original's
    # goods_need, $6435). Never cleared during a game: the store's energy price update
    # writes each player's energy users into it, the food and energy auctions set it
    # (not in the last round), and the smithore/crystite auctions and the last round's
    # auctions use whatever it holds.
    goods_need: list[int] = field(default_factory=list)     # one per player (at least 4)
    turn_order: list[int] = field(default_factory=list)  # player numbers by score, the leader first
    # The last random byte a computer player's plot choice drew on a tie ($DA): the
    # auctions use it (a computer's land-auction reserve is it + $400).
    ai_random: int = 0
    map_variant: int = 0                # which of the 3 background row sets the map is drawn with
    # How many more times each round event may still happen this game.
    event_quota: dict[RoundEvent, int] = field(default_factory=dict)
    personal_events_seen: set[int] = field(default_factory=set)  # each happens once a game
    # Shortages the last status screen announced (the computer players react to them).
    shortage_marks: set[Good] = field(default_factory=set)
    mule_shortage: bool = False
    # What the screens showed this game that is not kept elsewhere (read by computer
    # players' inputs only; never by the game): "event" (round, RoundEvent, hit),
    # "personal" {player number: (round, event number, money change)}.
    shown: dict = field(default_factory=dict)
    land_for_sale: list[Plot] = field(default_factory=list)  # plots put up at the land office
    colony_total: int = 0               # sum of all players' scores at the last status screen
    rating: int | None = None           # colony total // 20000, worked out after round 12
    starved: Good | None = None         # the colony failed for a total lack of this good
    # The computer players' land scores of the current land grant: land_scores[player][plot index].
    land_scores: dict[int, list[int]] = field(default_factory=dict)
    # Scratch the computer players keep between calls: their last forecast values
    # ("values") and what they did on the current development turn (world/ai.py).
    computer_turn: dict = field(default_factory=dict)
    # What mods keep between rounds, by mod id (empty with no mods on).
    mod_state: dict = field(default_factory=dict)

    def __post_init__(self):
        for number, player in enumerate(self.players):
            player.number = number
            player._colony = self
        if not self.turn_order:
            self.turn_order = [p.number for p in self.players]
        self.goods_need += [0] * (max(len(self.players), ORIGINAL_PLAYERS) - len(self.goods_need))

    # ---- the map
    def plot_at(self, column: int, row: int) -> Plot:
        return self.plots[row][column]

    def plot(self, index: int) -> Plot:
        """Plot by number 0..44 (row * 9 + column; row * columns + column on a mod's map)."""
        columns = self.shape.columns
        return self.plots[index // columns][index % columns]

    def all_plots(self) -> list[Plot]:
        """All 45 plots (``shape.plot_count``) in plot-number order."""
        return [p for row in self.plots for p in row]

    @property
    def plot_count(self) -> int:
        """45 in the original."""
        return self.shape.plot_count

    def free_plots(self) -> list[Plot]:
        """Unowned plots (not the town), in plot-number order."""
        return [p for p in self.all_plots() if p.is_free]

    def neighbours(self, plot: Plot) -> list[Plot]:
        """The up-to-four plots sharing a side with `plot`, in the order the original
        checks them: left, above, below, right."""
        plots = self.plots
        return [plots[r][c] for c, r in self.shape.neighbour_cells[plot.row * self.shape.columns + plot.column]]

    # ---- players
    def player_at_rank(self, rank: int) -> Player:
        """The player in place `rank` of the last scoring (0 = the leader)."""
        return self.players[self.turn_order[rank]]

    def per_seat(self, value: int) -> int:
        """A number the original sizes for its four players (the food wanted,
        the store's stock of M.U.L.E.s, ...) for this colony's seats: the same
        with four players, scaled with more (a mod's 5-8)."""
        return value * max(len(self.players), ORIGINAL_PLAYERS) // ORIGINAL_PLAYERS

    @property
    def humans(self) -> list[Player]:
        return [p for p in self.players if not p.is_computer]

    @property
    def computers(self) -> list[Player]:
        return [p for p in self.players if p.is_computer]

    @property
    def level(self) -> int:
        """Difficulty as the original's number: 0 Beginner, 1 Standard, 2 Tournament."""
        return self.difficulty.level

    @property
    def is_last_round(self) -> bool:
        return self.round >= self.last_round

    def holdings(self) -> Holdings:
        """Count every player's plots, M.U.L.E.s and production.

        Like the original, counting also reveals the crystite level of every plot
        a crystite M.U.L.E. works (mining tells everybody what is there)."""
        n = len(self.players)
        mules = {g: [0] * n for g in Good}
        produced = {g: [0] * n for g in Good}
        plots = [0] * n
        total = [0] * n
        for plot in self.all_plots():
            if plot.owner is None:
                continue
            p = plot.owner.number
            plots[p] += 1
            if plot.outfit is None:
                continue
            total[p] += 1
            mules[plot.outfit][p] += 1
            produced[plot.outfit][p] += plot.production
            if plot.outfit is Good.CRYSTITE:
                plot.crystite_survey = plot.crystite
                plot.crystite_guess = False
        return Holdings(mules, produced, plots, total)
