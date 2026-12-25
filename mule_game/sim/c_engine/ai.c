/* The original computer players' valuations in C: mule_game/sim/fast_ai.py
 * (the fast copy of world/ai.py, tools/check_fastsim.py proves them the
 * same) - _holdings, _forecast, _points, _worth, _best_good, score_land and
 * best_mule_move, the same statements in the same order (each names the
 * Python function it is). The Python code stays the reference; the
 * wrapper (c_engine/kernels.py) fills the AiWorld from the colony and
 * copies back what the forecast changes.
 */
#include "mule_engine.h"

#define FOOD 0
#define ENERGY 1
#define SMITHORE 2
#define CRYSTITE 3
#define MAXP 8

int mule_rng_below(MuleRng *g, int n);

typedef struct Hold {
    int mules[4][MAXP];
    int produced[4][MAXP];
    int total[MAXP];
} Hold;

static void holdings(AiWorld *w, Hold *h) {                  /* fast_ai._holdings */
    for (int g = 0; g < 4; g++)
        for (int p = 0; p < MAXP; p++)
            h->mules[g][p] = h->produced[g][p] = 0;
    for (int p = 0; p < MAXP; p++)
        h->total[p] = 0;
    for (int i = 0; i < w->n; i++) {
        int owner = w->owner[i], f = w->outfit[i];
        if (owner < 0 || f < 0)
            continue;
        h->total[owner] += 1;
        h->mules[f][owner] += 1;
        h->produced[f][owner] += w->production[i];
        if (f == CRYSTITE) {
            w->survey[i] = w->crystite[i];
            w->revealed[i] = 1;
        }
    }
}

static int sd(int old, int supply, int demand) {             /* _forecast.sd */
    int ratio = (((demand & 0xFF) * 8) / (supply > 1 ? supply : 1)) & 0xFF;
    int scaled = ((old * ratio) & 0xFFFF) >> 4;
    scaled = (scaled + (scaled >> 1)) & 0xFFFF;
    return ((old >> 2) + scaled) & 0xFFFF;
}

static int capped(int p, int low, int cap) {                 /* _forecast.capped */
    if (cap && p >= cap)
        p = cap;
    return p > low ? p : low;
}

typedef struct Sim {
    int supply_f, supply_e, supply_s;
    int made_f, made_e;
    int users[MAXP];
    int energy_demand;
    int floor_f, floor_e;
} Sim;

static void update(AiWorld *w, Sim *m, int rnd) {             /* _forecast.update */
    int *price = w->price;
    int food_demand = ((w->food_need + (rnd % 4 == 0 ? 1 : 0)) * 4) & 0xFF;
    m->supply_f = m->supply_f + m->made_f < 0xFF ? m->supply_f + m->made_f : 0xFF;
    price[FOOD] = capped(sd(price[FOOD], m->supply_f, food_demand), m->floor_f, w->price_cap);
    for (int p = w->np - 1; p >= 0; p--)
        w->goods_need[p] = m->users[p];
    m->supply_e = m->supply_e + m->made_e < 0xFF ? m->supply_e + m->made_e : 0xFF;
    price[ENERGY] = capped(sd(price[ENERGY], m->supply_e, m->energy_demand), m->floor_e, w->price_cap);
    /* update_smithore_and_crystite_price, spread width 0 */
    int smithore_demand = 5;
    int ratio = (((smithore_demand & 0xFF) * 8) / (m->supply_s > 1 ? m->supply_s : 1)) & 0xFF;
    if (ratio < w->ratio_low)
        ratio = w->ratio_low;
    if (ratio > w->ratio_high)
        ratio = w->ratio_high;
    int old = price[SMITHORE];
    int scaled = ((old * ratio) & 0xFFFF) >> 4;
    scaled = (scaled + (scaled >> 1)) & 0xFFFF;
    int p = capped(((old >> 2) + scaled) & 0xFFFF, w->smithore_ratio_floor, w->byte_cap);
    if (p > 0xFF)
        p = 0xFF;
    w->floor[SMITHORE] = w->smithore_floor;
    price[SMITHORE] = capped(p, w->smithore_floor, w->byte_cap);
    price[CRYSTITE] = w->crystite_base + mule_rng_below(&w->rng, w->crystite_range);
    m->supply_f = m->supply_f - food_demand > 0 ? m->supply_f - food_demand : 0;
    m->supply_e = m->supply_e - m->energy_demand > 0 ? m->supply_e - m->energy_demand : 0;
    m->supply_s = m->supply_s - smithore_demand > 0 ? m->supply_s - smithore_demand : 0;
}

static void forecast(AiWorld *w, int rounds, Hold *h) {       /* fast_ai._forecast */
    int *price = w->price, *floor = w->floor;
    int np = w->np;
    int saved_round = w->round;
    int saved[3] = {price[FOOD], price[ENERGY], price[SMITHORE]};
    int saved_f[MAXP], saved_e[MAXP];
    for (int p = 0; p < np; p++) {
        saved_f[p] = w->goods_food[p];
        saved_e[p] = w->goods_energy[p];
    }
    floor[FOOD] = floor[ENERGY] = w->simulation_floor;
    Sim m;
    m.supply_e = w->stock[ENERGY];
    for (int p = np - 1; p >= 0; p--)
        m.supply_e = (m.supply_e + w->goods_energy[p]) & 0xFF;
    m.supply_f = w->stock[FOOD];
    for (int p = np - 1; p >= 0; p--)
        m.supply_f = (m.supply_f + w->goods_food[p]) & 0xFF;
    m.supply_s = ((w->stock[SMITHORE] >> 1) + w->store_mules) & 0xFF;     /* S.smithore_supply */
    for (int p = 0; p < np; p++)
        w->goods_food[p] = w->goods_energy[p] = 0;

    /* production.produce(colony, simulated=True): the same every simulated round */
    holdings(w, h);
    int cap = w->max_output;
    for (int i = w->n - 1; i >= 0; i--) {
        int owner = w->owner[i], f = w->outfit[i];
        if (owner < 0 || f < 0) {
            w->production[i] = 0;
            continue;
        }
        int units = (h->mules[f][owner] / 3 + (f == CRYSTITE ? w->crystite[i] : w->base[i * 3 + f])) & 0xFF;
        for (int k = w->nb_start[i]; k < w->nb_start[i + 1]; k++) {
            int j = w->nbs[k];
            if (w->owner[j] == owner && w->outfit[j] == f) {
                units = (units + 1) & 0xFF;
                break;
            }
        }
        w->production[i] = (units & 0x80) ? 0 : (units < cap ? units : cap);
    }
    holdings(w, h);

    m.made_f = m.made_e = 0;
    for (int p = 0; p < np; p++) {
        m.made_f += h->produced[FOOD][p];
        m.made_e += h->produced[ENERGY][p];
    }
    int users_sum = 0;
    for (int p = 0; p < np; p++) {
        m.users[p] = h->mules[FOOD][p] + h->mules[SMITHORE][p] + h->mules[CRYSTITE][p];
        users_sum += m.users[p];
    }
    m.energy_demand = (users_sum + 4) & 0xFF;
    m.floor_f = floor[FOOD];
    m.floor_e = floor[ENERGY];

    int rnd = saved_round;
    update(w, &m, rnd);
    price[FOOD] = saved[0];
    price[ENERGY] = saved[1];
    price[SMITHORE] = saved[2];
    int sums[3] = {0, 0, 0};
    for (int k = 0; k < rounds; k++) {
        update(w, &m, rnd);
        sums[0] = (sums[0] + price[FOOD]) & 0xFFFF;
        sums[1] = (sums[1] + price[ENERGY]) & 0xFFFF;
        sums[2] = (sums[2] + price[SMITHORE]) & 0xFFFF;
        rnd += 1;
    }
    price[CRYSTITE] = (saved_round * 4 + 100) & 0xFF;
    int pcap = w->price_cap ? w->price_cap : w->ai_price_limit;
    int limit = pcap < w->ai_price_limit ? pcap : w->ai_price_limit;
    for (int g = 0; g < 3; g++) {
        int a = sums[g] / rounds;
        w->values[g] = (a < limit ? a : limit) >> 3;
    }
    w->values[3] = (price[CRYSTITE] < limit ? price[CRYSTITE] : limit) >> 3;
    price[FOOD] = saved[0];
    price[ENERGY] = saved[1];
    price[SMITHORE] = saved[2];
    for (int p = 0; p < np; p++) {
        w->goods_food[p] = saved_f[p];
        w->goods_energy[p] = saved_e[p];
    }
    floor[FOOD] = w->food_floor;
    floor[ENERGY] = w->energy_floor;
}

void mule_ai_forecast(AiWorld *w, int rounds, int *mules, int *produced, int *total) {
    /* ai.forecast_values (values in w->values); the holdings after it, if asked */
    Hold h;
    forecast(w, rounds, &h);
    if (mules)
        for (int g = 0; g < 4; g++)
            for (int p = 0; p < w->np; p++) {
                mules[g * w->np + p] = h.mules[g][p];
                produced[g * w->np + p] = h.produced[g][p];
            }
    if (total)
        for (int p = 0; p < w->np; p++)
            total[p] = h.total[p];
}

/* ---------------------------------------------------------------- valuing plots */
static void points_of(AiWorld *w, int p, const int *values, Hold *h, int *points) {   /* fast_ai._points */
    for (int g = 0; g < 4; g++)
        points[g] = values[g];
    if (w->round != 1) {
        int users = h->mules[FOOD][p] + h->mules[SMITHORE][p] + h->mules[CRYSTITE][p];
        int have = (w->goods_food[p] + h->produced[FOOD][p]) & 0xFF;
        if (have < w->food_need) {
            points[FOOD] = (points[FOOD] + 9 + 1) & 0xFF;
            if (w->short_food)
                points[FOOD] = (points[FOOD] + 4) & 0xFF;
        } else if (h->mules[FOOD][p] == 0) {
            points[FOOD] = (points[FOOD] + 1 + 11) & 0xFF;
        }
        have = (w->goods_energy[p] + 1 + h->produced[ENERGY][p]) & 0xFF;
        int energy_mules = h->mules[ENERGY][p];
        if (have < users) {
            points[ENERGY] = (points[ENERGY] + 9 + 2) & 0xFF;
            if (w->short_energy)
                points[ENERGY] = (points[ENERGY] + 4) & 0xFF;
        } else if (energy_mules == 0 || (h->total[p] >> 2) > energy_mules) {
            points[ENERGY] = (points[ENERGY] + 2 + 11) & 0xFF;
        }
    }
}

static int worth_of(AiWorld *w, int i, int good, int p, const int *points, Hold *h, int estimate) {   /* fast_ai._worth */
    int base;
    if (good == 3)
        base = estimate ? (w->survey[i] & 0x0F) : w->crystite[i];
    else
        base = w->base[i * 3 + good];
    int m = h->mules[good][p];
    int units;
    if (estimate) {
        int count = m + 1;
        units = (count / 3 + base) & 0xFF;
        if (count % 3 == 0)
            units = (units + m) & 0xFF;
    } else {
        units = (m / 3 + base) & 0xFF;
    }
    int bonus = 0;
    for (int k = w->nb_start[i]; k < w->nb_start[i + 1]; k++) {
        int j = w->nbs[k];
        if (w->owner[j] == p) {
            if (estimate == 2)
                bonus += 2;
            if (w->outfit[j] == good)
                bonus += 1;
        }
    }
    if (bonus > estimate + 1)
        bonus = estimate + 1;
    units = (units + bonus) & 0xFF;
    int worth = (units < 8 ? units : 8) * points[good];
    return worth > 0xFF ? 0xFF : worth;
}

static int best_good(AiWorld *w, int i, int p, const int *points, Hold *h, int estimate, int *best_good_out) {
    /* fast_ai._best_good: (points, good) */
    int top = w->level == 2 ? 3 : 2;
    if (w->flags[i] & 3)
        top = 1;
    int best = 0, bg = top;
    for (int good = top; good >= 0; good--) {
        int worth = worth_of(w, i, good, p, points, h, estimate);
        if (worth >= best) {
            best = worth;
            bg = good;
        }
    }
    *best_good_out = bg;
    return best;
}

/* ---------------------------------------------------------------- the land grant */
void mule_ai_score_land(AiWorld *w, int *scores) {
    /* fast_ai.score_land: scores[p * n + i], players worked out from the last */
    Hold h;
    forecast(w, 3, &h);
    holdings(w, &h);                                        /* (colony.holdings()) */
    int values[4];
    for (int g = 0; g < 4; g++)
        values[g] = w->values[g];
    int n = w->n;
    for (int p = w->np - 1; p >= 0; p--) {
        int own[4] = {values[0], values[1], values[2], values[3]};
        if (w->round == 1) {
            int favourite = mule_rng_below(&w->rng, 4);
            if (favourite != 3)
                own[favourite] = w->favourite_points;
        }
        int points[4];
        points_of(w, p, own, &h, points);
        for (int i = n - 1; i >= 0; i--) {
            int v = 0;
            if (w->owner[i] < 0 && !(w->flags[i] & 1)) {
                int g;
                int worth = best_good(w, i, p, points, &h, 2, &g);
                int d = worth - w->dist[i];
                v = d > 0 ? d : 0;
            }
            scores[p * n + i] = v;
        }
    }
}

/* ---------------------------------------------------------------- the development turn */
int mule_ai_best_mule_move(AiWorld *w, int p, const int *skip, int nskip, int *good_out) {
    /* fast_ai.best_mule_move after the strategy's say: the plot (-1 none) and
     * *good_out. skip: the first four plots done this turn. */
    Hold h;
    forecast(w, 2, &h);
    holdings(w, &h);                                        /* (colony.holdings()) */
    int points[4];
    points_of(w, p, w->values, &h, points);
    int estimate = 0;
    int best_gain = 0, choice = -1, choice_good = -1;
    for (int i = w->n - 1; i >= 0; i--) {
        if (w->owner[i] != p)
            continue;
        int skipped = 0;
        for (int k = 0; k < nskip; k++)
            if (skip[k] == i)
                skipped = 1;
        if (skipped)
            continue;
        int money = w->money[p];
        int outfit = w->outfit[i];
        int current;
        if (outfit < 0) {
            if (w->store_mules == 0)
                continue;
            money -= w->mule_price;
            if (money < 0)
                continue;
            current = 0;
        } else {
            current = worth_of(w, i, outfit, p, points, &h, estimate);
        }
        estimate = 1;
        int good;
        int worth = best_good(w, i, p, points, &h, 1, &good);
        if (outfit >= 0 && outfit == good)
            continue;
        int gain = worth - current;
        if (gain < w->min_gain || gain < best_gain)
            continue;
        if (money - w->outfit_price[good] < 0)
            continue;
        best_gain = gain;
        choice = i;
        choice_good = good;
    }
    *good_out = choice_good;
    return choice;
}

/* ---------------------------------------------------------------- production (world/production.py) */
int mule_rng_next_byte(MuleRng *g);

static int rng_spread(MuleRng *g, int base, int width) {      /* Random.spread */
    if (width == 0)
        return base;
    int total = 0;
    for (int k = 0; k < 12; k++)
        total += mule_rng_next_byte(g);
    total = (total - 0x5FA) & 0xFFFF;
    if (width != 2) {
        total = (total * width) & 0xFFFF;
        total = (total >> 1) | (total & 0x8000);
    }
    int high = total >> 8, low = total & 0xFF;
    if (low >= 0x81)
        high += 1;
    return (high + base) & 0xFF;
}

int mule_ai_produce(AiWorld *w, int *switched) {
    /* production.run_production (produce, simulated=False; no mod adjusting
     * the output), then sim.game.reveal_draws. switched[i]: 1 for a plot an
     * energy shortage stopped. Returns 0, or -1 if a shortage could not be
     * filled (the Python loop would not end: the caller plays it in Python). */
    Hold h;
    holdings(w, &h);                                        /* (colony.holdings()) */
    int width = w->level;
    int n = w->n;
    for (int i = n - 1; i >= 0; i--) {
        w->production[i] = 0;
        switched[i] = 0;
        int owner = w->owner[i], f = w->outfit[i];
        if (owner < 0 || f < 0)
            continue;
        /* plot_output (estimate PRODUCTION) */
        int base = f == CRYSTITE ? w->crystite[i] : w->base[i * 3 + f];
        int count = h.mules[f][owner];
        int units = (count / 3 + base) & 0xFF;
        int bonus = 0;
        for (int k = w->nb_start[i]; k < w->nb_start[i + 1]; k++) {
            int j = w->nbs[k];
            if (w->owner[j] == owner && w->outfit[j] == f)
                bonus += 1;
        }
        if (bonus > 1)
            bonus = 1;
        units = (units + bonus) & 0xFF;
        /* clamp_output(rng.spread(units, width)) */
        units = rng_spread(&w->rng, units, width);
        units = (units & 0x80) ? 0 : (units < w->max_output ? units : w->max_output);
        w->production[i] = units;
    }
    for (int p = w->np - 1; p >= 0; p--) {
        int missing = h.mules[FOOD][p] + h.mules[SMITHORE][p] + h.mules[CRYSTITE][p] - w->goods_energy[p];
        if (missing <= 0)
            continue;
        int can = 0;
        for (int i = 0; i < n; i++)
            if (w->owner[i] == p && w->outfit[i] >= 0 && w->outfit[i] != ENERGY)
                can++;
        if (missing > can)
            return -1;
        /* switch_off_mules */
        for (int k = 0; k < missing; k++) {
            int index = mule_rng_below(&w->rng, n);
            while (1) {
                if (w->owner[index] == p && w->outfit[index] >= 0 && w->outfit[index] != ENERGY
                        && switched[index] != 2) {
                    switched[index] = 2;
                    break;
                }
                index = index == 0 ? n - 1 : index - 1;
            }
        }
    }
    for (int i = 0; i < n; i++)
        if (switched[i]) {
            switched[i] = 1;
            w->production[i] = 0;
        }
    /* sim.game.reveal_draws */
    if (w->round == 0)
        return 0;
    int left[256];
    if (n > 256)
        return 0;
    int plots_left = 0;
    for (int i = 0; i < n; i++) {
        left[i] = (w->outfit[i] >= 0 && w->production[i] > 0) ? w->production[i] : 0;
        if (left[i])
            plots_left++;
    }
    int first = 1;
    while (first || plots_left) {
        first = 0;
        int index;
        while (1) {
            index = mule_rng_below(&w->rng, n);
            if (left[index])
                break;
            if (!plots_left)
                return 0;
        }
        left[index] -= 1;
        if (!left[index])
            plots_left -= 1;
        mule_rng_next_byte(&w->rng);
    }
    return 0;
}

/* ---------------------------------------------------------------- crystite (world/planet.py) */
static void diamonds(const int *peaks, int n, int columns, int rows, int *levels) {   /* crystite_diamonds */
    for (int i = 0; i < n; i++)
        levels[i] = 0;
    for (int index = 0; index < n; index++) {
        int level = peaks[index];
        if (level == 0)
            continue;
        int row = index / columns, column = index % columns;
        int reach = level - 1;
        int c0 = column - reach > 0 ? column - reach : 0;
        int c1 = column + reach < columns - 1 ? column + reach : columns - 1;
        int r0 = row - reach > 0 ? row - reach : 0;
        int r1 = row + reach < rows - 1 ? row + reach : rows - 1;
        for (int c = c0; c <= c1; c++)
            for (int r = r0; r <= r1; r++) {
                int dc = column - c, dr = row - r;
                int value = level - ((dc < 0 ? -dc : dc) + (dr < 0 ? -dr : dr));
                if (value > 0) {
                    int i = r * columns + c;
                    if (value > levels[i])
                        levels[i] = value;
                }
            }
    }
}

int mule_spread_crystite(int n, int columns, int rows, int *survey, int *guess) {
    /* planet.spread_crystite (n <= 256; else -1: Python) */
    if (n > 256 || n != columns * rows)
        return -1;
    int peaks[256], levels[256], hint_level[256], hint_guess[256];
    int any = 0;
    for (int i = 0; i < n; i++) {
        hint_level[i] = 0;
        hint_guess[i] = 1;
        peaks[i] = (!guess[i] && survey[i] == 2) ? 2 : 0;
        any |= peaks[i];
    }
    if (any) {
        diamonds(peaks, n, columns, rows, levels);
        for (int i = 0; i < n; i++) {
            hint_level[i] = levels[i];
            hint_guess[i] = levels[i] != 2;
        }
    }
    any = 0;
    for (int i = 0; i < n; i++) {
        peaks[i] = (!guess[i] && survey[i] == 3) ? 3 : 0;
        any |= peaks[i];
    }
    if (any) {
        diamonds(peaks, n, columns, rows, levels);
        for (int i = 0; i < n; i++)
            if (levels[i] > 0 && levels[i] >= hint_level[i]) {
                hint_level[i] = levels[i];
                hint_guess[i] = 0;
            }
    }
    for (int i = 0; i < n; i++)
        if (guess[i] && (hint_guess[i] || survey[i] < hint_level[i])) {
            survey[i] = hint_level[i];
            guess[i] = hint_guess[i];
        }
    return 0;
}
