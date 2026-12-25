/* The mods' goods traders in C: a computer seat with a strategy whose
 * goods_move is one of these is moved here, inside the C auction loop, with
 * no call back into Python.
 *
 *   TRADER_GENOME   mods/ai_personalities/strategies/strategy.py
 *                   GenomeStrategy.goods_move / _sell / _buy (also
 *                   SpoilerStrategy, which inherits them) and
 *                   helper.py HelperStrategy._sell (helper_share)
 *   TRADER_CUNNING  mods/smart_ai/goods_auction.py GoodsTrader.move / _sell /
 *                   _buy / _first_squeezer, ShortageSqueeze.target
 *                   (mods/smart_ai/__init__.py SmartComputer.goods_move)
 *
 * and for both seller_step, buyer_step, BidWatch.observe / holds and the
 * walk (mods/smart_ai/motion.py Walker.step / _stagger / _trade_in_reach /
 * _level_neighbour_moves / lean, mix32, hash_of, unit; the Temperament is
 * drawn in Python, by plan_goods).
 *
 * and in land auctions
 *
 *   TRADER_GENOME_LAND   GenomeStrategy.land_auction_move
 *   TRADER_CUNNING_LAND  mods/smart_ai/land_auction.py LandBluff.move / _lead /
 *                        _drop
 *
 * The same statements in the same order as the Python methods (each names
 * the one it is); the Python code stays the reference. The plan (Plan) and
 * the constants and genes the moves read are filled in by the wrapper
 * (c_engine/traders.py) once an auction; what the Python trader keeps
 * between moves (the start ask, the last rise of the scale) is kept in the
 * TraderState and copied back after the auction.
 *
 * Python's floats are C doubles; ``x ** y`` is the C library's pow, so on
 * Windows the pow of the C runtime Python uses (ucrtbase) is called, not
 * the compiler's own: the results are bit for bit Python's.
 */
#include <math.h>
#include "mule_engine.h"

#ifdef _WIN32
#include <windows.h>
typedef double (*pow_fn)(double, double);
static pow_fn crt_pow;

static double py_pow(double x, double y) {                  /* float.__pow__ (x in [0, 1], y > 0) */
    if (!crt_pow) {
        HMODULE h = GetModuleHandleA("ucrtbase.dll");
        if (!h)
            h = LoadLibraryA("ucrtbase.dll");
        if (h)
            crt_pow = (pow_fn)(void (*)(void))GetProcAddress(h, "pow");
        if (!crt_pow)
            crt_pow = pow;
    }
    if (y == 0.0)
        return 1.0;
    if (x == 1.0)
        return 1.0;
    return crt_pow(x, y);
}
#else
static double py_pow(double x, double y) {
    if (y == 0.0 || x == 1.0)
        return 1.0;
    return pow(x, y);
}
#endif

#define SELLER_START_Y 0x52
#define BUYER_START_Y  0xAE
#define STORE_ASK_Y    0x54
#define STORE_BID_Y    0x9A

#define STILL 0x0F
#define DOWN  0x0D
#define UP    0x0E

int mule_y_to_price(AuctionState *s, int y);              /* GoodsAuction._y_to_price (auction.c) */

static int price_at(AuctionState *s, int y) {               /* strategy.py / goods_auction.py price_at */
    if (y > s->bottom_y)
        return s->store_bid - ((y - s->bottom_y + 1) / 2) * s->price_step;   /* (y - bottom_y + 1 > 0) */
    return mule_y_to_price(s, y);
}

static double clock_share(AuctionState *s, TraderState *t) {
    /* f = max(0.0, min(1.0, (time_left if not time_left & 0x80 else 0) / FULL_CLOCK)) */
    int ticks = (s->time_left & 0x80) ? 0 : s->time_left;
    double f = (double)ticks / t->full_clock;
    if (!(f <= 1.0))            /* min(1.0, f): f unless f > 1.0 (f is never NaN) */
        f = 1.0;
    if (f < 0.0)
        f = 0.0;
    return f;
}

static int floor_price(AuctionState *s, TraderState *t, int traded) {
    int to_store = traded < t->store_units;
    if (to_store)
        return s->store_bid;
    return t->reservation > s->store_bid ? t->reservation : s->store_bid;
}

static int shortfall(AuctionState *s, int r) {               /* goods_auction.shortfall */
    int x = s->need[r] - s->goods[r];
    return x > 0 ? x : 0;
}

/* ---------------------------------------------------------------- motion.py */
#define HURRY 1
#define LIMIT 2

static unsigned int mix32(unsigned int x) {                    /* motion.mix32 */
    x ^= x >> 16;
    x *= 0x7FEB352Du;
    x ^= x >> 15;
    x *= 0x846CA68Bu;
    x ^= x >> 16;
    return x;
}

static double walker_unit(TraderState *t, long long a, long long b) {
    /* motion.unit(*key, a, b): hash_of(...) / 2 ** 32 */
    unsigned int h = 0x9E3779B9u;
    for (int i = 0; i < 4; i++)
        h = mix32(h ^ (unsigned int)t->w_key[i]);
    h = mix32(h ^ (unsigned int)a);
    h = mix32(h ^ (unsigned int)b);
    return h / 4294967296.0;
}

static int ticks_left(AuctionState *s) {
    return (s->time_left & 0x80) ? 0 : s->time_left;
}

static double walker_lean(AuctionState *s, TraderState *t, double f) {
    /* GenomeStrategy._lean / GoodsTrader._lean: Walker.lean, 0.0 without a walker */
    if (!t->has_walker)
        return 0.0;
    return t->w_lean * s->price_step * f;
}

static int level_neighbour_moves(AuctionState *s, int p, int want) {   /* Walker._level_neighbour_moves */
    int y = s->y[p];
    for (int q = p + 1; q < 4; q++) {
        if ((s->seller[q] != 0) != (s->seller[p] != 0) || s->out[q] || s->y[q] != y)
            continue;
        if ((s->move[q] | s->allowed[q]) == want)
            return 1;
    }
    return 0;
}

static int trade_in_reach(AuctionState *s, int p, int want) {          /* Walker._trade_in_reach */
    int step = s->price_step;
    if (s->seller[p]) {
        if (want != DOWN || s->buyer < 0)
            return 0;
        return mule_y_to_price(s, s->y[p]) - 2 * step <= s->best_bid;
    }
    if (want != UP)
        return 0;
    return mule_y_to_price(s, s->y[p]) + 2 * step >= s->best_ask;
}

static int stagger(AuctionState *s, int p, TraderState *t, int want) {  /* Walker._stagger */
    if (t->w_held < 1 && level_neighbour_moves(s, p, want)) {
        t->w_held += 1;
        return STILL;
    }
    t->w_held = 0;
    t->w_last = want;
    return want;
}

static int walker_step(AuctionState *s, int p, TraderState *t, int want, int urgent) {   /* Walker.step */
    t->w_steps += 1;
    if (want != UP && want != DOWN) {
        t->w_turn_wanted = 0;
        return want;
    }
    int in_trade = s->trade_kind && (p == s->buyer || p == s->asker);
    if (urgent == LIMIT || in_trade) {
        t->w_last = want;
        t->w_turn_wanted = 0;
        return want;
    }
    if (urgent || ticks_left(s) < t->urgent_ticks || trade_in_reach(s, p, want)) {
        t->w_turn_wanted = 0;
        return stagger(s, p, t, want);
    }
    if (t->w_steps <= t->w_reaction)
        return STILL;
    if (t->w_last && want != t->w_last) {
        t->w_turn_wanted += 1;
        if (t->w_turn_wanted < t->w_commit)
            return STILL;
    }
    t->w_turn_wanted = 0;
    if (t->w_pause) {
        t->w_pause -= 1;
        return STILL;
    }
    if (t->w_pause_chance && walker_unit(t, t->w_steps, 1) < t->w_pause_chance) {
        t->w_pause = t->w_pause_steps - 1;
        return STILL;
    }
    t->w_walked += t->w_pace;
    if (t->w_walked < 1)
        return STILL;
    t->w_walked -= 1;
    int move = stagger(s, p, t, want);
    if (move != want)
        t->w_walked += 1;
    return move;
}

/* ---------------------------------------------------------------- goods_auction.py BidWatch */
static void watch_observe(AuctionState *s, TraderState *t) {           /* BidWatch.observe */
    t->bids[t->bids_n % t->bids_cap] = s->buyer >= 0 ? s->best_bid : 0;
    t->bids_n += 1;
}

static int watch_bid(TraderState *t, int i) {                          /* bids[i] (0 <= i < bids_n) */
    return t->bids[i % t->bids_cap];
}

static int watch_holds(AuctionState *s, TraderState *t, int p, int left) {   /* BidWatch.holds */
    int good = s->good;
    if (left <= 0 || good == 3 || (good == 2 && !s->store_empty))
        return 0;
    int n = t->bids_n;
    int buyer = s->buyer;
    if (n < 2 || buyer < 0 || !watch_bid(t, n - 1))
        return 0;
    int first = n - t->bw_window;                       /* recent = b[-BID_WAIT_WINDOW:] */
    if (first < 0)
        first = 0;
    int last = watch_bid(t, n - 1), most = watch_bid(t, first);
    for (int i = first + 1; i < n; i++)
        if (watch_bid(t, i) > most)
            most = watch_bid(t, i);
    if (last < most || last - watch_bid(t, first) < t->bw_rise * s->price_step)
        return 0;
    int demand = 0, supply = 0, others = 0;
    if (good < 2)
        for (int r = 0; r < 4; r++)
            if (!s->seller[r] && !s->out[r])
                demand += shortfall(s, r);
    for (int r = 0; r < 4; r++) {
        if (r == p || !s->seller[r] || s->out[r])
            continue;
        others = 1;
        int x = s->goods[r] - (good < 2 ? s->need[r] : 0);
        supply += x > 0 ? x : 0;
    }
    int stock = s->store_empty ? 0 : s->stock;
    if (good < 2 && demand <= supply + stock)
        return 0;
    double pace = t->has_walker ? t->w_pace : 1.0;
    int walk = s->y[buyer] - s->y[p];
    walk = walk > 0 ? walk / 2 : 0;
    int tick = s->period > 1 ? s->period : 1;
    double need = walk * 8 / (pace > 0.3 ? pace : 0.3) / tick + t->bw_margin * (others ? 2 : 1);
    return ticks_left(s) > need;
}

/* ---------------------------------------------------------------- the steps (goods_auction.py) */
static int seller_step(AuctionState *s, int y, int here, double target, int floor, int step, int *urgent) {
    /* seller_step (urgent NULL: called without the trader) */
    if (here > target && here - step >= floor && y < STORE_BID_Y)
        return DOWN;
    if (here + step <= target && y > SELLER_START_Y) {
        if (urgent && here < floor)
            *urgent = LIMIT;
        return UP;
    }
    return STILL;
}

static int buyer_step(AuctionState *s, int y, int here, double target, int most, int step, int *urgent) {
    if (here + step <= target && (y > STORE_ASK_Y || s->store_empty))
        return UP;
    if (here > most) {
        if (urgent)
            *urgent = LIMIT;
        return DOWN;
    }
    return STILL;
}

/* ---------------------------------------------------------------- the genome's trader */
static int genome_sell(AuctionState *s, int p, TraderState *t, int traded, double f) {
    /* HelperStrategy._sell: the surplus shared at once */
    if (t->helper_share && t->mode == MODE_TRADE && t->reservation <= s->store_bid + 1)
        f = 0.0;
    /* GenomeStrategy._sell */
    int y = s->y[p];
    if (s->out[p] || traded >= t->units || t->units == 0)
        return y > SELLER_START_Y ? UP : STILL;
    int step = s->price_step;
    int floor = floor_price(s, t, traded);
    double target;
    if (t->mode == MODE_SQUEEZE && s->store_empty) {
        int tg = (int)(t->start_ask + t->squeeze_premium * f);
        if (tg < floor)
            tg = floor;
        int top_line = mule_y_to_price(s, STORE_ASK_Y);
        if (s->base_price != t->last_base) {
            t->last_base = s->base_price;
            t->last_rise = s->frames;
        }
        int pushing = s->frames - t->last_rise < t->push_patience;
        if (top_line >= tg || !pushing) {
            if (top_line < tg)
                tg = top_line;
        }
        target = tg;
    } else {
        int top = mule_y_to_price(s, SELLER_START_Y);
        double x = floor + (top - floor) * py_pow(f, t->sell_patience) + walker_lean(s, t, f);
        target = x > floor ? x : floor;
    }
    int here = price_at(s, y);
    if (p == s->asker && (s->trade_kind == 1 || s->trade_kind == 0x80) && here >= floor)
        return STILL;
    if (t->mode == MODE_TRADE && t->has_watch && watch_holds(s, t, p, t->units - traded)) {
        if (here > target)
            target = here;
    }
    if (here + step <= target && here < floor && y > SELLER_START_Y)
        t->urgent = LIMIT;
    return seller_step(s, y, here, target, floor, step, NULL);
}

static int others_selling(AuctionState *s, int p) {
    for (int r = 0; r < 4; r++)
        if (r != p && s->seller[r] && !s->out[r])
            return 1;
    return 0;
}

static int trader_buy(AuctionState *s, int p, TraderState *t, int traded, double f, int cunning) {
    /* GenomeStrategy._buy and GoodsTrader._buy (the same but the buyer's patience:
     * the genome's buy_patience, the cunning trader's 0.5, and where the urgency is set) */
    int y = s->y[p];
    if (s->out[p] || s->broke[p] || traded >= t->units || t->units == 0) {
        if (s->out[p])
            s->allowed[p] = DOWN;
        return y < BUYER_START_Y ? DOWN : STILL;
    }
    int step = s->price_step;
    int most = t->reservation < s->spendable[p] ? t->reservation : s->spendable[p];
    int sellers = others_selling(s, p);
    int store_has = !s->store_empty;
    double target;
    if (t->mode == MODE_CORNER || (store_has && !sellers))
        target = most;
    else if (store_has && s->stock <= s->total_short + t->units)
        target = most;
    else {
        target = s->store_bid + (most - s->store_bid) * py_pow(1 - f, cunning ? 0.5 : t->buy_patience);
        double x = target - walker_lean(s, t, f);
        target = x < most ? x : most;
    }
    if (cunning && t->mode == MODE_CORNER)
        t->urgent = HURRY;
    int here = price_at(s, y);
    if (p == s->buyer && (s->trade_kind == 1 || s->trade_kind == 0xFF))
        return here <= most ? STILL : DOWN;
    if (cunning)
        return buyer_step(s, y, here, target, most, step, &t->urgent);
    if (here > most)
        t->urgent = LIMIT;
    else if (t->mode == MODE_CORNER)
        t->urgent = HURRY;
    return buyer_step(s, y, here, target, most, step, NULL);
}

/* ---------------------------------------------------------------- the cunning computer's trader */
static int first_squeezer(AuctionState *s, int p) {          /* GoodsTrader._first_squeezer */
    /* max over the computers with a strategy, selling and in, by (goods, seat); default p */
    int best = -1;
    for (int r = 0; r < 4; r++) {
        if (!(s->has_strategy[r] && s->seller[r] && !s->out[r]))
            continue;
        if (best < 0 || s->goods[r] > s->goods[best] || (s->goods[r] == s->goods[best] && r > best))
            best = r;
    }
    if (best < 0)
        best = p;
    return best == p;
}

static int cunning_sell(AuctionState *s, int p, TraderState *t, int traded, double f) {   /* GoodsTrader._sell */
    int y = s->y[p];
    if (s->out[p] || traded >= t->units || t->units == 0)
        return y > SELLER_START_Y ? UP : STILL;
    int step = s->price_step;
    int floor = floor_price(s, t, traded);
    double target;
    if (t->mode == MODE_SQUEEZE && t->has_squeeze && s->store_empty) {
        int tg = (int)(t->start_ask + t->squeeze_premium * f);        /* ShortageSqueeze.target */
        if (tg < floor)
            tg = floor;
        int top_line = mule_y_to_price(s, STORE_ASK_Y);
        if (s->base_price != t->last_base) {
            t->last_base = s->base_price;
            t->last_rise = s->frames;
        }
        int pushing = s->frames - t->last_rise < t->push_patience;
        if (top_line >= tg || !pushing) {
            if (top_line < tg)
                tg = top_line;
        }
        if (t->ruthless && !first_squeezer(s, p)) {
            int high = mule_y_to_price(s, SELLER_START_Y);
            if (high > tg)
                tg = high;
        }
        target = tg;
    } else {
        int top = mule_y_to_price(s, SELLER_START_Y);
        double x = floor + (top - floor) * f * f + walker_lean(s, t, f);
        target = x > floor ? x : floor;
    }
    int here = price_at(s, y);
    if (p == s->asker && (s->trade_kind == 1 || s->trade_kind == 0x80) && here >= floor)
        return STILL;
    if (t->mode == MODE_TRADE && t->has_watch && watch_holds(s, t, p, t->units - traded)) {
        if (here > target)
            target = here;
    }
    return seller_step(s, y, here, target, floor, step, &t->urgent);
}

/* ---------------------------------------------------------------- the move */
int mule_trader_move(AuctionState *s, int p, int *move) {
    /* GenomeStrategy.goods_move / GoodsTrader.move. Returns 1 with the move,
     * 0 for None (no plan: the original computer decides), -1 when the seat's
     * trader is not one of these (ask Python). */
    TraderState *t = &s->trader[s->trader_slot[p]];
    switch (t->kind) {
    case TRADER_NONE:
        return 0;
    case TRADER_GENOME:
    case TRADER_CUNNING:
        break;
    default:
        return -1;
    }
    if (!t->start_ask) {
        t->start_ask = s->store_ask;
        t->last_base = s->base_price;
        t->last_rise = s->frames;
    }
    double f = clock_share(s, t);
    int traded = s->units[p];
    if (t->has_watch)
        watch_observe(s, t);
    t->urgent = 0;
    int want;
    if (t->kind == TRADER_GENOME)
        want = t->sell ? genome_sell(s, p, t, traded, f) : trader_buy(s, p, t, traded, f, 0);
    else
        want = t->sell ? cunning_sell(s, p, t, traded, f) : trader_buy(s, p, t, traded, f, 1);
    *move = t->has_walker ? walker_step(s, p, t, want, t->urgent) : want;
    return 1;
}

/* ---------------------------------------------------------------- land auctions */
static int land_lead(AuctionState *s, int p, TraderState *t) {
    /* LandBluff._lead (and the leader's loop of GenomeStrategy.land_auction_move) */
    int *y = s->y;
    for (int r = 0; r < 4; r++) {
        if (r == p || s->out[r] || r == s->trade_seller)
            continue;
        int gap = y[r] - y[p];
        if (0 <= gap && gap <= 2 && mule_y_to_price(s, y[p] - 2) <= t->land_limit)
            return UP;
    }
    return y[p] >= t->land_private_y ? STILL : DOWN;
}

int mule_land_trader_move(AuctionState *s, int p, int *move) {
    /* GenomeStrategy.land_auction_move / LandBluff.move: 1 and the move, -1 ask
     * Python (not a C trader, or a rival's limit it has not worked out yet) */
    TraderState *t = &s->trader[s->trader_slot[p]];
    if (t->kind != TRADER_GENOME_LAND && t->kind != TRADER_CUNNING_LAND)
        return -1;
    int *y = s->y;
    int price = mule_y_to_price(s, y[p]);
    int up_price = mule_y_to_price(s, y[p] - 2);
    int leader = s->buyer;
    int ticks = (s->time_left & 0x80) ? 0 : s->time_left;
    if (leader == p) {
        if (price > t->land_limit) {
            *move = DOWN;
            return 1;
        }
        *move = land_lead(s, p, t);
        return 1;
    }
    if (up_price <= t->land_limit) {
        *move = UP;
        return 1;
    }
    int drop = y[p] < t->land_bid_line_y ? DOWN : STILL;
    if (leader < 0 || t->land_bluff <= 0) {
        *move = drop;
        return 1;
    }
    if (leader > 3 || !t->rival_known[leader])
        return -1;
    if (t->kind == TRADER_GENOME_LAND) {
        if (up_price > t->rival_limit[leader] * t->land_bluff || ticks < t->safe_ticks) {
            *move = drop;
            return 1;
        }
        *move = y[p] - y[leader] > 2 ? UP : STILL;
        return 1;
    }
    /* LandBluff.move (no humans in the C engine: the ruthless take-the-lead never applies) */
    if (up_price > t->rival_limit[leader] || ticks < t->safe_ticks) {
        *move = drop;
        return 1;
    }
    int gap = y[p] - y[leader];
    *move = gap > 2 ? UP : STILL;
    return 1;
}
