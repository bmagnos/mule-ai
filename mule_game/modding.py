"""Mods: optional changes to the game that live outside the core, in the
repository's ``mods/`` folder.

With no mods enabled the game is the pure original; every comparison with
the original runs that way. A mod is a package ``mods/<id>/`` with

    mod.toml      its manifest: title, description, version, default
    __init__.py   ``def setup(mod: ModSetup) -> None``, which tells the core
                  what the mod changes through the few hooks below

A mod never patches the core's code. The core asks this module at the few
places a mod may change something:

    add_species(species)         a new playable species (a ``ModSpecies``):
                                 the species screens list it, every screen
                                 draws it with its own graphics
    replace_scene(name, factory) a screen of the game replaced by the mod's
                                 own (see ``REPLACEABLE_SCENES``)
    override_config(file, values)  rule values changed: ``values`` is merged
                                 over the config file ``mule_game/config/<file>.toml``
                                 (same sections and keys)
    adjust(name, fn)             a number the core works out passed through
                                 ``fn`` (see ``ADJUSTABLE``: M.U.L.E. output,
                                 prices, rewards, the wampus's look)
    add_building(building)       a building players may put on their plots
                                 (a ``ModBuilding``: price, picture, where the
                                 computer players build)
    pace(fn)                     run the game faster on screen: ``fn(app,
                                 scene)`` says how many of the game's frames
                                 run for each one shown (see ``ModSetup.pace``
                                 and ``PACE_PHASES``)
    computer_strategy(fn)        computer players that think for themselves:
                                 ``fn(colony, player)`` gives a
                                 ``ComputerStrategy`` (or None) that the
                                 computer players' decisions ask first
    offer_opponents(*options)    kinds of computer opponent (``Opponent``) the
                                 player may give each computer seat on the
                                 opponent screen (scenes/opponents.py); the
                                 choice reaches the strategies through
                                 ``opponent_choice(colony, player)``
    at_round_end(fn)             ``fn(colony)`` after each round's auctions,
                                 before the scores (``round_ended``)
    between_rounds(factory)      a screen of the mod's after each status
                                 summary but the last (``between_rounds_scenes``)
    add_auction(make, scene)     an auction of the mod's after the four goods
                                 auctions of each round (``mod_auctions``)
    add_town_door(door)          a building of the mod's on the town's street
                                 (a ``ModTownDoor``: entered like the others)
    offer_zero_players(speed)    the player menu offers only 0 PLAYERS: every seat
                                 a computer, the game watched (``zero_players``)

A mod may declare settings in its manifest (``[settings.<key>]``: an int, a
choice or an on/off value, see ``Setting``); the player sets them on the mods
screen or with ``--mods id:key=value``, and ``setup`` reads them from
``mod.settings``.

Which mods are on is decided once per App (``App(mods=[...])``, the mods
screen, ``--mods``); ``activate(ids, settings)`` loads them in the order of
``discover()`` and replaces whatever was active before.
"""
from __future__ import annotations

import copy
import importlib
import os
import stat
import sys
import tomllib
from dataclasses import dataclass, field
from typing import Callable, Iterable

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODS_DIR = os.path.join(REPO_ROOT, "mods")
MODS_PACKAGE = "mods"
MANIFEST = "mod.toml"
# The player's last choice on the mods screen (not in git).
SETTINGS_FILE = os.path.join(REPO_ROOT, "mods_enabled.toml")
if getattr(sys, "frozen", False):
    # the installed game (packaging/mule.spec) lives in a read-only folder:
    # the player's choices go to %APPDATA%\MULE instead
    _user_dir = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "MULE")
    os.makedirs(_user_dir, exist_ok=True)
    SETTINGS_FILE = os.path.join(_user_dir, "mods_enabled.toml")

# Screens a mod may replace, and how the core builds them.
REPLACEABLE_SCENES = {
    # factory(app, state: setup.SetupState, player: int) -> Scene
    "species_pick": "the species screen (the original's 3x3 grid)",
}

# Numbers the core passes through the mods' ``adjust`` functions, and what
# each function gets: fn(value, *context) -> the new value.
ADJUSTABLE = {
    "plot_output": "units one M.U.L.E. makes before the random spread: "
                   "fn(units, colony, plot, good, owner_number, estimate); units is an int "
                   "in the game, but may be a float (an expected output) when a computer "
                   "strategy asks, so a function must not assume an int",
    "mule_price": "what a player pays for a M.U.L.E. at the corral (and gets back "
                  "returning one): fn(price, colony, player)",
    "pub_winnings": "money won gambling at the pub: fn(win, colony, player)",
    "wampus_reward": "money for catching the wampus: fn(reward, colony, player)",
    "computers_hunt_wampus": "may computer players whose strategy hunts (ComputerStrategy.hunts_wampus) "
                             "hunt the wampus at all: fn(False, colony) -> bool (world/wampus.py)",
    "personal_event_money": "$ of a good or bad personal event: fn(amount, colony, player, event, bad)",
    "wampus_spot": "where the wampus hides each time it moves: fn(spot, colony)",
    "wampus_graphic": "how the wampus is drawn: fn((name, frame), colony)",
    "wampus_shows": "may the wampus be seen (and caught) when it blinks into sight: "
                    "fn(shows, colony, player, catches_this_turn)",
    "wampus_visible_time": "wampus steps (12 frames) it stays in sight each time it blinks in "
                           "(the original: 1-4): fn(steps, colony)",
    "wampus_hidden_time": "wampus steps (12 frames) it stays out of sight before it may blink in "
                          "again (the original: 4-7 between blinks, 0-63 at the start of a turn and "
                          "after a catch): fn(steps, colony)",
    "wampus_catch_area": "where the player touches the wampus, (left, right, top, bottom) from its "
                         "position (the original: (-4, 8, 0, 5)); it does not blink in there either: "
                         "fn(area, colony)",
    "wampus_hiding_place": "where the wampus hides after the game picked a spot (and after "
                           "wampus_spot), knowing the player: fn(spot, colony, player_xy or None)",
    "wampus_dodge": "each wampus step: a spot (events.WampusSpot) it slips away to as the player "
                    "comes near, or None (the original): fn(None, colony, wampus_xy, player_xy, seen)",
    "trade_pace": "how many times faster an auction runs (the original: 1): units change "
                  "hands, the traders walk and the clock ticks faster: fn(1, colony, good) "
                  "(the land auction asks with good 0)",
    "crystite_price": "the store's crystite price for the round's auction (the original: "
                      "50 + random 0..99): fn(price, colony)",
    "crystite_forecast": "the crystite price the computer players expect (the original: "
                         "100 + 4 x round): fn(price, colony)",
    "plot_production": "units a M.U.L.E. makes after the random spread, before the "
                       "most-units limit: fn(units, colony, plot)",
    "max_output": "the most units the M.U.L.E. on a plot makes in a round: fn(units, colony, plot)",
    "land_score": "a player's land on the status screen: fn(land, colony, player)",
    "goods_score": "a player's goods on the status screen: fn(goods, colony, player)",
    "debt_score": "a player's debts, taken off their total on the status screen (the original: 0): "
                  "fn(0, colony, player)",
    "status_message": "the message scrolled under the status screen (the original's: shortages, "
                      "the colony's rating...): fn(message, colony)",
    "turn_clock": "frames the development turn's clock counts this frame (the original: 1; "
                  "the town's and the map's clocks, not a computer's own time costs): "
                  "fn(1, colony, player, scene); may be a float (the rest is carried over)",
    "credit": "how far below $0 a player's money may go to pay for something - at the store, the "
              "corral, a building, a goods or land auction (the original: 0): fn(0, colony, player)",
}

FIRST_MOD_SPECIES = 8          # the original's species are 0-7

# A pace (``ModSetup.pace``): run every frame until the pace changes, shown as one.
INSTANT = float("inf")

# Where the game is, as a scene's ``pace_phase`` says (``Scene.pace_phase``;
# None everywhere else): what a mod's ``pace`` function goes by.
PACE_PHASES = {
    "land_grant": "the land grant (scenes/land_grant.py)",
    "auction": "a goods or land auction, and the land auction's map (scenes/auction.py)",
    "auction_status": "a goods auction's status board until its lines are all shown (the "
                      "amounts, usage, spoilage, production)",
    "auction_hold": "a goods auction's status board once complete: SHORTAGE / SURPLUS, the "
                    "store's units",
    "auction_idle": "an auction while its clock runs fast: the original's 4x when nobody moves",
    "intro": "a human's development turn before it starts: their personal event scrolls",
    "walk": "a human walks: on the map or the town's street (not in a shop, the corral, "
            "a pop-up, a message, the pub)",
    "computer_turn": "a computer player's development turn",
    "event": "the production screen: the round's event, the map built before it",
    "reveal": "the production marks appearing one by one (scenes/production.py)",
    "results": "the production screen once the marks are all up",
    "parade": "a status summary until the scores are up: the colonists walk in",
}


# ---------------------------------------------------------------- computer opponents
# The opponent screen (scenes/opponents.py) lets the player choose, for each
# computer seat (by colour), what plays it: ORIGINAL (the original computer),
# or one of the kinds the active mods offer (``ModSetup.offer_opponents``:
# the cunning computer, each personality, RANDOM). The choice is kept in the
# colony (``colony.mod_state[OPPONENTS_STATE]``, {colour name: opponent id})
# and the mods' strategy functions ask ``opponent_choice(colony, player)``:
#
# * a seat with a choice is played by the mod that offered that id (every
#   other mod gives it no strategy; ORIGINAL: no mod does);
# * a seat without one (no opponent screen: headless runs, the simulations,
#   tests) is played as each mod's own settings say, the first mod in load
#   order that gives a strategy winning.
ORIGINAL_OPPONENT = "original"
RANDOM_OPPONENT = "random"
OPPONENTS_STATE = "opponents"


@dataclass
class Opponent:
    """A kind of computer opponent a mod offers (``ModSetup.offer_opponents``)."""
    id: str                          # what ``opponent_choice`` gives (unique among the mods)
    name: str                        # shown on the opponent screen (upper case there)
    description: str = ""            # one or two short lines
    stars: int = 0                   # strength 1-5 from measured win rates (0: not rated)
    species: str | None = None       # the species it plays as ("flapper"; None: Mechtron;
                                     # "?" for a choice made later, e.g. RANDOM)
    note: str = ""                   # shown instead of the stars (e.g. "PLAYS TO SINK THE COLONY")
    order: int = 100                 # place on the screen's list, lower first (ORIGINAL is 0)
    mod: str = ""                    # the mod that offers it (set by ``offer_opponents``)


def player_colour(player) -> str:
    """A player's colour as the mods' settings and the opponent screen name
    it: "blue", "green", "magenta", "red"."""
    color = player.color
    return getattr(color, "name", str(color)).lower()


# ---------------------------------------------------------------- settings
@dataclass(frozen=True)
class Setting:
    """One setting a mod declares in its manifest, e.g.

        [settings.reward]
        type = "int"            # "int", "choice", "bool" or "map"
        label = "REWARD"        # on the mods screen (short: 14 characters show)
        help = "MONEY FOR ..."      # optional: one line under the settings
        default = 1000
        min = 100               # int: the range and the step Left/Right move by
        max = 5000
        step = 100
        format = "${}"          # optional: how the value is shown
        # choice: choices = [250, 500, "none"] (numbers or words)
        # map: one of the preset maps (world/maps.py ``presets``: every map
        #      file found; the mods screen shows a preview), default = "large"
        hidden = true           # optional: not on the mods screen (tools,
                                #   tests and the command line still set it)
        detail = "opponents"    # optional (a choice of opponent ids): A on it
                                #   shows each opponent, from the mod's
                                #   ``catalogue()`` (scenes/mods_screen.py)
    """
    key: str
    type: str
    default: object
    label: str = ""
    min: int = 0
    max: int = 0
    step: int = 1
    choices: tuple = ()
    format: str = "{}"          # how a number is shown ("${}", "1 IN {}")
    help: str = ""
    hidden: bool = False        # not shown on the mods screen
    detail: str = ""            # "opponents": a page describing each choice

    @classmethod
    def from_manifest(cls, key: str, m: dict) -> "Setting":
        kind = str(m.get("type", "int"))
        if kind not in ("int", "choice", "bool", "map"):
            raise ValueError(f"setting {key!r}: unknown type {kind!r} (int, choice, bool or map)")
        choices = tuple(m.get("choices", ()))
        if kind == "choice" and not choices:
            raise ValueError(f"setting {key!r}: a choice needs choices")
        setting = cls(key=key, type=kind, default=m.get("default"), label=str(m.get("label", key)),
                      min=int(m.get("min", 0)), max=int(m.get("max", 0)), step=max(1, int(m.get("step", 1))),
                      choices=choices, format=str(m.get("format", "{}")), help=str(m.get("help", "")),
                      hidden=bool(m.get("hidden", False)), detail=str(m.get("detail", "")))
        if not setting.allows(setting.default):
            raise ValueError(f"setting {key!r}: the default {setting.default!r} is not allowed")
        return setting

    @property
    def options(self) -> tuple:
        """A choice's choices; a map setting's: the preset maps' ids, found
        anew each time (a map file dropped in is offered at once)."""
        if self.type == "map":
            from .world import maps
            return tuple(maps.presets())
        return self.choices

    def allows(self, value) -> bool:
        if self.type == "bool":
            return isinstance(value, bool)
        if self.type == "int":
            return (isinstance(value, int) and not isinstance(value, bool)
                    and self.min <= value <= self.max)
        return value in self.options

    def parse(self, text: str):
        """A value from text (the command line); ValueError if not allowed."""
        text = text.strip()
        if self.type == "bool":
            value = {"on": True, "true": True, "yes": True, "1": True,
                     "off": False, "false": False, "no": False, "0": False}.get(text.lower())
        elif self.type == "int":
            try:
                value = int(text)
            except ValueError:
                value = None
        else:
            value = next((c for c in self.options if str(c).lower() == text.lower()), None)
        if value is None or not self.allows(value):
            raise ValueError(f"{text!r} is not a value of {self.key} ({self.describe_range()})")
        return value

    def describe_range(self) -> str:
        if self.type == "bool":
            return "on or off"
        if self.type == "int":
            return f"{self.min}-{self.max}"
        return ", ".join(str(c) for c in self.options)

    def moved(self, value, direction: int):
        """The value one step left (-1) or right (+1): ints stop at their
        ends, choices and on/off go round."""
        if self.type == "bool":
            return not value
        if self.type == "int":
            return min(self.max, max(self.min, value + direction * self.step))
        options = self.options
        i = options.index(value) if value in options else 0
        return options[(i + direction) % len(options)]

    def show(self, value) -> str:
        """The value as the mods screen shows it."""
        if self.type == "bool":
            return "ON" if value else "OFF"
        if self.type == "map":
            from .world import maps
            found = maps.presets().get(value)
            return found.short_name if found is not None else str(value).upper()
        if isinstance(value, int):
            return self.format.format(value).upper()
        return str(value).upper()


# ---------------------------------------------------------------- mods on disk
@dataclass(frozen=True)
class ModInfo:
    """A mod found in ``mods/``: its manifest."""
    id: str                     # the folder name, e.g. "ness"
    title: str                  # shown on the mods screen
    description: str            # one line
    version: str = "1"
    default: bool = False       # on when the player has not chosen yet
    folder: str = ""
    settings: tuple[Setting, ...] = ()
    # Not on the mods screen (still turned on by tools, tests, the command
    # line); ``replaced_by``: the mod the screen turns on instead when a
    # remembered choice has this one on (its features moved there).
    hidden: bool = False
    replaced_by: str = ""

    @property
    def package(self) -> str:
        return f"{MODS_PACKAGE}.{self.id}"

    def setting(self, key: str) -> Setting:
        for setting in self.settings:
            if setting.key == key:
                return setting
        raise KeyError(f"mod {self.id!r} has no setting {key!r} "
                       f"(settings: {', '.join(s.key for s in self.settings) or 'none'})")

    def defaults(self) -> dict:
        return {s.key: s.default for s in self.settings}

    def settings_with(self, values: dict | None) -> dict:
        """Every setting: ``values`` where they are allowed, else the default."""
        values = values or {}
        return {s.key: values[s.key] if s.key in values and s.allows(values[s.key]) else s.default
                for s in self.settings}


def discover(mods_dir: str = MODS_DIR) -> list[ModInfo]:
    """Every mod in ``mods_dir`` (folders with a mod.toml), by id."""
    found = []
    if not os.path.isdir(mods_dir):
        return found
    for name in sorted(os.listdir(mods_dir)):
        manifest = os.path.join(mods_dir, name, MANIFEST)
        try:
            st = os.stat(manifest)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        stamp = (st.st_mtime_ns, st.st_size)
        known = _manifests.get(manifest)
        if known is not None and known[0] == stamp:
            found.append(known[1])
            continue
        with open(manifest, "rb") as f:
            m = tomllib.load(f)
        settings = tuple(Setting.from_manifest(key, value)
                         for key, value in m.get("settings", {}).items())
        info = ModInfo(id=name, title=str(m.get("title", name)),
                       description=str(m.get("description", "")),
                       version=str(m.get("version", "1")),
                       default=bool(m.get("default", False)),
                       folder=os.path.join(mods_dir, name),
                       settings=settings, hidden=bool(m.get("hidden", False)),
                       replaced_by=str(m.get("replaced_by", "")))
        _manifests[manifest] = (stamp, info)
        found.append(info)
    return found


# manifest path -> ((modified time, size), its ModInfo): discover() reads a
# manifest again only when it changed (a simulation activates the mods every game)
_manifests: dict = {}


# ---------------------------------------------------------------- new species
class ModSpecies:
    """A playable species added by a mod. Subclass it, set ``name`` and
    ``description`` and give the graphics; ``add_species`` gives it its
    number (8, 9, ...: after the original's eight). It plays like the
    ordinary species (starting money as the rules give everybody).

    It stands in for a ``world.model.Species`` wherever a player's species
    is kept: ``name``, ``int(species)``. Graphics are (name, frame) as
    ``Screen.metasprite`` draws them: a NES metasprite or a full-colour
    image set (``engine.screen.register_image_set``)."""

    name = "?"                              # as shown, e.g. "NESS"
    description: tuple[str, ...] = ("",) * 5   # 5 lines under the name on the species screen
    speech: str | None = None               # recording of its name (None: nothing is said)
    number = -1

    def __int__(self) -> int:
        return self.number

    __index__ = __int__

    @property
    def value(self) -> int:
        return self.number

    def __repr__(self) -> str:
        return f"<ModSpecies {self.name} ({self.number})>"

    # graphics; directions: 0 down, 1 left, 2 up, 3 right
    def pose(self, direction: int, step: int) -> tuple[str, int, bool]:
        """(name, frame, mirrored) on the species screens, walking pose 0-7."""
        raise NotImplementedError

    def street_graphic(self, direction: int, moving: bool, frame_count: int) -> tuple[str, int, bool]:
        """(name, frame, flipped) in town, at auctions and on the status screen."""
        raise NotImplementedError

    def map_standing(self, sideways: bool) -> tuple[str, int]:
        """Standing on the planet map (flipped by the caller when facing right)."""
        raise NotImplementedError

    def map_walking(self, sideways: bool, step: int) -> tuple[str, int]:
        """Walking on the map, pose 0-3."""
        raise NotImplementedError


# ---------------------------------------------------------------- buildings
class ModBuilding:
    """A building a mod lets players put on their plots (``add_building``).
    Subclass it. A human builds it by pressing Start on their own plot on
    the map during their development turn; computer players build where
    ``computer_choice`` says. The plot keeps its id in ``Plot.building``;
    what it does is up to the mod (``adjust`` hooks, e.g. plot_production).
    ``image`` (a full-colour image set, ``engine.screen.register_image_set``)
    is drawn over the plot on every map, frame 0, its bottom-left corner
    ``offset`` pixels from the plot's bottom-left."""

    id = "?"                                # kept in Plot.building
    name = "?"                              # in messages, e.g. "FACTORY"
    image: str | None = None
    offset: tuple[int, int] = (2, -2)

    def price(self, colony, player) -> int:
        raise NotImplementedError

    def refusal(self, colony, player, plot) -> str | None:
        """Why ``player`` may not build on ``plot`` now (a short message for
        the map's top line), or None."""
        return None

    def computer_choice(self, colony, player):
        """The plot a computer player builds on now, or None."""
        return None


class ModTownDoor:
    """A building of a mod's in the town (``add_town_door``). Subclass it.
    It stands in the row of shops after the one named ``after`` ("corral",
    "pub", "land office", "assay office"; the end if unknown): the street
    gets a building longer and the buildings after it move one along (every
    scroll range 64 pixels longer). Its facade is a copy of its left
    neighbour's, with ``sign`` (one or two lines of up to 9 letters, in the
    original signs' small lettering: ``town.SIGN_FONT``) on the sign.
    The player walks up into its door like any other; ``visit(town, door)``
    is then a generator run by the street's script (one ``yield`` a frame),
    with the town scene's helpers (``open_door(door)``, ``popup_screen``,
    ``wait``, ``read_buttons``, ``draw_street``, ``close_door(door)``...);
    it must leave the street drawn again unless it ends the turn. A player
    leading a M.U.L.E. gets "NO MULES ALLOWED" unless ``allows_mule``."""

    id = "?"
    name = "?"
    after = "pub"
    sign: tuple = ("?", "")
    allows_mule = False

    def visit(self, town, door: int):
        return iter(())


class ComputerStrategy:
    """How a mod's computer player decides (``ModSetup.computer_strategy``).
    Subclass it and override what it decides differently; every method
    returning None leaves that decision to the original computer player
    (and the original draws its random numbers as always). Where the core
    asks:

    * ``land_grant_plot(colony, player, from_plot)`` - ``ai.land_grant_targets``
      (``from_plot`` the first plot) and ``ai.pick_best_plot``: the free plot
      it wants at or after ``from_plot`` in plot-number order.
    * ``mule_move(colony, player, done)`` - ``ai.best_mule_move``: ``(plot,
      good)`` to install or re-outfit next (it pays a M.U.L.E. if the plot has
      none, then the outfit), or ``PASS`` for nothing more this turn.
    * ``land_auction_limit(auction, p, spendable)`` - ``LandAuction._set_spendable``:
      the most it may bid (``spendable`` is the original's).
    * ``land_auction_move(auction, p)`` - ``LandAuction._land_computer_moves``:
      its move this step (``UP`` / ``DOWN`` / ``STILL`` of world/auction.py).
    * ``plan_goods(auction, p)`` - ``GoodsAuction._declare`` after the
      original's plan: may set ``auction.role[p]`` (1 sell, 0 buy) and
      ``auction.wants[p]``.
    * ``goods_move(auction, p)`` - ``GoodsAuction._computer_moves`` (also
      while units change hands): its move this step.
    * ``assay_plot(colony, player)`` - ``ai.next_development_action`` after
      the installs (Tournament): the plot to have sampled at the assay office
      next (with time for it left), or ``PASS`` for no more samples.
    * ``species(colony, player)`` - ``planet.new_game``, before the starting
      money is set: the species this computer plays as (a
      ``world.model.Species``), or None for the one the game gave it (the
      original's computers are always Mechtrons). A species only changes the
      starting money (``planet.starting_money``) and the Flapper's luck
      (``events._allowed``).

    The options a human has that the original's computers never take (all
    off unless the strategy asks for them; docs/ai_actions.md lists every
    option a player has and where a strategy chooses it):

    * ``declare_role(auction, p, left)`` - ``GoodsAuction._declare``, every
      frame of the declaring clock (after the original's plan and
      ``plan_goods``), as a human's stick is read: 1 to declare as a seller,
      0 as a buyer, None to stay as it is. ``left``: the calls still to come
      after this one (the last call has 0). Not called unless the strategy's
      class overrides it.
    * ``human_critical_level`` - True: a seller of this strategy that comes
      down to its need ("SELLER AT CRITICAL LEVEL!") is sent back up to the
      sellers' start, not out of the auction, on Standard and Tournament - as
      a human is - and may go down and sell again below its need (Beginner:
      out, as everybody). The original's computers are always out.
    * ``mule_move`` may also answer ``(MOVE, from_plot, to_plot, good)``: lead
      the M.U.L.E. of ``from_plot`` to ``to_plot`` (both its own), outfitted
      anew for ``good`` on the way (None: as it is; the outfit is paid), and
      install it there - swapped with the one there, if any, which goes on
      ``from_plot`` - or ``(SELL, plot)``: take the M.U.L.E. of ``plot`` back
      to the corral, for the M.U.L.E. price (the outfit is lost).
    * ``assay_every_level`` - True: ``assay_plot`` is asked on every level
      (the assay office is open to humans on every level), not only on
      Tournament; with None it takes no samples off Tournament.
    * ``land_sale_plot(colony, player)`` - ``ai.next_development_action``
      after the M.U.L.E. moves (and before the samples): a plot of its own to
      put up for sale at the land office (auctioned with it as the selling
      player before the colony's plots, as a human's), or None / PASS for
      none (more this turn). Asked only if the class overrides it. In that
      auction ``land_auction_move`` moves it as the seller: UP raises the
      price scale $16 (sending the bidders back), DOWN lowers it $16; None
      stands still.
    * ``button_press(auction, p) -> bool`` - True presses A/B, as a human's
      button (``auction.ready[p] = 0``), asked with its moves: in a
      Tournament goods auction a buyer and a seller who press within 10
      frames of each other start a private deal ("COLLUSION": the others and
      the store frozen, a $32 clock; ``goods_move`` keeps moving the
      colluders); in its own land sale the seller's press starts a private
      sale to the first bidder who can pay, and pressing again passes the
      offer on. Asked only if the class overrides it (Tournament goods
      auctions; land auctions where it sells). The simulations play such a
      goods auction with the core's auction (``sim.game.run_goods_auction``).
    * ``hunts_wampus`` - True, with its own ``hunt_wampus(colony, player,
      view) -> Plot | None``: hunts the mountain wampus (world/wampus.py)
      when its turn's errands are done, before the pub - asked every wampus
      step (12 frames) for the mountain plot to wait at (``view.mountains``;
      going there costs its walking time), None to stop. ``view``: where the
      wampus is in sight now and was last seen, where it waits, the time
      left, the catches and the reward. Only if the colony's switch is on
      too (``play_game(computers_hunt_wampus=True)``, or the Opponents mod's
      WAMPUS HUNT): off by default; the original's computers never hunt.
    * ``human_broke_rule`` - True: a buyer of this strategy that cannot pay
      the next unit ("BUYER'S STRAPPED FOR CASH!") is sent back down to its
      start and may bid again as far as its money goes, as a human - not
      marked broke (wants 0, walking down for the rest of the auction).
    """
    PASS = "pass"
    MOVE = "move"
    SELL = "sell"
    human_critical_level = False
    human_broke_rule = False
    hunts_wampus = False
    assay_every_level = False

    def declare_role(self, auction, p: int, left: int):
        return None

    def land_sale_plot(self, colony, player):
        return None

    def button_press(self, auction, p: int) -> bool:
        return False

    def hunt_wampus(self, colony, player, view):
        return None

    def assay_plot(self, colony, player):
        return None

    def species(self, colony, player):
        return None

    def land_grant_plot(self, colony, player, from_plot):
        return None

    def mule_move(self, colony, player, done):
        return None

    def land_auction_limit(self, auction, p: int, spendable: int):
        return None

    def land_auction_move(self, auction, p: int):
        return None

    def plan_goods(self, auction, p: int) -> None:
        return None

    def goods_move(self, auction, p: int):
        return None


# ---------------------------------------------------------------- what is active
@dataclass
class ActiveMods:
    mods: list[ModInfo] = field(default_factory=list)
    species: list[ModSpecies] = field(default_factory=list)
    buildings: list[ModBuilding] = field(default_factory=list)
    scenes: dict[str, Callable] = field(default_factory=dict)
    config: dict[str, dict] = field(default_factory=dict)
    adjusters: dict[str, list[Callable]] = field(default_factory=dict)
    paces: list[Callable] = field(default_factory=list)          # fn(app, scene), pace
    strategies: list[Callable] = field(default_factory=list)
    opponents: list[Opponent] = field(default_factory=list)
    opponent_defaults: list[Callable] = field(default_factory=list)
    seats: list[int] = field(default_factory=list)                # players a game seats, last wins
    maps: list = field(default_factory=list)                      # PlanetMaps used / offered, last wins
    round_end: list[Callable] = field(default_factory=list)       # fn(colony), at_round_end
    between: list[Callable] = field(default_factory=list)         # factory(app, then), between_rounds
    auctions: list = field(default_factory=list)                  # (make, scene), add_auction
    town_doors: list = field(default_factory=list)                # ModTownDoor, add_town_door
    watch: list = field(default_factory=list)                     # WatchMode, offer_zero_players (last wins)
    settings: dict[str, dict] = field(default_factory=dict)      # by mod id
    wanted: list[str] = field(default_factory=list)              # the ids being turned on
    merged: dict = field(default_factory=dict)   # (file, id(data)) -> (data, data with the changes)
    config_version: int = 0                      # counts override_config calls (config.load's cache)


_active = ActiveMods()


WATCH_SPEEDS = (1, 2, 4, 8)      # frames run per frame shown in a watched game


@dataclass(frozen=True)
class WatchMode:
    """How a game with no human players is watched (``offer_zero_players``)."""
    speed: int = 1               # the first speed (WATCH_SPEEDS)


class ModSetup:
    """What a mod's ``setup()`` gets: the hooks to register its changes."""

    def __init__(self, info: ModInfo, active: ActiveMods, settings: dict | None = None):
        self.info = info
        self._active = active
        # the player's settings (every one the manifest declares)
        self.settings: dict = info.settings_with(settings)

    def path(self, *parts: str) -> str:
        """A file in the mod's folder (e.g. its graphics)."""
        return os.path.join(self.info.folder, *parts)

    def is_on(self, mod_id: str) -> bool:
        """Whether the mod ``mod_id`` is turned on with this one (set up
        before or after it)."""
        return mod_id in self._active.wanted

    def add_building(self, building: ModBuilding) -> ModBuilding:
        """A building players may put on their plots (see ``ModBuilding``)."""
        self._active.buildings.append(building)
        return building

    def add_species(self, species: ModSpecies) -> ModSpecies:
        species.number = FIRST_MOD_SPECIES + len(self._active.species)
        self._active.species.append(species)
        return species

    def replace_scene(self, name: str, factory: Callable) -> None:
        if name not in REPLACEABLE_SCENES:
            raise ValueError(f"{name!r} is not a replaceable scene ({', '.join(REPLACEABLE_SCENES)})")
        self._active.scenes[name] = factory

    def override_config(self, file: str, values: dict) -> None:
        """Change rule values: ``values`` is {section: {key: value}} as in
        mule_game/config/<file>.toml. Later mods win."""
        _merge(self._active.config.setdefault(file, {}), values)
        self._active.merged.clear()
        self._active.config_version += 1

    def adjust(self, name: str, fn: Callable) -> None:
        """Pass a number the core works out through ``fn`` (names and
        arguments in ``ADJUSTABLE``). Several mods' functions run in load
        order, each getting the value the last one returned."""
        if name not in ADJUSTABLE:
            raise ValueError(f"{name!r} is not adjustable ({', '.join(ADJUSTABLE)})")
        self._active.adjusters.setdefault(name, []).append(fn)

    def pace(self, fn: Callable) -> None:
        """Run the game faster on screen: ``fn(app, scene)`` gives how many of
        the game's frames run for each frame shown (1: the original's pace; a
        float is carried over from frame to frame; ``INSTANT``: every frame
        until the answer changes, shown as one - with a window, as many as fit
        in a frame's time). The scene's ``pace_phase`` says where the game is
        (``PACE_PHASES``). The frames are the game's own, run whole: the game
        goes exactly as it would at 1x with the buttons held the same way (the
        frames after the first of an ``INSTANT`` stretch with none). Several
        mods' paces multiply."""
        self._active.paces.append(fn)

    def computer_strategy(self, fn: Callable) -> None:
        """Computer players with a mind of their own: ``fn(colony, player)``
        returns a ``ComputerStrategy`` for that computer player (or None:
        the original decides). See ``ComputerStrategy`` for where the core
        asks it."""
        self._active.strategies.append(fn)

    def offer_opponents(self, *options: Opponent, default: Callable | None = None) -> None:
        """Kinds of computer opponent the player may choose for each computer
        seat on the opponent screen (scenes/opponents.py). The mod's strategy
        function should play a seat whose ``opponent_choice`` is one of these
        ids, and give no strategy to a seat with any other choice.
        ``default(colour)``: the id the mod's settings give that seat (None:
        the mod's settings leave it to the others), the screen's starting
        value (``default_opponent``)."""
        for option in options:
            option.mod = self.info.id
            self._active.opponents.append(option)
        if default is not None:
            self._active.opponent_defaults.append(default)

    def at_round_end(self, fn: Callable) -> None:
        """``fn(colony)`` once each round, after the goods auctions and the
        store's M.U.L.E. building, just before the scores (the game:
        scenes/rounds.py; the simulations: sim/game.py). World only: no
        screen, and it must not draw from ``colony.rng``."""
        self._active.round_end.append(fn)

    def between_rounds(self, factory: Callable) -> None:
        """A screen of the mod's between rounds: ``factory(app, then)`` gives
        a Scene (or None: nothing this time) shown after each status summary
        but the last one (and not when the colony failed), before the next
        round's land grant; the scene calls ``then()`` when it is done."""
        self._active.between.append(factory)

    def add_auction(self, make: Callable, scene: Callable) -> None:
        """An auction of the mod's after the four goods auctions of every
        round (before the store builds M.U.L.E.s and the round's end):
        ``make(colony)`` gives the world's auction (a ``world.auction.GoodsAuction``
        subclass; None: none this round), made when its turn comes;
        ``scene(app, auction, on_done)`` the Scene that shows it in the game
        (the simulations run the auction alone, ``sim.game``)."""
        self._active.auctions.append((make, scene))

    def add_town_door(self, door: "ModTownDoor") -> "ModTownDoor":
        """A building on the town's street (see ``ModTownDoor``)."""
        self._active.town_doors.append(door)
        return door

    def offer_zero_players(self, speed: int = 1) -> None:
        """The player menu offers only 0 PLAYERS: every seat is a computer and
        the game plays itself, to be watched (``zero_players``). In such a game
        the watcher may change the speed (``App.watch_speed``: 1, 2, 4 or 8
        frames run per frame shown; ``speed`` the first) and pause on any
        screen; the status summaries wait, once the scores are up, for the
        watcher's A or B (controller 1). The last mod to say wins."""
        if speed not in WATCH_SPEEDS:
            raise ValueError(f"speed must be one of {WATCH_SPEEDS}, not {speed}")
        self._active.watch.append(WatchMode(speed))

    def seat_players(self, players: int) -> None:
        """A bigger colony: ``players`` seats (4-8; the humans first, the rest
        computers). Asked when a game is set up (``colony_players``); the last
        mod to say wins."""
        from .world.model import MAX_PLAYERS, ORIGINAL_PLAYERS
        if not ORIGINAL_PLAYERS <= players <= MAX_PLAYERS:
            raise ValueError(f"players must be {ORIGINAL_PLAYERS}-{MAX_PLAYERS}, not {players}")
        self._active.seats.append(players)

    def use_map(self, planet_map) -> None:
        """New games are played on ``planet_map`` (a ``world.maps.PlanetMap``:
        the original's generator on another size, ``maps.nes_planet(columns,
        rows)``; a hand-made map, ``maps.load_map(mod.path("x.toml"))``; or a
        subclass of its own). Asked when a game is set up (``planet_map``);
        the last mod to say wins."""
        from .world.maps import PlanetMap
        if not isinstance(planet_map, PlanetMap):
            raise TypeError("use_map wants a world.maps.PlanetMap")
        self._active.maps.append(planet_map)

    def colony_size(self, players: int, columns: int, rows: int) -> None:
        """``seat_players(players)`` and ``use_map`` of the original's generator
        on a ``columns`` x ``rows`` map (odd sizes, at least 9 x 5)."""
        from .world import maps
        if columns < 9 or rows < 5:
            raise ValueError(f"a map must be at least 9 x 5, not {columns} x {rows}")
        self.seat_players(players)
        self.use_map(maps.nes_planet(columns, rows))


def activate(ids: Iterable[str], settings: dict[str, dict] | None = None,
             mods_dir: str = MODS_DIR) -> list[str]:
    """Turn on exactly the mods ``ids`` (all others off), with ``settings``
    ({mod id: {key: value}}; what is not given keeps its default); returns
    their ids in load order. Raises KeyError for an unknown id or setting."""
    global _active
    settings = settings or {}
    wanted = list(dict.fromkeys(ids))
    known = {m.id: m for m in discover(mods_dir)}
    unknown = [i for i in wanted if i not in known]
    if unknown:
        raise KeyError(f"unknown mod(s): {', '.join(unknown)} (found: {', '.join(known) or 'none'})")
    for mod_id, values in settings.items():
        if mod_id in known:
            for key in values:
                known[mod_id].setting(key)    # (KeyError for a setting it does not have)
    active = ActiveMods(wanted=wanted)
    for info in known.values():               # discovery order: the same every time
        if info.id in wanted:
            mod = ModSetup(info, active, settings.get(info.id))
            active.settings[info.id] = mod.settings
            _import(info, mods_dir).setup(mod)
            active.mods.append(info)
    _active = active
    return [m.id for m in active.mods]


def deactivate() -> None:
    """No mods: the original game."""
    global _active
    _active = ActiveMods()


def _import(info: ModInfo, mods_dir: str):
    parent = os.path.dirname(mods_dir)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    return importlib.import_module(info.package)


# ---------------------------------------------------------------- what the core asks
def enabled() -> list[str]:
    """Ids of the mods on now."""
    return [m.id for m in _active.mods]


def is_enabled(mod_id: str) -> bool:
    return mod_id in enabled()


def settings(mod_id: str) -> dict:
    """The settings an active mod was turned on with ({} if it is off)."""
    return dict(_active.settings.get(mod_id, {}))


def adjusted(name: str, value, *context):
    """``value`` passed through the active mods' functions for ``name`` (see
    ``ADJUSTABLE``); with none, ``value`` itself."""
    for fn in _active.adjusters.get(name, ()):
        value = fn(value, *context)
    return value


def frame_pace(app, scene) -> float:
    """Frames of the game run for each one shown now (``ModSetup.pace``):
    1 with no mods; ``INSTANT`` for all of them until it changes."""
    pace = 1
    for fn in _active.paces:
        pace *= fn(app, scene)
    return pace


def round_ended(colony) -> None:
    """The round's auctions are over (``ModSetup.at_round_end``); nothing
    with no mods."""
    for fn in _active.round_end:
        fn(colony)


def between_rounds_scenes(app, then: Callable):
    """The mods' screens after a status summary (``ModSetup.between_rounds``),
    in load order, each made when the one before is done (a generator for
    the round flow; nothing with no mods). Each calls ``then`` when done."""
    for factory in list(_active.between):
        scene = factory(app, then)
        if scene is not None:
            yield scene


def mod_auctions(colony):
    """The mods' auctions of this round (``ModSetup.add_auction``), each
    made when the one before is over: a generator of (auction, scene
    factory); nothing with no mods."""
    for make, scene in list(_active.auctions):
        auction = make(colony)
        if auction is not None:
            yield auction, scene


def mod_auction_scenes(app, then: Callable):
    """The mods' auctions of this round as scenes (the round flow; nothing
    with no mods). Each calls ``then`` when done."""
    for auction, scene in mod_auctions(app.colony):
        yield scene(app, auction, then)


def town_doors() -> tuple:
    """The mods' doors on the town's street (none in the original)."""
    return tuple(_active.town_doors)


def computer_strategy(colony, player) -> "ComputerStrategy | None":
    """The strategy a mod gives this computer player (``ModSetup.computer_strategy``;
    the first mod that gives one), or None: the original's decisions. Always
    None for humans and with no mods."""
    if not _active.strategies or player is None or not player.is_computer:
        return None
    for fn in _active.strategies:
        strategy = fn(colony, player)
        if strategy is not None:
            return strategy
    return None


def overrides(strategy, name: str) -> bool:
    """Whether a computer's strategy has its own ``name`` (its class overrides
    that method of ``ComputerStrategy``): the hooks of the options the
    original's computers never take are asked only then."""
    if strategy is None:
        return False
    fn = getattr(type(strategy), name, None)
    return fn is not None and fn is not getattr(ComputerStrategy, name)


def declares_itself(strategy) -> bool:
    """Whether a computer's strategy decides its role on the declaring clock
    (``ComputerStrategy.declare_role``)."""
    return overrides(strategy, "declare_role")


def strategy_flag(strategy, name: str) -> bool:
    """A ``ComputerStrategy`` opt-in (``human_critical_level``,
    ``assay_every_level``): only a True set on the strategy or its class."""
    return strategy is not None and getattr(strategy, name, False) is True \
        and getattr(type(strategy), name, None) is not None


def human_options(strategy) -> list[str]:
    """The auction options of the human player a strategy takes (the
    approximate simulation, sim/approx, models none of them)."""
    out = [name for name in ("declare_role", "button_press") if overrides(strategy, name)]
    out += [name for name in ("human_critical_level", "human_broke_rule") if strategy_flag(strategy, name)]
    return out


def computer_species(colony, player):
    """The species a mod's strategy picks for this computer player
    (``ComputerStrategy.species``), or None: the one the game gave it. Always
    None for humans and with no mods."""
    strategy = computer_strategy(colony, player)
    return None if strategy is None else strategy.species(colony, player)


def zero_players() -> "WatchMode | None":
    """How a game with no humans is watched, if a mod offers 0 PLAYERS on
    the player menu (``ModSetup.offer_zero_players``); None with no mods."""
    return _active.watch[-1] if _active.watch else None


def colony_players() -> int:
    """How many players a new game seats (``ModSetup.seat_players``): the
    original's 4 with no mods."""
    from .world.model import ORIGINAL_PLAYERS
    return _active.seats[-1] if _active.seats else ORIGINAL_PLAYERS


def planet_map():
    """The map a new game is played on (``ModSetup.use_map``): the original's
    (``world.maps.ORIGINAL``) with no mods."""
    from .world.maps import ORIGINAL
    return _active.maps[-1] if _active.maps else ORIGINAL


def map_shape():
    """The geometry of ``planet_map()`` (``world.model.ORIGINAL_MAP`` with no mods)."""
    return planet_map().shape


def catalogue(info: ModInfo, mods_dir: str = MODS_DIR) -> list[Opponent]:
    """The opponents a mod describes (its package's ``catalogue()``, whether
    the mod is on or not), for the mods screen's opponent page (a setting
    with ``detail = "opponents"``); [] if it has none."""
    module = _import(info, mods_dir)
    fn = getattr(module, "catalogue", None)
    return list(fn()) if fn is not None else []


def opponent_options() -> tuple[Opponent, ...]:
    """The kinds of computer opponent the active mods offer (none with no
    mods: no opponent screen), in screen order."""
    return tuple(sorted(_active.opponents, key=lambda o: o.order))


def default_opponent(colour: str) -> str:
    """The opponent the active mods' settings give the computer seat of this
    colour: the first mod (in load order) whose settings play it, else
    ORIGINAL - as the strategies decide when no choice is made."""
    for fn in _active.opponent_defaults:
        found = fn(colour)
        if found is not None:
            return found
    return ORIGINAL_OPPONENT


def opponent_choice(colony, player) -> str | None:
    """What the player chose on the opponent screen for this computer seat
    (an ``Opponent`` id or ``ORIGINAL_OPPONENT``), or None: no choice made,
    the mods' own settings decide."""
    if colony is None or player is None:
        return None
    chosen = colony.mod_state.get(OPPONENTS_STATE)
    return None if not chosen else chosen.get(player_colour(player))


def kept_state(mod_state: dict) -> dict:
    """What of ``colony.mod_state`` a new game keeps (``planet.new_game``):
    only the opponents chosen for it (``set_opponents``)."""
    return {k: v for k, v in mod_state.items() if k == OPPONENTS_STATE}


def set_opponents(colony, choices: dict[str, str]) -> None:
    """Give the computer seats of a new colony their opponents ({colour name: id})."""
    colony.mod_state[OPPONENTS_STATE] = dict(choices)


def buildings() -> tuple[ModBuilding, ...]:
    """Buildings added by mods (none in the original)."""
    return tuple(_active.buildings)


def building(building_id: str | None) -> ModBuilding | None:
    """The active building with this id (None if its mod is off)."""
    return next((b for b in _active.buildings if b.id == building_id), None)


def extra_species() -> tuple[ModSpecies, ...]:
    """Species added by mods, in number order."""
    return tuple(_active.species)


def mod_species(species) -> ModSpecies | None:
    """The mod's species if ``species`` (a species or its number) is one."""
    if isinstance(species, ModSpecies):
        return species
    n = int(species) - FIRST_MOD_SPECIES
    return _active.species[n] if 0 <= n < len(_active.species) else None


def scene(name: str, default: Callable) -> Callable:
    """The factory for a replaceable screen: a mod's, else ``default``."""
    return _active.scenes.get(name, default)


def apply_config_overrides(file: str, data: dict) -> dict:
    """``data`` (a parsed config file) with the active mods' changes merged
    in; ``data`` itself is left alone. Kept until the mods change, so the
    core may ask for a value whenever it uses it."""
    changes = _active.config.get(file)
    if not changes:
        return data
    key = (file, id(data))
    merged = _active.merged.get(key)
    if merged is None or merged[0] is not data:
        merged = _active.merged[key] = (data, _merge(copy.deepcopy(data), changes))
    return merged[1]


def config_overrides(file: str) -> dict:
    return copy.deepcopy(_active.config.get(file, {}))


def _merge(into: dict, values: dict) -> dict:
    for key, value in values.items():
        if isinstance(value, dict) and isinstance(into.get(key), dict):
            _merge(into[key], value)
        else:
            into[key] = copy.deepcopy(value)
    return into


# ---------------------------------------------------------------- the player's choice
def load_choice(path: str = SETTINGS_FILE, mods_dir: str = MODS_DIR) -> list[str]:
    """The mods chosen last time (only ones that still exist); without a
    settings file, the mods that are on by default."""
    known = discover(mods_dir)
    try:
        with open(path, "rb") as f:
            saved = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError):
        saved = {}
    if "enabled" not in saved:               # (no file, or only the start choice in it)
        return [m.id for m in known if m.default]
    chosen = list(saved["enabled"])
    return [m.id for m in known if m.id in chosen]


def load_settings(path: str = SETTINGS_FILE, mods_dir: str = MODS_DIR) -> dict[str, dict]:
    """The settings chosen last time, {mod id: {key: value}}, for every mod
    found (values no longer allowed, or never set: the defaults)."""
    try:
        with open(path, "rb") as f:
            saved = tomllib.load(f).get("settings", {})
    except (OSError, tomllib.TOMLDecodeError):
        saved = {}
    return {m.id: m.settings_with(saved.get(m.id)) for m in discover(mods_dir) if m.settings}


def save_choice(ids: Iterable[str], path: str = SETTINGS_FILE,
                settings: dict[str, dict] | None = None) -> None:
    """Remember the mods on and every mod's settings (on or off)."""
    items = ", ".join(f'"{i}"' for i in ids)
    lines = ["# The mods chosen on the mods screen (written by the game).",
             f"enabled = [{items}]"]
    start = load_start(path, default=None)
    if start is not None:                    # (kept: the NORMAL PLAY / MODS choice)
        lines.append(f"start = {_toml_value(start)}")
    opponents = _load_table(path, OPPONENTS_TABLE)
    if opponents:                            # (kept: the last opponent choice)
        lines += ["", f"[{OPPONENTS_TABLE}]"]
        lines += [f"{key} = {_toml_value(value)}" for key, value in opponents.items()]
    for mod_id, values in (settings or {}).items():
        if values:
            lines += ["", f"[settings.{mod_id}]"]
            lines += [f"{key} = {_toml_value(value)}" for key, value in values.items()]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# After the title, windowed play asks NORMAL PLAY or MODS (scenes/start_choice.py);
# the answer is remembered as ``start`` in the settings file.
START_NORMAL, START_MODS = "normal", "mods"


def load_start(path: str = SETTINGS_FILE, default: str | None = START_NORMAL) -> str | None:
    """NORMAL PLAY or MODS, as chosen last time (``default`` if never)."""
    try:
        with open(path, "rb") as f:
            start = tomllib.load(f).get("start")
    except (OSError, tomllib.TOMLDecodeError):
        return default
    return start if start in (START_NORMAL, START_MODS) else default


def save_start(start: str, path: str = SETTINGS_FILE) -> None:
    """Remember NORMAL PLAY or MODS, leaving the mods chosen and their
    settings in the file as they are."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    # top-level keys come before the first [table]
    first_table = next((i for i, line in enumerate(lines) if line.lstrip().startswith("[")), len(lines))
    head = [line for line in lines[:first_table] if not line.replace(" ", "").startswith("start=")]
    while head and not head[-1].strip():
        head.pop()
    head.append(f"start = {_toml_value(start)}")
    rest = lines[first_table:]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(head + ([""] + rest if rest else [])) + "\n")


# The opponent screen's last choice (scenes/opponents.py), in the settings file:
# [opponents] blue = "champion" ... and, for each, the default the mods'
# settings gave then (blue_default = "random"): if the settings have changed
# since, the new default wins over the old choice.
OPPONENTS_TABLE = "opponents"


def _load_table(path: str, name: str) -> dict:
    try:
        with open(path, "rb") as f:
            table = tomllib.load(f).get(name, {})
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    return {k: v for k, v in table.items() if isinstance(v, (str, int, bool))} if isinstance(table, dict) else {}


def load_opponents(defaults: dict[str, str], path: str = SETTINGS_FILE) -> dict[str, str]:
    """The opponent chosen last time for each colour in ``defaults`` ({colour:
    the default the mods' settings give now}); the default where there is no
    choice remembered or the settings changed since."""
    saved = _load_table(path, OPPONENTS_TABLE)
    out = {}
    for colour, default in defaults.items():
        last = saved.get(colour)
        out[colour] = last if last is not None and saved.get(colour + "_default") == default else default
    return out


def save_opponents(choices: dict[str, str], defaults: dict[str, str], path: str = SETTINGS_FILE) -> None:
    """Remember the opponent screen's choice (and the defaults it was made
    against), leaving the rest of the settings file as it is."""
    saved = _load_table(path, OPPONENTS_TABLE)
    for colour, choice in choices.items():
        saved[colour] = choice
        saved[colour + "_default"] = defaults.get(colour, ORIGINAL_OPPONENT)
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    kept, skipping = [], False
    for line in lines:                       # every line but the old [opponents] table
        stripped = line.strip()
        if stripped.startswith("["):
            skipping = stripped == f"[{OPPONENTS_TABLE}]"
        if not skipping:
            kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    kept += ["", f"[{OPPONENTS_TABLE}]"]
    kept += [f"{key} = {_toml_value(value)}" for key, value in saved.items()]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(kept) + "\n")


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def parse_mods_arg(text: str, mods_dir: str = MODS_DIR) -> tuple[list[str], dict[str, dict]]:
    """The command line's ``--mods``: comma-separated mod ids, each with
    optional settings after colons, e.g. ``golden_wampus:reward=2000:chance=5,terrain``.
    Returns (ids, {mod id: {key: value}}); ValueError when an id, a setting
    or a value is unknown."""
    known = {m.id: m for m in discover(mods_dir)}
    ids, settings = [], {}
    for part in text.split(","):
        name, *pairs = [p.strip() for p in part.split(":")]
        if not name:
            continue
        if name not in known:
            raise ValueError(f"unknown mod {name!r} (mods found: {', '.join(known) or 'none'})")
        ids.append(name)
        for pair in pairs:
            key, eq, value = pair.partition("=")
            if not eq:
                raise ValueError(f"{name}: write a setting as key=value, not {pair!r}")
            try:
                setting = known[name].setting(key.strip())
            except KeyError as e:
                raise ValueError(e.args[0]) from None
            settings.setdefault(name, {})[setting.key] = setting.parse(value)
    return ids, settings
