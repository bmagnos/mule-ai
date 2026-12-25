/* The genome personalities' valuations in C: mods/ai_personalities/strategies/
 * valuation.py expected_units / Needs.food_short / energy_short /
 * forecast_price / surplus_unit_price / unit_values / mule_value_per_round /
 * best_use / plot_worth / layout_bonus, the same statements in the same order
 * (the Python code is the reference; c_engine/kernels.py fills a GenomeCtx
 * from the colony and the genes and calls these while a C-engine game plays).
 *
 * With ``smart`` set, the cunning computer's valuations instead
 * (mods/smart_ai/valuation.py expected_units / clamp / learning_spillover /
 * Needs / surplus_unit_price / unit_values / mule_value_per_round / best_use
 * / plot_worth): the differences are marked.
 *
 * Python's floats are doubles; integers stay exact in doubles here (all far
 * below 2^53). What the Python code reads through the mods or memos comes in
 * worked out: the food/energy supply and demand (valuation._supply_demand),
 * each plot's crystite base (crystite.expected_level or the survey).
 */
#include "mule_engine.h"

#define FOOD 0
#define ENERGY 1
#define SMITHORE 2
#define CRYSTITE 3
#define TOWN 1
#define RIVER 2

static int owner_of(const GenomeCtx *c, int plot) {
    return plot == c->owner_override_plot ? c->owner_override : c->owner[plot];
}

static int can_mine(const GenomeCtx *c, int plot, int good) {     /* valuation.can_mine */
    int fl = c->flags[plot];
    if (fl & TOWN)
        return 0;
    if ((fl & RIVER) && good != FOOD && good != ENERGY)
        return 0;
    return good != CRYSTITE || c->level == 2;
}

static double smart_clamp(const GenomeCtx *c, double units) {     /* smart valuation.clamp */
    /* production.clamp_output (no mod adjusters): 0 for a negative byte, at
     * most max_output; a fractional output keeps its fraction when whole */
    long long w = (long long)units;
    long long whole = (w & 0x80) ? 0 : (w < (long long)c->max_output ? w : (long long)c->max_output);
    if (units == (double)w)
        return (double)whole;                       /* (an int: clamp_output(units)) */
    return whole + (whole == w ? units - w : 0.0);
}

double mule_genome_expected_units(const GenomeCtx *c, int plot, int good, int p) {   /* expected_units */
    double base;
    if (good == CRYSTITE)
        base = c->cbase[plot];
    else
        base = c->base[plot * 3 + good];
    if (c->smart ? base == 0 : base <= 0)
        return 0.0;
    int here = c->outfit[plot] == good && owner_of(c, plot) == p;
    int count = c->mules[good * c->np + p] + (here ? 0 : 1);
    double units = base + count / 3;
    for (int k = c->nb_start[plot]; k < c->nb_start[plot + 1]; k++) {
        int n = c->nbs[k];
        if (c->outfit[n] == good && n != plot && owner_of(c, n) == p) {
            units += c->neighbour_weight;
            break;
        }
    }
    if (c->smart)
        return smart_clamp(c, units);
    if (c->max_output < units)
        units = c->max_output;
    return units;
}

static double food_short(const GenomeCtx *c) {                   /* Needs.food_short */
    double v = c->food_need - c->food_made - c->food_held;
    return v > 0.0 ? v : 0.0;
}

static double energy_short(const GenomeCtx *c, int extra) {      /* Needs.energy_short */
    double v = c->users + extra + c->energy_safety - c->energy_made - c->energy_held;
    return v > 0.0 ? v : 0.0;
}

static int forecast_price(const GenomeCtx *c, int k, int extra) { /* forecast_price (food 0, energy 1) */
    int supply = (int)c->supply[k] + extra;         /* min(0xFF, int(supply) + extra) */
    if (supply > 0xFF)
        supply = 0xFF;
    /* store.supply_and_demand_price */
    int price = c->store_price[k];
    int div = supply > 1 ? supply : 1;
    int num = (c->demand[k] & 0xFF) * 8;
    int ratio = (num / div) & 0xFF;                 /* (num >= 0, div >= 1: // is C's /) */
    int scaled = ((price * ratio) & 0xFFFF) >> 4;
    scaled = (scaled + (scaled >> 1)) & 0xFFFF;
    price = ((price >> 2) + scaled) & 0xFFFF;
    /* store.capped_price */
    if (c->price_cap && price >= c->price_cap)
        price = c->price_cap;
    return price > c->price_floor[k] ? price : c->price_floor[k];
}

static double surplus_unit_price(const GenomeCtx *c, int k, double units) {    /* surplus_unit_price */
    int price = forecast_price(c, k, (int)units);
    double v = price - 15;
    if (c->surplus_cap < v)
        v = c->surplus_cap;
    return v > 0.0 ? v : 0.0;
}

static double unit_values(const GenomeCtx *c, int good, double shrt, double units) {   /* unit_values */
    int price = c->price[good];
    if (good == FOOD || good == ENERGY) {
        double filled = units < shrt ? units : shrt;
        double premium = good == FOOD ? c->short_food_premium : c->short_energy_premium;
        double keep = good == FOOD ? c->surplus_keep : c->surplus_keep_energy;
        return filled * (price + premium) + (units - filled) * surplus_unit_price(c, good, units - filled) * keep;
    }
    if (c->smart && good == CRYSTITE)
        return units * c->crystite_worth;           /* (smart: crystite_unit_worth) */
    return units * price;
}

double mule_genome_mule_value(const GenomeCtx *c, int plot, int good, int p, int replacing) {
    /* mule_value_per_round (replacing: a good, -1 None) */
    if (!can_mine(c, plot, good))
        return 0.0;
    double units = mule_genome_expected_units(c, plot, good, p);
    if (c->smart) {
        /* units + learning_spillover (no early exit for no units) */
    } else if (units <= 0) {
        return 0.0;
    }
    if (c->learning && (!c->smart || good == CRYSTITE || c->base[plot * 3 + good] != 0)) {
        int here = c->outfit[plot] == good && owner_of(c, plot) == p;
        int others = c->mules[good * c->np + p] - (here ? 1 : 0);
        units += (others > 0 ? others : 0) / 3.0 * c->learning_weight;
    } else if (c->smart) {
        units += 0.0;                               /* (+ learning_spillover's 0.0) */
    }
    double fs = food_short(c), es = energy_short(c, 0);
    if (replacing == FOOD)
        fs += mule_genome_expected_units(c, plot, FOOD, p);
    else if (replacing == ENERGY)
        es += mule_genome_expected_units(c, plot, ENERGY, p);
    double value = unit_values(c, good, good == FOOD ? fs : es, units);
    if (!c->smart)
        value *= c->pref[good];
    if (good != ENERGY && (replacing == -1 || replacing == ENERGY))
        value -= c->price[ENERGY] + (energy_short(c, 1) > 0.0 ? c->short_energy_premium : 0);
    return value;
}

static const int GOODS_BY_PRICE[4] = {CRYSTITE, SMITHORE, ENERGY, FOOD};

double mule_genome_best_use(const GenomeCtx *c, int plot, int p, int *best_good) {   /* best_use */
    double best = 0.0;
    *best_good = -1;
    for (int k = 0; k < 4; k++) {
        int good = GOODS_BY_PRICE[k];
        double value = mule_genome_mule_value(c, plot, good, p, -1);
        if (value > best) {
            best = value;
            *best_good = good;
        }
    }
    return best;
}

static double layout_bonus(const GenomeCtx *c, int plot, int p, int good) {     /* layout_bonus */
    if (!c->cluster_bonus && !c->room_bonus)
        return 0.0;
    double fade = c->rounds_left / 6.0;
    if (fade > 1.0)
        fade = 1.0;
    double bonus = 0.0;
    if (c->cluster_bonus) {
        int own = 0;
        for (int k = c->nb_start[plot]; k < c->nb_start[plot + 1]; k++)
            if (c->owner[c->nbs[k]] == p)
                own++;
        bonus += c->cluster_bonus * (own < 3 ? own : 3);
    }
    if (c->room_bonus) {
        int here = c->outfit[plot] == good && c->owner[plot] == p ? 1 : 0;
        int m = c->mules[good * c->np + p] - here;
        bonus += c->room_bonus * (m < 2 ? m : 2) / 2;
    }
    return bonus * fade;
}

double mule_genome_plot_worth(GenomeCtx *c, int p, int plot) {     /* plot_worth (holdings, needs given) */
    int saved_plot = c->owner_override_plot, saved_owner = c->owner_override;
    c->owner_override_plot = plot;          /* plot.owner = player (for best_use) */
    c->owner_override = p;
    int good;
    double per_round = mule_genome_best_use(c, plot, p, &good);
    c->owner_override_plot = saved_plot;
    c->owner_override = saved_owner;
    double left = c->rounds_left * c->horizon;     /* (smart: horizon 1, no layout bonus) */
    if (good < 0 || left <= 0)
        return (double)c->land_value;
    double gain = per_round * left - c->mule_cost;
    if (c->smart)
        return c->land_value + (gain > 0.0 ? gain : 0.0);
    return c->land_value + (gain > 0.0 ? gain : 0.0) + layout_bonus(c, plot, p, good);
}
