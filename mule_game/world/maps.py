"""Planet maps: what stands on each plot of a new planet, and where.

A ``PlanetMap`` makes the plots of a new game (``make(rng)``) on its
``shape`` (world.model.MapShape: the size, the town's plot, the rivers'
columns; plot numbering and neighbours). Everything else asks the colony
(``colony.shape``, ``colony.plots``), so a new map is one object:

* ``NesPlanet`` - the original's generator (the default, ``ORIGINAL``): three
  crystite peaks, two mountains a row, the river down the middle. On any
  other shape it does the same at that size (3 peaks for every 45 plots, a
  mountain for every four or so columns between the rivers and the town),
  and it takes parameters: more mountains a range (``mountains``), more
  crystite peaks (``peaks`` for every 45 plots), which mountain pictures
  (``pictures``: the tall three-peak picture more often). On the original's
  9 x 5 with no parameters it draws exactly the original's random numbers
  and makes exactly its maps.
* ``FixedPlanet`` - a hand-made map: a grid of terrain letters (and crystite
  levels, or random peaks).
* a mod's own subclass: anything that returns the plots.

Map files (TOML; ``load_map``) describe either. The presets - the files in
``mule_game/config/maps/`` and in any mod's ``maps/`` folder - are found by
``presets()`` (adding a map is dropping a file there); the ``big_colony``
mod's MAP setting chooses among them, with a preview (scenes/map_choice.py).

Which map a new game uses is ``modding.planet_map()`` (a mod says with
``ModSetup.use_map``; with no mods ``ORIGINAL``), kept on the colony as
``colony.planet_map``; ``planet.new_game`` asks it for the plots.

A generated map's file::

    name = "TWO RIVERS"            # on the map screen (upper case)
    label = "2 RIVERS"             # optional: on the mods page (9 letters)
    description = "..."            # optional: a line on the map screen
    order = 40                     # optional: place among the presets
    columns = 13                   # odd sizes put the town in the middle
    rows = 7
    town = [6, 3]                  # optional: column, row (counted from 0)
    rivers = [3, 9]                # optional: the rivers' columns (default:
                                   #   one, down the town's column)
    mountains = 1                  # optional: mountains a range a row
    peaks = 3                      # optional: crystite peaks for every 45 plots
    pictures = [0, 1, 2, 3, 4]     # optional: mountain pictures drawn from

(``generator = "original"`` instead: the original's own map, ``ORIGINAL``.)

A hand-made map's file::

    name = "IRATA VALLEY"
    town = [5, 3]
    terrain = [                    # one string per row, one letter per plot:
        "..1..R..2..",             #   .  plains     R  river      T  the town
        ...                        #   1-5  a mountain (its picture: 1, 2 or 3 peaks)
    ]
    crystite = [ "0012...", ... ]  # optional: 0-3 per plot; without it the
                                   # original's random peaks (3 per 45 plots)

A river runs down a whole column (every plot of it R, or T for the town):
the map is drawn with the original's river pictures, which join only down
one column; there may be several (each drawn with another of the original's
three river shapes). Rivers run down even columns (0, 2, 4, ... - the
original's is column 4): the NES colours the screen in 2 x 2 tiles and a
plot is 3 tiles wide, so only there the water keeps its colour beside a
mountain. (Generated maps with the river in the middle: 9, 13, 17, 21
columns.) Mountains use the original's five pictures (1: two
peaks, 2: two peaks, 3: one, 4: three, 5: two - the wampus hides on the
peaks).
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field

from .model import ORIGINAL_MAP, MapShape, Plot, Terrain
from .rng import Random

TERRAIN_LETTERS = {".": Terrain.PLAINS, "R": Terrain.RIVER, "T": Terrain.TOWN}
MOUNTAIN_LETTERS = "12345"          # mountain picture 0-4
ALL_PICTURES = (0, 1, 2, 3, 4)
MAPS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "maps")
MOD_MAPS_FOLDER = "maps"            # a mod's maps/ folder holds presets too
PREVIEW_SEED = 1                    # generated maps are previewed as this game's


@dataclass
class PlanetMap:
    """Makes the plots of a new planet. Subclass it and override ``make``."""
    name: str
    shape: MapShape = ORIGINAL_MAP
    description: str = ""
    label: str = ""                 # short name (the mods page); "": the name
    order: int = 100                # place among the presets
    id: str = ""                    # the preset's id (its file name), if one

    @property
    def short_name(self) -> str:
        return self.label or self.name

    @property
    def size_text(self) -> str:
        """"9 X 5" (and ", 2 RIVERS" with more than one)."""
        rivers = len(self.shape.river_columns)
        text = f"{self.shape.columns} X {self.shape.rows}"
        return text + (f", {rivers} RIVERS" if rivers > 1 else "")

    def make(self, rng: Random) -> tuple[list[list[Plot]], int]:
        """The plots (``plots[row][column]``, every one with ``shape``) and the
        background variant 0-2 (one of the original's three river drawings),
        drawing any random numbers from ``rng``."""
        raise NotImplementedError

    def preview(self, seed: int = PREVIEW_SEED) -> tuple[list[list[Plot]], int]:
        """The plots (and variant) a game of ``seed`` (as sim.game numbers
        them) would get: the same at every look (the map screen's preview)."""
        rng = Random.power_on()
        rng.skip(seed * 37 + 11)
        return self.make(rng)

    # helpers for subclasses
    def new_plot(self, column: int, row: int, terrain: Terrain, picture: int | None = None) -> Plot:
        """A plot of this map with the original's base yields for its land."""
        from .planet import plot_base_yield
        plot = Plot(column, row, terrain, mountain_picture=picture, shape=self.shape)
        plot.base_yield = plot_base_yield(terrain)
        return plot


@dataclass
class NesPlanet(PlanetMap):
    """The original's planet generator, on any shape and with parameters (see
    the module docstring). Random numbers, in the original's order: the
    crystite peaks, the mountains' columns row by row, their pictures, the
    background variant."""
    mountains: int = 1                          # a range a row
    peaks: int = 3                              # crystite peaks for every 45 plots
    pictures: tuple[int, ...] = ALL_PICTURES    # the mountain pictures drawn from

    def make(self, rng: Random) -> tuple[list[list[Plot]], int]:
        from .planet import MAP_VARIANTS, mountain_terrain, place_crystite_peaks, place_mountains
        shape = self.shape
        rivers = shape.river_columns
        crystite = place_crystite_peaks(rng, shape, self.peaks)
        pictures = tuple(self.pictures)
        mountains = place_mountains(rng, shape, self.mountains, None if pictures == ALL_PICTURES else pictures)
        per_row = len(mountains) // shape.rows
        variant = rng.below(MAP_VARIANTS)
        plots: list[list[Plot]] = []
        for row in range(shape.rows):
            line = []
            for column in range(shape.columns):
                index = row * shape.columns + column
                picture = None
                for c, pic in mountains[per_row * row:per_row * (row + 1)]:
                    if c == column:
                        picture = pic
                if index == shape.town_index:
                    terrain, picture = Terrain.TOWN, None
                elif column in rivers:
                    terrain = Terrain.RIVER
                elif picture is not None:
                    terrain = mountain_terrain(picture)
                else:
                    terrain = Terrain.PLAINS
                plot = self.new_plot(column, row, terrain, picture)
                plot.crystite = 0 if column in rivers else crystite[index]
                line.append(plot)
            plots.append(line)
        return plots, variant


@dataclass
class FixedPlanet(PlanetMap):
    """A hand-made map: ``terrain`` rows of letters (``TERRAIN_LETTERS``,
    1-5 a mountain picture), ``crystite`` rows of levels 0-3 (None: random
    peaks as the original's). Draws only the peaks (if random) and the
    background variant."""
    terrain: list[str] = field(default_factory=list)
    crystite: list[str] | None = None

    def __post_init__(self):
        check_terrain(self.shape, self.terrain, self.crystite)

    def make(self, rng: Random) -> tuple[list[list[Plot]], int]:
        from .planet import MAP_VARIANTS, mountain_terrain, place_crystite_peaks
        shape = self.shape
        if self.crystite is None:
            levels = place_crystite_peaks(rng, shape)
        else:
            levels = [int(ch) for line in self.crystite for ch in line]
        variant = rng.below(MAP_VARIANTS)
        plots = []
        for row, letters in enumerate(self.terrain):
            line = []
            for column, letter in enumerate(letters):
                if letter in MOUNTAIN_LETTERS:
                    picture = MOUNTAIN_LETTERS.index(letter)
                    plot = self.new_plot(column, row, mountain_terrain(picture), picture)
                else:
                    plot = self.new_plot(column, row, TERRAIN_LETTERS[letter])
                plot.crystite = 0 if plot.is_river else levels[row * shape.columns + column]
                line.append(plot)
            plots.append(line)
        return plots, variant


def check_rivers(shape: MapShape) -> None:
    """Rivers run down even columns (the module docstring): ``ValueError`` if not."""
    odd = [c for c in shape.river_columns if c % 2]
    if odd:
        raise ValueError(f"rivers run down even columns (0, 2, 4, ...), not {', '.join(map(str, odd))}")


def check_terrain(shape: MapShape, terrain: list[str], crystite: list[str] | None) -> None:
    """A hand-made map must fit its shape: ``ValueError`` saying what is wrong."""
    if len(terrain) != shape.rows or any(len(line) != shape.columns for line in terrain):
        raise ValueError(f"the terrain must be {shape.rows} rows of {shape.columns} letters")
    rivers = shape.river_columns
    for row, line in enumerate(terrain):
        for column, letter in enumerate(line):
            if letter not in TERRAIN_LETTERS and letter not in MOUNTAIN_LETTERS:
                raise ValueError(f"unknown terrain letter {letter!r} (row {row}, column {column})")
            town = (column, row) == (shape.town_column, shape.town_row)
            if (letter == "T") != town:
                raise ValueError(f"the town must stand at {shape.town_column}, {shape.town_row} and only there")
            if (letter == "R") != (column in rivers and not town):
                raise ValueError(f"a river must run down a whole column (row {row}, column {column}; "
                                 f"rivers in columns {', '.join(map(str, rivers))})")
    check_rivers(shape)
    if crystite is not None:
        if len(crystite) != shape.rows or any(len(line) != shape.columns for line in crystite):
            raise ValueError(f"the crystite must be {shape.rows} rows of {shape.columns} digits")
        if any(ch not in "0123" for line in crystite for ch in line):
            raise ValueError("crystite levels are 0-3")


def river_columns_of(terrain: list[str], town: tuple[int, int]) -> list[int]:
    """The columns a hand-made map's rivers run down: every column with an R,
    the town's first if it is one."""
    found = sorted({c for line in terrain for c, letter in enumerate(line) if letter == "R"})
    if town[0] in found:
        found.remove(town[0])
        found.insert(0, town[0])
    return found


def map_shape(columns: int, rows: int, town=None, rivers=None) -> MapShape:
    """The geometry of a ``columns`` x ``rows`` map (town and river in the
    middle unless given: ``town`` (column, row), ``rivers`` columns, the main
    river first); the original's own ``ORIGINAL_MAP`` for its 9 x 5."""
    if columns < 3 or rows < 3:
        raise ValueError(f"a map is at least 3 x 3, not {columns} x {rows}")
    if town is not None:
        town = (int(town[0]), int(town[1]))
        if not (0 <= town[0] < columns and 0 <= town[1] < rows):
            raise ValueError(f"the town {town} is off the {columns} x {rows} map")
    shape = MapShape(columns, rows, town=town)
    if rivers is not None:
        rivers = [int(c) for c in rivers]
        if not rivers or len(set(rivers)) != len(rivers) or not all(0 <= c < columns for c in rivers):
            raise ValueError(f"rivers {rivers}: one or more different columns 0-{columns - 1}")
        shape = MapShape(columns, rows, town=town, river=rivers[0], more_rivers=tuple(rivers[1:]))
    check_rivers(shape)
    return ORIGINAL_MAP if shape.is_original else shape


def load_map(path: str, map_id: str | None = None) -> PlanetMap:
    """A map from a TOML file (format: the module docstring): a hand-made map
    (``terrain``), else the original's generator with the file's parameters."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    if map_id is None:
        map_id = os.path.splitext(os.path.basename(path))[0].lower()
    if data.get("generator") == "original":
        return ORIGINAL
    common = dict(description=str(data.get("description", "")), label=str(data.get("label", "")).upper(),
                  order=int(data.get("order", 100)), id=map_id)
    name = str(data.get("name", map_id.replace("_", " "))).upper()
    if "terrain" in data:
        terrain = [str(line) for line in data["terrain"]]
        rows, columns = len(terrain), len(terrain[0]) if terrain else 0
        town = (int(data["town"][0]), int(data["town"][1]))
        rivers = river_columns_of(terrain, town)
        main = data.get("river_column")
        if main is not None and int(main) in rivers:          # (which one is the main river)
            rivers.remove(int(main))
            rivers.insert(0, int(main))
        if not rivers:
            raise ValueError("a map needs a river (a column of R)")
        shape = MapShape(columns, rows, town=town, river=rivers[0], more_rivers=tuple(rivers[1:]))
        crystite = data.get("crystite")
        return FixedPlanet(name, shape, terrain=terrain,
                           crystite=None if crystite is None else [str(line) for line in crystite], **common)
    if data.get("generator", "nes") != "nes":
        raise ValueError(f"unknown generator {data['generator']!r} (nes or original)")
    pictures = tuple(int(p) for p in data.get("pictures", ALL_PICTURES))
    if not pictures or any(p not in ALL_PICTURES for p in pictures):
        raise ValueError("mountain pictures are 0-4")
    shape = map_shape(int(data.get("columns", 9)), int(data.get("rows", 5)), data.get("town"),
                      data.get("rivers"))
    return NesPlanet(name, shape, mountains=max(0, int(data.get("mountains", 1))),
                     peaks=max(1, int(data.get("peaks", 3))), pictures=pictures, **common)


def nes_planet(columns: int, rows: int, name: str = "", **parameters) -> NesPlanet:
    """The original's generator on a ``columns`` x ``rows`` map, town and river
    in the middle (odd sizes); ``parameters``: NesPlanet's (mountains, peaks,
    pictures, description, ...)."""
    if columns % 2 == 0 or rows % 2 == 0 or columns < 3 or rows < 3:
        raise ValueError(f"a generated map is odd-sized, at least 3 x 3, not {columns} x {rows}")
    return NesPlanet(name or f"{columns}X{rows}", map_shape(columns, rows), **parameters)


ORIGINAL = NesPlanet("ORIGINAL", ORIGINAL_MAP, "THE NES PLANET", id="original", order=0)


# ---------------------------------------------------------------- the presets
_loaded: dict[str, tuple[tuple, PlanetMap | None]] = {}       # by path: (file stamp, map; None: bad)


def map_files() -> list[str]:
    """Every preset map file: ``config/maps/*.toml``, then each mod's
    ``maps/*.toml`` (mods on or off: a map file is only data)."""
    from ..modding import MODS_DIR
    folders = [MAPS_DIR]
    if os.path.isdir(MODS_DIR):
        folders += [os.path.join(MODS_DIR, m, MOD_MAPS_FOLDER) for m in sorted(os.listdir(MODS_DIR))]
    found = []
    for folder in folders:
        if os.path.isdir(folder):
            found += [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if n.endswith(".toml")]
    return found


def presets() -> dict[str, PlanetMap]:
    """The preset maps by id (the file's name, lower case), in their ``order``
    (then name); the first file of an id wins. A file that does not load is
    left out (and said on stderr)."""
    found: dict[str, PlanetMap] = {}
    for path in map_files():
        map_id = os.path.splitext(os.path.basename(path))[0].lower()
        if map_id in found:
            continue
        try:
            st = os.stat(path)
        except OSError:
            continue
        stamp = (st.st_mtime_ns, st.st_size)
        known = _loaded.get(path)
        if known is None or known[0] != stamp:
            try:
                known = (stamp, load_map(path, map_id))
            except (OSError, ValueError, KeyError, TypeError, IndexError, tomllib.TOMLDecodeError) as e:
                import sys
                print(f"map {path}: {e}", file=sys.stderr)      # (once, until the file changes)
                known = (stamp, None)
            _loaded[path] = known
        if known[1] is not None:
            found[map_id] = known[1]
    return dict(sorted(found.items(), key=lambda kv: (kv[1].order, kv[1].name)))


def preset(map_id: str) -> PlanetMap:
    """The preset map ``map_id`` (KeyError if there is none)."""
    found = presets()
    if map_id not in found:
        raise KeyError(f"no map {map_id!r} (maps: {', '.join(found)})")
    return found[map_id]


def planet_map_of(colony) -> PlanetMap:
    """The map that makes (made) the colony's planet: ``colony.planet_map``, else
    the original's generator on ``colony.shape``."""
    found = getattr(colony, "planet_map", None)
    if found is not None:
        return found
    return ORIGINAL if colony.shape == ORIGINAL_MAP else NesPlanet("GENERATED", colony.shape)
