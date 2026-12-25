"""The development planner: the whole farm at once, not one M.U.L.E. at a time.

The learning curve gives *every* M.U.L.E. of a good one unit more for each 3
of that good the player owns, and a plot gains a unit when an own
neighbour works the same good - so what one M.U.L.E. is worth depends on
all the others, and the steps come at 3, 6, 9, ... M.U.L.E.s. A greedy
one-at-a-time choice cannot see that two more smithore M.U.L.E.s lift all
nine; this planner can.

``plan(colony, player)`` searches outfit assignments for all the player's
plots (each plot: food, energy, smithore, crystite where allowed, or what
is there now; unmuled plots also "none") for the best value over the rounds
left, with the exact production rule (world/production.py: base + count//3
+ neighbour bonus, the mods' changes, at most the output cap):

* minerals: units x their worth (smithore at the store's price drifting to
  its long-run level, crystite at its average);
* food and energy: what the player's own needs would cost to buy (the store's
  forecast price + its spread, + a premium for the shortage it saves:
  food costs turn time, energy switches M.U.L.E.s off), and the surplus at
  the forecast store bid (market.py: every player's M.U.L.E.s counted);
* less, once: new M.U.L.E.s (price less the $35 they score) and food outfits
  (energy, smithore and crystite outfits are scored back as land);
  a re-outfit costs the new outfit, less the old one's land score.

The search: hill climbing over single-plot changes from the current farm
and from "every plot the same good" starts (the learning-curve corners),
keeping the best. ``next_move`` then picks, among the plots the plan
changes, the one the plan values most, if the money allows. A few
milliseconds a decision; draws no random numbers.
"""
from __future__ import annotations

import sys

from mule_game import modding
from mule_game.world import production
from mule_game.world import store as store_rules
from mule_game.world.model import Colony, Good, Plot
from mule_game.world.production import Estimate
from mule_game.world.scoring import LAND_SCORE_OUTFITS
from mule_game.world.turn import INSTALL_ERRAND, walk_cost

from . import market
from . import valuation as v

GOODS = (Good.FOOD, Good.ENERGY, Good.SMITHORE, Good.CRYSTITE)
BUY_SPREAD = 20                 # the store sells food/energy about this above its price
SWITCH_MARGIN = 40              # a re-outfit must gain this much more (the walk; an install slot of the turn)
ITERATIONS = 6
FILL_FIRST = True               # empty plots before re-outfits (a turn has time for about 3 installs)
PER_TIME = False                # rank the moves by gain per unit of turn time (the walk there and back)
SMITHORE_NOW_WEIGHT = 0.5       # smithore valued at this share of today's price, the rest its long-run ~55
FOOD_SAFETY = 2                 # food units planned above the need (output varies: +-full on Tournament)
ENERGY_SAFETY = 2               # energy units planned above the M.U.L.E.s' use


class Farm:
    """The player's plots and what the planner may put on each."""

    def __init__(self, colony: Colony, player):
        self.colony = colony
        self.player = player
        self.p = player.number
        self.plots = [plot for plot in player.plots if not plot.is_town]
        self.index = {plot.index: i for i, plot in enumerate(self.plots)}
        self.options = []
        self.bases = [{g: self._base(plot, g) for g in GOODS} for plot in self.plots]
        self.memo: dict = {}
        self.values: dict = {}          # value of each assignment tried (tuple(assign) -> value)
        self._costs = None              # cost of each plot's choices (``cost``)
        for plot, bases in zip(self.plots, self.bases):
            goods = [g for g in GOODS if v.can_mine(colony, plot, g) and bases[g] > 0]
            if plot.outfit is not None and plot.outfit not in goods:
                goods.append(plot.outfit)
            self.options.append(goods)
        self.neighbours = [[self.index[n.index] for n in colony.neighbours(plot) if n.index in self.index]
                           for plot in self.plots]
        self.left = v.rounds_left(colony)
        store = colony.store
        self.mule_cost = max(0, store_rules.mule_price(colony, player) - store.mule_value)
        self.prices = self._prices()
        # food and energy held over to the next auction (after eating / use and spoilage)
        self.food_held, self.energy_held = v.carried_over(colony, player)
        self.food_need = colony.food_need

    def _base(self, plot: Plot, good: Good) -> float:
        if good is Good.CRYSTITE:
            return v.crystite_base(self.colony, plot)
        return plot.output_per_mule(good)

    def _prices(self) -> dict:
        colony = self.colony
        out = {}
        for good in (Good.FOOD, Good.ENERGY):
            out[good] = market.PriceCurve(colony, self.player, good)
        smithore = colony.store.price[Good.SMITHORE]
        out[Good.SMITHORE] = SMITHORE_NOW_WEIGHT * smithore + (1 - SMITHORE_NOW_WEIGHT) * market.SMITHORE_LONG_RUN
        out[Good.CRYSTITE] = v.crystite_unit_worth(colony)
        return out

    # ------------------------------------------------------------ value of an assignment
    def units(self, assign: list) -> list[int]:
        learning = [assign.count(g) // 3 for g in GOODS]     # by good (GOODS are 0-3)
        bases, neighbours, memo = self.bases, self.neighbours, self.memo
        out = []
        for i, g in enumerate(assign):
            if g is None:
                out.append(0)
                continue
            units = bases[i][g] + learning[g]
            for j in neighbours[i]:
                if assign[j] is g:
                    units += 1
                    break
            found = memo.get((i, g, units))
            if found is None:
                found = self._output(i, g, units)
            out.append(found)
        return out

    def _output(self, i: int, g: Good, units) -> float:
        """Plot i's units of g from its base + learning + neighbour count: the
        mods' changes, the output cap (memoised)."""
        plot = self.plots[i]
        found = modding.adjusted("plot_output", units, self.colony, plot, g, self.p, Estimate.AI_OUTFIT)
        found = self.memo[(i, g, units)] = v.clamp(found, self.colony, plot)
        return found

    def per_round(self, assign: list) -> float:
        # (units() and the sums by good in one pass, in the same order)
        learning = [assign.count(g) // 3 for g in GOODS]
        bases, neighbours, memo = self.bases, self.neighbours, self.memo
        made = [0, 0, 0, 0]
        users = 0
        energy = Good.ENERGY
        for i, g in enumerate(assign):
            if g is None:
                continue
            units = bases[i][g] + learning[g]
            for j in neighbours[i]:
                if assign[j] is g:
                    units += 1
                    break
            found = memo.get((i, g, units))
            if found is None:
                found = self._output(i, g, units)
            made[g] += found
            if g is not energy:
                users += 1
        value = made[Good.SMITHORE] * self.prices[Good.SMITHORE] + made[Good.CRYSTITE] * self.prices[Good.CRYSTITE]
        for good, need, held, premium in (
                (Good.FOOD, self.food_need + FOOD_SAFETY, self.food_held, v.SHORT_FOOD_PREMIUM),
                (Good.ENERGY, users + 1 + ENERGY_SAFETY, self.energy_held, v.SHORT_ENERGY_PREMIUM)):
            have = made[good] + held
            price = self.prices[good](made[good])         # the store's price with our output on the market
            if have < need:
                value -= (need - have) * (price + BUY_SPREAD + premium)
            else:
                surplus = min(have - need, made[good])
                value += surplus * max(0, min(price - 15, v.SURPLUS_FORECAST_CAP))
        return value

    def cost(self, assign: list) -> float:
        costs = self._costs
        if costs is None:
            costs = self._costs = self._plot_costs()
        if costs:                               # (whole dollars: the same sum in any grouping)
            cost = 0.0
            for row, g in zip(costs, assign):
                found = row.get(g)
                if found is None:
                    return self._cost(assign)
                cost += found
            return cost
        return self._cost(assign)

    def _plot_costs(self) -> list:
        """What each plot's outfit choice costs (``_cost`` plot by plot), if
        every amount is whole dollars; else [] (``_cost`` adds them up)."""
        outfit = self.colony.store.outfit_price
        if not (isinstance(self.mule_cost, int) and all(isinstance(outfit[g], int) for g in GOODS)
                and isinstance(SWITCH_MARGIN, int)):
            return []
        table = []
        for plot, options in zip(self.plots, self.options):
            row = {}
            for g in list(options) + [None, plot.outfit]:
                row[g] = self._cost_of(plot, g, outfit)
            table.append(row)
        return table

    def _cost_of(self, plot: Plot, g, outfit) -> int:
        cost = 0
        if g is plot.outfit:
            return cost
        if plot.outfit is None:
            cost += self.mule_cost
        if g is not None:
            cost += outfit[g] if g not in LAND_SCORE_OUTFITS else 0
        if plot.outfit is not None:
            cost += SWITCH_MARGIN
            if plot.outfit in LAND_SCORE_OUTFITS:
                cost += outfit[plot.outfit]
        return cost

    def _cost(self, assign: list) -> float:
        cost = 0.0
        outfit = self.colony.store.outfit_price
        for plot, g in zip(self.plots, assign):
            if g is plot.outfit:
                continue
            if plot.outfit is None:
                cost += self.mule_cost
            if g is not None:
                cost += outfit[g] if g not in LAND_SCORE_OUTFITS else 0
            if plot.outfit is not None:
                cost += SWITCH_MARGIN               # a re-outfit: the walk, the risk
                if plot.outfit in LAND_SCORE_OUTFITS:
                    cost += outfit[plot.outfit]     # its land score is lost
        return cost

    def value(self, assign: list) -> float:
        key = tuple(assign)
        found = self.values.get(key)
        if found is None:
            found = self.values[key] = self.per_round(assign) * self.left - self.cost(assign)
        return found

    # ------------------------------------------------------------ search
    def climb(self, assign: list) -> tuple[float, list]:
        best = self.value(assign)
        for _ in range(ITERATIONS):
            improved = False
            for i, plot in enumerate(self.plots):
                choices = list(self.options[i])
                if plot.outfit is None:
                    choices.append(None)
                for g in choices:
                    if g is assign[i]:
                        continue
                    trial = list(assign)
                    trial[i] = g
                    score = self.value(trial)
                    if score > best + 1e-6:
                        best, assign, improved = score, trial, True
            if not improved:
                break
        return best, assign

    def plan(self) -> list:
        kernels = sys.modules.get("mule_game.sim.c_engine.kernels")     # (a C-engine game: planner.c)
        if kernels is not None and kernels.active is not None:
            found = kernels.farm_plan(self, sys.modules[__name__])
            if found is not None:
                return found
        current = [plot.outfit for plot in self.plots]
        best, plan = self.climb(current)
        for g in GOODS:
            start = [g if g in self.options[i] else current[i] for i in range(len(self.plots))]
            score, assign = self.climb(start)
            if score > best:
                best, plan = score, assign
        return plan


def next_move(colony: Colony, player, done: list[Plot], keep_money: int) -> tuple[Plot, Good] | None:
    """The next install or re-outfit towards the planned farm, or None."""
    if v.rounds_left(colony) == 0:
        return None
    farm = Farm(colony, player)
    if not farm.plots:
        return None
    plan = farm.plan()
    current = [plot.outfit for plot in farm.plots]
    base = farm.value(current)
    store = colony.store
    best, choice = 0.0, None
    for i, plot in enumerate(farm.plots):
        good = plan[i]
        if good is None or good is plot.outfit or plot in done:
            continue
        price = store.outfit_price[good]
        if plot.outfit is None:
            if store.mules == 0:
                continue
            price += store_rules.mule_price(colony, player)
        if player.money - price < keep_money:
            continue
        trial = list(current)
        trial[i] = good
        # this change's worth: alone, and as a step towards the plan
        gain = max(farm.value(trial) - base, 0.0) + 0.5 * (farm.value(plan) - farm.value(
            [plan[j] if j != i else current[i] for j in range(len(plan))]))
        if PER_TIME:
            gain = gain / walk_cost(plot, INSTALL_ERRAND)
        if FILL_FIRST and plot.outfit is None:
            gain += 1e6
        if gain > best:
            best, choice = gain, (plot, good)
    return choice
