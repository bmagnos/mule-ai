"""``NeuralStrategy``: a genome player steered by a small neural network.

The body is a genome (normally the Adaptive Champion's: the cunning
computer's whole-farm planner for its M.U.L.E.s, evolved land and auction
play). Once a round, at its first decision, the network reads what a player
can see (``features``: the round, its money and standing, the colony's
food / energy / smithore balance, the store's stock and prices, its own
farm and crystite land) and sets the genes in ``STEERED`` for that round:

    gene = base gene + span x tanh(network output)

so the planner's shortage premiums and safety stocks, how much smithore is
worth now, what a re-outfit must gain, the money kept, the land bids and
the auction play (cash target, patience, sell ratio, speculation, corners)
move with the situation. A network whose last layer is zero plays exactly
as its body.

The network: ``N_FEATURES`` -> hidden layers (tanh; default one of
``HIDDEN``; none: linear) -> ``len(STEERED)`` (tanh), plain numpy, its
weights a flat list (``n_params(hidden)``). Trained by evolution
strategies in the league of advanced computers (tools/train_neural.py).
A personality file with ``"strategy": "neural"`` carries ``"policy"`` (the
flat weights) beside its ``"genes"`` (the body).
"""
from __future__ import annotations

import json
import math

import numpy as np

from mule_game.world.model import Good

from . import genome as G
from .strategy import GenomeStrategy

HIDDEN = 24
# gene: span (the most the network moves it from the body's value)
STEERED = {
    "plan_short_energy": 150, "plan_short_food": 120, "plan_food_safety": 2, "plan_energy_safety": 2,
    "plan_smithore_now": 0.4, "plan_switch": 100, "plan_keep": 120,
    "land_share": 0.5, "land_reserve": 250, "land_margin": 80, "walk_penalty": 6,
    "cash_target": 500, "sell_patience": 1.0, "buy_patience": 0.8, "mineral_sell_ratio": 0.25,
    "spec_budget": 0.4, "spec_edge": 15, "corner": 0.3, "squeeze_premium": 30, "food_sell_deep": 1.5,
}
GOODS = (Good.FOOD, Good.ENERGY, Good.SMITHORE, Good.CRYSTITE)
N_FEATURES = 34


def features(colony, player) -> np.ndarray:
    """What the player sees at the start of its round's decisions, scaled to about -1..1."""
    store = colony.store
    p = player.number
    last = max(1, getattr(colony, "last_round", 12))
    rnd = colony.round
    holdings = colony.holdings()
    worth = []
    for q in colony.players:
        w = q.money + len([pl for pl in q.plots if not pl.is_town]) * 500
        for good in GOODS:
            w += q.goods.get(good, 0) * store.price[good] if hasattr(q, "goods") and isinstance(q.goods, dict) else 0
        worth.append(w)
    mine = worth[p]
    best_other = max(w for i, w in enumerate(worth) if i != p) if len(worth) > 1 else mine
    rank = sum(1 for w in worth if w > mine)
    # the colony's food and energy: made next round (M.U.L.E.s) against what is needed
    mules = {good: sum(holdings.mules[good]) for good in GOODS}
    players = len(colony.players)
    food_need = players * 4 + rnd // 4 * players
    energy_use = sum(mules[g] for g in GOODS if g is not Good.ENERGY)
    own = [holdings.mules[good][p] for good in GOODS]
    own_total = sum(own) or 1
    plots = [pl for pl in player.plots if not pl.is_town]
    crystite = max([(pl.crystite_survey & 0x0F) for pl in plots] or [0])
    free = sum(1 for pl in colony.all_plots() if pl.owner is None and not pl.is_town)
    worked = [pl for pl in plots if pl.outfit is not None]
    own_cluster = (sum(1 for pl in worked if any(n.owner is player and n.outfit is pl.outfit and n is not pl
                                                for n in colony.neighbours(pl))) / len(worked)) if worked else 0.0
    seen = set()
    free_same_terrain = 0
    for pl in plots:
        for n in colony.neighbours(pl):
            if n.owner is None and not n.is_town and n.terrain is pl.terrain and id(n) not in seen:
                seen.add(id(n))
                free_same_terrain += 1
    unmuled = sum(1 for pl in colony.all_plots() if pl.owner is not None and pl.outfit is None and not pl.is_town)
    smithore_supply = store.stock[Good.SMITHORE] + mules[Good.SMITHORE] * 3
    smithore_demand = 2 * (min(unmuled + min(free, 8), 14) + max(0, 14 - store.mules)) // 2
    try:
        from mods.smart_ai import market
        no_pirates = market.no_pirates_odds(colony, 1) if rnd < last else 1.0
    except Exception:                                   # noqa: BLE001
        no_pirates = 1.0
    x = [
        rnd / last, (last - rnd) / last,
        math.tanh(player.money / 2000), math.tanh((mine - best_other) / 5000), rank / 3,
        math.tanh((mules[Good.FOOD] * 3 - food_need) / 10),
        math.tanh((mules[Good.ENERGY] * 3 - energy_use) / 10),
        math.tanh(store.stock[Good.FOOD] / 20), math.tanh(store.stock[Good.ENERGY] / 20),
        math.tanh(store.stock[Good.SMITHORE] / 20), store.mules / 14,
        store.price[Good.FOOD] / 100, store.price[Good.ENERGY] / 100,
        store.price[Good.SMITHORE] / 100, store.price[Good.CRYSTITE] / 150,
        len(plots) / 10, sum(1 for pl in plots if pl.outfit is None) / 5,
        own[0] / own_total, own[1] / own_total, own[2] / own_total, own[3] / own_total,
        crystite / 4, sum(mules.values()) / 30,
        # (from hand-played test games against the agents)
        # smithore boom and bust: next round's smithore supply against the M.U.L.E. factory's demand
        math.tanh((smithore_supply - smithore_demand) / 10), 1.0 if store.mules == 0 else 0.0,
        store.mule_price / 200,
        # pirates: the chance none comes at the next round event (the visible pool; none after the last)
        no_pirates,
        # the end game: cheap M.U.L.E.s and food at the cap pay back fast
        1.0 if last - rnd < 3 else 0.0,
        # its own minerals held, and its place in the development order (the leader goes first)
        math.tanh(player.goods.get(Good.SMITHORE, 0) / 10), math.tanh(player.goods.get(Good.CRYSTITE, 0) / 10),
        getattr(player, "rank", 0) / 3,
        # clusters (the neighbour bonus: +1 for an own neighbour working the same good)
        own_cluster, math.tanh(free_same_terrain / 4),
        1.0,
    ]
    return np.asarray(x, dtype=np.float64)


def _sizes(hidden) -> list:
    hidden = (hidden,) if isinstance(hidden, int) else tuple(hidden)
    return [N_FEATURES] + [h for h in hidden if h > 0] + [len(STEERED)]


def n_params(hidden=HIDDEN) -> int:
    """Weights of a network with these hidden layers (an int, a list; 0 or []: linear)."""
    sz = _sizes(hidden)
    return sum(a * b + b for a, b in zip(sz, sz[1:]))


def unpack(w, hidden=HIDDEN) -> list:
    """[(W, b), ...] layer by layer."""
    w = np.asarray(w, dtype=np.float64)
    sz = _sizes(hidden)
    out, at = [], 0
    for a, b in zip(sz, sz[1:]):
        W = w[at:at + a * b].reshape(b, a)
        at += a * b
        out.append((W, w[at:at + b]))
        at += b
    return out


def forward(layers, x):
    for W, b in layers:
        x = np.tanh(W @ x + b)
    return x


def init_params(rng: np.random.Generator, hidden=HIDDEN) -> np.ndarray:
    """Random hidden layers, zero last layer: plays exactly as the body."""
    sz = _sizes(hidden)
    parts = []
    for k, (a, b) in enumerate(zip(sz, sz[1:])):
        last = k == len(sz) - 2
        parts.append(np.zeros(a * b) if last else rng.normal(0, 1 / math.sqrt(a), a * b))
        parts.append(np.zeros(b))
    return np.concatenate(parts)


class NeuralStrategy(GenomeStrategy):
    """See the module docstring."""

    kind = "neural"

    def __init__(self, genes: dict | None = None, policy=None, seed: int = 0, variability: float = 0.0,
                 name: str = "Neural", liveliness: float | None = None, hidden=HIDDEN):
        super().__init__(genes, seed=seed, variability=variability, name=name, liveliness=liveliness)
        self.base = dict(self.g)
        self.net = unpack(policy if policy is not None else np.zeros(n_params(hidden)), hidden)
        self._round = None
        # a game's own variation (``variability``, from its own generator): every
        # output moved by up to +-variability of its span for the whole game
        self.offset = np.array([self.rng.uniform(-variability, variability) for _ in STEERED]) \
            if variability > 0 else np.zeros(len(STEERED))
        self.steering: list = []          # (round, {gene: value}) - for the reports

    def _steer(self, colony, player) -> None:
        if self._round == colony.round:
            return
        self._round = colony.round
        out = forward(self.net, features(colony, player)) + self.offset
        g = dict(self.base)
        for o, (gene, span) in zip(out, STEERED.items()):
            g[gene] = self.base[gene] + span * float(o)
        g = G.clip(g)
        self.g.clear()
        self.g.update(g)                  # (in place: the auction plans hold this dict)
        if len(self.steering) < 20:
            self.steering.append((colony.round, {k: g[k] for k in STEERED}))

    def land_grant_plot(self, colony, player, from_plot):
        self._steer(colony, player)
        return super().land_grant_plot(colony, player, from_plot)

    def land_auction_limit(self, auction, p, spendable):
        self._steer(auction.colony, auction.colony.players[p])
        return super().land_auction_limit(auction, p, spendable)

    def mule_move(self, colony, player, done):
        self._steer(colony, player)
        return super().mule_move(colony, player, done)

    def plan_goods(self, auction, p):
        self._steer(auction.colony, auction.colony.players[p])
        return super().plan_goods(auction, p)


def strategy_from_file(path: str, seed: int = 0, variability: float = 0.0) -> NeuralStrategy:
    with open(path) as f:
        data = json.load(f)
    return NeuralStrategy(data["genes"], data["policy"], seed=seed, variability=variability,
                          name=data.get("name", "Neural"), hidden=data.get("network", {}).get("hidden", HIDDEN))
