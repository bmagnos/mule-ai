"""``SpoilerStrategy``: a computer player that does not try to win - it tries
to make the colony do as badly as possible (the lowest colony total, the
worst rating at the end of round 12: below 3 x $20,000 the colony FAILED).

It plays strictly by the game's rules, through the same hooks as every
computer strategy (``modding.ComputerStrategy``); no wampus hunting. Its
tactics, each driven by genes of ``SPACE`` below (``tools/evolve_colony.py``
trains them on the colony's total, not on the spoiler's own score):

* **Land grant - denial.** It takes the plot the other players want most
  (the original computers' own land scores, ``colony.land_scores``), the
  plots with known crystite, and plots wedged between rivals' plots (no
  neighbour bonus for them there). A lower-ranked player claims first, and
  the spoiler is usually last.
* **Idle or wasted land.** It runs at most ``max_mules`` M.U.L.E.s; with
  ``wrong_fit`` it puts the outfit the plot is worst at. Empty plots also
  count as M.U.L.E.s the colony wants (dearer smithore, dearer M.U.L.E.s).
* **M.U.L.E. hogging.** When the store is down to ``hog_store`` M.U.L.E.s it
  buys one for an empty plot (the next players in the turn find none).
* **Money burning.** ``burn_outfits`` re-outfits a turn (each outfit paid is
  money gone; the land score counts only the last one) with the money above
  ``burn_keep``, and ``burn_last``: in the last round everything it can.
  The time spent also means no pub winnings.
* **Land auctions.** ``bid_up``: walks the leading rival up towards its limit
  and drops out (the price leaves the colony); ``land_buy``: buys the plot
  itself up to that share of the best rival's limit.
* **Food and energy hoarding.** Buys and holds ``hoard_food`` /
  ``hoard_energy`` units above its own need (``only_short``: only when the
  others are short), paying up to ``hoard_premium`` above the store's asking
  price, so the store runs dry: shorter development turns (food) and
  M.U.L.E.s switched off (energy); what it holds spoils. ``sell_food`` /
  ``sell_energy`` off: it never sells a unit.
* **Smithore.** ``ore_buy``: buys smithore (from the sellers before the
  store gets it, and the store's stock up to ``ore_premium`` above its bid),
  ``ore_sell`` off: never sells - the store builds no M.U.L.E.s and the
  M.U.L.E. price climbs; above 50 units it spoils.
* ``crys_sell``: whether it sells crystite at all.
* ``species``: 0 Mechtron, 5 Flapper, 7 Humanoid (-$400 to start except on
  Tournament).

Everything not decided here is the genome strategy's (``GenomeStrategy`` with
the default genome).
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass

from mule_game.world import auction as A
from mule_game.world import production
from mule_game.world import store as store_rules
from mule_game.world.model import Good, Species
from mule_game.world.production import Estimate
from mule_game.world.turn import distance_to_town

from . import genome as G
from .strategy import GenomeStrategy, Plan, auction_state, shortfall, store_lines


@dataclass(frozen=True)
class Gene:
    low: float
    high: float
    default: float
    kind: type = float
    help: str = ""


SPACE: dict[str, Gene] = {
    # land grant
    "deny_weight": Gene(0, 2, 1.0, float, "x the best rival's land score for the plot (take what they want)"),
    "own_weight": Gene(0, 2, 0.0, float, "x its own land score for the plot"),
    "crys_weight": Gene(0, 60, 20, int, "points per level of known crystite (half for a guess)"),
    "wedge_weight": Gene(0, 40, 10, int, "points per side neighbour owned by a rival"),
    "far_weight": Gene(-10, 10, 0, int, "points per step from town (+: far plots)"),
    # development
    "max_mules": Gene(0, 12, 3, int, "the most M.U.L.E.s it runs (not counting hogging)"),
    "wrong_fit": Gene(0, 1, 0, float, "(>0.5) puts the outfit the plot is worst at"),
    "pref_food": Gene(0, 2, 0.5, float, "taste for food M.U.L.E.s"),
    "pref_energy": Gene(0, 2, 0.5, float, "taste for energy M.U.L.E.s"),
    "pref_smithore": Gene(0, 2, 1.0, float, "taste for smithore M.U.L.E.s"),
    "pref_crystite": Gene(0, 2, 1.0, float, "taste for crystite M.U.L.E.s"),
    "hog_store": Gene(0, 14, 0, int, "buys a M.U.L.E. for an empty plot when the store has at most this many"),
    "burn_outfits": Gene(0, 4, 0, int, "re-outfits a turn to burn money"),
    "burn_keep": Gene(0, 1500, 600, int, "money kept back from burning"),
    "burn_last": Gene(0, 1, 0, float, "(>0.5) the last round: burns all it can (outfits, store goods)"),
    # land auctions
    "bid_up": Gene(0, 1, 0.6, float, "walks the leading rival up to this share of its limit"),
    "land_buy": Gene(0, 1, 0.0, float, "buys the plot itself up to this share of the best rival's limit"),
    "land_keep": Gene(0, 1000, 300, int, "money kept after buying land"),
    # goods
    "hoard_food": Gene(0, 30, 6, int, "food units held above its need"),
    "hoard_energy": Gene(0, 30, 6, int, "energy units held above its need"),
    "hoard_premium": Gene(0, 120, 20, int, "$ above the store's asking price it pays to hoard"),
    "hoard_share": Gene(0, 1, 0.5, float, "share of its money it may spend hoarding"),
    "only_short": Gene(0, 1, 0, float, "(>0.5) hoards only when the others are short"),
    "buy_patience": Gene(0.2, 3, 0.5, float, "a buyer's price goes up as (1-clock)^this"),
    "sell_food": Gene(0, 1, 0, float, "(>0.5) sells its food surplus (else never sells)"),
    "sell_energy": Gene(0, 1, 0, float, "(>0.5) sells its energy surplus"),
    "ore_buy": Gene(0, 50, 20, int, "smithore it tries to hold"),
    "ore_premium": Gene(0, 60, 10, int, "$ above the store's bid it pays for smithore"),
    "ore_sell": Gene(0, 1, 0, float, "(>0.5) sells smithore as the genome strategy does"),
    "crys_sell": Gene(0, 1, 1, float, "(>0.5) sells crystite as the genome strategy does"),
    "species": Gene(0, 7, 0, int, "species: 0 Mechtron, 5 Flapper, 7 Humanoid"),
}
GENES = tuple(SPACE)
SWITCHES = ("wrong_fit", "burn_last", "only_short", "sell_food", "sell_energy", "ore_sell", "crys_sell")
SPECIES_CHOICES = (0, 5, 7)
# tactic -> the genes that turn it off (the ablation in tools/evolve_colony.py)
TACTICS: dict[str, dict] = {
    "deny_land": {"deny_weight": 0, "crys_weight": 0, "wedge_weight": 0, "own_weight": 1.0, "far_weight": 0},
    "idle_land": {"max_mules": 12, "wrong_fit": 0, "pref_food": 1, "pref_energy": 1,
                  "pref_smithore": 1, "pref_crystite": 1},
    "hog_mules": {"hog_store": 0},
    "burn_money": {"burn_outfits": 0, "burn_last": 0},
    "land_auction": {"bid_up": 0, "land_buy": 0},
    "hoard_food_energy": {"hoard_food": 0, "hoard_energy": 0, "sell_food": 1, "sell_energy": 1},
    "hold_smithore": {"ore_buy": 0, "ore_sell": 1},
    "hold_crystite": {"crys_sell": 1},
    "species": {"species": 0},
}


def defaults() -> dict:
    return {k: g.default for k, g in SPACE.items()}


def clip(genes: dict) -> dict:
    out = {}
    for key, gene in SPACE.items():
        value = min(gene.high, max(gene.low, float(genes.get(key, gene.default))))
        out[key] = int(round(value)) if gene.kind is int else round(value, 4)
    return out


def mutate(genes: dict, rng: random.Random, rate: float = 0.25, scale: float = 0.15) -> dict:
    out = dict(genes)
    for key, gene in SPACE.items():
        if rng.random() < rate:
            if key == "species":
                out[key] = rng.choice(SPECIES_CHOICES)
            elif key in SWITCHES and rng.random() < 0.5:
                out[key] = 0.0 if out.get(key, gene.default) > 0.5 else 1.0
            else:
                out[key] = out.get(key, gene.default) + rng.gauss(0, scale * (gene.high - gene.low))
    return clip(out)


def crossover(a: dict, b: dict, rng: random.Random) -> dict:
    return clip({k: (a if rng.random() < 0.5 else b).get(k, g.default) for k, g in SPACE.items()})


def random_genome(rng: random.Random) -> dict:
    return clip({k: rng.uniform(g.low, g.high) for k, g in SPACE.items()})


PERSONALITIES_DIR = G.PERSONALITIES_DIR


def load(path: str) -> dict:
    with open(path) as f:
        data = json.load(f)
    data["genes"] = clip(data.get("genes", {}))
    data.setdefault("name", os.path.splitext(os.path.basename(path))[0])
    return data


PREF = {Good.FOOD: "pref_food", Good.ENERGY: "pref_energy", Good.SMITHORE: "pref_smithore",
        Good.CRYSTITE: "pref_crystite"}
ALL_GOODS = (Good.CRYSTITE, Good.SMITHORE, Good.ENERGY, Good.FOOD)


def can_mine(colony, plot, good) -> bool:
    if plot.is_town:
        return False
    if plot.is_river and good not in (Good.FOOD, Good.ENERGY):
        return False
    return good is not Good.CRYSTITE or colony.level == 2


def known_crystite(plot) -> float:
    level = plot.crystite_survey & 0x0F
    return level / 2 if plot.crystite_guess else level


class SpoilerStrategy(GenomeStrategy):
    """See the module docstring."""

    kind = "spoiler"

    def __init__(self, genes: dict | None = None, seed: int = 0, variability: float = 0.0, name: str = "Spoiler",
                 base: dict | None = None):
        super().__init__(base or G.defaults(), seed=seed, variability=variability, name=name)
        self.s = clip(genes or {})
        # its trades are its tactics: it walks on the auction board exactly as
        # its plan says (no temperament, mods/smart_ai/motion.py) - with the
        # temperament's dawdling it was trained without, it did about a third
        # (spoiler) / half (helper) less to the colony (docs/AI_LEAGUE.md)
        self.liveliness = -1
        self.g = dict(self.g)
        self.g["land_bluff"] = self.s["bid_up"]
        self.g["buy_patience"] = self.s["buy_patience"]
        self.g["corner"] = 0.0
        self.g["spec_budget"] = 0.0

    def species(self, colony, player):
        chosen = Species(self.s["species"])
        return None if chosen is Species.MECHTRON else chosen

    def assay_plot(self, colony, player):
        return None                 # the original's samples (they tell everybody where the crystite is)

    # ---------------------------------------------------------------- land grant
    def land_grant_plot(self, colony, player, from_plot):
        s = self.s
        scores = getattr(colony, "land_scores", None) or {}
        p = player.number
        best, choice = None, None
        for plot in colony.all_plots()[from_plot.index:]:
            if not plot.is_free:
                continue
            i = plot.index
            rival = max((scores[q][i] for q in scores if q != p), default=0)
            own = scores.get(p, [0] * colony.plot_count)[i]
            wedge = sum(1 for n in colony.neighbours(plot) if n.owner is not None and n.owner is not player)
            worth = (s["deny_weight"] * rival + s["own_weight"] * own + s["crys_weight"] * known_crystite(plot)
                     + s["wedge_weight"] * wedge + s["far_weight"] * distance_to_town(plot))
            worth = self.jitter(worth)
            if best is None or worth > best:
                best, choice = worth, plot
        return choice

    # ---------------------------------------------------------------- development
    def _outfit_score(self, colony, holdings, plot, good, p) -> float:
        units = production.plot_output(colony, holdings, plot, good, p, Estimate.AI_OUTFIT)
        if good is Good.CRYSTITE:
            units = known_crystite(plot)
        if self.s["wrong_fit"] > 0.5:
            units = 8 - units
        price = colony.store.price[good] if good is not Good.CRYSTITE else 100
        return self.s[PREF[good]] * units * max(price, 20)

    def mule_move(self, colony, player, done):
        s = self.s
        store = colony.store
        holdings = colony.holdings()
        p = player.number
        mules = holdings.mule_total[p]
        price = store_rules.mule_price(colony, player)
        last = colony.round >= colony.last_round
        empty = [pl for pl in player.plots if pl.outfit is None and not pl.is_town]
        installs = sum(1 for pl in done if pl in player.plots)
        # 1. a working M.U.L.E. (up to max_mules)
        if empty and store.mules and mules < s["max_mules"] and not last:
            best, choice = 0.0, None
            for plot in empty:
                for good in ALL_GOODS:
                    if not can_mine(colony, plot, good):
                        continue
                    if player.money < price + store.outfit_price[good]:
                        continue
                    score = self._outfit_score(colony, holdings, plot, good, p)
                    if score > best:
                        best, choice = score, (plot, good)
            if choice is not None:
                return choice
        # 2. hogging: the store's last M.U.L.E.s
        if (empty and store.mules and store.mules <= s["hog_store"]
                and player.money >= price + store.outfit_price[Good.FOOD]):
            return min(empty, key=distance_to_town), Good.FOOD
        # 3. burning money on re-outfits
        burns = s["burn_outfits"] if not (last and s["burn_last"] > 0.5) else 6
        keep = s["burn_keep"] if not (last and s["burn_last"] > 0.5) else 0
        if installs < burns:
            muled = [pl for pl in player.plots if pl.outfit is not None and not pl.is_town]
            if muled:
                plot = min(muled, key=distance_to_town)
                goods = [g for g in ALL_GOODS if g is not plot.outfit and can_mine(colony, plot, g)]
                goods = [g for g in goods if player.money - store.outfit_price[g] >= keep]
                if goods:
                    # the dearest outfit, but end on the plot's old good when it worked
                    return plot, max(goods, key=lambda g: store.outfit_price[g])
            if last and s["burn_last"] > 0.5 and empty and store.mules and player.money >= price + 25:
                return min(empty, key=distance_to_town), Good.FOOD
        return self.PASS

    # ---------------------------------------------------------------- land auctions
    def _genuine_limit(self, auction, p: int) -> int:
        s = self.s
        if s["land_buy"] <= 0.01:
            return 0
        best = 0
        for r in range(auction.n):
            if r == p or r == auction.trade_seller or r == auction.selling_player:
                continue
            best = max(best, self._rival_limit(auction, r))
        player = auction.colony.players[p]
        return int(max(0, min(best * s["land_buy"], player.money - s["land_keep"])))

    # ---------------------------------------------------------------- goods
    def _plan(self, auction, p: int) -> Plan:
        s = self.s
        colony = auction.colony
        player = colony.players[p]
        good = Good(auction.good)
        have = auction._goods(p)
        last = colony.round >= colony.last_round
        bid, ask = store_lines(auction)
        stock = colony.store.stock[good]
        if last:
            if s["burn_last"] > 0.5 and stock and good is not Good.CRYSTITE:
                units = min(stock, max(0, player.money - 10) // max(1, ask))
                if units:
                    return Plan(False, units, reservation=ask, mode="corner")
            return Plan(True, 0)
        if good in (Good.FOOD, Good.ENERGY):
            hoard = s["hoard_food"] if good is Good.FOOD else s["hoard_energy"]
            sells = s["sell_food" if good is Good.FOOD else "sell_energy"] > 0.5
            keep = auction.need[p] + hoard
            rivals_short = sum(shortfall(auction, r) for r in range(auction.n) if r != p)
            if hoard and (s["only_short"] <= 0.5 or rivals_short):
                want = keep - have
                budget = int(player.money * s["hoard_share"])
                most = ask + s["hoard_premium"]
                if want > 0 and budget >= bid:
                    units = min(want, max(1, budget // max(1, most)))
                    return Plan(False, units, reservation=most, mode="trade")
            if sells:
                return super()._plan(auction, p)
            if have < auction.need[p]:
                return Plan(False, auction.need[p] - have, reservation=ask)
            return Plan(True, 0)
        if good is Good.SMITHORE:
            if s["ore_buy"] > have:
                most = bid + s["ore_premium"]
                units = min(s["ore_buy"] - have, max(0, player.money - 200) // max(1, most))
                if units > 0:
                    return Plan(False, units, reservation=most, mode="trade")
            if s["ore_sell"] > 0.5:
                return super()._plan(auction, p)
            return Plan(True, 0)
        if s["crys_sell"] > 0.5:
            return super()._plan(auction, p)
        return Plan(True, 0)


def strategy_from_file(path: str, seed: int = 0, variability: float = 0.0) -> SpoilerStrategy:
    data = load(path)
    return SpoilerStrategy(data["genes"], seed=seed, variability=variability, name=data.get("name", "Spoiler"))
