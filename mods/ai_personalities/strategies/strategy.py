"""``GenomeStrategy``: a computer player whose every big decision is driven by
a genome (genome.py), through the core's ``modding.ComputerStrategy`` hook.

* **Land grant** - the free plot worth most (valuation.plot_worth with the
  genome's tastes), less ``walk_penalty`` a step from town.
* **M.U.L.E.s** - every own plot and good weighed in dollars of final score
  over the rounds left (x ``horizon``); a new M.U.L.E. must gain
  ``mule_min_gain``, a re-outfit ``reoutfit_margin``; at most ``max_mules``
  M.U.L.E.s and ``installs_per_turn`` installs a turn (the time left pays at
  the pub); ``dev_cash_keep`` money kept back. No wampus hunting (the core's
  computer players never hunt it).
* **Land auctions** - bids up to ``land_share`` of a plot's forecast earnings
  (the land itself up to $500 - ``land_margin``), keeping ``land_reserve``;
  with ``land_bluff`` > 0 walks a rival who wants the plot more up to that
  share of the rival's limit, then drops out.
* **Goods auctions** - food/energy: keeps the need + safety stock, sells the
  rest (``food_sell_deep``: food even below the need), buys what it lacks;
  **corners** the store's food/energy when rivals are short (``corner``: the
  share of money it may spend) and **squeezes** a shortage
  (``squeeze_premium``). Smithore/crystite: sells to the store when the price
  is at least ``mineral_sell_ratio`` of what holding is worth (the pirates
  counted x ``pirate_aversion``), to players only ``mineral_markup`` above
  the store; **speculates** - buys minerals below their hold value by
  ``spec_edge`` with ``spec_budget`` of the money above ``cash_target``;
  ``ore_starve`` keeps smithore from a store short of M.U.L.E.s.
  Prices walk towards targets with ``sell_patience`` / ``buy_patience``;
  how it walks there (reaction, pace, pauses, a small lean of the target
  path, no lockstep) is its temperament (mods/smart_ai/motion.py: from
  ``sell_patience`` and ``mineral_markup`` and a per-game draw, never the
  game's random numbers); ``bid_wait`` (> 0.5): while the bids for its food
  or energy climb it waits and sells late (smart_ai ``BidWatch``).
* ``noise`` (and the mod's variability setting): every valuation gets a
  random spread from the strategy's own generator (never the game's).
* ``crystite_insight`` (> 0.5) - crystite read from every crystite map still
  possible (the cunning computer's model, mods/smart_ai/crystite.py), and
  its own choice of soil samples; ``carry_exact`` (> 0.5) - food and energy
  carried to the next auction counted exactly.
* Lessons of the cunning computer as genes (all off in the older genomes):
  ``fill_first`` (> 0.5) - a M.U.L.E. on an empty plot before any re-outfit;
  ``cluster_bonus`` / ``room_bonus`` - land layout: $ for own plots next to
  a plot, and for a plot whose best good it already runs (towards 3, 6, 9);
  ``deny_share`` - the land grant counts that share of what the plot is
  worth to the best rival; ``unmuled_reserve`` (> 0.5) - land bought only
  with money left for a M.U.L.E. on every empty plot.
* ``species`` - the species it plays as (``ComputerStrategy.species``): 0
  Mechtron like the original's computers, 5 Flapper ($1600 to start except on
  Tournament, where every computer gets $1200; good personal events even
  while leading), 7 Humanoid ($600 except on Tournament); the others play
  as a Mechtron does.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

from mule_game.modding import ComputerStrategy
from mule_game.world import auction as A
from mule_game.world import store as store_rules
from mule_game.world.model import Colony, Good, Plot, Species
from mule_game.world.scoring import LAND_VALUE
from mule_game.world.turn import distance_to_town

from mods.smart_ai import goods_auction as GA
from mods.smart_ai import motion

from . import genome as G
from . import valuation as v

FULL_CLOCK = 0x46
PUSH_PATIENCE = 120
FEW_MULES = 6
SAFE_TICKS = 10


def auction_state(auction, strategy) -> dict:
    """What one strategy keeps during one auction, kept on the auction itself
    (an id() would be reused by a later auction)."""
    states = auction.__dict__.get("_strategy_state")
    if states is None:
        states = auction.__dict__["_strategy_state"] = {}
    state = states.get(id(strategy))
    if state is None:
        state = states[id(strategy)] = {}
    return state


@dataclass
class Plan:
    sell: bool
    units: int = 0
    store_units: int = 0
    reservation: int = 0
    mode: str = "trade"           # trade, corner, squeeze, speculate


def store_lines(auction) -> tuple[int, int]:
    price = auction.colony.store.price[Good(auction.good)]
    step = A.PRICE_STEP_TABLE[auction.good]
    if auction.good >= 2:
        bid = price & 0xFFFC if step != 1 else price
        bid = max(bid, step * 4)
    else:
        bid = price - 15
    return bid, bid + 35 * step


def shortfall(auction, r: int) -> int:
    return max(0, auction.need[r] - auction._goods(r))


def price_at(auction, y: int) -> int:
    if y > auction.bottom_y:
        return auction.store_bid - ((y - auction.bottom_y + 1) // 2) * auction.price_step
    return auction._y_to_price(y)


PLAN_VARIED = ("plan_switch", "plan_short_energy", "plan_short_food", "plan_smithore_now", "plan_keep")


class GenomeStrategy(ComputerStrategy):
    """A computer player driven by a genome (see the module docstring)."""

    def __init__(self, genes: dict | None = None, seed: int = 0, variability: float = 0.0, name: str = "",
                 liveliness: float | None = None):
        self.g = G.clip(genes or {})
        self.name = name
        self.rng = random.Random(seed)
        self.noise = max(self.g["noise"], variability)
        if variability > 0 and self.g.get("adaptive", 0) > 0.5:
            # (a game's own variation of the planner's knobs: two copies of one
            #  personality do not plan alike; drawn from its own generator)
            self.g = G.clip({**self.g, **{k: self.g[k] * (1 + self.rng.uniform(-variability, variability))
                                          for k in PLAN_VARIED}})
        # how it walks on the goods-auction board (mods/smart_ai/motion.py; < 0: as the moves say)
        self.liveliness = motion.LIVELINESS if liveliness is None else liveliness

    def jitter(self, value: float) -> float:
        if self.noise <= 0:
            return value
        return value * (1 + self.rng.uniform(-self.noise, self.noise))

    def assay_plot(self, colony, player):
        """With ``crystite_insight``: the soil sample that tells most (the cunning
        computer's choice, mods/smart_ai/crystite.py); else the original's."""
        if self.g.get("crystite_insight", 0) <= 0.5:
            return None
        from mods.smart_ai import crystite
        return crystite.best_assay(colony, player) or self.PASS

    def species(self, colony, player):
        """The genome's species (None: Mechtron, as the game gives a computer)."""
        chosen = Species(self.g["species"])
        return None if chosen is Species.MECHTRON else chosen

    # ---------------------------------------------------------------- development
    def land_grant_plot(self, colony, player, from_plot):
        holdings = colony.holdings()
        needs = v.Needs(colony, holdings, player, self.g)
        best, choice = -1e9, None
        deny = self.g.get("deny_share", 0)
        rivals = [q for q in colony.players if q is not player] if deny > 0.02 else []
        lead_deny = self.g.get("leader_deny", 0)
        leader = None
        if lead_deny > 0.02:
            others = [q for q in colony.players if q is not player]
            leader = max(others, key=lambda q: (q.money + sum(1 for _ in q.plots) * v.LAND_VALUE, -q.number))
        cache: dict = {}
        for plot in colony.all_plots()[from_plot.index:]:
            if not plot.is_free:
                continue
            worth = v.plot_worth(colony, player, plot, self.g, holdings, needs)
            worth += v.cluster_worth(colony, player, plot, self.g, holdings, needs, cache)
            if rivals:
                rival = max(v.plot_worth(colony, q, plot, self.g, holdings) for q in rivals)
                worth += deny * max(0.0, rival - v.LAND_VALUE)
            if leader is not None:
                worth += lead_deny * max(0.0, v.plot_worth(colony, leader, plot, self.g, holdings) - v.LAND_VALUE)
            worth = self.jitter(worth) - self.g["walk_penalty"] * distance_to_town(plot)
            if worth > best:
                best, choice = worth, plot
        return choice

    def mule_move(self, colony, player, done):
        g = self.g
        if len(done) >= g["installs_per_turn"]:
            return self.PASS
        if g.get("adaptive", 0) > 0.5:
            return self._planned_move(colony, player, done)
        store = colony.store
        left = v.rounds_left(colony) * g["horizon"]
        if left <= 0:
            return self.PASS
        holdings = colony.holdings()
        needs = v.Needs(colony, holdings, player, g)
        mule_price = store_rules.mule_price(colony, player)
        mules = holdings.mule_total[player.number]
        fill_first = g.get("fill_first", 0) > 0.5
        best, choice = 0.0, None
        best_new, choice_new = 0.0, None
        for plot in player.plots:
            if plot in done or plot.is_town:
                continue
            new_mule = plot.outfit is None
            if new_mule and (store.mules == 0 or mules >= g["max_mules"]):
                continue
            current = 0.0
            if not new_mule:
                current = v.mule_value_per_round(colony, holdings, needs, plot, plot.outfit, player, g,
                                                 replacing=plot.outfit)
            for good in v.GOODS_BY_PRICE:
                if good is plot.outfit or not v.can_mine(colony, plot, good):
                    continue
                paid = store.outfit_price[good] + (mule_price if new_mule else 0)
                if player.money - paid < (g["dev_cash_keep"] if new_mule else 0):
                    continue
                value = v.mule_value_per_round(colony, holdings, needs, plot, good, player, g,
                                               replacing=plot.outfit)
                scored_back = (v.land_score_of_outfit(colony, good) - v.land_score_of_outfit(colony, plot.outfit)
                               + (store.mule_value if new_mule else 0))
                gain = self.jitter((value - current) * left) - (paid - scored_back)
                if not new_mule:
                    gain -= g["reoutfit_margin"]
                elif gain < g["mule_min_gain"]:
                    continue
                if gain > best:
                    best, choice = gain, (plot, good)
                if new_mule and gain > best_new:
                    best_new, choice_new = gain, (plot, good)
        if fill_first and choice_new is not None:
            return choice_new
        if choice is not None and choice[0].outfit is not None:
            self.reoutfits = getattr(self, "reoutfits", 0) + 1      # (counted for the reports)
        return choice or self.PASS

    def _planned_move(self, colony, player, done):
        """The adaptive development (gene ``adaptive``): the cunning computer's
        whole-farm planner (mods/smart_ai/planner.py) with this genome's
        settings - each turn the farm is re-planned from the forecast prices
        and shortages, the crystite estimates and the learning curve, so the
        focus moves with the game (energy when the colony will be short,
        smithore when it is dear, crystite on good crystite land) and a
        M.U.L.E. is re-outfitted when the gain over the rounds left beats the
        outfit, the land score lost and ``plan_switch``."""
        from mods.smart_ai import planner
        from mods.smart_ai import valuation as sv
        g = self.g
        saved = (planner.SWITCH_MARGIN, planner.FOOD_SAFETY, planner.ENERGY_SAFETY, planner.SMITHORE_NOW_WEIGHT,
                 sv.SHORT_FOOD_PREMIUM, sv.SHORT_ENERGY_PREMIUM)
        planner.SWITCH_MARGIN, planner.FOOD_SAFETY = int(g["plan_switch"]), int(g["plan_food_safety"])
        planner.ENERGY_SAFETY, planner.SMITHORE_NOW_WEIGHT = int(g["plan_energy_safety"]), g["plan_smithore_now"]
        sv.SHORT_FOOD_PREMIUM, sv.SHORT_ENERGY_PREMIUM = int(g["plan_short_food"]), int(g["plan_short_energy"])
        try:
            choice = planner.next_move(colony, player, done, int(g["plan_keep"]))
        finally:
            (planner.SWITCH_MARGIN, planner.FOOD_SAFETY, planner.ENERGY_SAFETY, planner.SMITHORE_NOW_WEIGHT,
             sv.SHORT_FOOD_PREMIUM, sv.SHORT_ENERGY_PREMIUM) = saved
        if choice is None:
            return self.PASS
        plot, good = choice
        if plot.outfit is None and colony.holdings().mule_total[player.number] >= g["max_mules"]:
            return self.PASS
        if plot.outfit is not None:
            self.reoutfits = getattr(self, "reoutfits", 0) + 1
        return choice

    # ---------------------------------------------------------------- land auctions
    def _genuine_limit(self, auction, p: int) -> int:
        colony: Colony = auction.colony
        player = colony.players[p]
        g = self.g
        worth = self.jitter(v.plot_worth(colony, player, auction.plot, g) + v.cluster_worth(colony, player,
                                                                                            auction.plot, g))
        share = g["land_share"]
        late = g.get("land_late", 0.0)
        if late:
            share = max(0.0, share * (1 + late * (colony.round - 6.5) / 5.5))
        worth = min(worth, LAND_VALUE - g["land_margin"]) + max(0.0, worth - LAND_VALUE) * share
        keep = colony.store.mule_price + 100 + g["land_reserve"]
        if g.get("unmuled_reserve", 0) > 0.5:
            empty = sum(1 for q in player.plots if q.outfit is None and not q.is_town)
            keep += empty * (colony.store.mule_price + colony.store.outfit_price[Good.FOOD])
        return int(max(0, min(worth, player.money - keep)))

    def _rival_limit(self, auction, r: int) -> int:
        """What we think bidder `r` pays at most (worked out once an auction:
        nobody's money changes while it runs)."""
        cache = auction_state(auction, self).setdefault("rivals", {})
        if r not in cache:
            cache[r] = self._rival_limit_now(auction, r)
        return cache[r]

    def _rival_limit_now(self, auction, r: int) -> int:
        colony = auction.colony
        player = colony.players[r]
        if player.is_computer and auction.strategies[r] is None:
            left = (colony.last_round - colony.round) & 0xFF
            worth = auction.values[r] - 12 * left
            return max(0, min(worth, player.money - 0x190 - 0x80))
        worth = v.plot_worth(colony, player, auction.plot, G.defaults())
        return int(max(0, min(worth, player.money - 150)))

    def land_auction_limit(self, auction, p, spendable):
        limit = self._genuine_limit(auction, p)
        ceiling = limit
        if self.g["land_bluff"] > 0:
            for r in range(auction.n):
                if r == p or r == auction.trade_seller or r == auction.selling_player:
                    continue
                ceiling = max(ceiling, int(self._rival_limit(auction, r) * self.g["land_bluff"]))
        ceiling = max(0, min(ceiling, auction.colony.players[p].money - 1))
        auction_state(auction, self)["land"] = (limit, ceiling)
        return ceiling

    def land_auction_move(self, auction, p):
        state = auction_state(auction, self).get("land")
        if state is None:
            return None
        limit, _ceiling = state
        y = auction.y
        price = auction._y_to_price(y[p])
        up_price = auction._y_to_price(y[p] - 2)
        leader = auction.buyer
        ticks = auction.time_left if not auction.time_left & 0x80 else 0
        if leader == p:
            if price > limit:
                return A.DOWN
            for r in range(auction.n):
                if r == p or auction.out[r] or r == auction.trade_seller:
                    continue
                gap = y[r] - y[p]
                if 0 <= gap <= 2 and auction._y_to_price(y[p] - 2) <= limit:
                    return A.UP
            return A.STILL if y[p] >= A.LAND_PRIVATE_Y else A.DOWN
        if up_price <= limit:
            return A.UP
        drop = A.DOWN if y[p] < A.LAND_BID_LINE_Y else A.STILL
        if leader < 0 or self.g["land_bluff"] <= 0:
            return drop
        if up_price > self._rival_limit(auction, leader) * self.g["land_bluff"] or ticks < SAFE_TICKS:
            return drop
        return A.UP if y[p] - y[leader] > 2 else A.STILL

    # ---------------------------------------------------------------- goods auctions
    def plan_goods(self, auction, p):
        colony = auction.colony
        good = Good(auction.good)
        memory = v.memory(colony)
        if good is Good.CRYSTITE and memory.get("crystite_round") != colony.round:
            memory["crystite_round"] = colony.round
            memory["crystite_seen"].append(colony.store.price[good])
        memory.setdefault(("price", auction.good, colony.round), colony.store.price[good])
        plan = self._plan(auction, p)
        walker = None
        if self.liveliness is not None and self.liveliness >= 0:
            seed = motion.game_seed(colony)
            calm = (self.g["sell_patience"] - 0.3) / 2.7
            greed = self.g["mineral_markup"] / 30
            walker = motion.Walker(auction, p, motion.temperament(seed, p, self.liveliness, calm, greed), seed)
        watch = GA.BidWatch() if self.g.get("bid_wait", 0) > 0.5 else None
        auction_state(auction, self)["trade"] = [plan, 0, 0, 0, walker, watch, 0]
        auction.role[p] = 1 if plan.sell else 0
        auction.wants[p] = plan.units

    def _corner_units(self, auction, p: int) -> int:
        colony = auction.colony
        if auction.good >= 2 or colony.round >= colony.last_round or self.g["corner"] <= 0.02:
            return 0
        stock = colony.store.stock[Good(auction.good)]
        if stock == 0:
            return 0
        rivals = [r for r in range(auction.n) if r != p]
        rivals_short = sum(shortfall(auction, r) for r in rivals)
        before = v.memory(colony).get(("price", auction.good, colony.round - 1))
        rising = before is not None and colony.store.price[Good(auction.good)] > before
        slack = 4 + (4 if rising else 0)
        if rivals_short == 0 or stock > rivals_short + slack:
            return 0
        _bid, ask = store_lines(auction)
        if stock * ask > self.g["corner"] * colony.players[p].money:
            return 0
        return stock

    def _plan(self, auction, p: int) -> Plan:
        g = self.g
        colony = auction.colony
        player = colony.players[p]
        good = Good(auction.good)
        have = auction._goods(p)
        last = colony.round >= colony.last_round
        bid, ask = store_lines(auction)
        price = colony.store.price[good]
        if good < 2:
            safety = g["food_safety"] if good is Good.FOOD else g["energy_safety"]
            keep = auction.need[p] + min(safety, 1 + safety // 2)
            if good is Good.FOOD:
                if colony.round % 4 == 0:
                    keep += 1
                keep = max(0, keep - g["food_sell_deep"])
            surplus = have - keep
            cornered = self._corner_units(auction, p)
            if cornered:
                return Plan(False, cornered + max(0, -surplus), reservation=ask, mode="corner")
            if surplus > 0:
                if last:
                    return Plan(True, surplus, 0, reservation=price + 1)
                squeeze = (not colony.store.stock[good]
                           and any(shortfall(auction, r) for r in range(auction.n) if r != p))
                return Plan(True, surplus, surplus, reservation=bid, mode="squeeze" if squeeze else "trade")
            if surplus < 0 and not last:
                return Plan(False, -surplus, reservation=ask)
            return Plan(True, 0)
        if last:
            return Plan(True, have, 0, reservation=price + g["mineral_markup"]) if have else Plan(False, 0)
        hold = self.jitter(v.mineral_hold_value(colony, good, g))
        spare = player.money - g["cash_target"]
        if hold > bid + g["spec_edge"] and spare > 0 and g["spec_budget"] > 0.02:
            most = int(hold - g["spec_edge"])
            units = min(50 - have, int(spare * g["spec_budget"]) // max(1, most))
            if units > 0:
                return Plan(False, units, reservation=most, mode="speculate")
        if have == 0:
            return Plan(False, 0)
        cash_units = -(-(g["cash_target"] - player.money) // max(1, bid)) if player.money < g["cash_target"] else 0
        store_units = max(cash_units, have - 50, 0)
        if bid >= hold * g["mineral_sell_ratio"]:
            store_units = have
        if (good is Good.SMITHORE and g["ore_starve"] > 0.5 and colony.store.mules < FEW_MULES
                and player.money >= g["cash_target"] // 2):
            store_units = max(0, have - 50)
        reservation = max(bid + g["mineral_markup"], int(hold * g["mineral_sell_ratio"]))
        return Plan(True, have, min(have, store_units), reservation=reservation)

    def goods_move(self, auction, p):
        state = auction_state(auction, self).get("trade")
        if state is None:
            return None
        plan = state[0]
        if not state[1]:
            state[1] = auction.store_ask
            state[2], state[3] = auction.base_price, auction.frames
        f = max(0.0, min(1.0, (auction.time_left if not auction.time_left & 0x80 else 0) / FULL_CLOCK))
        traded = auction.units[p]
        walker, watch = state[4], state[5]
        if watch is not None:
            watch.observe(auction)
        state[6] = 0                        # (motion.HURRY / LIMIT: set by _sell / _buy)
        if plan.sell:
            want = self._sell(auction, p, plan, state, traded, f)
        else:
            want = self._buy(auction, p, plan, traded, f)
        if walker is None:
            return want
        return walker.step(auction, p, want, state[6])

    @staticmethod
    def _lean(state, auction, f: float) -> float:
        return state[4].lean(auction, f) if state is not None and state[4] is not None else 0.0

    def _sell(self, auction, p, plan: Plan, state, traded: int, f: float) -> int:
        y = auction.y[p]
        if auction.out[p] or traded >= plan.units or plan.units == 0:
            return A.UP if y > A.SELLER_START_Y else A.STILL
        step = auction.price_step
        to_store = traded < plan.store_units
        floor = auction.store_bid if to_store else max(plan.reservation, auction.store_bid)
        if plan.mode == "squeeze" and auction.store_empty:
            target = max(floor, int(state[1] + self.g["squeeze_premium"] * f))
            top_line = auction._y_to_price(A.STORE_ASK_Y)
            if auction.base_price != state[2]:
                state[2], state[3] = auction.base_price, auction.frames
            pushing = auction.frames - state[3] < PUSH_PATIENCE
            if top_line >= target or not pushing:
                target = min(target, top_line)
        else:
            top = auction._y_to_price(A.SELLER_START_Y)
            target = max(floor, floor + (top - floor) * f ** self.g["sell_patience"] + self._lean(state, auction, f))
        here = price_at(auction, y)
        if p == auction.asker and auction.trade_kind in (1, 0x80) and here >= floor:
            return A.STILL
        if plan.mode == "trade" and state[5] is not None and state[5].holds(auction, p, plan.units - traded, state[4]):
            target = max(target, here)          # bids climbing: let them (smart_ai BidWatch)
        if here + step <= target and here < floor and y > A.SELLER_START_Y:
            state[6] = motion.LIMIT             # below the least it takes: up at once
        return GA.seller_step(auction, y, here, target, floor, step)

    def _buy(self, auction, p, plan: Plan, traded: int, f: float) -> int:
        y = auction.y[p]
        if auction.out[p] or auction.broke[p] or traded >= plan.units or plan.units == 0:
            if auction.out[p]:
                auction.allowed[p] = A.DOWN
            return A.DOWN if y < A.BUYER_START_Y else A.STILL
        step = auction.price_step
        most = min(plan.reservation, auction.spendable[p])
        sellers = any(auction.seller[r] and not auction.out[r] for r in range(auction.n) if r != p)
        store_has = not auction.store_empty
        if plan.mode == "corner" or (store_has and not sellers):
            target = most
        elif store_has and auction.colony.store.stock[Good(auction.good)] <= auction.total_short + plan.units:
            target = most
        else:
            target = auction.store_bid + (most - auction.store_bid) * (1 - f) ** self.g["buy_patience"]
            target = min(most, target - self._lean(auction_state(auction, self).get("trade"), auction, f))
        here = price_at(auction, y)
        if p == auction.buyer and auction.trade_kind in (1, 0xFF):
            return A.STILL if here <= most else A.DOWN
        state = auction_state(auction, self).get("trade")
        if state is not None and here > most:
            state[6] = motion.LIMIT             # above the most it pays: down at once
        elif state is not None and plan.mode == "corner":
            state[6] = motion.HURRY             # buy the store out first thing
        return GA.buyer_step(auction, y, here, target, most, step)
