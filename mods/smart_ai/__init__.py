"""Cunning computers: computer players that think ahead, especially at the
auctions. They decide through the core's computer-strategy hook
(``modding.ComputerStrategy``); with the mod off the computers are the
original's.

The tactics, each in its own module:

* ``planner`` - the development planner: the whole farm's outfits searched
  at once with the exact production rule (the learning curve's steps at 3,
  6, 9 M.U.L.E.s of a good, the neighbour bonus), food and energy valued at
  the store's forecast price with our own output on the market; the next
  install or re-outfit is the step towards that plan worth most.
* ``market`` - what the smart players know of the market: every player's
  M.U.L.E.s and stocks turned into the store's next food and energy prices,
  the pirates' odds from the events seen, and what a mineral kept is worth
  (crystite's random price: an optimal-stopping problem).
* ``crystite`` - where the crystite is: the colony's assays read against
  every crystite map the planet could have made (3 peaks, diamonds around
  them); the expected level of each plot, and which soil sample to take
  next (``assay_plot``: the one that tells most about its own and the free
  plots).
* ``development`` - land grant picks by what a plot is worth to them (and
  the old one-at-a-time M.U.L.E. choice, ``PLANNER = False``).
* ``land_auction`` - genuine bids up to a plot's worth; the bluff: walk a
  rival who wants the plot more up to near its limit, never ending up with it.
* ``goods_auction`` - patient trading towards target prices; the market
  corner (buy the store out of food or energy the rivals need); the shortage
  squeeze (sell to short buyers only at a high price, no undercutting); a
  shortage of its own bought at up to what it costs (a food shortage cuts
  the next turn); minerals sold when the store pays what keeping them is
  worth, and bought to hold when cheap (speculation).
* ``motion`` - how a mod computer walks on the goods-auction board: a
  temperament per computer and game (reaction, pace, pauses, a small lean,
  no turning on the spot, no lockstep with a level neighbour), drawn from a
  hash of the game's random state - never from the game's generator. The
  ``temperament`` setting (0-100) spreads them; also used by the
  ai_personalities computers. And ``goods_auction.BidWatch``: while the bids
  for its food or energy climb, a seller waits and sells late.
* ``tuning`` - constants found by self-play (tools/tune_smart_ai.py,
  ``tuned.json``) applied over the modules' values.

Never hunts the wampus (nor do the original computers).

Species: a cunning computer picks its own species (``species`` setting,
through ``ComputerStrategy.species``): Flapper by default - the only species
with an edge for a computer: $1600 to start instead of $1000 on Beginner and
Standard (on Tournament every computer starts with $1200 whatever its
species), and good personal events even while it leads the colony (for
others the catch-up rule keeps them from the leader). ``original`` keeps the
game's Mechtron.

Settings: ``level`` sharp / ruthless (ruthless also bluffs humans, takes a
human's lead to make them bid again, colludes with the other cunning
sellers and keeps smithore from the store while it is short of M.U.L.E.s),
``computers`` all or one colour (any of the eight: big_colony seats 5-8 in
yellow, cyan, orange, purple), and the groups of tactics (``land``,
``market``, ``development``; off = the original's decisions there).

The opponent screen (scenes/opponents.py, before the game starts) offers
CUNNING for each computer seat; a seat chosen there overrides ``computers``
(chosen ORIGINAL or a personality: this mod leaves the seat alone; see
``modding.opponent_choice``). Seats are matched by colour.

The smart players draw no random numbers of their own; the original
computers' decisions they replace no longer draw the game's (so a game with
the mod goes differently from the first smart decision on).
"""
from __future__ import annotations

import weakref
from typing import Callable

from mule_game import modding
from mule_game.modding import ComputerStrategy, ModSetup, Opponent
from mule_game.world.model import Good, Species

from . import development, goods_auction, land_auction, market, motion
from . import valuation as v
from . import tuning

tuning.load()

COLOURS = ("blue", "green", "magenta", "red", "yellow", "cyan", "orange", "purple")   # (5-8: big_colony)
ASSAY = True            # choose its own soil samples (crystite.best_assay); False: the original's


def _auction_state(auction, strategy) -> dict:
    """What one smart player keeps during one auction, kept on the auction
    itself (an id() of a finished auction is reused by later ones)."""
    return auction.__dict__.setdefault("_strategy_state", {}).setdefault(id(strategy), {})


class SmartComputer(ComputerStrategy):
    """A cunning computer player: asks its tactics (see the module docstring)."""

    def __init__(self, level: str = "sharp", land: bool = True, market: bool = True,
                 develop: bool = True, species: str = "flapper", liveliness: float | None = None):
        self.level = level
        self.liveliness = motion.LIVELINESS if liveliness is None else liveliness   # (motion.py; < 0: off)
        if self.liveliness < 0:
            self.liveliness = None
        self.species_choice = species
        self.land = land
        self.market = market
        self.develop = develop

    def species(self, colony, player):
        """Flapper (see the module docstring), a species by name, or None ("original")."""
        if self.species_choice == "original":
            return None
        return Species[self.species_choice.upper()]

    # ---------------------------------------------------------------- development
    def land_grant_plot(self, colony, player, from_plot):
        if not self.land:
            return None
        return development.pick_land(colony, player, from_plot)

    def mule_move(self, colony, player, done):
        if not self.develop:
            return None
        return development.best_mule_move(colony, player, done) or self.PASS

    def assay_plot(self, colony, player):
        """Tournament: the soil sample that tells most about our and the free
        plots (crystite.best_assay), PASS when none is worth the time."""
        if not self.develop or not ASSAY:
            return None
        from . import crystite
        return crystite.best_assay(colony, player) or self.PASS

    # ---------------------------------------------------------------- land auctions
    def _bluff(self, auction) -> land_auction.LandBluff:
        state = _auction_state(auction, self)
        if "bluff" not in state:
            state["bluff"] = land_auction.LandBluff(self.level, bluff=True)
        return state["bluff"]

    def land_auction_limit(self, auction, p, spendable):
        if not self.land:
            return None
        return self._bluff(auction).setup(auction, p)

    def land_auction_move(self, auction, p):
        if not self.land:
            return None
        return self._bluff(auction).move(auction, p)

    # ---------------------------------------------------------------- goods auctions
    def plan_goods(self, auction, p):
        if not self.market:
            return
        colony = auction.colony
        memory = v.memory(colony)
        good = Good(auction.good)
        if good is Good.CRYSTITE and memory.get("crystite_round") != colony.round:
            memory["crystite_round"] = colony.round
            memory["crystite_seen"].append(colony.store.price[good])
        memory.setdefault(("price", auction.good, colony.round), colony.store.price[good])
        corner = goods_auction.MarketCorner(self.level)
        plan = goods_auction.plan(auction, p, self.level, corner)
        trader = goods_auction.GoodsTrader(self.level, goods_auction.ShortageSqueeze(self.level))
        trader.plan = plan
        if self.liveliness is not None:
            seed = motion.game_seed(colony)
            calm = 0.35 if self.level == "ruthless" else 0.5
            trader.walker = motion.Walker(auction, p, motion.temperament(seed, p, self.liveliness, calm, 0.6), seed)
        _auction_state(auction, self)["trader"] = trader
        auction.role[p] = 1 if plan.sell else 0
        auction.wants[p] = plan.units

    def goods_move(self, auction, p):
        trader = _auction_state(auction, self).get("trader")
        if trader is None:
            return None
        return trader.move(auction, p)


OPPONENT_ID = "cunning"          # on the opponent screen (scenes/opponents.py)

# Strategies by (colony, player number): a smart player keeps its auction state.
_players: dict[tuple[int, int], tuple] = {}     # -> (the colony, weakly; its player)


def setup(mod: ModSetup) -> None:
    s = mod.settings
    who = s["computers"]
    colours = None if who == "all" else {c for c in str(who).split("+") if c in COLOURS}
    install(mod, s, lambda colour: colours is None or colour in colours)


def opponent(species: str = "flapper") -> Opponent:
    """The cunning computer as the opponent screen (and the mods screen's
    opponent page) shows it."""
    from mods.ai_personalities.opponents import CUNNING_TEXT     # (all the opponents' texts)
    return Opponent(OPPONENT_ID, "Cunning", CUNNING_TEXT, stars=5,
                    species=None if species == "original" else species, order=1)


def install(mod: ModSetup, s: dict, plays: Callable[[str], bool]) -> None:
    """Register the cunning computer on ``mod`` (this mod's ``setup``, or the
    computer opponents mod's, ai_personalities, which offers it among its
    personalities): ``s`` the settings (``level``, ``land``, ``market``,
    ``development``, ``species``; missing ones as this mod's defaults),
    ``plays(colour)`` whether a seat with no opponent chosen is cunning."""
    s = {**mod_defaults(), **s}
    _players.clear()

    def strategy(colony, player):
        choice = modding.opponent_choice(colony, player)      # (the opponent screen's)
        if choice is not None:
            if choice != OPPONENT_ID:
                return None
        elif not plays(modding.player_colour(player)):
            return None
        key = (id(colony), player.number)
        found = _players.get(key)
        if found is not None and found[0]() is colony:      # (not a finished game's colony
            return found[1]                                 #  whose id a new one got)
        if len(_players) > 64:
            _players.clear()
        made = SmartComputer(s["level"], s["land"], s["market"], s["development"],
                             s.get("species", "flapper"), s.get("temperament", motion.LIVELINESS))
        _players[key] = (weakref.ref(colony), made)
        return made

    mod.computer_strategy(strategy)
    mod.offer_opponents(opponent(s.get("species", "flapper")),
                        default=lambda colour: OPPONENT_ID if plays(colour) else None)


def mod_defaults() -> dict:
    """This mod's settings as its manifest's defaults."""
    import os
    folder = os.path.dirname(os.path.abspath(__file__))
    for info in modding.discover(os.path.dirname(folder)):
        if info.id == os.path.basename(folder):
            return info.defaults()
    return {}
