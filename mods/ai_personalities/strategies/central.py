"""The Colony Director: one controller plays every seat it is given, for the
colony's final total (the sum of all players' scores).

Every Director seat is a ``CentralStrategy``; the seats of one game share one
``Director`` (kept on the colony), which sees all players' private state and
plans jointly. Seats that are not Director seats are treated as uncontrolled
(their moves are not planned, only expected).

What the Director plans (the rest - land grants and the development turn -
is each seat's network, the Colony Builder's by default):

* Land auctions - one bidder: the Director seat with the lowest score bids,
  the other Director seats stay out, so a plot goes for its first price and
  no money leaves the colony. With uncontrolled bidders at the table the
  bidder bids as its network says.
* Food and energy - every Director seat keeps its need (and a margin); seats
  with a surplus give it to seats short of it in the auction (a trade inside
  the colony: the money only moves between players), the rest of the surplus
  goes to the store, a colony shortage is bought from the store. The last
  round: nothing is sold (held goods score at the store's price, the store's
  bid is below it).
* Smithore - the store's smithore price follows supply (half the store's
  smithore plus its M.U.L.E.s) against demand (the plots wanting M.U.L.E.s):
  from round ``squeeze`` the Director sells the store only what keeps its
  supply at most ``supply`` after the M.U.L.E.s the colony will buy, so the
  price climbs (to $250) and every unit held scores at it. Seats over the
  50-unit spoilage line pass smithore to seats with room.
* Crystite (Tournament) - its price is drawn anew each round (50-149):
  sold to the store at ``cry_sell`` or more, else held (the part above 50
  that would spoil is sold); the last round: held.

Options (``options``, all numbers; tools/central/*): see ``DEFAULTS``.
"""
from __future__ import annotations

from dataclasses import dataclass

from mule_game import modding
from mule_game.world import auction as A
from mule_game.world.model import Good

from .neural_full import NeuralFullStrategy
from .strategy import GenomeStrategy, Plan, store_lines

SPOIL = 50
DEFAULTS = {
    "land": 1,           # one bidder among the Director's seats
    "fe": 1,             # food/energy planned by the Director (0: each seat's network)
    "fe_margin": 1,      # units kept over the need
    "fe_gap": 1,         # trades inside the colony this many price steps below the store's ask
    "wash": 6,           # units traded inside the colony to lift the mean price (0: none)
    "fe_store": 0,       # the surplus to the store when nobody of ours is short
    "squeeze": 3,        # first round of the smithore squeeze (0: never; each seat's network sells)
    "supply": 0,         # the store's smithore supply aimed at after the colony's M.U.L.E. buys
    "spoil_sell": 0,     # 1: smithore that would spoil is sold to the store even in the squeeze
    "cry_sell": 0,       # crystite sold at this price or more (0: each seat's network)
    "hold_last": 1,      # the last round: hold every good
    "ratio": 16,         # (squeeze) a new M.U.L.E. only if the store's smithore ratio stays at least this
    "keep_empty": 2,     # (squeeze) the demand kept for the store's price: free or empty plots
    "hunt": 1,           # (only with the game's WAMPUS HUNT switch on) hunt the wampus after the errands
    "hunt_min": 4,       # time units left at which it stops hunting (and goes to the pub)
    "hunt_max": 99,      # catches a turn at most
    "pump": 4,           # (last round, not Beginner) food/energy units sold at the pushed-up price (0: no pump)
    "pump_beg": 1,       # the last-round pump on Beginner too
    "pump_end": 1,       # auction clock ticks left when the pump's seller comes down
    "pump_all": 0,       # from this round (0: never) every food/energy auction is pumped, the surplus sold high
    "pump_end_all": 20,  # (pump_all) clock ticks left when the sellers come down
    "convert": 3,        # (squeeze) re-outfits a turn at most: smithore that would spoil -> energy, and back
    "convert_slack": 4,  # smithore a round that may spoil before converting
    "e_val": 200,        # what a unit of energy held to the end is taken to score
    "board": 0,          # 1: the network's in-auction head moves the Director's goods trades too
}


@dataclass
class Staged(Plan):
    """A sale in two parts: ``first`` units inside the colony at ``hi`` or more, then
    the rest to the store (down to its bid)."""
    first: int = 0
    hi: int = 0
    bid: int = 0

    def phase(self, traded: int) -> Plan:
        if traded < self.first:
            return Plan(True, self.first, 0, reservation=self.hi)
        return Plan(True, self.units, self.units, reservation=self.bid)


@dataclass
class Pump(Plan):
    """(The last round, Standard/Tournament) lifting the store's food/energy price, which
    is the mean trade price of the auction: the buyer buys out the store, then stands at
    the top pushing up (the scale rises a step every board move while the store is
    empty); near the end the seller comes down and sells it ``units`` at the top."""
    end: int = 6                 # clock ticks left when the seller comes down


def director(colony) -> "Director":
    d = colony.__dict__.get("_central_director")
    if d is None:
        d = colony.__dict__["_central_director"] = Director(colony)
    return d


def _score(colony, player, holdings):
    from mule_game.world import scoring
    return scoring.player_score(colony, player, holdings).total


class Director:
    """The joint plan of one colony's Director seats."""

    def __init__(self, colony):
        self.colony = colony
        self.options = dict(DEFAULTS)
        self._seats = None

    # -- who is ours
    def seats(self) -> list[int]:
        if self._seats is None:
            self._seats = [pl.number for pl in self.colony.players
                           if isinstance(modding.computer_strategy(self.colony, pl), CentralStrategy)]
        return self._seats

    def opt(self, key):
        return self.options.get(key, DEFAULTS.get(key))

    # -- land auctions
    def land_bidder(self, auction) -> int | None:
        """The one Director seat that bids (the lowest score; ties: the lowest number)."""
        colony = self.colony
        h = colony.holdings()
        ours = [p for p in self.seats() if p != auction.selling_player]
        if not ours:
            return None
        return min(ours, key=lambda q: (_score(colony, colony.players[q], h), q))

    def land_alone(self, auction) -> bool:
        """Every bidder at this auction is a Director seat."""
        ours = set(self.seats())
        return all(r in ours for r in range(auction.n) if r != auction.selling_player)

    # -- goods auctions
    def goods_plans(self, auction) -> dict | None:
        key = "_central_plans"
        plans = auction.__dict__.get(key, False)
        if plans is False:
            plans = auction.__dict__[key] = self._make_plans(auction)
        return plans

    def _make_plans(self, auction) -> dict | None:
        colony = self.colony
        g = Good(auction.good)
        ours = self.seats()
        have = {p: auction._goods(p) for p in ours}
        last = colony.round >= colony.last_round
        if last and self.opt("pump") and g < 2 and (colony.level > 0 or self.opt("pump_beg")) and len(ours) > 1:
            return self._pump_plans(auction, g, ours, have)
        if last and self.opt("hold_last"):
            return {p: Plan(True, 0) for p in ours}
        if g < 2:
            if not self.opt("fe"):
                return None
            pa = int(self.opt("pump_all"))
            if pa and colony.round >= pa and colony.level > 0 and len(ours) > 1:
                plans = self._pump_round(auction, g, ours, have)
                if plans is not None:
                    return plans
            return self._fe_plans(auction, g, ours, have)
        if g is Good.SMITHORE:
            k = self.squeeze_round()
            if k and colony.round >= k:
                return self._ore_plans(auction, ours, have)
            return None
        if self.opt("cry_sell"):
            return self._cry_plans(auction, ours, have)
        return None

    def _fe_plans(self, auction, g, ours, have) -> dict:
        """Food or energy: shortages covered inside the colony at a high price (the
        store's price after the auction is the mean trade price, and money moving
        between the colony's players costs it nothing), ``wash`` more units traded
        inside it to lift that mean; the surplus to the store (``fe_store``) only
        when nobody of ours is short."""
        colony = self.colony
        last = colony.round >= colony.last_round
        bid, ask = store_lines(auction)
        step = max(1, auction.price_step)
        hi = ask - int(self.opt("fe_gap")) * step
        keep = {p: (0 if last else auction.need[p] + int(self.opt("fe_margin"))) for p in ours}
        surplus = {p: have[p] - keep[p] for p in ours}
        give = sum(max(0, s) for s in surplus.values())
        want = sum(max(0, -s) for s in surplus.values())
        plans = {p: Plan(True, 0) for p in ours}
        money = {p: colony.players[p].money for p in ours}
        store_ok = bool(self.opt("fe_store")) and not last
        if want:
            inside = min(give, want)
            left = inside
            for p in sorted(ours, key=lambda q: -surplus[q]):
                if surplus[p] > 0:
                    k = min(surplus[p], left)
                    left -= k
                    rest = surplus[p] - k if store_ok else 0
                    if k or rest:
                        plans[p] = Staged(True, k + rest, rest, reservation=hi, first=k, hi=hi, bid=bid)
            for p in ours:
                if surplus[p] < 0:
                    # (what the colony lacks: from the store, at its price)
                    plans[p] = Plan(False, -surplus[p], reservation=ask if give < want else hi, mode="corner")
            return plans
        wash = int(self.opt("wash"))
        sellers = sorted((p for p in ours if surplus[p] > 0), key=lambda q: -surplus[q])
        if wash and sellers and len(ours) > 1:
            s = sellers[0]
            b = max((p for p in ours if p != s), key=lambda q: (money[q], -q))
            k = min(wash, surplus[s], money[b] // max(1, hi))
            if k > 0:
                rest = surplus[s] - k if store_ok else 0
                plans[s] = Staged(True, k + rest, rest, reservation=hi, first=k, hi=hi, bid=bid)
                plans[b] = Plan(False, k, reservation=hi, mode="corner")
                if store_ok:
                    for p in sellers[1:]:
                        if p != b:
                            plans[p] = Plan(True, surplus[p], surplus[p], reservation=bid)
                return plans
        if store_ok:
            for p in sellers:
                plans[p] = Plan(True, surplus[p], surplus[p], reservation=bid)
        return plans

    def _pump_plans(self, auction, g, ours, have) -> dict:
        colony = self.colony
        plans = {p: Plan(True, 0) for p in ours}
        seller = max(ours, key=lambda q: (have[q], -q))
        if have[seller] == 0:
            return plans
        buyer = max((q for q in ours if q != seller), key=lambda q: (colony.players[q].money, -q))
        k = min(have[seller], int(self.opt("pump")))
        stock = colony.store.stock[g]
        plans[seller] = Pump(True, k, 0, end=int(self.opt("pump_end")))
        plans[buyer] = Pump(False, stock + k, 0, end=int(self.opt("pump_end")))
        return plans

    def _pump_round(self, auction, g, ours, have) -> dict | None:
        """A round's food/energy auction with nobody of ours short: pump the price up (as
        ``_pump_plans``), then the surplus goes to the store at its raised bid."""
        colony = self.colony
        keep = {p: auction.need[p] + int(self.opt("fe_margin")) for p in ours}
        surplus = {p: have[p] - keep[p] for p in ours}
        if any(s < 0 for s in surplus.values()):
            return None
        seller = max(ours, key=lambda q: (surplus[q], -q))
        if surplus[seller] <= 0:
            return None
        buyer = max((q for q in ours if q != seller), key=lambda q: (colony.players[q].money, -q))
        k = min(surplus[seller], int(self.opt("pump")))
        stock = colony.store.stock[g]
        end = int(self.opt("pump_end_all"))
        plans = {p: Plan(True, 0) for p in ours}
        plans[seller] = Pump(True, surplus[seller], 0, end=end)
        plans[buyer] = Pump(False, stock + k, 0, end=end)
        for p in ours:
            if p not in (seller, buyer) and surplus[p] > 0:
                plans[p] = Pump(True, surplus[p], 0, end=end)
        return plans

    def _mules_next(self, ours) -> int:
        """M.U.L.E.s the colony's seats will likely buy next development: their empty plots
        and the plots they get next round (a grant each, about one auction)."""
        colony = self.colony
        empty = sum(1 for pl in colony.all_plots()
                    if pl.owner is not None and pl.owner.number in ours and pl.outfit is None and not pl.is_town)
        free = len(colony.free_plots())
        new = min(free, len(ours) + 1)
        keep = max(0, int(self.opt("keep_empty")) - min(free - new, 4))      # (plots left empty: the demand)
        return max(0, empty + new - keep)

    def _ore_plans(self, auction, ours, have) -> dict:
        colony = self.colony
        st = colony.store
        bid, ask = store_lines(auction)
        ore, mules = st.stock[Good.SMITHORE], st.mules
        buys = self._mules_next(ours)
        target = int(self.opt("supply"))
        # after the auction the store makes M.U.L.E.s of pairs (up to its capacity); next
        # development the colony buys ``buys``: supply then = ore left / 2 + mules left
        allow = max(0, 2 * (target + buys - mules) - ore)
        allow -= allow & 1                       # (pairs: an odd unit stays in the store as supply)
        over = {p: max(0, have[p] - SPOIL) for p in ours}
        room = {p: max(0, SPOIL - have[p]) for p in ours}
        spoil = sum(over.values())
        moved = min(spoil, sum(room.values()))
        spoil -= moved
        if self.opt("spoil_sell"):
            allow = max(allow, spoil)
        plans = {}
        # store sales from the biggest holders; transfers from those over the line to those with room
        sell = {p: 0 for p in ours}
        left = allow
        for p in sorted(ours, key=lambda q: -have[q]):
            take = min(have[p], left)
            sell[p] = take
            left -= take
        give = {p: max(0, over[p] - sell[p]) for p in ours}
        give_total = sum(give.values())
        for p in ours:
            if sell[p] or give[p]:
                plans[p] = Plan(True, sell[p] + give[p], sell[p], reservation=bid + 4 * auction.price_step)
            elif room[p] and give_total and have[p] < SPOIL:
                plans[p] = Plan(False, min(room[p], give_total), reservation=bid + 8 * auction.price_step)
            else:
                plans[p] = Plan(True, 0)
        return plans

    def squeeze_round(self) -> int:
        """The first round of the smithore squeeze (0: none). Not on Beginner: its store
        starts every development with 25 M.U.L.E.s and no smithore."""
        if self.colony.level == 0 or not self.all_computers():
            return 0
        return int(self.opt("squeeze"))

    def all_computers(self) -> bool:
        """Every computer at the table is a Director seat (another computer would sell
        the store the smithore the squeeze keeps from it)."""
        ours = set(self.seats())
        return all(pl.number in ours for pl in self.colony.players if pl.is_computer)

    # -- M.U.L.E.s and the smithore price
    def store_ratio(self, bought: int = 0) -> int:
        """The smithore supply-and-demand ratio the store will use (before its 2..24 limit)
        if the colony buys ``bought`` more M.U.L.E.s (each fills an empty owned plot)."""
        colony = self.colony
        st = colony.store
        empty = sum(1 for pl in colony.all_plots() if pl.owner is not None and pl.outfit is None and not pl.is_town)
        demand = min(min(len(colony.free_plots()), 4) + empty - bought, 8)
        supply = max(1, (st.stock[Good.SMITHORE] >> 1) + st.mules - bought)
        return max(0, demand) * 8 // supply

    # -- re-outfits for the squeeze: smithore that would spoil made into energy, and back
    def conversion(self, player, done):
        """(Option ``convert``) a re-outfit for this seat now, or None. Before the last
        round, while the colony's smithore would spoil (its seats hold 50 each), its
        smithore M.U.L.E.s that make energy nearly as well make energy instead (held, a
        quarter lost a round, scored at the last round's pumped price); in the last round
        energy M.U.L.E.s the colony does not need go back to smithore where they make more."""
        n_max = int(self.opt("convert"))
        if not n_max or not self.squeeze_round() or self.colony.round < self.squeeze_round():
            return None
        colony = self.colony
        if sum(1 for pl in done if pl is not None) >= n_max:
            return None
        from mule_game.world import production as PR
        st = colony.store
        h = colony.holdings()
        ours = self.seats()
        p = player.number
        money = player.money
        last = colony.round >= colony.last_round
        e_val = float(self.opt("e_val"))
        done_set = {pl.index for pl in done if pl is not None}
        cands = []
        if not last:
            held = sum(min(SPOIL, colony.players[q].goods[Good.SMITHORE]) for q in ours)
            room = SPOIL * len(ours) - held + 2 * self._mules_next(ours)
            make = sum(PR.plot_output(colony, h, pl, Good.SMITHORE, pl.owner.number)
                       for pl in colony.all_plots()
                       if pl.owner is not None and pl.owner.number in ours and pl.outfit is Good.SMITHORE)
            if make <= room + int(self.opt("convert_slack")):
                return None
            if money < st.outfit_price[Good.ENERGY] + 50:
                return None
            decay = 0.75 ** (colony.last_round - colony.round)
            for pl in player.plots:
                if pl.outfit is not Good.SMITHORE or pl.index in done_set:
                    continue
                ore = PR.plot_output(colony, h, pl, Good.SMITHORE, p)
                en = PR.plot_output(colony, h, pl, Good.ENERGY, p)
                gain = en * e_val * decay * 1.5 - st.outfit_price[Good.ENERGY] - 25
                if gain > 0:
                    cands.append((-(en - 0.5 * ore), pl, Good.ENERGY))
        else:
            need = h.energy_users(player) + 1 - player.goods[Good.ENERGY]
            energy_mules = [pl for pl in player.plots if pl.outfit is Good.ENERGY and pl.index not in done_set]
            spare = len(energy_mules) - max(0, need // 3 + 1)
            if spare <= 0 or money < st.outfit_price[Good.SMITHORE] + 50:
                return None
            price = st.price[Good.SMITHORE]
            for pl in energy_mules:
                ore = PR.plot_output(colony, h, pl, Good.SMITHORE, p)
                en = PR.plot_output(colony, h, pl, Good.ENERGY, p)
                gain = ore * price + 25 - en * e_val - st.outfit_price[Good.SMITHORE]
                if gain > 0 and PR is not None and pl.is_river is False:
                    cands.append((-gain, pl, Good.SMITHORE))
        if not cands:
            return None
        cands.sort(key=lambda c: (c[0], c[1].index))
        return cands[0][1], cands[0][2]

    def _cry_plans(self, auction, ours, have) -> dict:
        colony = self.colony
        bid, ask = store_lines(auction)
        price = colony.store.price[Good.CRYSTITE]
        plans = {}
        for p in ours:
            if price >= self.opt("cry_sell"):
                plans[p] = Plan(True, have[p], have[p], reservation=bid) if have[p] else Plan(True, 0)
            elif have[p] > SPOIL:
                plans[p] = Plan(True, have[p] - SPOIL, have[p] - SPOIL, reservation=bid)
            else:
                plans[p] = Plan(True, 0)
        return plans


def _pump_move(auction, p, plan) -> int:
    y = auction.y[p]
    left = auction.time_left if not auction.time_left & 0x80 else 0
    traded = auction.units[p]
    if plan.sell:
        if traded >= plan.units:
            return A.UP if y > A.SELLER_START_Y else A.STILL
        if left > plan.end:
            return A.UP if y > A.SELLER_START_Y else A.STILL
        return A.DOWN
    if traded >= plan.units:
        return A.DOWN if y < A.BUYER_START_Y else A.STILL
    return A.UP


def _nearest(colony, view):
    from mule_game.world import wampus as W
    shape = colony.shape

    def walk(to):
        return W.WALK_FRAMES_COLUMN * abs(to.column - shape.town_column) + W.WALK_FRAMES_ROW * abs(to.row - shape.town_row)
    return min(view.mountains, key=lambda m: (walk(m), m.index))


class CentralStrategy(NeuralFullStrategy):
    """A Director seat: the colony's shared Director decides what it plans,
    this seat's network the rest (see the module docstring)."""

    def __init__(self, net, seed: int = 0, options: dict | None = None, **kw):
        kw.setdefault("teacher_id", "adaptive")
        kw.setdefault("name", "Colony Director")
        super().__init__(net, seed=seed, temperature=kw.pop("temperature", 0.0), **kw)
        self.options = dict(options or {})
        self.board_hold_net = self.board_hold

    def _dir(self, colony) -> Director:
        d = director(colony)
        if self.options:
            d.options.update(self.options)
        return d

    # -- the wampus (asked only with the game's switch on: off by default)
    hunts_wampus = True

    def hunt_wampus(self, colony, player, view):
        d = self._dir(colony)
        if not d.opt("hunt") or view.time_left < d.opt("hunt_min") or view.catches >= d.opt("hunt_max"):
            return None
        if view.seen is not None:
            return view.seen
        if view.at is not None and not view.walking and view.last_seen is not None and view.last_seen is not view.at:
            return view.last_seen
        return view.at or view.last_seen or _nearest(colony, view)

    # -- land auctions
    def land_auction_limit(self, auction, p, spendable):
        d = self._dir(auction.colony)
        if not d.opt("land"):
            return super().land_auction_limit(auction, p, spendable)
        from .strategy import auction_state
        bidder = d.land_bidder(auction)
        st = auction_state(auction, self)
        st["central"] = True
        if p != bidder:
            st["land"] = (0, 0)
            return 0
        if not d.land_alone(auction):
            st["central"] = False
            return super().land_auction_limit(auction, p, spendable)
        money = auction.colony.players[p].money
        limit = max(0, min(1000, money - 1))
        st["land"] = (limit, limit)
        return limit

    def land_auction_move(self, auction, p):
        from .strategy import auction_state
        st = auction_state(auction, self)
        if st.get("central") and p != auction.selling_player:
            return GenomeStrategy.land_auction_move(self, auction, p)
        return super().land_auction_move(auction, p)

    # -- development
    def mule_move(self, colony, player, done):
        """The network's move, with new M.U.L.E.s masked out while one would cost the
        smithore squeeze its price (so the network picks a re-outfit or passes); first
        the Director's re-outfits (``convert``), if any."""
        d = self._dir(colony)
        conv = d.conversion(player, done)
        if conv is not None:
            from mule_game.world import turn as turn_rules
            from .neural_full import INSTALL_WAIT
            clock = self._turn_clock(colony, player, done)
            clock.time -= turn_rules.walk_cost(conv[0], turn_rules.INSTALL_ERRAND)
            clock.frames(INSTALL_WAIT)
            return conv
        k = d.squeeze_round()
        after = d.store_ratio(1) if k and colony.round >= k else 0
        if not k or colony.round < k or after >= d.opt("ratio") or after >= d.store_ratio(0):
            return super().mule_move(colony, player, done)
        from . import neural_full as NF
        orig = NF.develop_mask

        def masked(c, pl, dn):
            m = orig(c, pl, dn)
            for plot in pl.plots:
                if plot.outfit is None:
                    m[plot.index] = False
            return m
        NF.develop_mask = masked
        try:
            return super().mule_move(colony, player, done)
        finally:
            NF.develop_mask = orig

    # -- goods auctions
    def _plan(self, auction, p) -> Plan:
        plans = self._dir(auction.colony).goods_plans(auction)
        if plans is not None and p in plans:
            self._central_auction = id(auction)
            return plans[p]
        self._central_auction = None
        return super()._plan(auction, p)

    def goods_move(self, auction, p):
        if getattr(self, "_central_auction", None) == id(auction) and not self._dir(auction.colony).opt("board"):
            if self.open_auction is not None and self.open_auction[0] == auction.good:
                colony = auction.colony
                g = Good(auction.good)
                self.open_auction = self.open_auction[:5] + (([pl.goods[g] for pl in colony.players],
                                                              [pl.money for pl in colony.players]),)
            from .strategy import auction_state
            state = auction_state(auction, self).get("trade")
            plan = state[0] if state is not None else None
            if isinstance(plan, Pump):
                return self._no_wrap(auction, p, _pump_move(auction, p, plan))
            if isinstance(plan, Staged):
                state[0] = plan.phase(auction.units[p])
                try:
                    move = GenomeStrategy.goods_move(self, auction, p)
                finally:
                    state[0] = plan
            else:
                move = GenomeStrategy.goods_move(self, auction, p)
            return self._no_wrap(auction, p, move)
        return super().goods_move(auction, p)


def strategy_from_file(path: str, seed: int = 0, variability: float = 0.0):
    """A personality file with "strategy": "central": its weights ("weights")
    and the Director's options ("options")."""
    import json
    import os
    from . import neural_full as NF
    with open(path) as f:
        data = json.load(f)
    weights = os.path.join(os.path.dirname(path), data.get("weights", "colony.npz"))
    net = NF._NETS.get(weights)
    if net is None:
        net = NF._NETS[weights] = NF.NumpyNet(weights)
    return CentralStrategy(net, seed=seed, options=data.get("options", {}), name=data.get("name", "Colony Director"))
