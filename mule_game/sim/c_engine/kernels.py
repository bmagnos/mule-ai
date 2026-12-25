"""The mods' strategies' hot valuations in C (planner.c ...), called from the
mods' Python code while a C-engine game plays.

``active`` is the loaded library while ``play_game(..., engine="c")`` plays
(``kernels_on``), else None; the mods' code asks ``kernels.active`` and, when
it is set, hands the work to the C function here, which gives exactly what
the Python code gives (same arithmetic, same order; the Python code stays the
reference: ``tools/check_fastsim.py --py-strategies``). The game itself never
turns them on.
"""
from __future__ import annotations

from contextlib import contextmanager

from mule_game import modding
from mule_game.world import ai, production
from mule_game.world import store as S
from mule_game.world.model import Good

from . import mirrors

_GOODS = tuple(Good)
_FOOD, _ENERGY, _CRYSTITE = Good.FOOD, Good.ENERGY, Good.CRYSTITE
ffi = rng_to_c = rng_from_c = None      # (c_engine's, once its library is loaded: kernels_on)
active = None           # the C library while a C-engine game plays (else None)
enabled = True          # c_engine.strategies_in_c(False) turns them off


@contextmanager
def kernels_on(on: bool = True):
    """The kernels on for a C-engine game (if the library is built and
    ``enabled``); restores the previous state afterwards."""
    global active
    saved = active
    if on and enabled:
        global ffi, rng_to_c, rng_from_c
        from . import library
        active = library()
        if active is not None:
            from . import ffi, rng_from_c, rng_to_c      # (set once the library is loaded)
    try:
        yield
    finally:
        active = saved


# ---------------------------------------------------------------- smart_ai planner.Farm
def farm_plan(farm, planner) -> list | None:
    """``Farm.plan()`` in C (planner.c); None when the C code cannot take this
    farm (then the caller runs the Python code)."""
    lib = active
    if lib is None or type(farm) is not planner.Farm:
        return None
    if not mirrors.unchanged("planner"):
        return None
    costs = farm._costs
    if costs is None:
        costs = farm._costs = farm._plot_costs()
    if not costs:
        return None                     # (not whole dollars: Farm._cost adds them up)
    goods = planner.GOODS
    n = len(farm.plots)
    if n > 256:
        return None
    options = farm.options
    outfit = [-1 if pl.outfit is None else int(pl.outfit) for pl in farm.plots]
    opt_start, opts = [0], []
    for o in options:
        opts.extend(int(g) for g in o)
        opt_start.append(len(opts))
    nb_start, nbs = [0], []
    for nb in farm.neighbours:
        nbs.extend(nb)
        nb_start.append(len(nbs))
    # how many plots may take each good: the learning curve's reach
    reach = [sum(1 for o in options if g in o) for g in goods]
    bases, memo = farm.bases, farm.memo
    out_start = [-1] * (4 * n)
    out: list = []
    most = [0.0, 0.0, 0.0, 0.0]         # the most a plot can make of a good, summed (the curves' reach)
    for i in range(n):
        for g in options[i]:
            gi = int(g)
            out_start[i * 4 + gi] = len(out)
            top = 0
            for learning in range(reach[gi] // 3 + 1):
                for nb in (0, 1):
                    units = bases[i][g] + learning           # (as Farm.per_round adds them up)
                    if nb:
                        units += 1
                    found = memo.get((i, g, units))
                    if found is None:
                        found = farm._output(i, g, units)
                    out.append(found)
                    if found > top:
                        top = found
            most[gi] += top
    cost = []
    for row, pl in zip(costs, farm.plots):
        for g in goods:
            cost.append(row.get(g, 0))
        cost.append(row[None])
    curves = []
    for g in (goods[0], goods[1]):
        pc = farm.prices[g]
        others = pc.others
        span = int(min(max(0, 0xFF - others), int(most[int(g)]))) + 2
        curves.append([pc(m) for m in range(span)])
    from mods.smart_ai import valuation as v
    f = ffi.new("FarmIn *")
    keep = [ffi.new("int[]", outfit), ffi.new("int[]", opt_start), ffi.new("int[]", opts or [0]),
            ffi.new("int[]", nb_start), ffi.new("int[]", nbs or [0]), ffi.new("int[]", out_start or [0]),
            ffi.new("double[]", out or [0.0]), ffi.new("double[]", cost or [0.0]),
            ffi.new("int[]", curves[0]), ffi.new("int[]", curves[1])]
    f.n = n
    (f.outfit, f.opt_start, f.opts, f.nb_start, f.nbs, f.out_start, f.out, f.cost,
     f.curve_food, f.curve_energy) = keep
    f.curve_food_len, f.curve_energy_len = len(curves[0]), len(curves[1])
    f.price_smithore = farm.prices[goods[2]]
    f.price_crystite = farm.prices[goods[3]]
    f.food_need = farm.food_need + planner.FOOD_SAFETY
    f.food_held, f.energy_held = farm.food_held, farm.energy_held
    f.energy_safety = planner.ENERGY_SAFETY
    f.buy_spread = planner.BUY_SPREAD
    f.food_premium, f.energy_premium = v.SHORT_FOOD_PREMIUM, v.SHORT_ENERGY_PREMIUM
    f.surplus_cap = v.SURPLUS_FORECAST_CAP
    f.left = farm.left
    f.iterations = planner.ITERATIONS
    f.margin = 1e-6
    plan = ffi.new("int[]", max(1, n))
    if lib.mule_farm_plan(f, plan):
        return None
    return [None if plan[i] < 0 else goods[plan[i]] for i in range(n)]


# ---------------------------------------------------------------- ai_personalities valuation
_GENOME_GENES = ("neighbour_weight", "learning_weight", "pref_food", "pref_energy", "pref_smithore",
                 "pref_crystite", "short_food_premium", "short_energy_premium", "surplus_keep", "surplus_cap",
                 "horizon", "crystite_insight", "crystite_guess", "cluster_bonus", "room_bonus")


def _colony_static(colony):
    """The plots' flags and neighbour lists (fixed for a colony)."""
    found = colony.__dict__.get("_c_genome_static")
    if found is None:
        plots = colony.all_plots()
        index = {id(pl): i for i, pl in enumerate(plots)}
        flags = [(1 if pl.is_town else 0) | (2 if pl.is_river else 0) for pl in plots]
        nb_start, nbs = [0], []
        for pl in plots:
            nbs.extend(index[id(n)] for n in colony.neighbours(pl))
            nb_start.append(len(nbs))
        found = (plots, index, ffi.new("int[]", flags), ffi.new("int[]", nb_start), ffi.new("int[]", nbs or [0]))
        colony.__dict__["_c_genome_static"] = found
    return found


class _GenomeView:
    """The colony as the genome valuation reads it, for one Holdings (the
    callers work out a Holdings for each decision and change nothing while
    they use it); the contexts (genes and needs on top) by key."""

    def __init__(self, colony, holdings, v):
        store_rules = S
        plots, index, flags, nb_start, nbs = _colony_static(colony)
        self.colony, self.holdings, self.index = colony, holdings, index
        self.plots = plots
        self.flags, self.nb_start, self.nbs = flags, nb_start, nbs
        self.owner = ffi.new("int[]", [pl.owner.number if pl.owner is not None else -1 for pl in plots])
        self.outfit = ffi.new("int[]", [int(pl.outfit) if pl.outfit is not None else -1 for pl in plots])
        base = []
        for pl in plots:
            y = pl.base_yield
            base.extend((y[Good.FOOD], y[Good.ENERGY], y[Good.SMITHORE]))
        self.base = ffi.new("int[]", base)
        np_ = len(colony.players)
        self.np = np_
        mules = []
        for g in Good:
            mules.extend(holdings.mules[g])
        self.mules = ffi.new("int[]", mules)
        store = colony.store
        self.fixed = dict(
            np=np_, level=colony.level, max_output=production.max_output(),
            price=[v.expected_price(colony, g) for g in Good],
            learning=int(production.plot_output is not None), rounds_left=v.rounds_left(colony),
            mule_cost=max(0, store.mule_price - store.mule_value), land_value=v.LAND_VALUE,
            store_price=[store.price[Good.FOOD], store.price[Good.ENERGY]],
            price_floor=[store.price_floor[Good.FOOD], store.price_floor[Good.ENERGY]],
            price_cap=store_rules.price_cap())
        self.ctxs = {}
        self.cbases = {}

    def cbase(self, g, v):
        """Each plot's crystite base as expected_units reads it with these genes."""
        insight = g.get("crystite_insight", 0) > 0.5
        key = (insight, g["crystite_guess"] if not insight else None)
        found = self.cbases.get(key)
        if found is None:
            colony = self.colony
            out = []
            if insight:
                # (crystite.expected_level of every plot: the same for the same
                # observations - kept on the colony by them)
                from mods.smart_ai import crystite
                obs = crystite.observations(colony)
                levels = colony.__dict__.get("_c_crystite_levels")
                if levels is None or levels[0] != obs:
                    levels = colony.__dict__["_c_crystite_levels"] = (
                        obs, [crystite.expected_level(colony, pl) if not pl.is_town else 0.0 for pl in self.plots])
                out = list(levels[1])
            else:
                for pl in self.plots:
                    b = pl.crystite_survey & 0x0F
                    if pl.crystite_guess:
                        b = b * g["crystite_guess"]
                    out.append(b)
            found = self.cbases[key] = (ffi.new("double[]", out), out)
        return found[0]

    def ctx(self, needs, g, v):
        key = (id(needs), tuple(g.get(k, 0) for k in _GENOME_GENES))
        found = self.ctxs.get(key)
        if found is not None and found[1] is needs:
            return found[0]
        c = ffi.new("GenomeCtx *")
        for name, value in self.fixed.items():
            setattr(c, name, value)
        c.owner, c.outfit, c.flags, c.base = self.owner, self.outfit, self.flags, self.base
        c.cbase = self.cbase(g, v)
        c.nb_start, c.nbs, c.mules = self.nb_start, self.nbs, self.mules
        sd = [v._supply_demand(self.colony, good, g) for good in (Good.FOOD, Good.ENERGY)]
        c.supply = [sd[0][0], sd[1][0]]
        c.demand = [sd[0][1], sd[1][1]]
        c.neighbour_weight, c.learning_weight = g["neighbour_weight"], g["learning_weight"]
        c.pref = [g[v.PREF[good]] for good in Good]
        c.short_food_premium, c.short_energy_premium = g["short_food_premium"], g["short_energy_premium"]
        c.surplus_keep, c.surplus_keep_energy = g["surplus_keep"], g["surplus_keep"] + 0.15
        c.surplus_cap, c.horizon = g["surplus_cap"], g["horizon"]
        c.cluster_bonus, c.room_bonus = g.get("cluster_bonus", 0), g.get("room_bonus", 0)
        c.food_need, c.food_made, c.food_held = needs.food_need, needs.food_made, needs.food_held
        c.users, c.energy_safety = needs.users, needs.energy_safety
        c.energy_made, c.energy_held = needs.energy_made, needs.energy_held
        c.owner_override_plot, c.owner_override = -1, -1
        if len(self.ctxs) > 64:
            self.ctxs.clear()
        self.ctxs[key] = (c, needs)
        return c


def _genome_view(colony, holdings, v, group="genome_value"):
    """The view of this Holdings for valuation module v (kept on it), or None
    when the C code cannot value this colony (a mod changes plot outputs; a
    mirrored function was changed)."""
    key = "_c_view_" + group
    found = holdings.__dict__.get(key)
    if found is not None and found.colony is colony:
        return found
    adjusters = modding._active.adjusters
    if any(adjusters.get(name) for name in ("plot_output", "plot_production", "max_output")) \
            or not mirrors.unchanged(group):
        return None
    found = holdings.__dict__[key] = _GenomeView(colony, holdings, v)
    return found


def genome_mule_value(colony, holdings, needs, plot, good, player, g, replacing, v):
    """valuation.mule_value_per_round in C (genome.c), or None (then Python)."""
    view = _genome_view(colony, holdings, v)
    if view is None:
        return None
    i = view.index.get(id(plot))
    if i is None:
        return None
    c = view.ctx(needs, g, v)
    return active.mule_genome_mule_value(c, i, int(good), player.number, -1 if replacing is None else int(replacing))


def genome_plot_worth(colony, player, plot, g, holdings, needs, v):
    """valuation.plot_worth in C (genome.c), or None (then Python)."""
    view = _genome_view(colony, holdings, v)
    if view is None:
        return None
    i = view.index.get(id(plot))
    if i is None:
        return None
    c = view.ctx(needs, g, v)
    return active.mule_genome_plot_worth(c, player.number, i)


# ---------------------------------------------------------------- smart_ai valuation
def _smart_ctx(view, needs, v):
    """The cunning computer's valuation context (genome.c with ``smart``): its
    module constants for genes; None when the C code does not cover the
    settings (no forecast surplus; a supply that is not whole)."""
    found = view.ctxs.get(("smart", id(needs)))
    if found is not None and found[1] is needs:
        return found[0]
    if not v.FORECAST_SURPLUS:
        return None
    from mods.smart_ai import market
    sd = [market._supply_and_demand(view.colony, good) for good in (Good.FOOD, Good.ENERGY)]
    if any(type(x) is not int for pair in sd for x in pair):
        return None
    c = ffi.new("GenomeCtx *")
    for name, value in view.fixed.items():
        setattr(c, name, value)
    c.owner, c.outfit, c.flags, c.base = view.owner, view.outfit, view.flags, view.base
    colony = view.colony
    from mods.smart_ai import crystite
    obs = crystite.observations(colony)
    levels = colony.__dict__.get("_c_smart_crystite")
    if not v.CRYSTITE_POSTERIOR:       # (the survey, guesses at 2/3: not decided by the observations alone)
        levels = (None, None, [v.crystite_base(colony, pl) if not pl.is_town else 0.0 for pl in view.plots])
    elif levels is None or levels[0] != obs:
        levels = colony.__dict__["_c_smart_crystite"] = (
            obs, True, [v.crystite_base(colony, pl) if not pl.is_town else 0.0 for pl in view.plots])
    cb = ffi.new("double[]", levels[2])
    c.cbase = cb
    c.nb_start, c.nbs, c.mules = view.nb_start, view.nbs, view.mules
    c.supply = [sd[0][0], sd[1][0]]
    c.demand = [sd[0][1], sd[1][1]]
    c.neighbour_weight, c.learning_weight = 1.0, v.LEARNING_WEIGHT
    c.pref = [1.0, 1.0, 1.0, 1.0]
    c.short_food_premium, c.short_energy_premium = v.SHORT_FOOD_PREMIUM, v.SHORT_ENERGY_PREMIUM
    c.surplus_keep, c.surplus_keep_energy = v.SURPLUS_FOOD_KEEP, v.SURPLUS_ENERGY_KEEP
    c.surplus_cap, c.horizon = v.SURPLUS_FORECAST_CAP, 1.0
    c.cluster_bonus = c.room_bonus = 0
    c.food_need, c.food_made, c.food_held = needs.food_need, needs.food_made, needs.food_held
    c.users, c.energy_safety = needs.users, 1
    c.energy_made, c.energy_held = needs.energy_made, needs.energy_held
    c.owner_override_plot, c.owner_override = -1, -1
    c.smart = 1
    c.crystite_worth = v.crystite_unit_worth(colony)
    if len(view.ctxs) > 64:
        view.ctxs.clear()
    view.ctxs[("smart", id(needs))] = (c, needs, cb)
    return c


def smart_mule_value(colony, holdings, needs, plot, good, player, replacing, v):
    """smart_ai valuation.mule_value_per_round in C (genome.c), or None."""
    view = _genome_view(colony, holdings, v, "smart_value")
    if view is None:
        return None
    i = view.index.get(id(plot))
    c = _smart_ctx(view, needs, v) if i is not None else None
    if c is None:
        return None
    return active.mule_genome_mule_value(c, i, int(good), player.number, -1 if replacing is None else int(replacing))


def smart_plot_worth(colony, player, plot, holdings, needs, v):
    """smart_ai valuation.plot_worth in C (genome.c), or None."""
    view = _genome_view(colony, holdings, v, "smart_value")
    if view is None:
        return None
    i = view.index.get(id(plot))
    c = _smart_ctx(view, needs, v) if i is not None else None
    if c is None:
        return None
    return active.mule_genome_plot_worth(c, player.number, i)


# ---------------------------------------------------------------- the original computers (fast_ai.py; ai.c)
def _ai_static(colony, fast_ai):
    """The plots' fixed numbers (kept on the colony): yields, flags, neighbours,
    distances to town."""
    found = colony.__dict__.get("_c_ai_static")
    if found is None or found[0] is not colony.plots:
        _, plots, neigh, dist = fast_ai._map(colony)
        base, flags, nb_start, nbs = [], [], [0], []
        for pl, nb in zip(plots, neigh):
            y = pl.base_yield
            base.extend((y[Good.FOOD], y[Good.ENERGY], y[Good.SMITHORE]))
            flags.append((1 if pl.is_town else 0) | (2 if pl.is_river else 0))
            nbs.extend(nb)
            nb_start.append(len(nbs))
        n = len(plots)
        found = (colony.plots, plots, ffi.new("int[]", base), ffi.new("int[]", flags),
                 ffi.new("int[]", nb_start), ffi.new("int[]", nbs or [0]), ffi.new("int[]", list(dist)),
                 ffi.new("int[]", n), ffi.new("int[]", n), ffi.new("int[]", n), ffi.new("int[]", n),
                 ffi.new("int[]", n), ffi.new("int[]", n), ffi.new("AiWorld *"))
        colony.__dict__["_c_ai_static"] = found
    return found


def _ai_world(colony, fast_ai):
    """The AiWorld of the colony as it is now (one per colony, refilled), or
    None when the C code does not cover it (more than 8 players; a mirrored
    function changed)."""
    players = colony.players
    if len(players) > 8 or not mirrors.unchanged("original_ai"):
        return None
    (_, plots, base, flags, nb_start, nbs, dist, owner, outfit, crystite, survey, revealed,
     prod, w) = _ai_static(colony, fast_ai)
    n = len(plots)
    w.round, w.level, w.last_round, w.food_need = colony.round, colony.level, colony.last_round, colony.food_need
    marks = colony.shortage_marks
    w.short_food, w.short_energy = int(Good.FOOD in marks), int(Good.ENERGY in marks)
    owners = [pl.owner for pl in plots]
    owner[0:n] = [o.number if o is not None else -1 for o in owners]
    outfits = [pl.outfit for pl in plots]
    outfit[0:n] = [-1 if f is None else f for f in outfits]
    crystite[0:n] = [pl.crystite for pl in plots]
    survey[0:n] = [pl.crystite_survey for pl in plots]
    # (the plots a crystite M.U.L.E. works: their crystite is revealed, _ai_back)
    colony.__dict__["_c_ai_mined"] = [i for i, f in enumerate(outfits) if f is _CRYSTITE and owners[i] is not None]
    np_ = len(players)
    w.money[0:np_] = [pl.money for pl in players]
    w.goods_food[0:np_] = [pl.goods[_FOOD] for pl in players]
    w.goods_energy[0:np_] = [pl.goods[_ENERGY] for pl in players]
    w.goods_need[0:np_] = colony.goods_need[:np_]
    store = colony.store
    price, floor, stock, outfit_price = store.price, store.price_floor, store.stock, store.outfit_price
    w.price = [price[g] for g in _GOODS]
    w.floor = [floor[g] for g in _GOODS]
    w.stock = [stock[g] for g in _GOODS]
    w.store_mules = store.mules
    w.outfit_price = [outfit_price[g] for g in _GOODS]
    w.mule_price = store.mule_price
    if not w.min_gain:          # (the constants: once a colony; rules read when used, fixed for a game)
        w.max_output = production.max_output()
        w.price_cap, w.byte_cap = S.price_cap(), S.byte_price_cap()
        w.simulation_floor, w.food_floor, w.energy_floor = S.SIMULATION_FLOOR, S.FOOD_FLOOR, S.ENERGY_FLOOR
        w.smithore_floor, w.smithore_ratio_floor = S.SMITHORE_FLOOR, S.SMITHORE_RATIO_FLOOR
        w.ratio_low, w.ratio_high = S.SMITHORE_RATIO_RANGE
        w.crystite_base, w.crystite_range = S.CRYSTITE_PRICE_BASE, S.CRYSTITE_PRICE_RANGE
        w.ai_price_limit, w.min_gain, w.favourite_points = ai.AI_PRICE_LIMIT, ai.MIN_GAIN, ai.FAVOURITE_GOOD_POINTS
        w.flags, w.base, w.nb_start, w.nbs, w.dist = flags, base, nb_start, nbs, dist
        w.owner, w.outfit, w.crystite, w.survey, w.revealed, w.production = owner, outfit, crystite, survey, \
            revealed, prod
        w.n, w.np = n, len(players)
    rng_to_c(colony.rng, w.rng)
    return w


def _ai_back(colony, w) -> None:
    """What the forecast changed, back into the colony."""
    d = colony.__dict__
    plots = d["_c_ai_static"][1]
    n = len(plots)
    for pl, v in zip(plots, ffi.unpack(w.production, n)):
        pl.production = v
    for i in d["_c_ai_mined"]:
        pl = plots[i]
        pl.crystite_survey = pl.crystite
        pl.crystite_guess = False
    np_ = len(colony.players)
    colony.goods_need[:np_] = w.goods_need[0:np_]
    store = colony.store
    price, floor = store.price, store.price_floor
    wp, wf = w.price, w.floor
    for i, g in enumerate(_GOODS):
        price[g] = wp[i]
        floor[g] = wf[i]
    rng_from_c(w.rng, colony.rng)
    colony.computer_turn["values"] = list(w.values)


def ai_forecast(colony, rounds, fast_ai):
    """fast_ai.forecast_values in C, or None (then Python)."""
    w = _ai_world(colony, fast_ai)
    if w is None:
        return None
    active.mule_ai_forecast(w, rounds, ffi.NULL, ffi.NULL, ffi.NULL)
    _ai_back(colony, w)
    return list(w.values)


def ai_best_mule_move(colony, player, done, fast_ai):
    """fast_ai.best_mule_move after the strategy's say, in C: (found, choice)."""
    w = _ai_world(colony, fast_ai)
    if w is None:
        return False, None
    skip = [pl.index for pl in done[:4]]
    good = ffi.new("int *")
    i = active.mule_ai_best_mule_move(w, player.number, skip or [0], len(skip), good)
    _ai_back(colony, w)
    if i < 0:
        return True, None
    return True, (colony.__dict__["_c_ai_static"][1][i], Good(good[0]))


def ai_score_land(colony, fast_ai):
    """fast_ai.score_land in C, or None."""
    w = _ai_world(colony, fast_ai)
    if w is None:
        return None
    n, np_ = w.n, w.np
    out = ffi.new("int[]", n * np_)
    active.mule_ai_score_land(w, out)
    _ai_back(colony, w)
    flat = ffi.unpack(out, n * np_)
    scores = {}
    for player in reversed(colony.players):
        p = player.number
        scores[p] = flat[p * n:(p + 1) * n]
    colony.land_scores = scores
    return scores


def ai_produce(colony, fast_ai) -> bool:
    """The round's production (production.run_production, no mod adjusting
    the output) and sim.game.reveal_draws in C (ai.c); False: not done (then
    Python)."""
    if not mirrors.unchanged("production"):
        return False
    w = _ai_world(colony, fast_ai)
    if w is None:
        return False
    plots = colony.__dict__["_c_ai_static"][1]
    n = len(plots)
    switched = ffi.new("int[]", n)
    if active.mule_ai_produce(w, switched) != 0:
        return False
    for pl, v in zip(plots, ffi.unpack(w.production, n)):
        pl.production = v
    for i in colony.__dict__["_c_ai_mined"]:
        pl = plots[i]
        pl.crystite_survey = pl.crystite
        pl.crystite_guess = False
    rng_from_c(w.rng, colony.rng)
    return True


def spread_crystite(colony) -> bool:
    """planet.spread_crystite in C (ai.c); False: not done (then Python)."""
    if not mirrors.unchanged("production"):
        return False
    plots = colony.all_plots()
    n = len(plots)
    shape = colony.shape
    survey = ffi.new("int[]", [pl.crystite_survey for pl in plots])
    guess = ffi.new("int[]", [1 if pl.crystite_guess else 0 for pl in plots])
    if active.mule_spread_crystite(n, shape.columns, shape.rows, survey, guess) != 0:
        return False
    for pl, s, g in zip(plots, ffi.unpack(survey, n), ffi.unpack(guess, n)):
        if pl.crystite_survey != s or pl.crystite_guess != bool(g):
            pl.crystite_survey, pl.crystite_guess = s, bool(g)
    return True
