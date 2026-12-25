"""``NeuralFullStrategy``: a computer player whose decisions are made by a
neural network (tools/neural_full/ trains it); the code here only builds
what the player can see and carries out the network's choices.

What the network sees (``Observer.observe``) - only public information, what
a human at the table can know or work out:

* **the map** - one token per plot: terrain, place (column, row, steps from
  town), owner (me / each rival), the M.U.L.E. and its good, last output,
  crystite known from assays / guessed / expected from every crystite map
  still possible, each good's base output and the output a M.U.L.E. of it
  would make for me now (learning curve, neighbour bonus), those in dollars
  a round at the forecast prices, which goods may be mined, the neighbours
  (mine / rivals' / free, same terrain free, mine working each good), the
  size of my cluster, whether it is free / up for auction / already worked
  on this turn, and what a trip there costs on the turn clock.
* **the players** - one token each (me first, then the rivals in seat
  order): money, goods, M.U.L.E.s per good, plots, last output, score
  (money / land / goods) and its trend over 3 rounds, rank and turn order,
  energy users, food and energy balance for next round, species, debt, what
  they did at the last auctions (units bought or sold and at what price per
  good) and a running summary of their style (goods mix, land auctions won
  and paid, how much they buy and sell).
* **the colony** - round, rounds left, difficulty, colony size and map,
  food need, the store (price, stock, outfit price, floor per good,
  M.U.L.E.s and their price, the smithore for new M.U.L.E.s), the price
  formula's forecast and the colony's supply-demand balance per good
  (a shortage flag and its depth), pirate odds from the event pool, the
  crystite prices seen, the history of the last 4 rounds' store prices,
  stocks and trades per good, the score gap to the leader.
* **the decision** - which one (land grant, a development step, a soil
  sample, a land-auction limit, a goods-auction plan and its good), the
  development turn's clock (time left, what an install or a sample costs,
  the pub's expected winnings now), the goods auction's needs and holdings,
  the teacher style id (behaviour cloning; zero when it plays).

What it decides (``NeuralFullStrategy``): the land-grant plot; each step of
the development turn (a M.U.L.E. for a good on a plot - buying it if the plot
has none - or a re-outfit, or stop and go to the pub), one at a time so it
can stop when the clock runs short; the soil samples; the most it bids for a
plot; for each goods auction buy or sell, how many units, how many it lets
the store have, the price it holds out for, and patient or aggressive.
Walking on the auction boards is the GenomeStrategy executor's (the
Adaptive Champion's temperament), the development errands the core's; as a
seller it holds its price while buyers below it are still walking up to it
(``_hold_for_buyers``). A net with inputs version 7 also decides on the goods
board itself, every BOARD_EVERY steps while it trades (``_board_decide``):
from where every trader stands, which side each is on and how each has moved
(``_board_inputs``), plus the clock, the store's lines and stock, its plan and
the executor's next move, it follows the executor, holds, steps toward the
other side or steps away (a small MLP of its own, ``NumpyNet.board_forward``).

The network runs in plain numpy (``NumpyNet``): the game does not need
torch. Weights: ``<name>.npz`` next to the personality file (``meta`` holds
the sizes as JSON).
"""
from __future__ import annotations

import json
import math
import os

import numpy as np

from mule_game.world import store as store_rules
from mule_game.world import turn as turn_rules
from mule_game.world.model import Good, Species, Terrain

from . import genome as G
from .strategy import GenomeStrategy, Plan

GOODS = (Good.FOOD, Good.ENERGY, Good.SMITHORE, Good.CRYSTITE)
MAXP = 8                    # player tokens (absent seats masked)
NPLOT = 45                  # plot tokens of the original map (a bigger map: more tokens, same net)
HIST = 4                    # rounds of market history
KINDS = ("grant", "develop", "assay", "land", "goods")
TEACHERS = ("adaptive", "contender", "powerlord", "champion", "cunning", "other")

# action spaces
LAND_STEP = 50
LAND_BINS = 41              # $0 .. $2000
UNIT_BINS = 41              # 0 .. 40 units
RES_BINS = 48
RES_LO, RES_HI = 0.3, 3.6   # the price held out for, x the store's price
RES_RATIOS = RES_LO * (RES_HI / RES_LO) ** (np.arange(RES_BINS) / (RES_BINS - 1))
PLOT_OUT = 6                # per-plot logits: grant, develop food/energy/smithore/crystite, assay
GLOB_OUT = {"pass_dev": 1, "pass_assay": 1, "land": LAND_BINS, "role": 2, "units": UNIT_BINS,
            "store": UNIT_BINS, "res": RES_BINS, "mode": 2, "value": 1, "aux": 4}
INSTALLS_CAP = 8            # development steps a turn at most (a safety net; the clock decides)
# the goods-auction board (NeuralFullStrategy._hold_for_buyers): a seller holds while buyers come up
BOARD_HIST = 16             # board steps of positions kept
HOLD_WINDOW = 6             # a buyer stepped up within this many board steps: still coming
HOLD_GRACE = 12             # the first board steps: the buyers are still setting off
HOLD_END_TICKS = 12         # auction clock ticks (of 70) left: from here it meets the buyers as before
# (inputs version 7) the in-auction decision: every BOARD_EVERY board steps while it trades, the net
# sees the board (BF inputs: the clock, the store's lines and stock, its plan, the executor's next move,
# and every trader's side, position and movement) and chooses: follow the executor, hold, step toward
# the other side, step away (a small MLP of its own: numpy-fast, run many times an auction)
BOARD_EVERY = 1             # (1: a choice lasts one step - "follow" asks the executor every step)
BOARD_GEN = 72              # board inputs: general
BOARD_SLOT = 64             # board inputs: per player slot
BF = BOARD_GEN + 8 * BOARD_SLOT
BOARD_CHOICES = ("follow", "hold", "toward", "away")
BOARD_POS_STEPS = 35        # a position: price steps above the store's buying line / 35 (its selling line: 1)
# the land auction's board decision (a second head of the same kind): its inputs fill the first LF of BF
LAND_CHOICES = ("follow", "hold", "up", "back", "drop")
LAND_GEN = 64
LAND_SLOT = 64
LF = LAND_GEN + 8 * LAND_SLOT
# (inputs version 8) the declaring clock: keep the side it is on, or be a seller / a buyer
DECL_CHOICES = ("keep", "seller", "buyer")
DECL_GEN = 64
DECL_SLOT = 32
DF = DECL_GEN + 8 * DECL_SLOT
DECL_EVERY = 8              # clock frames between its decisions

FP = 80                     # plot features (64 before inputs version 3, 72 before 8)
FPL = 144                   # player features (64 before inputs version 6: + 4 rounds of each player's history; 128 before 8)
MEM = 4                     # (inputs version 6) rounds of each player's behaviour remembered
MEMF = 16                   # features of a player's round (see Observer._round_summary)
MOD_IDS = ("ai_personalities", "big_colony", "colony_stock", "crystite_market", "factory", "fast_trading",
           "golden_wampus", "irata_valley", "ness", "one_wampus_per_turn", "output_cap", "skip_computer_turns",
           "smart_ai", "species_abilities", "species_pager", "terrain", "uncapped_prices", "wampus_difficulty",
           "watch_computers")
FG = 256                    # colony + decision features (160 before inputs version 4, 192 before 6, 224 before 8)

TERRAINS = (Terrain.PLAINS, Terrain.RIVER, Terrain.MOUNTAIN_1, Terrain.MOUNTAIN_2, Terrain.MOUNTAIN_3,
            Terrain.TOWN)
PUB_ROUND_BONUS = (50, 100, 150, 200)
MIN_TIME_TO_INSTALL, MIN_TIME_TO_ASSAY = 0x23, 0x16
START_WAIT, INSTALL_WAIT, ASSAY_WAIT = 20, 100, 200

ADAPTIVE_FILE = os.path.join(G.PERSONALITIES_DIR, "adaptive.json")


def res_bin(ratio: float) -> int:
    ratio = min(max(ratio, RES_LO), RES_HI)
    return int(round(math.log(ratio / RES_LO) / math.log(RES_HI / RES_LO) * (RES_BINS - 1)))


# ---------------------------------------------------------------- the clock
def price_of(auction, y: int) -> int:
    """The price at board position y (below the store's buying line too)."""
    if y > auction.bottom_y:
        return auction.store_bid - ((y - auction.bottom_y + 1) // 2) * auction.price_step
    return auction._y_to_price(y)


class Clock:
    """The development turn's clock as the core runs it (sim/game.py
    development_turn, world/turn.py): the time, and the frames to the next
    tick; installs and samples charge it."""

    def __init__(self, time: int):
        self.time = time
        self.wait = turn_rules.FRAMES_PER_TICK

    def frames(self, n: int) -> None:
        if n <= self.wait:
            self.wait -= n
            return
        n -= self.wait + 1
        drops = 1 + n // (turn_rules.FRAMES_PER_TICK + 1)
        self.wait = turn_rules.FRAMES_PER_TICK - n % (turn_rules.FRAMES_PER_TICK + 1)
        while drops and self.time > 0:
            self.time -= turn_rules.UNITS_PER_TICK
            drops -= 1


# ---------------------------------------------------------------- what it sees
class Observer:
    """Builds the network's inputs and keeps what a player remembers over the
    game (market history, the rivals' habits, the turn clock)."""

    def reset_memory(self, colony) -> None:
        self._colony_id = id(colony)
        self.hist_rounds: dict[int, dict] = {}          # round -> {"price": [4], "stock": [4], ...}
        self.last_trades = [[0.0] * 8 for _ in range(MAXP)]     # per player: units +bought/-sold, price ratio x4
        self.style = np.zeros((MAXP, 10), np.float32)  # buys, sells per good; land won, paid
        self.worth = {}                                 # round -> totals per seat
        self.open_auction = None                        # (good, start goods, start money, store price)
        self.clock = None
        self.clock_key = None
        self.crystite_seen: list[int] = []
        self.adj = None
        self.round_state: dict[int, tuple] = {}         # round -> (plot owners, plot outfits, M.U.L.E.s per seat)
        self.land_won = np.zeros(MAXP, np.float32)      # per seat number: land auctions won, $ paid
        self.land_paid = np.zeros(MAXP, np.float32)
        self.pending_land = None                        # (plot index, money per seat) of the last land auction
        self.memory: dict[int, list] = {}               # (v6) seat -> its last MEM rounds' summaries, newest first
        self.mem_snap = None                            # (v6) what each seat had at the start of this round

    def ensure_memory(self, colony) -> None:
        if getattr(self, "_colony_id", None) != id(colony):
            self.reset_memory(colony)

    # -- market memory
    def close_auction(self, colony) -> None:
        """The goods auction last planned is over: what each player bought or sold."""
        if self.open_auction is None:
            return
        good, goods0, money0, price, rnd, live = self.open_auction
        self.open_auction = None
        goods1, money1 = live if live is not None else ([pl.goods[good] for pl in colony.players],
                                                         [pl.money for pl in colony.players])
        n = len(colony.players)
        h = self.hist_rounds.setdefault(rnd, {"traded": [0.0] * 4, "avg": [0.0] * 4})
        units_total, money_total = 0, 0
        for r in range(n):
            d = goods1[r] - goods0[r]
            m = money1[r] - money0[r]
            ratio = min(4.0, (abs(m) / abs(d)) / max(1, price)) if d else 0.0
            self.last_trades[r][int(good)] = d / 10.0
            self.last_trades[r][4 + int(good)] = ratio
            if d > 0:
                self.style[r][int(good)] += d
                units_total += d
                money_total += -m
            elif d < 0:
                self.style[r][4 + int(good)] += -d
        h["traded"][int(good)] = units_total
        h["avg"][int(good)] = min(4.0, max(0.0, money_total / units_total / max(1, price))) if units_total else 0.0

    def note_round(self, colony) -> None:
        rnd = colony.round
        h = self.hist_rounds.setdefault(rnd, {"traded": [0.0] * 4, "avg": [0.0] * 4})
        if "price" not in h:
            h["price"] = [colony.store.price[g] for g in GOODS]
            h["stock"] = [colony.store.stock[g] for g in GOODS]
        if rnd not in self.round_state and getattr(self, "feature_version", 1) >= 5:
            plots = colony.all_plots()
            hold = colony.holdings()
            self.round_state[rnd] = ([pl.owner.number if pl.owner is not None else -1 for pl in plots],
                                     [int(pl.outfit) if pl.outfit is not None else -1 for pl in plots],
                                     [hold.mule_total[s] for s in range(len(colony.players))])
        if rnd not in self.worth:
            from mule_game.world import scoring
            hold = colony.holdings()
            self.worth[rnd] = [scoring.player_score(colony, pl, hold).total for pl in colony.players]
            if getattr(self, "feature_version", 1) >= 6:
                self._remember_round(colony, hold, rnd)

    def _remember_round(self, colony, hold, rnd) -> None:
        """(Inputs version 6) a new round: each player's last round, summed up
        against what it had at the start of it, joins its memory (newest first,
        MEM rounds) - updated once a round, never recomputed."""
        plots = colony.all_plots()
        n = len(colony.players)
        snap = {"owner": [pl.owner.number if pl.owner is not None else -1 for pl in plots],
                "money": [pl.money for pl in colony.players], "worth": list(self.worth[rnd]),
                "mules": [[hold.mules[g][s] for g in GOODS] for s in range(n)],
                "won": self.land_won.copy(), "paid": self.land_paid.copy(), "style": self.style.copy()}
        old = self.mem_snap
        self.mem_snap = snap
        if old is None or len(old["money"]) != n:
            return
        for s in range(min(n, MAXP)):
            v = np.zeros(MEMF, np.float32)
            for i, pl in enumerate(plots):
                if i < len(old["owner"]) and snap["owner"][i] == s and old["owner"][i] != s:
                    v[0] += 1 / 3
                    v[1 + (1 if pl.is_river else 2 if pl.terrain.is_mountain else 0)] += 1 / 3
            v[4] = (snap["won"][s] - old["won"][s]) / 2.0
            v[5] = (snap["paid"][s] - old["paid"][s]) / 1000.0
            for gi in range(4):
                v[6 + gi] = (snap["mules"][s][gi] - old["mules"][s][gi]) / 3.0
                bought = snap["style"][s][gi] - old["style"][s][gi]
                sold = snap["style"][s][4 + gi] - old["style"][s][4 + gi]
                v[12 + gi] = (bought - sold) / 10.0
            v[10] = (snap["money"][s] - old["money"][s]) / 2000.0
            v[11] = (snap["worth"][s] - old["worth"][s]) / 5000.0
            self.memory[s] = ([np.clip(v, -12, 12)] + self.memory.get(s, []))[:MEM]

    def _v8_inputs(self, colony, player, plots, seats, X, Y, z) -> None:
        """(Inputs version 8) what a human sees on the screens that the other
        inputs miss. Plots 72-76: owner / M.U.L.E. changed since the start of this
        round, hit by the last round event, M.U.L.E. switched off by the last energy
        shortage (made nothing), in the acid rain's row. Players 128-135: M.U.L.E.s installed or
        re-outfitted and plots gained this round, M.U.L.E.s switched off, the last
        personal event (good, bad, $, rounds ago), out of food. Colony 224-249: the
        last round event (which, rounds ago, the good the pirates took), the
        shortages the status screen announced, personal events still possible
        (good, bad), plots granted this round, the human options' rules."""
        from mule_game.world import events as EV
        shown = getattr(colony, "shown", None) or {}
        rnd = colony.round
        start = self.round_state.get(rnd)
        P = len(plots)
        slot = {s: k for k, s in enumerate(seats)}
        if start is not None:
            owners, outfits, _ = start
            for i, pl in enumerate(plots):
                if i >= len(owners):
                    break
                o = pl.owner.number if pl.owner is not None else -1
                f = int(pl.outfit) if pl.outfit is not None else -1
                if o != owners[i]:
                    X[i, 72] = 1.0
                    if o >= 0 and o in slot:
                        Y[slot[o], 129] += 1 / 3
                        z[245] += 1 / 8
                if f != outfits[i] and f >= 0:
                    X[i, 73] = 1.0
                    if o >= 0 and o in slot:
                        Y[slot[o], 128] += 1 / 3
        ev = shown.get("event")
        if ev is not None:
            er, event, hit = ev
            age = rnd - er
            z[224 + int(event)] = 1.0
            z[233] = age / 4.0
            if isinstance(hit, int) and not isinstance(hit, bool):
                if int(event) == 2:                        # (acid rain: a map row)
                    for i, pl in enumerate(plots):
                        if pl.row == hit:
                            X[i, 76] = 1.0
                elif int(event) == 1 and 0 <= hit < 4:     # (pirates: the good)
                    z[234 + hit] = 1.0
                elif 0 <= hit < P:
                    X[hit, 74] = 1.0
        else:
            z[232] = 1.0
        for i, pl in enumerate(plots):                  # (a working M.U.L.E. that made nothing: switched off)
            if pl.owner is not None and pl.outfit is not None and int(pl.outfit) != 1 and not pl.production:
                X[i, 75] = 1.0
                if pl.owner.number in slot:
                    Y[slot[pl.owner.number], 130] += 1 / 4
        for q, (er, number, dm) in (shown.get("personal") or {}).items():
            if q in slot:
                k = slot[q]
                bad = EV.is_bad(number) if 0 <= number < EV.PERSONAL_EVENT_COUNT else dm < 0
                Y[k, 131 if not bad else 132] = 1.0
                Y[k, 133] = dm / 1000.0
                Y[k, 134] = (rnd - er) / 4.0
        for q, k in slot.items():
            if q < len(colony.players):
                Y[k, 135] = 1.0 if colony.players[q].goods[0] == 0 else 0.0
        for g in getattr(colony, "shortage_marks", ()) or ():
            if 0 <= int(g) < 4:
                z[238 + int(g)] = 1.0
        z[242] = 1.0 if getattr(colony, "mule_shortage", False) else 0.0
        seen = getattr(colony, "personal_events_seen", set())
        left = [e for e in range(EV.PERSONAL_EVENT_COUNT) if e not in seen]
        z[243] = sum(1 for e in left if not EV.is_bad(e)) / 11.0
        z[244] = sum(1 for e in left if EV.is_bad(e)) / 11.0
        z[248] = 1.0 if getattr(self, "human_critical_level", False) else 0.0
        z[249] = 1.0 if getattr(self, "human_broke_rule", False) else 0.0

    def seat_order(self, colony, player) -> list[int]:
        n = len(colony.players)
        return [(player.number + k) % n for k in range(n)][:MAXP]

    def _adjacency(self, colony):
        if self.adj is None:
            plots = colony.all_plots()
            self.adj = [[n.index for n in colony.neighbours(pl)] for pl in plots]
        return self.adj

    def observe(self, colony, player, kind: str, ctx: dict | None = None) -> dict:
        """The inputs: ``plots`` [P, FP], ``players`` [MAXP, FPL], ``glob`` [FG],
        ``pmask`` [MAXP] (seats present), ``adj`` [P, P], ``own`` [P, MAXP]."""
        from mods.smart_ai import crystite as CR
        from mods.smart_ai import market as M
        from mods.smart_ai import valuation as SV
        from mule_game.world import scoring
        ctx = ctx or {}
        self.ensure_memory(colony)
        self.note_round(colony)
        hold = colony.holdings()
        store = colony.store
        plots = colony.all_plots()
        P = len(plots)
        seats = self.seat_order(colony, player)
        slot_of = {s: k for k, s in enumerate(seats)}
        me = player.number
        n = len(colony.players)
        adj = self._adjacency(colony)
        rounds_left = max(0, colony.last_round - colony.round + 1)
        tour = colony.level == 2
        try:
            post = CR.posterior(colony) if colony.shape.is_original else None
        except Exception:                                   # noqa: BLE001
            post = None
        # forecast prices: food/energy from the price formula, minerals what holding is worth
        fc = []
        for g in GOODS:
            try:
                if g < 2:
                    fc.append(float(M.forecast_price(colony, g)))
                else:
                    fc.append(float(M.mineral_hold_value(colony, g)))
            except Exception:                               # noqa: BLE001
                fc.append(float(store.price[g]))
        balance = []
        for g in GOODS[:2]:
            try:
                balance.append(float(M.colony_balance(colony, g)))
            except Exception:                               # noqa: BLE001
                balance.append(0.0)
        # ---- plots
        X = np.zeros((P, FP), np.float32)
        own_m = np.zeros((P, MAXP), np.float32)
        auction_plot = ctx.get("plot")
        done = ctx.get("done") or ()
        done_idx = {pl.index for pl in done}
        cluster = self._clusters(plots, adj)
        from mule_game import modding
        adj_map = modding._active.adjusters
        adjusted = bool(adj_map.get("plot_output") or adj_map.get("plot_production") or adj_map.get("max_output"))
        from mule_game.world import production as PR
        self._cap = PR.max_output()
        for i, pl in enumerate(plots):
            x = X[i]
            x[TERRAINS.index(pl.terrain)] = 1
            x[6] = pl.column / 8.0
            x[7] = pl.row / 4.0
            dist = 0 if pl.is_town else turn_rules.distance_to_town(pl)
            x[8] = dist / 8.0
            if pl.owner is None:
                x[17] = 1
            else:
                k = slot_of.get(pl.owner.number, MAXP - 1)
                x[9 + k] = 1
                own_m[i, k] = 1
            if pl.outfit is None:
                x[22] = 1
            else:
                x[18 + int(pl.outfit)] = 1
            x[23] = pl.production / 8.0
            known = not pl.crystite_guess
            x[24] = (pl.crystite_survey & 0x0F) / 4.0 if known else 0.0
            x[25] = 0.0 if known else 1.0
            x[26] = (pl.crystite_survey & 0x0F) / 4.0
            x[27] = (float(post[i]) if post is not None and i < len(post) else 0.0) / 4.0
            if not pl.is_town:
                for g in GOODS:
                    base = pl.output_per_mule(g) if g is not Good.CRYSTITE else x[27] * 4
                    x[28 + int(g)] = base / 4.0
                    can = SV.can_mine(colony, pl, g)
                    x[32 + int(g)] = 1.0 if can else 0.0
                    if can:
                        units = self._expected(colony, hold, pl, g, me, base, adj, plots, adjusted)
                        x[36 + int(g)] = units / 8.0
                        x[40 + int(g)] = units * fc[int(g)] / 400.0
            mine = rival = free = same_free = 0
            for j in adj[i]:
                q = plots[j]
                if q.owner is None:
                    if not q.is_town:
                        free += 1
                        if q.terrain is pl.terrain:
                            same_free += 1
                elif q.owner is player:
                    mine += 1
                    if q.outfit is not None:
                        x[48 + int(q.outfit)] = 1
                else:
                    rival += 1
            x[44], x[45], x[46], x[47] = mine / 4.0, rival / 4.0, free / 4.0, same_free / 4.0
            x[52] = 1.0 if pl.is_free and not pl.is_town else 0.0
            x[53] = 1.0 if auction_plot is not None and pl is auction_plot else 0.0
            x[54] = 1.0 if i in done_idx else 0.0
            x[55] = 1.0 if pl.building else 0.0
            x[56] = cluster[i] / 8.0
            x[57] = (dist * 4 + turn_rules.INSTALL_ERRAND) / 100.0 if not pl.is_town else 0.0
            x[58] = (dist * 4 + turn_rules.ASSAY_ERRAND) / 100.0 if not pl.is_town else 0.0
            if pl.outfit is not None and pl.owner is not None:
                g = pl.outfit
                base = pl.output_per_mule(g) if g is not Good.CRYSTITE else x[27] * 4
                x[59] = self._expected(colony, hold, pl, g, pl.owner.number, base, adj, plots, adjusted) / 8.0
            x[60] = 1.0 if pl.is_river else 0.0
            x[61] = 1.0 if pl.terrain.is_mountain else 0.0
        if getattr(self, "feature_version", 1) >= 2 and kind in ("grant", "land"):
            self._land_worth(colony, player, plots, X, hold, kind, auction_plot)
        if getattr(self, "feature_version", 1) >= 3:
            self._layout = self._block_inputs(colony, player, plots, X)
        # ---- players
        Y = np.zeros((MAXP, FPL), np.float32)
        pmask = np.zeros(MAXP, np.float32)
        scores = [scoring.player_score(colony, pl, hold) for pl in colony.players]
        totals = [s.total for s in scores]
        order = list(colony.turn_order) if colony.turn_order else list(range(n))
        auction_need = ctx.get("need")
        auction_have = ctx.get("have")
        for k, s in enumerate(seats):
            pl = colony.players[s]
            y = Y[k]
            pmask[k] = 1
            y[0] = 1
            y[1] = 1.0 if s == me else 0.0
            y[2] = pl.money / 2000.0
            for g in GOODS:
                y[3 + int(g)] = pl.goods[g] / 20.0
                y[7 + int(g)] = hold.mules[g][s] / 6.0
                y[12 + int(g)] = hold.produced[g][s] / 20.0
            y[11] = hold.plots[s] / 10.0
            sc = scores[s]
            y[16] = sc.total / 20000.0
            y[17] = sc.land / 10000.0
            y[18] = sc.goods / 10000.0
            y[19] = pl.rank / 3.0
            y[20] = (order.index(s) / 3.0) if s in order else 0.0
            users = hold.energy_users(pl)
            y[21] = users / 8.0
            try:
                needs = SV.Needs(colony, hold, pl)
                y[22] = (needs.food_made + needs.food_held - needs.food_need) / 10.0
                y[23] = (needs.energy_made + needs.energy_held - needs.users - 1) / 10.0
                y[24] = needs.food_made / 10.0
                y[25] = needs.energy_made / 10.0
            except Exception:                               # noqa: BLE001
                pass
            sp = pl.species
            y[26] = 1.0 if sp == Species.FLAPPER else 0.0
            y[27] = 1.0 if sp == Species.HUMANOID else 0.0
            y[28] = 1.0 if sp == Species.MECHTRON else 0.0
            y[29] = 1.0 if int(sp) not in (0, 5, 7) else 0.0
            y[30] = sc.debt / 1000.0
            for back in (1, 2, 3):
                past = self.worth.get(colony.round - back)
                if past is not None and s < len(past):
                    y[30 + back] = (totals[s] - past[s]) / 5000.0
            y[34:42] = self.last_trades[s]
            st = self.style[s]
            y[42:50] = st[:8] / 30.0
            y[50] = st[8] / 3.0
            y[51] = st[9] / 1000.0
            if auction_need is not None:
                y[52] = auction_need[s] / 20.0
                y[53] = auction_have[s] / 20.0
            mt = max(1, hold.mule_total[s])
            for g in GOODS:
                y[54 + int(g)] = hold.mules[g][s] / mt
            y[58] = (totals[s] - totals[me]) / 10000.0
            y[59] = math.asinh(pl.money / 1000.0)
        # ---- colony + decision
        z = np.zeros(FG, np.float32)
        z[0] = colony.round / 12.0
        z[1] = rounds_left / 12.0
        z[2] = 1.0 if colony.round >= colony.last_round else 0.0
        z[3 + colony.level] = 1
        z[6] = n / 8.0
        z[7] = colony.shape.columns / 9.0
        z[8] = colony.shape.rows / 5.0
        z[9] = colony.food_need / 6.0
        for g in GOODS:
            gi = int(g)
            z[10 + gi] = store.price[g] / 200.0
            z[14 + gi] = store.stock[g] / 30.0
            z[18 + gi] = store.outfit_price[g] / 100.0
            z[22 + gi] = store.price_floor[g] / 200.0
            z[26 + gi] = fc[gi] / 200.0
        z[30] = balance[0] / 20.0
        z[31] = balance[1] / 20.0
        z[32] = max(0.0, -balance[0]) / 10.0
        z[33] = max(0.0, -balance[1]) / 10.0
        z[34] = store.mules / 20.0
        z[35] = store_rules.mule_price(colony, player) / 300.0
        z[36] = min(store.stock[Good.SMITHORE] // 2, 14) / 14.0          # M.U.L.E.s the store can build
        try:
            z[37] = M.no_pirates_odds(colony, max(0, colony.last_round - colony.round))
        except Exception:                                   # noqa: BLE001
            z[37] = 1.0
        pool = colony.event_quota or {}
        for k, (ev, cnt) in enumerate(sorted(((e, c) for e, c in pool.items()), key=lambda t: int(t[0]))):
            if k < 12:
                z[38 + k] = cnt / 3.0
        seen = self.crystite_seen
        z[50] = (sum(seen) / len(seen) / 150.0) if seen else 0.67
        z[51] = len(seen) / 12.0
        for b in range(1, HIST + 1):
            h = self.hist_rounds.get(colony.round - b)
            if not h or "price" not in h:
                continue
            base = 52 + (b - 1) * 16
            for gi in range(4):
                z[base + gi] = h["price"][gi] / 200.0
                z[base + 4 + gi] = h["stock"][gi] / 30.0
                z[base + 8 + gi] = h["traded"][gi] / 20.0
                z[base + 12 + gi] = h["avg"][gi]
        # (116..) the decision
        z[116 + KINDS.index(kind)] = 1
        good = ctx.get("good")
        if good is not None:
            z[121 + int(good)] = 1
        clock = ctx.get("clock")
        if clock is not None:
            z[125] = clock / 128.0
            z[126] = 1.0 if clock >= MIN_TIME_TO_INSTALL else 0.0
            z[127] = 1.0 if clock >= MIN_TIME_TO_ASSAY else 0.0
            z[128] = min(250, max(0, clock) + PUB_ROUND_BONUS[min(colony.round // 4, 3)]) / 250.0
        z[129] = len(done) / 6.0
        if "money_limit" in ctx:
            z[130] = ctx["money_limit"] / 2000.0
        if good is not None and ctx.get("need") is not None:
            z[131] = ctx["need"][me] / 20.0
            z[132] = ctx["have"][me] / 20.0
            z[133] = ctx.get("total_short", 0) / 20.0
            z[134] = ctx.get("bid", 0) / 200.0
            z[135] = ctx.get("ask", 0) / 200.0
        t = ctx.get("teacher")
        if t is not None:
            z[136 + TEACHERS.index(t)] = 1
        z[142] = (max(totals) - totals[me]) / 10000.0
        z[143] = (totals[me] - sorted(totals)[-2] if totals[me] == max(totals) else 0) / 10000.0
        z[144] = player.money / 2000.0
        z[145] = 1.0 if colony.round == 0 else 0.0
        z[146] = colony.land_for_sale.__len__() / 4.0 if hasattr(colony, "land_for_sale") else 0.0
        np.clip(Y, -12, 12, out=Y)
        if getattr(self, "feature_version", 1) >= 3 and getattr(self, "_layout", None):
            z[147:159] = self._layout
        if getattr(self, "feature_version", 1) >= 4:
            self._v4_inputs(colony, player, plots, X, totals, z)
        if getattr(self, "feature_version", 1) >= 5:
            self._v5_inputs(colony, plots, seats, X, Y)
        if getattr(self, "feature_version", 1) >= 6:
            for k, s in enumerate(seats):                # (each player's last MEM rounds: players 64-127)
                for j, v in enumerate(self.memory.get(s, [])):
                    Y[k, 64 + j * MEMF:64 + (j + 1) * MEMF] = v
            try:                                        # (mods on: colony inputs 192-210)
                from mule_game import modding
                on = set(modding._active.wanted)
                for i, m in enumerate(MOD_IDS):
                    if m in on:
                        z[192 + i] = 1.0
            except Exception:                           # noqa: BLE001
                pass
        if getattr(self, "feature_version", 1) >= 8:
            self._v8_inputs(colony, player, plots, seats, X, Y, z)
        np.clip(z, -12, 12, out=z)
        return {"plots": X, "players": Y, "glob": z, "pmask": pmask, "own": own_m, "adj": self._adj_matrix(P, adj)}

    def _v5_inputs(self, colony, plots, seats, X, Y) -> None:
        """(Inputs version 5) the rivals' recent actions. Plots 68-69: its owner
        changed / its M.U.L.E. changed since the start of the last round (land
        grants and auctions, installs and re-outfits). Players 60-63: plots
        gained since then, land auctions won and $ paid in all, M.U.L.E.s added
        since then."""
        if self.pending_land is not None:               # (who won the last land auction, and for how much)
            i, money0 = self.pending_land
            pl = plots[i] if i < len(plots) else None
            if pl is not None and pl.owner is not None:
                q = pl.owner.number
                if q < MAXP:
                    self.land_won[q] += 1
                    self.land_paid[q] += max(0, money0[q] - colony.players[q].money)
                    self._last_land_price = max(0, money0[q] - colony.players[q].money)
                    lr = getattr(self, "_land_rec", None)  # (the land head's reward: worth - price, if it won)
                    if lr is not None and q == lr[2]:
                        lr[0]["s_end"] = 0.25 * (float(lr[1]) - self._last_land_price)   # (worth: a long-term estimate)
                self._land_rec = None
                self.pending_land = None
        past = self.round_state.get(colony.round - 1) or self.round_state.get(colony.round)
        if past is None:
            return
        owners, outfits, mules = past
        gained = np.zeros(MAXP, np.float32)
        for i, pl in enumerate(plots):
            if i >= len(owners):
                break
            o = pl.owner.number if pl.owner is not None else -1
            if o != owners[i]:
                X[i, 68] = 1.0
                if 0 <= o < MAXP:
                    gained[o] += 1
            f = int(pl.outfit) if pl.outfit is not None else -1
            if f != outfits[i]:
                X[i, 69] = 1.0
        hold = colony.holdings()
        for k, s in enumerate(seats):
            Y[k, 60] = gained[s] / 3.0
            Y[k, 61] = self.land_won[s] / 5.0
            Y[k, 62] = self.land_paid[s] / 2000.0
            if s < len(mules):
                Y[k, 63] = (hold.mule_total[s] - mules[s]) / 4.0

    def _v4_inputs(self, colony, player, plots, X, totals, z) -> None:
        """(Inputs version 4) colony inputs 160-189: the store's prices 5-8 rounds
        back; the colony's and my expected production of each good next round
        (the shortage forecast); what the rivals hold of each good; the colony's
        total score and my share of it."""
        for b in range(HIST + 1, 2 * HIST + 1):
            h = self.hist_rounds.get(colony.round - b)
            if h and "price" in h:
                base = 160 + (b - HIST - 1) * 4
                for gi in range(4):
                    z[base + gi] = h["price"][gi] / 200.0
        me = player.number
        made, mine = [0.0] * 4, [0.0] * 4
        for i, pl in enumerate(plots):
            if pl.outfit is not None and pl.owner is not None:
                u = float(X[i, 59]) * 8.0
                made[int(pl.outfit)] += u
                if pl.owner.number == me:
                    mine[int(pl.outfit)] += u
        for gi, g in enumerate(GOODS):
            z[176 + gi] = made[gi] / 40.0
            z[180 + gi] = mine[gi] / 20.0
            z[184 + gi] = sum(pl.goods[g] for pl in colony.players if pl.number != me) / 40.0
        tot = float(sum(totals))
        z[188] = tot / 100000.0
        z[189] = totals[me] / tot if tot > 0 else 0.25

    def _block_inputs(self, colony, player, plots, X) -> list:
        """(Inputs version 3) my layout. Plots 64-67: distance in plots to my
        nearest plot, free and next to my land (the frontier), the size of my
        blocks it would join, my plots beside it. Returns the colony inputs
        147-158: per good my M.U.L.E.s mod 3 (the learning curve: +1 per 3 of a
        good), whether one more completes a three, my largest block, the
        frontier, my plots, my blocks, the M.U.L.E.s in the store."""
        me = player.number
        mine = [pl.index for pl in plots if pl.owner is not None and pl.owner.number == me and not pl.is_town]
        mset = set(mine)
        comp, sizes = {}, []
        for i in mine:
            if i in comp:
                continue
            k = len(sizes)
            stack, n = [i], 0
            comp[i] = k
            while stack:
                x = stack.pop()
                n += 1
                for nb in colony.neighbours(plots[x]):
                    if nb.index in mset and nb.index not in comp:
                        comp[nb.index] = k
                        stack.append(nb.index)
            sizes.append(n)
        frontier = 0
        for i, pl in enumerate(plots):
            if pl.is_town:
                continue
            if mine:
                d = min(abs(pl.column - plots[j].column) + abs(pl.row - plots[j].row) for j in mine)
                X[i, 64] = min(d, 8) / 4.0
            else:
                X[i, 64] = 2.0
            nbs = [nb.index for nb in colony.neighbours(pl) if nb.index in mset]
            X[i, 67] = len(nbs) / 4.0
            if pl.is_free and nbs:
                X[i, 65] = 1.0
                frontier += 1
            if i not in mset and nbs:
                X[i, 66] = sum(sizes[k] for k in {comp[j] for j in nbs}) / 10.0
        counts = [0, 0, 0, 0]
        for i in mine:
            if plots[i].outfit is not None:
                counts[int(plots[i].outfit)] += 1
        out = [c % 3 / 2.0 for c in counts] + [1.0 if c % 3 == 2 else 0.0 for c in counts]
        try:
            mules = colony.store.mules / 25.0
        except Exception:                                   # noqa: BLE001
            mules = 0.0
        return out + [max(sizes, default=0) / 10.0, frontier / 10.0, len(mine) / 10.0, len(sizes) / 5.0][:3] + [mules]

    def _land_worth(self, colony, player, plots, X, hold, kind, auction_plot) -> None:
        """(Feature version 2) what a plot is worth to me in final score - $500 of
        land and the best M.U.L.E. there over the rounds left (valuation.plot_worth)
        - and what it adds to my layout: the neighbour bonus and room for a block
        of one good (valuation.cluster_worth); for the free plots (land grant) or
        the plot on sale (land auction)."""
        from mods.ai_personalities.strategies import valuation as PV
        g = self.g
        try:
            needs = PV.Needs(colony, hold, player, g)
        except Exception:                                   # noqa: BLE001
            return
        cache: dict = {}
        for i, pl in enumerate(plots):
            if kind == "grant" and not (pl.is_free and not pl.is_town):
                continue
            if kind == "land" and pl is not auction_plot:
                continue
            try:
                X[i, 62] = PV.plot_worth(colony, player, pl, g, hold, needs) / 1000.0
                X[i, 63] = PV.cluster_worth(colony, player, pl, g, hold, needs, cache) / 1000.0
            except Exception:                               # noqa: BLE001
                pass

    def _expected(self, colony, hold, pl, g, p, base, adj, plots, adjusted) -> float:
        """valuation.expected_units (the learning curve, the neighbour bonus, the cap),
        quicker: the base given."""
        if adjusted:
            from mods.smart_ai import valuation as SV
            try:
                return float(SV.expected_units(colony, hold, pl, g, p))
            except Exception:                               # noqa: BLE001
                return 0.0
        if base <= 0:
            return 0.0
        mine = pl.outfit is g and pl.owner is not None and pl.owner.number == p
        units = base + (hold.mules[g][p] + (0 if mine else 1)) // 3
        for j in adj[pl.index]:
            q = plots[j]
            if q.outfit is g and q.owner is not None and q.owner.number == p:
                units += 1
                break
        return float(min(units, self._cap))

    @staticmethod
    def _clusters(plots, adj) -> list[int]:
        """Each plot: the size of its owner's connected group it is in (0 free)."""
        size = [0] * len(plots)
        seen = set()
        for i, pl in enumerate(plots):
            if pl.owner is None or i in seen:
                continue
            group, stack = [], [i]
            seen.add(i)
            while stack:
                j = stack.pop()
                group.append(j)
                for k in adj[j]:
                    if k not in seen and plots[k].owner is pl.owner:
                        seen.add(k)
                        stack.append(k)
            for j in group:
                size[j] = len(group)
        return size

    def _adj_matrix(self, P, adj):
        m = getattr(self, "_adjm", None)
        if m is None or m.shape[0] != P:
            m = np.zeros((P, P), np.float32)
            for i, ns in enumerate(adj):
                for j in ns:
                    m[i, j] = 1
            self._adjm = m
        return m


# ---------------------------------------------------------------- masks
def grant_mask(colony, from_plot) -> np.ndarray:
    plots = colony.all_plots()
    m = np.zeros(len(plots), bool)
    for pl in plots[from_plot.index:]:
        if pl.is_free and not pl.is_town:
            m[pl.index] = True
    return m


def develop_mask(colony, player, done) -> np.ndarray:
    """[P, 4]: (plot, good) installs / re-outfits it can pay for now."""
    from mods.smart_ai import valuation as SV
    plots = colony.all_plots()
    m = np.zeros((len(plots), 4), bool)
    store = colony.store
    mule_price = store_rules.mule_price(colony, player)
    done_set = {pl.index for pl in done}
    for pl in player.plots:
        if pl.is_town or pl.index in done_set:
            continue
        new = pl.outfit is None
        if new and store.mules <= 0:
            continue
        for g in GOODS:
            if g is pl.outfit or not SV.can_mine(colony, pl, g):
                continue
            cost = store.outfit_price[g] + (mule_price if new else 0)
            if player.money >= cost:
                m[pl.index, int(g)] = True
    return m


def assay_mask(colony, player) -> np.ndarray:
    plots = colony.all_plots()
    m = np.zeros(len(plots), bool)
    for pl in plots:
        if pl.is_river or pl.is_town or not pl.crystite_guess:
            continue
        if pl.owner is None or pl.owner is player:
            m[pl.index] = True
    return m


# ---------------------------------------------------------------- the network in numpy
def _ln(x, g, b, eps=1e-5):
    mu = x.mean(-1, keepdims=True)
    var = ((x - mu) ** 2).mean(-1, keepdims=True)
    return (x - mu) / np.sqrt(var + eps) * g + b


_BLAS_LIMITED = False


def _one_blas_thread() -> None:
    """The network's small products run fastest on one BLAS thread (many
    threads spin and fight the game for the CPU): numpy's OpenBLAS set to 1."""
    global _BLAS_LIMITED
    if _BLAS_LIMITED:
        return
    _BLAS_LIMITED = True
    try:
        import ctypes
        import glob
        libs = os.path.join(os.path.dirname(np.__file__), "..", "numpy.libs")
        for f in glob.glob(os.path.join(libs, "*openblas*")):
            lib = ctypes.CDLL(f)
            for name in ("scipy_openblas_set_num_threads64_", "openblas_set_num_threads64_",
                         "openblas_set_num_threads"):
                fn = getattr(lib, name, None)
                if fn is not None:
                    fn(1)
                    return
    except Exception:                                       # noqa: BLE001
        pass


class NumpyNet:
    """The trained network's forward pass in numpy (the same arithmetic as
    tools/neural_full/model.py's torch model)."""

    def __init__(self, path: str):
        _one_blas_thread()
        data = np.load(path, allow_pickle=False)
        self.meta = json.loads(str(data["meta"]))
        self.w = {k: data[k].astype(np.float32) for k in data.files if k != "meta"}
        self.D = self.meta["d"]
        self.heads = self.meta["heads"]
        self.layers = self.meta["layers"]
        self.has_board = "board_fc1.weight" in self.w      # (inputs version 7: the in-auction decision)
        if self.has_board:
            self._bw = [(self.w[f"board_{k}.weight"].T.copy(), self.w[f"board_{k}.bias"]) for k in ("fc1", "fc2", "out")]
            self._bc = self.w["board_ctx.weight"].T.copy() if "board_ctx.weight" in self.w else None
        self.has_decl = "decl_fc1.weight" in self.w         # (the declaring clock's head)
        if self.has_decl:
            self._dw = [(self.w[f"decl_{k}.weight"].T.copy(), self.w[f"decl_{k}.bias"]) for k in ("fc1", "fc2", "out")]
            self._dc = self.w["decl_ctx.weight"].T.copy()
        self.has_land = "land_fc1.weight" in self.w         # (the land auction's head)
        if self.has_land:
            self._lw = [(self.w[f"land_{k}.weight"].T.copy(), self.w[f"land_{k}.bias"]) for k in ("fc1", "fc2", "out")]
            self._lc = self.w["land_ctx.weight"].T.copy()

    def decl_context(self, ctx: np.ndarray | None) -> np.ndarray:
        if ctx is None or len(ctx) != self._dc.shape[0]:
            return np.zeros(self._dw[0][0].shape[1], np.float32)
        return ctx @ self._dc

    def decl_forward(self, x: np.ndarray, ctxp: np.ndarray | None = None) -> tuple[np.ndarray, float]:
        """The declaring clock's decision: logits (DECL_CHOICES) and value."""
        (w1, b1), (w2, b2), (w3, b3) = self._dw
        pre = x[:w1.shape[0]] @ w1 + b1
        if ctxp is not None:
            pre = pre + ctxp
        h = np.maximum(np.maximum(pre, 0) @ w2 + b2, 0)
        o = h @ w3 + b3
        return o[:len(DECL_CHOICES)], float(o[len(DECL_CHOICES)])

    def land_context(self, ctx: np.ndarray | None) -> np.ndarray:
        if ctx is None or len(ctx) != self._lc.shape[0]:
            return np.zeros(self._lw[0][0].shape[1], np.float32)
        return ctx @ self._lc

    def land_forward(self, x: np.ndarray, ctxp: np.ndarray | None = None) -> tuple[np.ndarray, float]:
        """The land auction's decision: logits (LAND_CHOICES) and value."""
        (w1, b1), (w2, b2), (w3, b3) = self._lw
        pre = x[:w1.shape[0]] @ w1 + b1
        if ctxp is not None:
            pre = pre + ctxp
        h = np.maximum(np.maximum(pre, 0) @ w2 + b2, 0)
        o = h @ w3 + b3
        return o[:len(LAND_CHOICES)], float(o[len(LAND_CHOICES)])

    def board_context(self, ctx: np.ndarray | None) -> np.ndarray:
        """The trunk's context (colony + player tokens at the auction's plan) through the
        board head's first layer: once an auction, added at every decision."""
        if self._bc is None or ctx is None or len(ctx) != self._bc.shape[0]:
            return np.zeros(self._bw[0][0].shape[1], np.float32)
        return ctx @ self._bc

    def board_forward(self, x: np.ndarray, ctxp: np.ndarray | None = None) -> tuple[np.ndarray, float]:
        """The in-auction decision's logits (BOARD_CHOICES) and value, from the board
        inputs [BF] and the context through the first layer (board_context)."""
        (w1, b1), (w2, b2), (w3, b3) = self._bw
        pre = x[:w1.shape[0]] @ w1 + b1
        if ctxp is not None:
            pre = pre + ctxp
        h = np.maximum(pre, 0)
        h = np.maximum(h @ w2 + b2, 0)
        o = h @ w3 + b3
        return o[:len(BOARD_CHOICES)], float(o[len(BOARD_CHOICES)])

    def lin(self, x, name):
        return x @ self.w[name + ".weight"].T + self.w[name + ".bias"]

    def forward(self, obs: dict) -> tuple[np.ndarray, dict]:
        w = self.w
        X, Y, z = obs["plots"], obs["players"], obs["glob"]
        P = X.shape[0]
        tp = self.lin(X[:, :self.w["plot_in.weight"].shape[1]], "plot_in")      # (an older net: its inputs)
        ty = self.lin(Y[:, :self.w["player_in.weight"].shape[1]], "player_in")    # (an older net: its inputs)
        tg = self.lin(z[None, :self.w["glob_in.weight"].shape[1]], "glob_in")    # (an older net: its inputs)
        h = np.concatenate([tp, ty, tg], 0)                 # [T, D]
        T = h.shape[0]
        valid = np.concatenate([np.ones(P, np.float32), obs["pmask"], np.ones(1, np.float32)])
        adj = np.zeros((T, T), np.float32)
        adj[:P, :P] = obs["adj"]
        own = np.zeros((T, T), np.float32)
        own[:P, P:P + MAXP] = obs["own"]
        own[P:P + MAXP, :P] = obs["own"].T
        neg = np.where(valid > 0, 0.0, -1e9).astype(np.float32)[None, None, :]
        H, D = self.heads, self.D
        dh = D // H
        for l in range(self.layers):
            pre = f"blocks.{l}."
            a = _ln(h, w[pre + "ln1.weight"], w[pre + "ln1.bias"])
            qkv = self.lin(a, pre + "qkv").reshape(T, 3, H, dh)
            q, k, v = qkv[:, 0].transpose(1, 0, 2), qkv[:, 1].transpose(1, 0, 2), qkv[:, 2].transpose(1, 0, 2)
            att = q @ k.transpose(0, 2, 1) / math.sqrt(dh)
            att = att + w[pre + "adj_bias"][:, None, None] * adj[None] + w[pre + "own_bias"][:, None, None] * own[None]
            att = att + neg
            att = att - att.max(-1, keepdims=True)
            att = np.exp(att)
            att /= att.sum(-1, keepdims=True)
            o = (att @ v).transpose(1, 0, 2).reshape(T, D)
            h = h + self.lin(o, pre + "proj")
            a = _ln(h, w[pre + "ln2.weight"], w[pre + "ln2.bias"])
            h = h + self.lin(np.maximum(self.lin(a, pre + "fc1"), 0), pre + "fc2")
        h = _ln(h, w["ln_f.weight"], w["ln_f.bias"])
        hp, hy, hg = h[:P], h[P:P + MAXP], h[-1]
        self.last_ctx = np.concatenate([hg, hy.reshape(-1)])     # (the board head's context: colony + players)
        gctx = self.lin(hg[None, :], "plot_ctx")[0]
        ph = np.maximum(self.lin(hp, "plot_h") + gctx, 0)
        plot_logits = self.lin(ph, "plot_out")              # [P, 6]
        pooled = np.concatenate([hg, hp.mean(0), hy[0]])
        gh = np.maximum(self.lin(pooled[None, :], "glob_h1"), 0)
        gh = np.maximum(self.lin(gh, "glob_h2"), 0)
        out = self.lin(gh, "glob_out")[0]
        heads, i = {}, 0
        for name, size in GLOB_OUT.items():
            heads[name] = out[i:i + size]
            i += size
        return plot_logits, heads


def _ZERO_PLOTS(P):
    return np.zeros((P, PLOT_OUT), np.float32)


_ZERO_HEADS = {k: np.zeros(v, np.float32) for k, v in GLOB_OUT.items()}


# ---------------------------------------------------------------- choosing
def pick(logits: np.ndarray, mask: np.ndarray | None, rng, temperature: float) -> tuple[int, float]:
    """An index from the masked logits: the best (temperature 0) or drawn;
    returns it and its log-probability (at temperature 1). A negative
    temperature -m: near-ties only - drawn (at temperature 1) among the
    choices whose logit is within m of the best, so copies differ where the
    network thinks it hardly matters and play its best choice elsewhere."""
    x = logits.astype(np.float64).copy()
    if mask is not None:
        x[~mask] = -1e9
    m = x.max()
    p = np.exp(x - m)
    p /= p.sum()
    if temperature < 0:
        near = x >= m + temperature
        q = np.where(near, p, 0.0)
        i = int(rng.choice(len(x), p=q / q.sum())) if near.sum() > 1 else int(np.argmax(x))
    elif temperature == 0:
        i = int(np.argmax(x))
    elif temperature == 1:
        i = int(rng.choice(len(x), p=p))
    else:
        q = np.exp((x - m) / temperature)
        q /= q.sum()
        i = int(rng.choice(len(x), p=q))
    return i, float(np.log(max(p[i], 1e-12)))


class NeuralFullStrategy(GenomeStrategy, Observer):
    """The fully neural computer player (see the module docstring).

    ``temperature``: 0 plays the network's best choice, > 0 draws (the
    copies differ). ``recorder``: a list getting (obs, masks, action,
    logp) for training (tools/neural_full). ``teacher``: a strategy asked
    for its choice at every decision (DAgger labels, kept with the record)."""

    def __init__(self, net, seed: int = 0, temperature: float = 0.0, name: str = "Neural",
                 recorder: list | None = None, teacher=None, genes: dict | None = None,
                 teacher_id: str | None = None, policy=None):
        if genes is None:
            genes = G.load(ADAPTIVE_FILE)["genes"]
        super().__init__(genes, seed=seed, name=name)
        self.net = net
        self.policy = policy                    # (training) a batched policy instead of net.forward
        self.temperature = temperature
        self.near_heads = None                  # (near-tie draws: only on these heads; None: all)
        self.executor = "genome"                # goods auction moves for the net's plan: genome or cunning
        self.market = "net"                     # "cunning": the cunning computer plans and trades (an option)
        self._smart = None
        self.nrng = np.random.default_rng(seed * 7919 + 17)
        self.recorder = recorder
        self.teacher = teacher
        self.teacher_id = teacher_id
        self.follow = False                     # (behaviour cloning) play the teacher's choices
        self.board_hold = os.environ.get("NF_BOARD_HOLD", "1") != "0"
        self.board_gate = float(os.environ.get("NF_GATE", "0") or 0)
        if os.environ.get("NF_HUMAN_RULES", "0") != "0":    # (the human options: sent back at the critical
            self.human_critical_level = True                # level, not out; assays on every level)
            self.assay_every_level = True
        if os.environ.get("NF_BROKE_RULE", "0") != "0":     # (strapped: back to its floor, not broke)
            self.human_broke_rule = True
        self.nrng_seed = seed
        self.brng = None                        # (the in-auction decisions' own draws: the others' stay as they were)
        # inputs version (2: the plots' land worth and layout worth, plots 62-63); the net's own
        self.net_fv = int(getattr(net, "meta", {}).get("fv", 1)) if net is not None else 1
        self.feature_version = self.net_fv      # (recording for training may ask for more)

    # -- the network
    def _forward(self, obs):
        if self.policy is not None:
            return self.policy(obs)
        if self.net is None:
            return _ZERO_PLOTS(obs["plots"].shape[0]), _ZERO_HEADS
        if self.net_fv < 2 and self.feature_version >= 2:          # (an older net: inputs it knows)
            obs = dict(obs, plots=obs["plots"].copy())
            obs["plots"][:, 62:64] = 0
        if self.net_fv < 3 and self.feature_version >= 3:
            obs = dict(obs, glob=obs["glob"].copy())
            obs["glob"][147:159] = 0
        if self.net_fv < 5 and self.feature_version >= 5:          # (rivals' recent actions: version 5)
            obs = dict(obs, plots=obs["plots"].copy(), players=obs["players"].copy())
            obs["plots"][:, 68:72] = 0
            obs["players"][:, 60:64] = 0
        return self.net.forward(obs)

    def _record(self, kind, obs, masks, action, logp, value, label=None):
        if self.recorder is not None:
            self.recorder.append({"kind": kind, "obs": obs, "masks": masks, "action": action,
                                  "logp": logp, "value": value, "label": label})

    def _observe(self, colony, player, kind, ctx=None):
        ctx = dict(ctx or {})
        if self.teacher_id is not None:
            ctx["teacher"] = self.teacher_id
        self.ensure_memory(colony)
        self.close_auction(colony)
        return self.observe(colony, player, kind, ctx)

    # -- land grant
    def land_grant_plot(self, colony, player, from_plot):
        mask = grant_mask(colony, from_plot)
        if not mask.any():
            return None
        obs = self._observe(colony, player, "grant")
        plot_logits, heads = self._forward(obs)
        i, lp = pick(plot_logits[:, 0], mask, self.nrng, self._temp("grant"))
        label = None
        if self.teacher is not None:
            if getattr(self, "cunning_teacher", False):        # (the cunning computer's land choice)
                from mods.smart_ai import development as SD
                t = SD.pick_land(colony, player, from_plot)
            else:
                t = self.teacher.land_grant_plot(colony, player, from_plot)
            label = t.index if t is not None and mask[t.index] else None
            if self.follow and label is not None:
                i = label
        self._record("grant", obs, {"plot": mask}, {"ptr": i}, lp, float(heads["value"][0]),
                     None if label is None else {"ptr": label})
        return colony.all_plots()[i]

    # -- the development turn, a step at a time
    def _turn_clock(self, colony, player, done) -> Clock:
        key = (colony.round, player.number, id(colony))
        if self.clock_key != key:
            self.clock_key = key
            self.clock = Clock(turn_rules.development_time(colony, player))
            self.clock.frames(START_WAIT)
        return self.clock

    def mule_move(self, colony, player, done):
        self.ensure_memory(colony)
        clock = self._turn_clock(colony, player, done)
        mask = develop_mask(colony, player, done)
        if len(done) >= INSTALLS_CAP or not mask.any():
            return self.PASS
        obs = self._observe(colony, player, "develop", {"done": done, "clock": clock.time})
        plot_logits, heads = self._forward(obs)
        P = mask.shape[0]
        logits = np.concatenate([plot_logits[:, 1:5].reshape(-1), heads["pass_dev"]])
        full = np.concatenate([mask.reshape(-1), [True]])
        i, lp = pick(logits, full, self.nrng, self._temp("develop"))
        label = None
        if self.teacher is not None:
            t = self.teacher.mule_move(colony, player, done)
            if t is None or t == self.PASS:
                label = {"ptr": P * 4}
            else:
                j = t[0].index * 4 + int(t[1])
                label = {"ptr": j} if full[j] else None
            if self.follow and label is not None:
                i = label["ptr"]
        self._record("develop", obs, {"dev": full}, {"ptr": i}, lp, float(heads["value"][0]), label)
        if i == P * 4:
            return self.PASS
        plot = colony.all_plots()[i // 4]
        # the core walks there and installs: charge our copy of the clock as it will
        clock.time -= turn_rules.walk_cost(plot, turn_rules.INSTALL_ERRAND)
        clock.frames(INSTALL_WAIT)
        return plot, Good(i % 4)

    def assay_plot(self, colony, player):
        self.ensure_memory(colony)
        clock = self._turn_clock(colony, player, [None])
        mask = assay_mask(colony, player)
        if not mask.any():
            return self.PASS
        obs = self._observe(colony, player, "assay", {"clock": clock.time})
        plot_logits, heads = self._forward(obs)
        P = mask.shape[0]
        logits = np.concatenate([plot_logits[:, 5], heads["pass_assay"]])
        full = np.concatenate([mask, [True]])
        i, lp = pick(logits, full, self.nrng, self._temp("assay"))
        label = None
        if self.teacher is not None:
            t = self.teacher.assay_plot(colony, player)
            if t is None or t == self.PASS:
                label = {"ptr": P}
            else:
                label = {"ptr": t.index} if full[t.index] else None
            if self.follow and label is not None:
                i = label["ptr"]
        self._record("assay", obs, {"assay": full}, {"ptr": i}, lp, float(heads["value"][0]), label)
        if i == P:
            return self.PASS
        plot = colony.all_plots()[i]
        clock.frames(ASSAY_WAIT)
        clock.time -= turn_rules.walk_cost(plot, turn_rules.ASSAY_ERRAND)
        return plot

    # -- land auctions
    def land_auction_limit(self, auction, p, spendable):
        from mods.ai_personalities.strategies.strategy import auction_state
        colony = auction.colony
        player = colony.players[p]
        obs = self._observe(colony, player, "land", {"plot": auction.plot, "money_limit": player.money})
        plot_logits, heads = self._forward(obs)
        i, lp = pick(heads["land"], None, self.nrng, self._temp("land"))
        label = None
        if self.teacher is not None:
            t = self.teacher.land_auction_limit(auction, p, spendable)
            if t is not None:
                label = {"land": min(LAND_BINS - 1, int(round(t / LAND_STEP)))}
                if self.follow:
                    i = label["land"]
        self._record("land", obs, {}, {"land": i}, lp, float(heads["value"][0]), label)
        self._board_ctx = getattr(self.net, "last_ctx", None) if self.net is not None and self.policy is None else None
        self.pending_land = (auction.plot.index, [pl.money for pl in colony.players] + [0] * MAXP)
        limit = max(0, min(i * LAND_STEP, player.money - 1))
        auction_state(auction, self)["land"] = (limit, limit)
        self._land_auction = (auction.plot, limit)
        return limit

    # -- goods auctions
    def plan_goods(self, auction, p):
        colony = auction.colony
        good = Good(auction.good)
        self.ensure_memory(colony)
        if good is Good.CRYSTITE and (not self.crystite_seen or getattr(self, "_cry_round", -1) != colony.round):
            self._cry_round = colony.round
            self.crystite_seen.append(colony.store.price[good])
        if self.market == "cunning":                    # (option: the cunning computer trades for it)
            self._cunning().plan_goods(auction, p)
        else:
            super().plan_goods(auction, p)
            if self.executor == "cunning":
                self._cunning_trader(auction)
        # what everybody holds now: the trades are read off when the auction is over
        self.open_auction = (good, [pl.goods[good] for pl in colony.players],
                             [pl.money for pl in colony.players], colony.store.price[good], colony.round, None)

    def goods_move(self, auction, p):
        if self.open_auction is not None and self.open_auction[0] == auction.good:
            colony = auction.colony
            g = Good(auction.good)
            self.open_auction = self.open_auction[:5] + (([pl.goods[g] for pl in colony.players],
                                                          [pl.money for pl in colony.players]),)
        if self.market == "cunning":
            return self._no_wrap(auction, p, self._cunning().goods_move(auction, p))
        if self.executor == "cunning":
            from .strategy import auction_state
            trader = auction_state(auction, self).get("cunning_trader")
            if trader is not None:
                return self._no_wrap(auction, p, trader.move(auction, p))
        board = self._board_watch(auction, p)
        move = super().goods_move(auction, p)
        if self.board_hold:
            held = self._hold_for_buyers(auction, p, move, board)
            board["held"] = held != move
            move = held
        if self._board_on():
            move = self._board_decide(auction, p, move, board)
        return self._no_wrap(auction, p, move)

    # -- the declaring clock (inputs version 8, the declare head)
    def _decl_on(self) -> bool:
        net = self.net
        if net is not None and getattr(net, "has_decl", False):
            return True
        return self.recorder is not None and self.feature_version >= 8 and self.follow

    def declare_role(self, auction, p, left):
        """Each frame of the declaring clock: None keeps the side, 1 seller, 0
        buyer. A switch takes the other side's plan (worked out with the plan)."""
        if not self._decl_on():
            return None
        from .strategy import auction_state
        st = auction_state(auction, self)
        d = st.get("decl")
        if d is None:
            total = max(1, left + 1)
            d = st["decl"] = {"total": total, "start": [bool(auction.seller[r]) for r in range(auction.n)],
                              "flips": [0] * auction.n, "last": [bool(auction.seller[r]) for r in range(auction.n)],
                              "role0": bool(auction.seller[p]), "next": left, "ctx": self._board_ctx}
        for r in range(auction.n):
            if bool(auction.seller[r]) != d["last"][r]:
                d["flips"][r] += 1
                d["last"][r] = bool(auction.seller[r])
        if left > d["next"]:
            return None
        d["next"] = left - DECL_EVERY
        x = self._decl_inputs(auction, p, left, d)
        if self.recorder is not None and "ctx_i" not in d:
            ctx = d.get("ctx")
            self._ctx_n = getattr(self, "_ctx_n", -1) + 1
            self.recorder.append({"kind": "board_ctx", "ctx": None if ctx is None else ctx.astype(np.float16)})
            d["ctx_i"] = self._ctx_n
        if self.net is not None and getattr(self.net, "has_decl", False):
            if "ctxp" not in d:
                d["ctxp"] = self.net.decl_context(d.get("ctx"))
            logits, value = self.net.decl_forward(x, d["ctxp"])
        else:
            logits, value = np.zeros(len(DECL_CHOICES), np.float32), 0.0
        mine = auction._goods(p)
        mask = np.ones(len(DECL_CHOICES), bool)
        if mine <= 0 and not auction.seller[p]:
            mask[1] = False                             # (nothing to sell)
        if self.follow:
            choice, logp = 0, 0.0
        else:
            if self.brng is None:
                self.brng = np.random.default_rng(self.nrng_seed * 31 + 7)
            choice, logp = pick(self._gated(logits), mask, self.brng, self._temp("board"))
        if self.recorder is not None:
            feat = np.zeros(BF, np.float16)
            feat[:DF] = x
            self.recorder.append({"kind": "board", "head": 2, "obs": {"board": feat}, "masks": {},
                                  "action": {"board": choice}, "logp": logp, "value": value,
                                  "label": {"board": 0}, "s0": 0, "s_end": 0, "ctx_i": d.get("ctx_i", -1)})
        if choice == 0:
            return None
        sell = choice == 1
        if sell != bool(auction.seller[p]):
            self._switch_side(auction, p, sell, st)
        return 1 if sell else 0

    def _switch_side(self, auction, p, sell, st) -> None:
        """The other side's plan: the plan heads' best units, store units,
        reservation and mode with that side's masks (kept from the plan)."""
        alt = getattr(self, "_alt_plans", {}).get(id(auction), {}).get(sell)
        tr = st.get("trade")
        if alt is None or tr is None:
            return
        tr[0] = alt
        auction.wants[p] = alt.units

    def _decl_inputs(self, auction, p, left, d) -> np.ndarray:
        """(Inputs version 8) the declaring clock as a human sees it [DF]."""
        from .strategy import store_lines
        x = np.zeros(DF, np.float32)
        colony = auction.colony
        n = auction.n
        g = int(auction.good)
        pl = colony.players[p]
        if "lt" not in d:
            d["lt"] = self._long_term(colony, p)
            d["need"] = self._need_costs(colony, p)
        bid, ask = store_lines(auction)
        price = max(1, colony.store.price[Good(g)])
        mine = auction._goods(p)
        need = auction.need[p]
        x[0] = left / max(1, d["total"])
        x[1] = d["total"] / 500.0
        x[2] = 1.0 if auction.seller[p] else 0.0
        x[3] = 1.0 if d["role0"] else 0.0
        x[4 + g] = 1.0
        x[8] = mine / 10.0
        x[9] = need / 10.0
        x[10] = (mine - need) / 10.0
        x[11] = auction.wants[p] / 10.0
        x[12] = colony.store.stock[Good(g)] / 50.0
        x[13] = bid / 200.0
        x[14] = ask / 200.0
        x[15] = price / 200.0
        x[16] = colony.round / 12.0
        x[17] = max(0, colony.last_round - colony.round) / 12.0
        x[18] = pl.money / 2000.0
        sellers = [r for r in range(n) if auction.seller[r]]
        x[19] = len(sellers) / 4.0
        x[20] = (n - len(sellers)) / 4.0
        supply = sum(max(0, auction._goods(r) - auction.need[r]) for r in sellers)
        short = sum(max(0, auction.need[r] - auction._goods(r)) for r in range(n) if not auction.seller[r])
        x[21] = supply / 20.0
        x[22] = short / 20.0
        x[23] = (supply - short) / 20.0
        alts = getattr(self, "_alt_plans", {}).get(id(auction), {})
        for k, side in enumerate((True, False)):
            a = alts.get(side)
            if a is not None:
                x[24 + 2 * k] = a.units / 10.0
                x[25 + 2 * k] = a.reservation / 200.0
        nc = d.get("need") or {}
        x[28] = nc.get("users", 0) / 10.0
        x[29] = nc.get("food_need", 0) / 10.0
        x[30] = nc.get("at_risk", 0.0) / 2000.0
        x[31] = 1.0 if colony.round >= colony.last_round else 0.0
        x[32] = colony.level / 2.0
        x[33] = d["flips"][p] / 4.0
        lt = d["lt"][p] if p < len(d["lt"]) else None
        if lt is not None:
            x[40:57] = lt[:17]
        for slot, r in enumerate(self.seat_order(colony, pl)[:MAXP]):
            if r >= n:
                continue
            o = DECL_GEN + slot * DECL_SLOT
            q = colony.players[r]
            x[o] = 1.0
            x[o + 1] = 1.0 if r == p else 0.0
            x[o + 2] = 1.0 if auction.seller[r] else 0.0
            x[o + 3] = 1.0 if d["start"][r] else 0.0
            x[o + 4] = d["flips"][r] / 4.0
            x[o + 5] = auction._goods(r) / 10.0
            x[o + 6] = auction.need[r] / 10.0
            x[o + 7] = (auction._goods(r) - auction.need[r]) / 10.0
            x[o + 8] = math.asinh(q.money / 1000.0)
            x[o + 9] = 1.0 if r < getattr(auction, "humans", 0) else 0.0
            lt = d["lt"][r] if r < len(d["lt"]) else None
            if lt is not None:
                x[o + 10:o + 27] = lt[:17]
        np.clip(x, -12, 12, out=x)
        return x

    # -- the land auction's board (inputs version 7, the land head)
    def _land_on(self) -> bool:
        net = self.net
        if net is not None and getattr(net, "has_land", False):
            return True
        return self.recorder is not None and self.feature_version >= 7 and self.follow

    def land_auction_move(self, auction, p):
        move = super().land_auction_move(auction, p)
        if move is None or not self._land_on():
            return move
        from mule_game.world import auction as A
        from .strategy import auction_state
        b = self._board_watch(auction, p)
        below = b.setdefault("below", [None] * auction.n)     # (the step each bidder went below the bid line)
        for r in range(auction.n):
            if auction.y[r] > A.LAND_BID_LINE_Y:
                if below[r] is None:
                    below[r] = b["step"]
            else:
                below[r] = None
        state = auction_state(auction, self).get("land")
        if state is None or auction.out[p] or p == auction.selling_player or auction.phase != "bid":
            b["choice"] = None
            return move
        label = 2 if move == A.UP else 3 if move == A.DOWN else 1
        if b.get("choice") is None or (b["step"] - b.get("chosen_at", 0)) >= BOARD_EVERY:
            x = self._land_inputs(auction, p, state[0], label, b)
            if self.recorder is not None and "ctx_i" not in b:
                ctx = b.get("ctx")
                self._ctx_n = getattr(self, "_ctx_n", -1) + 1
                self.recorder.append({"kind": "board_ctx", "ctx": None if ctx is None else ctx.astype(np.float16)})
                b["ctx_i"] = self._ctx_n
            if self.net is not None and getattr(self.net, "has_land", False):
                if "ctxp" not in b:
                    b["ctxp"] = self.net.land_context(b.get("ctx"))
                logits, value = self.net.land_forward(x, b["ctxp"])
            else:
                logits, value = np.zeros(len(LAND_CHOICES), np.float32), 0.0
            if self.follow:
                choice, logp = label, 0.0
            else:
                if self.brng is None:
                    self.brng = np.random.default_rng(self.nrng_seed * 31 + 7)
                choice, logp = pick(self._gated(logits), None, self.brng, self._temp("board"))
            b["choice"], b["chosen_at"] = choice, b["step"]
            if self.recorder is not None:
                feat = np.zeros(BF, np.float16)
                feat[:LF] = x
                rec = {"kind": "board", "head": 1, "obs": {"board": feat}, "masks": {},
                       "action": {"board": choice}, "logp": logp, "value": value,
                       "label": {"board": label}, "s0": 0, "s_end": 0, "ctx_i": b.get("ctx_i", -1)}
                self.recorder.append(rec)
                self._land_rec = (rec, b["worth"][p][0], p)   # (its reward: when the winner is known)
        choice = b["choice"]
        y = auction.y[p]
        if choice == 0:
            return move
        if choice == 1:
            return A.STILL
        if choice == 2:                                 # (up: from below the bid line too - it may come back in)
            return A.UP if y > A.STORE_ASK_Y else A.STILL
        if choice == 3 and b["step"] != b["chosen_at"]:
            return A.STILL                              # (back: one step down, then it stands)
        return A.DOWN if y < A.LAND_START_Y else A.STILL   # (drop: down to the start; not final)

    def _land_inputs(self, auction, p, limit, label, b) -> np.ndarray:
        """(Inputs version 7) the land auction as this bidder sees it now [LF]."""
        from mule_game.world import auction as A
        from . import valuation as V
        x = np.zeros(LF, np.float32)
        colony = auction.colony
        n = auction.n
        k = b["step"]
        H = b["hist"]
        plot = auction.plot
        pl = colony.players[p]

        def back(j):
            return H[-1 - j] if j < len(H) else H[0]

        def pos_y(y):
            return (A.LAND_BID_LINE_Y - y) / 2 / BOARD_POS_STEPS

        ticks = auction.time_left if not auction.time_left & 0x80 else 0
        leader = auction.buyer
        price = [price_of(auction, auction.y[r]) for r in range(n)]
        x[0] = ticks / 70.0
        x[1] = price[p] / 1000.0
        x[2] = pos_y(auction.y[p])
        x[3] = limit / 1000.0
        x[4] = price[leader] / 1000.0 if leader >= 0 else 0.0
        x[5] = 1.0 if leader == p else 0.0
        x[6 + label - 1] = 1.0
        x[9] = auction.store_bid / 1000.0
        x[10] = auction.store_ask / 1000.0
        x[11] = (auction.store_bid - auction.start_price) / 1000.0
        if plot.terrain in TERRAINS:
            x[12 + TERRAINS.index(plot.terrain)] = 1.0
        known = not plot.crystite_guess
        x[18] = (plot.crystite_survey & 0x0F) / 4.0
        x[19] = 0.0 if known else 1.0
        x[28] = 1.0 if plot.is_river else 0.0
        x[29] = 1.0 if plot.terrain.is_mountain else 0.0
        if "worth" not in b:                            # (what the plot is worth to each player: once an auction)
            w = []
            for r in range(n):
                try:
                    q = colony.players[r]
                    w.append((V.plot_worth(colony, q, plot, self.g), V.cluster_worth(colony, q, plot, self.g)))
                except Exception:                       # noqa: BLE001
                    w.append((0.0, 0.0))
            nb = [colony.neighbours(plot)] if hasattr(colony, "neighbours") else [[]]
            b["worth"], b["nbrs"] = w, nb[0]
        x[21] = b["worth"][p][0] / 1000.0
        x[22] = b["worth"][p][1] / 1000.0
        nbrs = b["nbrs"]
        x[23] = sum(1 for q in nbrs if q.owner is pl) / 4.0
        x[24] = sum(1 for q in nbrs if q.owner is not None and q.owner is not pl) / 4.0
        x[25] = sum(1 for q in nbrs if q.owner is None and not q.is_town) / 4.0
        x[26] = 1.0 if auction.selling_player < 0 else 0.0
        x[27] = 1.0 if auction.selling_player >= 0 else 0.0
        won = float(self.land_won.sum()) if hasattr(self, "land_won") else 0.0
        paid = float(self.land_paid.sum()) if hasattr(self, "land_paid") else 0.0
        x[30] = won / 10.0
        x[31] = (paid / won / 1000.0) if won else 0.0
        x[32] = getattr(self, "_last_land_price", 0) / 1000.0
        x[33] = colony.round / 12.0
        x[34] = max(0, colony.last_round - colony.round) / 12.0
        x[35] = pl.money / 2000.0
        x[36] = len(pl.plots) / 10.0
        x[37] = sum(1 for r in range(n) if not auction.out[r] and r != auction.selling_player) / 8.0
        x[38] = (price[leader] - price[p]) / 1000.0 if leader >= 0 else 0.0
        x[39] = k / 200.0
        if b.get("leader") != leader:
            b["leader"], b["leader_at"] = leader, k
        x[40] = (k - b.get("leader_at", k)) / 50.0
        x[41] = colony.store.land_price / 1000.0
        x[43] = (b.get("choice") or 0) / 4.0
        below = b.get("below") or [None] * n
        x[44] = 1.0 if below[p] is not None else 0.0     # (out of the bidding: below the bid line, and how long)
        x[45] = (k - below[p]) / 50.0 if below[p] is not None else 0.0
        for slot, r in enumerate(self.seat_order(colony, pl)[:MAXP]):
            if r >= n:
                continue
            o = LAND_GEN + slot * LAND_SLOT
            y = auction.y[r]
            q = colony.players[r]
            x[o] = 1.0
            x[o + 1] = 0.0 if auction.out[r] else 1.0
            x[o + 2] = 1.0 if r == auction.selling_player else 0.0
            x[o + 3] = pos_y(y)
            x[o + 4] = (back(2)[r] - y) / 2 / 2.0
            x[o + 5] = (back(8)[r] - y) / 2 / 8.0
            last_move = max(b["up"][r], b["down"][r])
            x[o + 6] = 1.0 if k - last_move >= 2 else 0.0
            x[o + 7] = min(k - last_move, 100) / 20.0
            x[o + 8] = math.asinh(q.money / 1000.0)
            x[o + 9] = min(20.0, q.money / max(1, price[r])) / 5.0
            x[o + 10] = (price[leader] - price[r]) / 1000.0 if leader >= 0 else 0.0
            x[o + 11] = 1.0 if r == leader else 0.0
            x[o + 12] = sum(1 for nb in nbrs if nb.owner is q) / 4.0
            x[o + 13] = 1.0 if any(nb.owner is q for nb in nbrs) else 0.0
            x[o + 14] = b["worth"][r][0] / 1000.0
            x[o + 15] = b["worth"][r][1] / 1000.0
            if hasattr(self, "land_won") and r < len(self.land_won):
                x[o + 16] = self.land_won[r] / 3.0
                x[o + 17] = self.land_paid[r] / 2000.0
            for i, j in enumerate((1, 2, 3, 4, 6, 8, 12, 16)):
                x[o + 18 + i] = pos_y(back(j)[r]) - x[o + 3]
            lt = b["lt"][r] if r < len(b["lt"]) else None
            if lt is not None:
                x[o + 26:o + 43] = lt[:17]
            x[o + 43] = q.money / 2000.0
            x[o + 44] = 1.0 if r == p else 0.0
            x[o + 45] = 1.0 if below[r] is not None else 0.0
            x[o + 46] = (k - below[r]) / 50.0 if below[r] is not None else 0.0
        np.clip(x, -12, 12, out=x)
        return x

    def _board_on(self) -> bool:
        """(Inputs version 7) the in-auction decision: a net with the board head,
        or recording for training at inputs version 7 (labels: the executor's moves)."""
        net = self.net
        if net is not None and getattr(net, "has_board", False):
            return True
        return self.recorder is not None and self.feature_version >= 7 and self.follow

    def _gated(self, logits: np.ndarray) -> np.ndarray:
        """(Play) the in-auction heads leave "follow" only when a choice beats it by
        the gate (NF_GATE, logits; 0 off): no coin flips on near ties."""
        if self.board_gate <= 0 or self._temp("board") != 0:
            return logits
        if np.max(logits[1:]) - logits[0] >= self.board_gate:
            return logits
        out = logits.copy()
        out[0] = np.max(logits) + 1.0
        return out

    @staticmethod
    def _goods_value(units: int, b: dict) -> float:
        """(The board head's reward) what holding ``units`` is worth: the units up
        to my need at the store's selling price (what a shortfall costs to make
        up), the rest at what the store pays for them now (a surplus held is not
        worth the store's price: food and energy spoil, and the rest was valued so
        high that holding looked better than selling - a head trained on that held
        its surplus and lost)."""
        need = int(b.get("need0", 0) or 0)
        ask = max(b.get("ask0", 0) or 0, b["price0"])
        bid = min(b.get("bid0", b["price0"]) or 0, b["price0"])
        low = min(units, need)
        return low * ask + max(0, units - need) * bid

    def _board_decide(self, auction, p, move, b):
        """Every BOARD_EVERY board steps while it trades (units left, not in a
        trade): the net's choice - follow the executor's move, hold, step towards
        the other side, step away - kept until the next one."""
        from mule_game.world import auction as A
        from .strategy import auction_state
        st = auction_state(auction, self).get("trade")
        pl = auction.colony.players[p]
        surplus = (pl.money - b["money0"]) + self._goods_value(pl.goods[Good(auction.good)], b) \
            - self._goods_value(b["goods0_me"], b)
        if b.get("last_rec") is not None:
            b["last_rec"]["s_end"] = surplus            # (what the last decision's steps earned, so far)
        plan = st[0] if st else None
        seller = bool(auction.seller[p])
        active = (plan is not None and plan.units > 0 and not auction.out[p] and auction.units[p] < plan.units
                  and (seller or not auction.broke[p]))
        in_trade = auction.trade_kind and p in (auction.buyer, auction.asker)
        if not active or in_trade:
            b["choice"] = None
            return move
        toward, away = (A.DOWN, A.UP) if seller else (A.UP, A.DOWN)
        label = 2 if move == toward else 3 if move == away else 1
        if b.get("choice") is None or (b["step"] - b.get("chosen_at", 0)) >= BOARD_EVERY:
            x = self._board_inputs(auction, p, plan, label, b)
            if self.recorder is not None and "ctx_i" not in b:      # (the auction's context, recorded once)
                ctx = b.get("ctx")
                self._ctx_n = getattr(self, "_ctx_n", -1) + 1
                self.recorder.append({"kind": "board_ctx", "ctx": None if ctx is None else ctx.astype(np.float16)})
                b["ctx_i"] = self._ctx_n
            if self.net is not None and getattr(self.net, "has_board", False):
                if "ctxp" not in b:
                    b["ctxp"] = self.net.board_context(b.get("ctx"))
                logits, value = self.net.board_forward(x, b["ctxp"])
            else:
                logits, value = np.zeros(len(BOARD_CHOICES), np.float32), 0.0
            if self.follow:
                choice, logp = label, 0.0
            else:
                if self.brng is None:
                    self.brng = np.random.default_rng(self.nrng_seed * 31 + 7)
                choice, logp = pick(self._gated(logits), None, self.brng, self._temp("board"))
            b["choice"], b["chosen_at"] = choice, b["step"]
            if self.recorder is not None:
                rec = {"kind": "board", "obs": {"board": x.astype(np.float16)}, "masks": {},
                       "action": {"board": choice}, "logp": logp, "value": value, "label": {"board": label},
                       "s0": surplus, "s_end": surplus, "ctx_i": b.get("ctx_i", -1)}
                self.recorder.append(rec)
                b["last_rec"] = rec
        choice = b["choice"]
        if choice == 0:
            return move
        if choice == 1:
            return A.STILL
        want = toward if choice == 2 else away
        y = auction.y[p]
        if want == A.UP:
            ok = y > A.SELLER_START_Y if seller else (y > A.STORE_ASK_Y or auction.store_empty)
        else:
            ok = y < A.STORE_BID_Y if seller else y < A.BUYER_START_Y
        return want if ok else A.STILL

    def _board_inputs(self, auction, p, plan, label, b) -> np.ndarray:
        """(Inputs version 7) the board as this trader sees it now [BF], refreshed at
        every in-auction decision (positions: price steps above the store's buying
        line / 35, its selling line at 1). BOARD_GEN general inputs, then
        BOARD_SLOT per player slot (me first, then the rivals in seat order)."""
        x = np.zeros(BF, np.float32)
        n = auction.n
        step = max(1, auction.price_step)
        bottom = auction.bottom_y
        bid = auction.store_bid
        colony = auction.colony
        pl = colony.players[p]
        g = Good(auction.good)
        ticks = auction.time_left if not auction.time_left & 0x80 else 0
        k = b["step"]
        H = b["hist"]

        def pos_y(y):
            return (bottom - y) / 2 / BOARD_POS_STEPS

        def pos_price(price):
            return (price - bid) / step / BOARD_POS_STEPS

        def back(j):                                     # positions j board steps ago
            return H[-1 - j] if j < len(H) else H[0]

        seller = [bool(auction.seller[r]) for r in range(n)]
        out = [bool(auction.out[r]) for r in range(n)]
        have = [auction._goods(r) for r in range(n)]
        need = [auction.need[r] for r in range(n)]
        pos = [pos_y(auction.y[r]) for r in range(n)]
        active_b = [r for r in range(n) if not seller[r] and not out[r] and not auction.broke[r]]
        active_s = [r for r in range(n) if seller[r] and not out[r] and have[r] > 0]
        store_stock = auction._store_stock
        trades = b["trades"]                             # (step, price, kind, units)
        # ---- general
        x[0] = ticks / 70.0
        x[1] = 1.0 if seller[p] else 0.0
        x[2] = pos[p]
        x[3] = (plan.units - auction.units[p]) / 10.0
        x[4] = auction.units[p] / 10.0
        x[5] = pos_price(plan.reservation) if plan.reservation else (0.0 if seller[p] else 1.0)
        x[6 + label - 1] = 1.0                           # (the executor's next move: hold / toward / away)
        x[9] = 1.0 if auction.store_empty else 0.0
        x[10] = store_stock / 50.0
        x[11] = colony.store.price[g] / 200.0
        x[12] = step / 4.0
        x[13] = pos_price(auction.best_bid) if auction.buyer >= 0 else -1.0
        x[14] = pos_price(auction.best_ask) if auction.asker >= 0 else (1.0 if not auction.store_empty else 2.0)
        x[15] = 1.0 if plan.mode in ("squeeze", "corner") else 0.0
        x[16] = pl.money / 2000.0
        x[17 + int(g)] = 1.0
        x[21] = colony.round / 12.0
        x[22] = (need[p] - have[p]) / 10.0
        x[23] = k / 200.0
        x[24] = 1.0 if b.get("held") else 0.0
        x[25] = len([r for r in active_s if r != p]) / 4.0
        x[26] = len([r for r in active_b if r != p]) / 4.0
        x[27] = 1.0 if auction.trade_kind else 0.0
        x[28] = (b.get("choice") if b.get("choice") is not None else 0) / 3.0
        x[29] = bid / 200.0                              # (the store's lines now: they rise when the board is pushed)
        x[30] = auction.store_ask / 200.0
        x[31] = (bid - b["bid0"]) / step / 40.0
        if trades:
            x[32] = pos_price(trades[-1][1])
            x[33] = trades[-1][1] / 200.0
            last3 = [t[1] for t in trades[-3:]]
            x[37] = pos_price(sum(last3) / len(last3))
            x[61] = (k - trades[-1][0]) / 100.0
        else:
            x[61] = k / 100.0
        x[34] = sum(t[3] for t in trades) / 20.0
        x[35] = sum(t[3] for t in trades if t[2] != 1) / 20.0          # (with the store)
        x[36] = sum(t[3] for t in trades if t[2] == 1) / 20.0          # (between players)
        hb = max((pos[r] for r in active_b), default=-1.0)
        ls = min((pos[r] for r in active_s), default=2.0)
        x[38] = ls - hb                                  # (the gap: lowest seller over highest buyer)
        x[39] = sum(max(0, need[r] - have[r]) for r in range(n) if not seller[r]) / 20.0
        x[40] = sum(max(0, have[r] - need[r]) for r in range(n) if seller[r]) / 20.0
        x[41] = len(active_b) / 8.0
        x[42] = len(active_s) / 8.0
        x[43] = have[p] / 20.0
        x[44] = (have[p] - need[p]) / 10.0
        x[45] = plan.units / 10.0
        x[46] = plan.store_units / 10.0
        short = getattr(auction, "total_short", 0) or 0
        x[47] = short / 20.0
        x[48] = 1.0 if short and store_stock < short else 0.0
        for i, j in enumerate((1, 2, 4, 8, 16)):         # (the store's stock and lines over this auction)
            sb = b["store"][-1 - j] if j < len(b["store"]) else b["store"][0]
            x[49 + i] = (store_stock - sb[0]) / 10.0
            if i >= 2:
                x[52 + i] = (bid - sb[1]) / step / 10.0
        kind = auction.trade_kind
        x[57] = 1.0 if kind == 1 else 0.0
        x[58] = 1.0 if kind == 0xFF else 0.0
        x[59] = 1.0 if kind == 0x80 else 0.0
        x[60] = 1.0 if kind and p in (auction.buyer, auction.asker) else 0.0
        x[62] = price_of(auction, auction.y[p]) / 200.0
        x[63] = need[p] / 20.0
        # (what selling into its own need would cost: food short -> less development time next
        #  round; energy short -> M.U.L.E.s without energy make nothing)
        lt = b["lt"][p] if p < len(b["lt"]) else None
        food, energy = pl.goods[Good.FOOD], pl.goods[Good.ENERGY]
        x[64] = b.get("users", 0) / 8.0
        x[65] = b.get("food_need", 0) / 6.0
        x[66] = (food - b.get("food_need", 0)) / 6.0
        x[67] = (energy - b.get("users", 0)) / 8.0
        x[68] = b.get("at_risk", 0.0) / 2000.0           # ($ a round its M.U.L.E.s make that need energy)
        x[69] = 1.0 if colony.round >= colony.last_round else 0.0
        x[70] = max(0, colony.last_round - colony.round) / 12.0
        x[71] = lt[13] if lt is not None else 0.0
        # ---- each player
        for slot, r in enumerate(self.seat_order(colony, pl)[:MAXP]):
            if r >= n:
                continue
            o = BOARD_GEN + slot * BOARD_SLOT
            y = auction.y[r]
            x[o] = 1.0
            x[o + 1] = 1.0 if seller[r] else 0.0
            x[o + 2] = 0.0 if out[r] else 1.0
            x[o + 3] = pos[r]
            x[o + 4] = (back(2)[r] - y) / 2 / 2.0        # (steps up per board step, last 2)
            x[o + 5] = (back(8)[r] - y) / 2 / 8.0        # (last 8)
            x[o + 6] = auction.units[r] / 10.0
            x[o + 7] = (need[r] - have[r]) / 10.0
            x[o + 8] = have[r] / 20.0
            x[o + 9] = colony.players[r].money / 2000.0
            last_move = max(b["up"][r], b["down"][r])
            x[o + 10] = 1.0 if k - last_move >= 2 else 0.0
            x[o + 11] = min(k - last_move, 100) / 20.0
            x[o + 12] = 1.0 if kind and r in (auction.buyer, auction.asker) else 0.0
            opp = active_b if seller[r] else active_s
            if opp:
                q = min(opp, key=lambda q: abs(pos[q] - pos[r]))
                x[o + 13] = (pos[r] - pos[q]) if seller[r] else (pos[q] - pos[r])
                vr = (back(4)[r] - y) / 2 / 4.0
                vq = (back(4)[q] - auction.y[q]) / 2 / 4.0
                closing = (vq - vr) if seller[r] else (vr - vq)      # (steps a board step the gap closes)
                gap = x[o + 13] * BOARD_POS_STEPS
                if closing > 0.05 and gap > 0:
                    t = gap / closing                                 # (where they would meet at these speeds)
                    x[o + 14] = pos[r] + (vr * t if not seller[r] else vr * t) / BOARD_POS_STEPS
                else:
                    x[o + 14] = pos[q] if not seller[r] else pos[r]
                x[o + 15] = min(gap / closing, 100) / 50.0 if closing > 0.05 and gap > 0 else 2.0
            else:
                x[o + 13] = 2.0
                x[o + 14] = pos[r]
                x[o + 15] = 2.0
            x[o + 16] = 1.0 if r == p else 0.0
            x[o + 17] = b["u_store"][r] / 10.0
            x[o + 18] = b["u_players"][r] / 10.0
            x[o + 19] = pos_price(b["paid"][r] / max(1, b["u_store"][r] + b["u_players"][r])) \
                if b["u_store"][r] + b["u_players"][r] else 0.0
            for i, j in enumerate((1, 2, 3, 4, 6, 8, 12, 16)):        # (where it stood j board steps ago)
                x[o + 20 + i] = pos_y(back(j)[r]) - pos[r]
            x[o + 28] = need[r] / 20.0
            x[o + 29] = 1.0 if need[r] > have[r] else 0.0
            x[o + 30] = auction.wants[r] / 10.0
            x[o + 31] = 1.0 if auction.in_market[r] else 0.0
            x[o + 32] = 1.0 if b["up"][r] > b["down"][r] else (-1.0 if b["down"][r] > b["up"][r] else 0.0)
            pr = max(1, price_of(auction, y))
            x[o + 33] = min(40.0, colony.players[r].money / pr) / 10.0   # (units it could pay for at its price)
            x[o + 34] = 1.0 if auction.broke[r] else 0.0
            x[o + 35] = (b["goods0"][r] - have[r]) / 10.0 if seller[r] else (have[r] - b["goods0"][r]) / 10.0
            q = colony.players[r]                        # (the long term: all goods held, live; the rest once an auction)
            for gi, gg in enumerate(GOODS):
                x[o + 36 + gi] = q.goods[gg] / 20.0
            x[o + 40] = math.asinh(q.money / 1000.0)
            lt = b["lt"][r] if r < len(b["lt"]) else None
            if lt is not None:
                x[o + 41:o + 58] = lt[:17]
        np.clip(x, -12, 12, out=x)
        return x

    def _long_term(self, colony, p) -> list:
        """(Inputs version 7) each seat's long-term standing, once an auction (the
        board head's player slots): M.U.L.E.s and production per good, plots, land
        value, score, rank, food and energy balance for next round, score gap to me."""
        from mods.smart_ai import valuation as SV
        from mule_game.world import scoring
        try:
            hold = colony.holdings()
            n = len(colony.players)
            scores = [scoring.player_score(colony, q, hold) for q in colony.players]
            out = []
            for s in range(n):
                q = colony.players[s]
                v = np.zeros(20, np.float32)
                for g in GOODS:
                    v[int(g)] = hold.mules[g][s] / 6.0
                    v[4 + int(g)] = hold.produced[g][s] / 20.0
                v[8] = hold.plots[s] / 10.0
                v[9] = scores[s].land / 10000.0
                v[10] = scores[s].total / 20000.0
                v[11] = q.rank / 3.0
                try:
                    needs = SV.Needs(colony, hold, q)
                    v[12] = (needs.food_made + needs.food_held - needs.food_need) / 10.0
                    v[13] = (needs.energy_made + needs.energy_held - needs.users - 1) / 10.0
                except Exception:                           # noqa: BLE001
                    pass
                v[14] = (scores[s].total - scores[p].total) / 10000.0
                v[15] = scores[s].goods / 10000.0
                v[16] = hold.mule_total[s] / 12.0
                out.append(v)
            return out
        except Exception:                                   # noqa: BLE001
            return [np.zeros(20, np.float32) for _ in colony.players]

    def _need_costs(self, colony, p) -> dict:
        """(Inputs version 7) my food need, energy users, and the $ a round of
        production that needs energy (at the store's prices): what a shortfall costs."""
        try:
            hold = colony.holdings()
            pl = colony.players[p]
            users = hold.energy_users(pl)
            risk = sum(hold.produced[g][p] * colony.store.price[g] for g in GOODS if g is not Good.ENERGY)
            return {"users": users, "food_need": colony.food_need, "at_risk": float(risk)}
        except Exception:                                   # noqa: BLE001
            return {}

    # -- the goods-auction board: where everybody stands and how they move
    def _board_watch(self, auction, p) -> dict:
        """The goods-auction board each step of this auction (kept in the auction
        state): every trader's position (y falls as one moves up) for the last
        BOARD_HIST steps, the step each last moved up / down, the units each has
        traded with the store and with players and what it paid / got, every
        trade's step, price and kind, and the store's stock and lines."""
        from .strategy import auction_state
        st = auction_state(auction, self)
        b = st.get("board")
        n = auction.n
        if b is None:
            g = Good(auction.good)
            pl = auction.colony.players[p]
            b = st["board"] = {"step": 0, "y": list(auction.y[:n]), "up": [-999] * n, "down": [-999] * n,
                               "hist": [list(auction.y[:n])], "money0": pl.money, "goods0_me": pl.goods[g],
                               "goods0": [auction._goods(r) for r in range(n)],
                               "price0": auction.colony.store.price[g], "bid0": auction.store_bid,
                               "ask0": auction.store_ask, "need0": auction.need[p],
                               "units": list(auction.units[:n]), "money": [q.money for q in auction.colony.players],
                               "u_store": [0] * n, "u_players": [0] * n, "paid": [0] * n, "trades": [],
                               "store": [(auction._store_stock, auction.store_bid)],
                               "ctx": getattr(self, "_board_ctx", None), "lt": self._long_term(auction.colony, p),
                               **self._need_costs(auction.colony, p)}
            self._board_ctx = None
        b["step"] += 1
        k = b["step"]
        for r in range(n):
            y0, y1 = b["y"][r], auction.y[r]
            if y1 < y0:
                b["up"][r] = k
            elif y1 > y0:
                b["down"][r] = k
            du = auction.units[r] - b["units"][r]
            if du > 0:                                  # (units changed hands since the last step)
                m = auction.colony.players[r].money
                kind = auction.trade_kind or 1
                if kind == 1:
                    b["u_players"][r] += du
                else:
                    b["u_store"][r] += du
                b["paid"][r] += abs(m - b["money"][r])
                if auction.seller[r] or kind != 1:      # (each trade once: from the seller's side, or the store's)
                    price = abs(m - b["money"][r]) // du if m != b["money"][r] else price_of(auction, auction.y[r])
                    b["trades"].append((k, price, kind, du))
        b["units"] = list(auction.units[:n])
        b["money"] = [q.money for q in auction.colony.players]
        b["y"] = list(auction.y[:n])
        b["hist"].append(b["y"])
        if len(b["hist"]) > BOARD_HIST + 1:
            del b["hist"][0]
        b["store"].append((auction._store_stock, auction.store_bid))
        if len(b["store"]) > BOARD_HIST + 1:
            del b["store"][0]
        return b

    def _hold_for_buyers(self, auction, p, move, b):
        """A seller does not walk down to buyers who are walking up to it: while
        a buyer below it has stepped up within the last HOLD_WINDOW board steps
        (or the auction has just begun and they are still setting off), it holds
        its price instead of the executor's step down. It walks down as before
        once the buyers stand still, when the clock runs short, when another
        seller asks less (the buyers would meet that one first), when the store
        still has stock and it asks at least the store's price, or in a trade."""
        from mule_game.world import auction as A
        from .strategy import price_at
        try:
            if move != A.DOWN or not auction.seller[p] or auction.out[p]:
                return move
            if auction.trade_kind and p in (auction.buyer, auction.asker):
                return move
            ticks = auction.time_left if not auction.time_left & 0x80 else 0
            if ticks < HOLD_END_TICKS:
                return move
            y = auction.y[p]
            here = price_at(auction, y)
            if not auction.store_empty and here >= auction.store_ask:
                return move
            n = auction.n
            for r in range(n):
                if r != p and auction.seller[r] and not auction.out[r] and auction._goods(r) > 0 \
                        and auction.y[r] > y:
                    return move                                 # (another seller asks less)
            k = b["step"]
            for r in range(n):
                if auction.seller[r] or auction.out[r] or auction.broke[r] or auction.y[r] <= y:
                    continue
                if k <= HOLD_GRACE or k - b["up"][r] <= HOLD_WINDOW:
                    return A.STILL
        except Exception:                                   # noqa: BLE001
            return move
        return move

    @staticmethod
    def _no_wrap(auction, p, move):
        """Never bid up to the store's line with less money than the store's price:
        the store sells a unit without looking at the purse, and the 16-bit money
        would wrap round to a fortune (an engine quirk the player must not use;
        trained nets found it)."""
        from mule_game.world import auction as A
        from .strategy import price_at
        try:
            if auction.seller[p] or auction.colony.players[p].money >= auction.store_ask:
                return move
            here, step = price_at(auction, auction.y[p]), max(1, auction.price_step)
        except Exception:                                   # noqa: BLE001
            return move
        if here + 2 * step >= auction.store_ask:
            return A.DOWN if auction.y[p] < A.BUYER_START_Y else A.STILL
        if move == A.UP and here + 3 * step >= auction.store_ask:
            return A.STILL
        return move

    def _cunning(self):
        """(market "cunning") a cunning computer that plans and makes this player's goods trades."""
        if self._smart is None:
            from mods.smart_ai import SmartComputer
            self._smart = SmartComputer(level="sharp")
        return self._smart

    @staticmethod
    def _cunning_plan(auction, p):
        """(teaching) the cunning computer's plan for this auction (smart_ai.goods_auction.plan)."""
        from mods.smart_ai import goods_auction as SGA
        from mods.smart_ai import valuation as SV
        colony = auction.colony
        good = Good(auction.good)
        memory = SV.memory(colony)
        if good is Good.CRYSTITE and memory.get("crystite_round") != colony.round:
            memory["crystite_round"] = colony.round
            memory["crystite_seen"].append(colony.store.price[good])
        memory.setdefault(("price", auction.good, colony.round), colony.store.price[good])
        return SGA.plan(auction, p, "sharp", SGA.MarketCorner("sharp"))

    def _cunning_trader(self, auction) -> None:
        """(executor "cunning") the network's plan - sell or buy, how many, its
        reservation price, trade or corner/squeeze - carried out with the
        cunning computer's moves in the auction (smart_ai.goods_auction.GoodsTrader)
        instead of the genome strategy's."""
        from mods.smart_ai import goods_auction as SGA
        from .strategy import auction_state
        state = auction_state(auction, self)
        st = state.get("trade")
        if st is None:
            return
        plan = st[0]
        trader = SGA.GoodsTrader("sharp", SGA.ShortageSqueeze("sharp"))
        trader.plan = SGA.Plan(plan.sell, plan.units, plan.store_units, plan.reservation,
                               plan.mode if plan.mode in ("trade", "corner", "squeeze") else "trade")
        trader.walker = st[4]
        state["cunning_trader"] = trader

    def _plan(self, auction, p) -> Plan:
        from mods.ai_personalities.strategies.strategy import store_lines
        colony = auction.colony
        player = colony.players[p]
        good = Good(auction.good)
        n = len(colony.players)
        need = [auction.need[r] for r in range(n)]
        have = [auction._goods(r) for r in range(n)]
        bid, ask = store_lines(auction)
        self.close_auction(colony)
        obs = self._observe(colony, player, "goods", {"good": good, "need": need, "have": have, "bid": bid,
                                                    "ask": ask, "total_short": getattr(auction, "total_short", 0)})
        plot_logits, heads = self._forward(obs)
        self._board_ctx = getattr(self.net, "last_ctx", None) if self.net is not None and self.policy is None else None
        mine = have[p]
        label = None
        if self.teacher is not None and getattr(self, "cunning_market_teacher", False):
            label = plan_label(self._cunning_plan(auction, p), colony.store.price[good])
        elif self.teacher is not None:
            label = plan_label(self.teacher._plan(auction, p), colony.store.price[good])
        units_mask = np.ones(UNIT_BINS, bool)
        role, lp0 = pick(heads["role"], None, self.nrng, self._temp("role"))
        if self.follow and label is not None:
            role = label["role"]
        if role == 1:
            units_mask[min(mine, UNIT_BINS - 1) + 1:] = False
        units, lp1 = pick(heads["units"], units_mask, self.nrng, self._temp("units"))
        if self.follow and label is not None:
            units = label["units"] if units_mask[label["units"]] else int(np.flatnonzero(units_mask)[-1])
            label["units"] = units
        store_mask = np.zeros(UNIT_BINS, bool)
        store_mask[:units + 1] = True
        sto, lp2 = (pick(heads["store"], store_mask, self.nrng, self._temp("store")) if role == 1 and units
                    else (0, 0.0))
        res, lp3 = pick(heads["res"], None, self.nrng, self._temp("res")) if units else (0, 0.0)
        mode, lp4 = pick(heads["mode"], None, self.nrng, self._temp("mode")) if units else (0, 0.0)
        if self.follow and label is not None:
            if label["store"] > units:
                label["store"] = units
            sto = max(0, label["store"]) if role == 1 and units else 0
            res = max(0, label["res"]) if units else 0
            mode = max(0, label["mode"]) if units else 0
        action = {"role": role, "units": units, "store": sto if role == 1 and units else -1,
                  "res": res if units else -1, "mode": mode if units else -1}
        masks = {"units": units_mask, "store": store_mask}
        self._record("goods", obs, masks, action, lp0 + lp1 + lp2 + lp3 + lp4, float(heads["value"][0]), label)
        price = max(1, colony.store.price[good])
        reservation = int(round(price * RES_RATIOS[res]))
        if self.feature_version >= 8 and self._decl_on():    # (the other side's plan, for the declaring clock)
            self._alt_plans = {id(auction): {role == 1: None}}
            other = 1 - role
            um = np.ones(UNIT_BINS, bool)
            if other == 1:
                um[min(mine, UNIT_BINS - 1) + 1:] = False
            u2 = int(np.argmax(np.where(um, heads["units"], -1e9)))
            sm = np.zeros(UNIT_BINS, bool)
            sm[:u2 + 1] = True
            s2 = int(np.argmax(np.where(sm, heads["store"], -1e9))) if other == 1 and u2 else 0
            r2 = int(np.argmax(heads["res"])) if u2 else 0
            m2 = int(np.argmax(heads["mode"])) if u2 else 0
            rv2 = int(round(price * RES_RATIOS[r2]))
            self._alt_plans[id(auction)][other == 1] = (
                Plan(True, u2, s2, reservation=rv2, mode="squeeze" if m2 else "trade") if other == 1
                else Plan(False, u2, reservation=rv2, mode="corner" if m2 else "trade"))
        if role == 1:
            plan = Plan(True, units, sto, reservation=reservation, mode="squeeze" if mode else "trade")
        else:
            plan = Plan(False, units, reservation=reservation, mode="corner" if mode else "trade")
        if self.feature_version >= 8 and getattr(self, "_alt_plans", None):
            self._alt_plans[id(auction)][role == 1] = plan
        return plan


def plan_label(plan: Plan, price: int) -> dict:
    """A GenomeStrategy plan in the network's action terms."""
    units = max(0, min(UNIT_BINS - 1, int(plan.units)))
    return {"role": 1 if plan.sell else 0, "units": units,
            "store": max(0, min(units, int(plan.store_units))) if plan.sell else -1,
            "res": res_bin(plan.reservation / max(1, price)) if units else -1,
            "mode": (1 if plan.mode in ("corner", "squeeze") else 0) if units else -1}


# ---------------------------------------------------------------- the game's loader
_NETS: dict = {}


def _temp(self, head: str) -> float:
    """The temperature for one head: near-tie draws (negative) only on the
    heads ``near_heads`` names, the best choice on the others."""
    if self.temperature < 0 and self.near_heads is not None and head not in self.near_heads:
        return 0.0
    return self.temperature


NeuralFullStrategy._temp = _temp


def strategy_from_file(path: str, seed: int = 0, variability: float = 0.0):
    """A personality file with "strategy": "neural_full": its weights file
    ("weights", next to it) and settings ("temperature": 0 its best choice
    every time, more: drawn, so copies differ; or "near_tie": m, drawn only
    among choices within m logits of the best, on the "near_tie_heads" only).
    The mod's variability setting v (a fraction: 0.10 for 10%) only widens the
    near-tie window, to 3*v if that is wider (10%: 0.3, the shipped setting);
    it never draws on every head, which costs the Champion games."""
    with open(path) as f:
        data = json.load(f)
    weights = os.path.join(os.path.dirname(path), data.get("weights", "neural_full.npz"))
    net = _NETS.get(weights)
    if net is None:
        net = _NETS[weights] = NumpyNet(weights)
    temperature = float(data.get("temperature", 0.0))
    if data.get("near_tie"):                    # (variety only among near-equal choices: see pick)
        temperature = -float(data["near_tie"])
    v = float(variability or 0.0)
    if v > 0:
        width = -temperature if temperature < 0 else 0.0
        temperature = -max(width, 3.0 * v)
    s = NeuralFullStrategy(net, seed=seed, temperature=temperature,
                           name=data.get("name", "Neural"), teacher_id=data.get("teacher_id", "adaptive"))
    s.executor = data.get("executor", "genome")
    s.market = data.get("market", "net")
    if temperature < 0 and data.get("near_tie_heads"):
        s.near_heads = tuple(data["near_tie_heads"])
    return s
