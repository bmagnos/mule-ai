/* The cunning computer's development planner in C: mods/smart_ai/planner.py
 * Farm.per_round / cost / value / climb / plan, the same statements in the
 * same order (the Python code is the reference; c_engine/kernels.py fills a
 * FarmIn from a Farm and calls these when the C engine plays).
 *
 * What the Python Farm works out through the mods (a plot's output for a
 * good, its base + learning + neighbour count: Farm._output, memoised) and
 * the store's price curves (market.PriceCurve) come in as tables, filled by
 * the wrapper with the Python functions themselves; the cost of each plot's
 * choice is Farm._plot_costs (whole dollars). Python's floats are doubles;
 * the sums run in the Python code's order.
 */
#include <string.h>
#include "mule_engine.h"

#define MAX_FARM 256

static double output(const FarmIn *f, int i, int g, int learning, int nb) {
    return f->out[f->out_start[i * 4 + g] + learning * 2 + nb];
}

static int curve(const int *table, int len, double made) {   /* PriceCurve.__call__ */
    int m = (int)made;          /* max(0, int(made)): made >= 0 */
    if (m < 0)
        m = 0;
    if (m >= len)
        m = len - 1;            /* (the supply is at its 0xFF cap from len - 1 on) */
    return table[m];
}

static double per_round(const FarmIn *f, const int *assign) {   /* Farm.per_round */
    int count[4] = {0, 0, 0, 0};
    for (int i = 0; i < f->n; i++)
        if (assign[i] >= 0)
            count[assign[i]]++;
    double made[4] = {0.0, 0.0, 0.0, 0.0};
    int users = 0;
    for (int i = 0; i < f->n; i++) {
        int g = assign[i];
        if (g < 0)
            continue;
        int nb = 0;
        for (int k = f->nb_start[i]; k < f->nb_start[i + 1]; k++) {
            if (assign[f->nbs[k]] == g) {
                nb = 1;
                break;
            }
        }
        made[g] += output(f, i, g, count[g] / 3, nb);
        if (g != 1)
            users++;
    }
    double value = made[2] * f->price_smithore + made[3] * f->price_crystite;
    for (int k = 0; k < 2; k++) {               /* food, then energy */
        double need = k == 0 ? f->food_need : users + 1 + f->energy_safety;
        double have = made[k] + (k == 0 ? f->food_held : f->energy_held);
        int price = curve(k == 0 ? f->curve_food : f->curve_energy,
                          k == 0 ? f->curve_food_len : f->curve_energy_len, made[k]);
        if (have < need) {
            value -= (need - have) * (price + f->buy_spread + (k == 0 ? f->food_premium : f->energy_premium));
        } else {
            double surplus = have - need;
            if (made[k] < surplus)
                surplus = made[k];
            double unit = price - 15;
            if (f->surplus_cap < unit)
                unit = f->surplus_cap;
            if (unit < 0)
                unit = 0;
            value += surplus * unit;
        }
    }
    return value;
}

static double cost(const FarmIn *f, const int *assign) {         /* Farm.cost (the table) */
    double c = 0.0;
    for (int i = 0; i < f->n; i++)
        c += f->cost[i * 5 + (assign[i] < 0 ? 4 : assign[i])];
    return c;
}

double mule_farm_value(const FarmIn *f, const int *assign) {     /* Farm.value */
    return per_round(f, assign) * f->left - cost(f, assign);
}

static double climb(const FarmIn *f, int *assign) {              /* Farm.climb (assign in and out) */
    int trial[MAX_FARM];
    double best = mule_farm_value(f, assign);
    for (int it = 0; it < f->iterations; it++) {
        int improved = 0;
        for (int i = 0; i < f->n; i++) {
            int n_choices = f->opt_start[i + 1] - f->opt_start[i];
            int with_none = f->outfit[i] < 0;
            for (int c = 0; c < n_choices + with_none; c++) {
                int g = c < n_choices ? f->opts[f->opt_start[i] + c] : -1;
                if (g == assign[i])
                    continue;
                memcpy(trial, assign, sizeof(int) * f->n);
                trial[i] = g;
                double score = mule_farm_value(f, trial);
                if (score > best + f->margin) {
                    best = score;
                    memcpy(assign, trial, sizeof(int) * f->n);
                    improved = 1;
                }
            }
        }
        if (!improved)
            break;
    }
    return best;
}

int mule_farm_plan(const FarmIn *f, int *plan) {                 /* Farm.plan */
    if (f->n > MAX_FARM || f->n < 0)
        return 1;
    int start[MAX_FARM];
    memcpy(plan, f->outfit, sizeof(int) * f->n);
    double best = climb(f, plan);
    for (int g = 0; g < 4; g++) {
        for (int i = 0; i < f->n; i++) {
            int allowed = 0;
            for (int k = f->opt_start[i]; k < f->opt_start[i + 1]; k++)
                if (f->opts[k] == g)
                    allowed = 1;
            start[i] = allowed ? g : f->outfit[i];
        }
        double score = climb(f, start);
        if (score > best) {
            best = score;
            memcpy(plan, start, sizeof(int) * f->n);
        }
    }
    return 0;
}
