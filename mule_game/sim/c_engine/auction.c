/* The goods auction's trading in C: GoodsAuction._trade (world/auction.py) as
 * sim/fast_auction.py's FastGoodsAuction._trade_flat runs it - the auctioneer
 * runs the frames itself; each frame the board's job, then the clock's.
 *
 * Every function here is a Python method of world/auction.py GoodsAuction or
 * sim/fast_auction.py FastGoodsAuction (named in its comment), the same
 * statements in the same order, so the trades, prices and random numbers come
 * out exactly the same (tools/check_fastsim.py --engine c checks it). The
 * original's routines are named where the Python code names them (bank:address).
 *
 * What the Python fast path does at once or in bulk (FastGoodsAuction._fused,
 * _count_down) runs here frame by frame: plain frames cost a few
 * nanoseconds, so this is simply the core's job loop (_Jobs.frame) with the
 * auctioneer, the board and the clock.
 *
 * Nothing is drawn. `drew` is the core's _drew: the auctioneer drew something
 * this frame (the board then waits a frame before it draws the price lines);
 * it is set where the core's auctioneer emits an event (or where the fast
 * path sets self._drew).
 *
 * A computer seat with a strategy (has_strategy) is asked through
 * st->strategy_move (Python) at the same point as GoodsAuction._strategy_move.
 */
#include <setjmp.h>
#include <string.h>
#include "mule_engine.h"

/* ---------------------------------------------------------------- constants (world/auction.py) */
#define SELLER_START_Y 0x52
#define BUYER_START_Y  0xAE
#define STORE_ASK_Y    0x54
#define STORE_BID_Y    0x9A
#define MOVE_LIMIT_Y   0xAF

#define STILL 0x0F
#define DOWN  0x0D
#define UP    0x0E
#define FREE  0x0C

#define STOP_STORE_DRY       0xFF
#define STOP_SELLER_DRY      1
#define STOP_SELLER_CRITICAL 2
#define STOP_BUYER_BROKE     0x80

/* what the auctioneer waits for (fast_auction.py _wait_kind) */
#define WAIT_BOARD 1
#define WAIT_LINES 2
#define WAIT_IDLE  3
#define WAIT_ACK   4
#define WAIT_TIMER 5

#define FRAME_LIMIT 400000

#define U8(v)  ((v) & 0xFF)
#define U16(v) ((v) & 0xFFFF)

typedef struct {
    AuctionState *st;
    jmp_buf abort;
    long long start_frames;
} Run;

static void stop(Run *r, int error) {
    r->st->error = error;
    longjmp(r->abort, 1);
}

/* ---------------------------------------------------------------- the random generator (world/rng.py) */
int mule_rng_next_byte(MuleRng *g) {
    /* Random.next_byte: both positions walk down the table (wrapping), the byte
     * at the first is added into the byte at the second */
    g->first = g->first == 0 ? 54 : g->first - 1;
    g->second = g->second == 0 ? 54 : g->second - 1;
    int v = (g->table[g->second] + g->table[g->first]) & 0xFF;
    g->table[g->second] = (unsigned char)v;
    g->draws++;
    return v;
}

int mule_rng_below(MuleRng *g, int n) {
    /* Random.below: the high byte of byte * n */
    return (mule_rng_next_byte(g) * (n & 0xFF)) >> 8;
}

int mule_engine_version(void) { return 6; }

/* The sizes of the structs the Python side shares (c_engine/__init__.py
 * compares them with cffi's, read from mule_engine.h: a header changed
 * without the library rebuilt is refused, not run with the wrong layout). */
long long mule_engine_layout(int which) {
    switch (which) {
    case 0: return (long long)sizeof(AuctionState);
    case 1: return (long long)sizeof(TraderState);
    case 2: return (long long)sizeof(FarmIn);
    case 3: return (long long)sizeof(GenomeCtx);
    case 4: return (long long)sizeof(MuleRng);
    case 5: return (long long)sizeof(AiWorld);
    }
    return -1;
}

#define BYTE(s)     mule_rng_next_byte(&(s)->rng)
#define BELOW(s, n) mule_rng_below(&(s)->rng, (n))

/* ---------------------------------------------------------------- prices and heights */
int mule_y_to_price(AuctionState *s, int y);
static int y_to_price(AuctionState *s, int y) {             /* GoodsAuction._y_to_price */
    int steps = U8(s->bottom_y - y) >> 1;
    if (s->price_step != 1)
        steps = U8(steps << 2);
    return U16(steps + s->base_price);
}

int mule_y_to_price(AuctionState *s, int y) { return y_to_price(s, y); }

static int price_to_y(AuctionState *s, int price) {         /* GoodsAuction._price_to_y */
    int d = U16(price - s->base_price);
    if (s->price_step != 1)
        d >>= 2;
    return U8(s->bottom_y - U8(d << 1));
}

static void update_price(AuctionState *s, int p) {          /* GoodsAuction._update_price */
    s->price[p] = y_to_price(s, s->y[p]);
}

static void set_price_range(AuctionState *s) {              /* GoodsAuction._set_price_range */
    /* (price_step is set by the caller from PRICE_STEP_TABLE[good]) */
    int price = s->store_price;
    if (s->good >= 2) {
        int low = U8(price);
        if (s->price_step != 1)
            low &= 0xFC;
        if (low < s->price_step * 4)
            low = s->price_step * 4;
        s->store_bid = low;
    } else {
        s->store_bid = U16(price - 15);
    }
    s->base_price = s->store_bid;
    s->store_ask = U16(s->store_bid + 35 * s->price_step);
}

/* ---------------------------------------------------------------- the computers' money and eagerness */
static void set_spendable(AuctionState *s) {                /* GoodsAuction._set_spendable (no humans) */
    for (int p = 3; p >= 0; p--) {
        int v = s->money[p] - s->reserve[p];
        s->spendable[p] = v < 0 ? 1 : v;
    }
}

static void tally_supply_and_demand(AuctionState *s);
static void set_eagerness(AuctionState *s, int first) {     /* GoodsAuction._set_eagerness */
    int scarce = 0, check;
    if (s->store_empty)
        check = s->total_short != 0;
    else
        check = (s->total_short >> 1) >= s->stock;
    if (check) {
        int sellers = 0, ok = 1;
        for (int p = 3; p >= 0; p--) {
            if (s->seller[p]) {
                sellers++;
                if (s->short_amount[p] >= 6) { ok = 0; break; }
            }
        }
        if (ok && sellers)
            scarce = 1;
    }
    s->scarce = scarce;
    for (int p = first; p >= 0; p--) {
        int goods = s->goods[p];
        int chance = 0xFF;
        if (!s->seller[p]) {
            if (goods && s->store_stock_ai) {
                int v = U16((s->need[p] * 0x7D) / goods);
                v = U16(v * s->total_short);
                int q = v / s->store_stock_ai;
                if (q < 0x100) chance = q;
            }
        } else {
            if (s->need[p] && s->total_short) {
                int v = U16((goods * 0x0F) / s->need[p]);
                v = U16(v * s->store_stock_ai);
                int q = v / s->total_short;
                if (q < 0x100) chance = q;
            }
        }
        s->chance[p] = chance;
        if (s->seller[p] && s->scarce)
            s->chance[p] >>= 1;
    }
}

static void tally_supply_and_demand(AuctionState *s) {      /* GoodsAuction._tally_supply_and_demand */
    if (s->good >= 2)
        return;
    s->total_short = 0;
    s->store_stock_ai = s->stock;
    for (int p = 3; p >= 0; p--) {
        if (!s->seller[p]) {
            if (s->short_count[p])
                s->total_short = U8(s->total_short + s->short_amount[p]);
        } else if (!s->short_count[p]) {
            int v = s->store_stock_ai + s->short_amount[p];
            s->store_stock_ai = v > 0xFF ? 0xFF : v;
        }
    }
    set_eagerness(s, 3);
}

static void buy_out_store(AuctionState *s) {                /* GoodsAuction._buy_out_store */
    if (s->good >= 2 || s->round == s->last_round)
        return;
    int stock = s->stock;
    if (stock >= 0x15)
        return;
    for (int p = 3; p >= 0; p--)
        if (stock > s->wants[p] && U16(s->store_ask * stock) < s->spendable[p])
            s->wants[p] = stock;
}

/* ---------------------------------------------------------------- positions */
static void set_buyer_limits(AuctionState *s) {             /* GoodsAuction._set_buyer_limits */
    for (int p = 3; p >= 0; p--) {
        if (s->seller[p])
            continue;
        if (s->spendable[p] >= s->store_ask && s->price_line_top) {
            s->top_y[p] = s->price_line_top;
            continue;
        }
        int r = s->price_step != 1 ? (s->spendable[p] & 0xFFFC) : s->spendable[p];   /* _round_to_step */
        if (r < s->store_bid) {
            s->out[p] = 1;
            continue;
        }
        s->top_y[p] = price_to_y(s, r);
    }
}

static void set_allowed_moves(AuctionState *s) {            /* GoodsAuction._set_allowed_moves */
    for (int p = 3; p >= 0; p--) {
        if (s->out[p]) s->allowed[p] = STILL;
        else if (s->y[p] <= s->top_y[p]) s->allowed[p] = DOWN;
        else if (s->y[p] < s->floor_y[p]) s->allowed[p] = FREE;
        else s->allowed[p] = UP;
    }
}

static void set_allowed_moves_money(AuctionState *s) {      /* GoodsAuction._set_allowed_moves_money */
    for (int p = 3; p >= 0; p--) {
        if (s->out[p]) { s->allowed[p] = STILL; continue; }
        if (s->seller[p]) {
            if (s->y[p] <= s->top_y[p]) { s->allowed[p] = DOWN; continue; }
        } else {
            if (s->spendable[p] < U16(s->price[p] + s->price_step)) { s->allowed[p] = DOWN; continue; }
        }
        s->allowed[p] = s->y[p] < s->floor_y[p] ? FREE : UP;
    }
}

static void set_allowed_moves_trading(AuctionState *s) {    /* GoodsAuction._set_allowed_moves_trading */
    for (int p = 3; p >= 0; p--) {
        if (p == s->buyer || p == s->asker)
            continue;
        if (s->out[p]) { s->allowed[p] = STILL; continue; }
        int y = s->y[p];
        if (s->seller[p]) {
            if (y <= SELLER_START_Y) s->allowed[p] = DOWN;
            else if (y < s->trade_level) s->allowed[p] = FREE;
            else s->allowed[p] = UP;
            continue;
        }
        if (y <= s->trade_level) s->allowed[p] = DOWN;
        else if (s->spendable[p] < U16(s->price[p] + s->price_step)) s->allowed[p] = DOWN;
        else if (y < BUYER_START_Y) s->allowed[p] = FREE;
        else s->allowed[p] = UP;
    }
}

static void reset_allowed(AuctionState *s) {                /* GoodsAuction._reset_allowed */
    for (int p = 0; p < 4; p++)
        s->allowed[p] = STILL;
    s->board_frame = 0xFF;
    s->board_ack = 0;
}

static void mark_in_market(AuctionState *s) {               /* GoodsAuction._mark_in_market */
    for (int p = 3; p >= 0; p--) {
        if (s->seller[p]) s->in_market[p] = s->y[p] < STORE_ASK_Y ? 0 : 1;
        else s->in_market[p] = s->y[p] >= 0x9B ? 0 : 1;
    }
}

/* ---------------------------------------------------------------- the computer traders */
#define ASK_GOODS_MOVE 0
#define ASK_LAND_MOVE  1
#define ASK_LAND_LIMIT 2

static int ask_strategy(Run *r, int p, int kind) {         /* (the callback into Python) */
    AuctionState *s = r->st;
    int rc = s->strategy_move(s, p, kind);
    if (rc == -2)
        stop(r, 1);
    return rc;
}

static int strategy_move(Run *r, int p) {                 /* GoodsAuction._strategy_move */
    AuctionState *s = r->st;
    if (!s->has_strategy[p])
        return 0;
    if (!s->land && s->broke[p] && !s->seller[p]) {
        /* broke: it walks back down whatever its strategy (the store's sale has no
           money check, 5:9C72-9C88; see GoodsAuction._strategy_move) */
        s->allowed[p] = DOWN;
        s->move[p] = (s->y[p] != BUYER_START_Y ? DOWN : STILL) | DOWN;
        return 1;
    }
    {                                   /* a trader moved in C (traders.c) */
        int m, rc = s->land ? mule_land_trader_move(s, p, &m) : mule_trader_move(s, p, &m);
        if (rc == 0)
            return 0;
        if (rc == 1) {
            s->move[p] = m | s->allowed[p];
            return 1;
        }
    }
    if (!s->strategy_move)
        return 0;
    if (!ask_strategy(r, p, s->land ? ASK_LAND_MOVE : ASK_GOODS_MOVE))
        return 0;                       /* None: the original computer decides */
    s->move[p] = s->cb_value | s->allowed[p];   /* (allowed as the strategy left it) */
    return 1;
}

static int seller_back_up(AuctionState *s, int p) {         /* GoodsAuction._seller_back_up */
    for (;;) {
        if (s->y[p] != SELLER_START_Y)
            return UP | s->allowed[p];
        if (s->good < 2 && s->round != s->last_round
                && s->short_amount[p] != s->units[p] && s->best_bid >= 0xC8) {
            s->wants[p] = U8(s->short_amount[p] - s->units[p]);
            if (s->wants[p] == 0)
                continue;
            if (s->stubborn[p])
                return STILL | s->allowed[p];
            if (!s->scarce)
                return DOWN;
            if (s->patience >= 0x80) {
                if (U8(s->time_left) >= 0x10)
                    return STILL | s->allowed[p];
                if (BYTE(s) < 0x80)
                    s->patience = 0x32;
                return STILL | s->allowed[p];
            }
            int roll = BELOW(s, s->patience);
            return roll < s->chance[p] ? DOWN : (STILL | s->allowed[p]);
        }
        s->out[p] = 1;
        return STILL | s->allowed[p];
    }
}

static int computer_seller_move(AuctionState *s, int p) {   /* GoodsAuction._computer_seller_move */
    int hold = STILL | s->allowed[p];
    if (!s->out[p] && s->good >= 2)
        return s->wants[p] ? DOWN : seller_back_up(s, p);
    if (s->out[p])
        return seller_back_up(s, p);
    if (s->wants[p] == 0)
        return seller_back_up(s, p);
    if (s->stubborn[p])
        return hold;
    if (!s->scarce) {
        if (s->y[p] < STORE_ASK_Y)
            return DOWN;
    } else if (s->patience >= 0x80) {
        if (U8(s->time_left) >= 0x10)
            return hold;
        if (BYTE(s) < 0x80)
            s->patience = 0x32;
        return hold;
    }
    int roll = BELOW(s, s->patience);
    return roll < s->chance[p] ? DOWN : hold;
}

static int computer_buyer_move(AuctionState *s, int p) {    /* GoodsAuction._computer_buyer_move */
    if (s->out[p])
        s->allowed[p] = DOWN;
    int a = s->allowed[p];
    if (s->good >= 2) {
        if (s->wants[p])
            return (s->y[p] != STORE_BID_Y ? UP : STILL) | a;
        return (s->y[p] != BUYER_START_Y ? DOWN : STILL) | a;
    }
    if (s->store_empty) {
        int all_out = 1;
        for (int q = 0; q < 4; q++)
            if (s->seller[q] && !s->out[q]) all_out = 0;
        if (all_out)
            return STILL | a;
    }
    if (s->wants[p] == 0)
        return (s->y[p] != BUYER_START_Y ? DOWN : STILL) | a;
    if (s->stubborn[p])
        return STILL | a;
    if (s->store_side && s->ai_random < 5) {
        s->stubborn[p]++;
        return STILL | a;
    }
    if (s->y[p] >= 0x9B)
        return UP | a;
    int roll = BELOW(s, s->patience);
    return (roll >= s->chance[p] ? STILL : UP) | a;
}

static void computer_moves(Run *r) {                      /* GoodsAuction._computer_moves */
    AuctionState *s = r->st;
    if (s->collusion_on) {
        for (int p = 0; p < 4; p++) s->move[p] = STILL;
        return;
    }
    if (s->trade_kind == 0) {
        if (s->patience >= 0x80) s->patience -= 2;
        else s->patience = s->patience >= 3 ? s->patience - 3 : 5;
    }
    if (s->market_kind & 0x80) {
        /* _computer_moves_only_buyers: nobody sells, the buyers who want some go up to the store */
        for (int p = 3; p >= 0; p--) {
            if (strategy_move(r, p)) continue;
            int m = STILL;
            if (s->good < 2) {
                if (s->out[p]) s->allowed[p] = DOWN;
                if (s->wants[p] == 0) {
                    if (s->y[p] < 0x56) m = DOWN;
                } else if (s->y[p] != STORE_ASK_Y) {
                    m = UP;
                }
            }
            s->move[p] = m | s->allowed[p];
        }
    } else if (s->market_kind == 0) {
        /* _computer_moves_only_sellers: nobody buys, the sellers go down to the store */
        for (int p = 3; p >= 0; p--) {
            if (strategy_move(r, p)) continue;
            int m = STILL;
            if (!s->out[p]) {
                if (s->wants[p]) m = DOWN;
                else if (s->y[p] >= STORE_BID_Y) m = UP;
            }
            s->move[p] = m;
        }
    } else {
        for (int p = 3; p >= 0; p--) {
            if (strategy_move(r, p)) continue;
            s->move[p] = s->seller[p] ? computer_seller_move(s, p) : computer_buyer_move(s, p);
        }
    }
}

/* ---------------------------------------------------------------- the board */
static void apply_moves(AuctionState *s) {                  /* GoodsAuction._apply_moves (goods) */
    s->hold_count = 0;
    s->side_balance = 0;
    int ts = s->trade_seller;
    if (ts < 0x80 && (s->move[ts] | s->allowed[ts]) != STILL)
        for (int p = 0; p < 4; p++)
            if (p != ts) s->allowed[p] = STILL;
    int bt = s->best_trader;
    if (bt < 0x80 && (s->move[bt] | s->allowed[bt]) == UP)
        s->hold_count++;
    for (int p = 3; p >= 0; p--) {
        int a = s->move[p] | s->allowed[p];
        int step;
        if (s->hold_count && a == UP)
            continue;
        if (s->hold_count && !s->seller[p]) {
            step = 2;
        } else {
            if (a == STILL)
                continue;
            int d = a & 3;
            step = d == 1 ? 2 : (d == 2 ? -2 : 0);
        }
        int ny = U8(s->y[p] + step);
        if (ny >= s->move_limit)
            continue;
        if (!s->seller[p] && ny < STORE_ASK_Y)
            continue;
        s->y[p] = ny;
    }
}

static int place_lines(AuctionState *s) {                   /* FastGoodsAuction._place_lines (GoodsAuction._draw_lines) */
    /* the traders it puts level and where the two price lines go; returns the
     * frames the original takes to draw them */
    int *y = s->y;
    int b = s->buyer, a = s->asker;
    if (b >= 0 && a >= 0) {
        if (y[b] < y[a]) y[b] = y[a];
    } else if (b < 0 && a >= 0) {
        if (y[a] > STORE_BID_Y) y[a] = STORE_BID_Y;
    } else if (a < 0 && b >= 0) {
        if (y[b] < SELLER_START_Y) y[b] = SELLER_START_Y;
    }
    int n = 0;
    if (b >= 0) {
        s->bid_line = y[b];
        if (a < 0) {
            if (s->stock && !s->collusion_on && (y[b] >> 3) == 0x0A) {
                s->ask_line = STORE_ASK_Y;
                return 1;
            }
        } else if ((y[b] >> 3) == (y[a] >> 3)) {
            s->ask_line = y[a];
            return 1;
        }
        n = 1;
    }
    if (a >= 0) {
        s->ask_line = y[a];
        if (b < 0 && !(s->store_side & 0x80) && (y[a] >> 3) == 0x13) {
            s->bid_line = STORE_BID_Y;
            return n + 1;
        }
        n++;
    }
    if (b < 0) {
        if (!(s->store_side & 0x80)) {
            s->bid_line = STORE_BID_Y;
            n++;
        }
    } else if (a >= 0) {
        return n;
    }
    if (a < 0 && !s->collusion_on && s->stock) {
        s->ask_line = STORE_ASK_Y;
        n++;
    }
    return n;
}

static void check_collusion(AuctionState *s) {              /* GoodsAuction._check_collusion */
    /* (nobody can press a button: ready is 1 for everybody, so it never starts) */
    if (s->level != 2)
        return;
    for (int p = 3; p >= 0; p--) {
        int w = s->collusion_wait[p];
        if (w > 0 && w < 0x80 && s->ready[p] == 0) {
            s->collusion_timer = 0x0A;
            s->collusion_count++;
            s->done_flag[p] = 1;
            s->collusion_wait[p] = 0x9C;
        }
        s->collusion_wait[p] = U8(s->collusion_wait[p] + 1);
        if (!(s->collusion_wait[p] & 0x80))
            s->collusion_wait[p] = s->ready[p];
    }
    if (!s->collusion_timer) {
        s->collusion_count = 0;
        for (int p = 0; p < 4; p++) s->done_flag[p] = 0;
        return;
    }
    s->collusion_timer--;
    if (s->collusion_count < 2)
        return;
    int buyer_in = 0, seller_in = 0;
    for (int p = 0; p < 4; p++) {
        if (s->done_flag[p] && !s->seller[p]) buyer_in = 1;
        if (s->done_flag[p] && s->seller[p]) seller_in = 1;
    }
    if (buyer_in && seller_in)
        s->collusion_on++;
}

static void board_countdown(AuctionState *s) {              /* GoodsAuction._board_countdown */
    s->board_frame = U8(s->board_frame - 1);
    if (s->signal_delay) s->signal_delay--;
    if (s->clock_wait) s->clock_wait--;
    int b = s->buyer, a = s->asker;
    if (b >= 0 && (s->move[b] | s->allowed[b]) != STILL)
        s->seller_wait = s->move[b] | s->allowed[b];
    if (a >= 0 && (s->move[a] | s->allowed[a]) != STILL)
        s->buyer_wait = s->move[a] | s->allowed[a];
    int a_all = STILL;
    for (int p = 3; p >= 0; p--)
        if (s->in_market[p]) a_all &= s->move[p];
    s->clock_period = (a_all | 0x0C) == STILL ? s->period >> 2 : s->period;
    if (!s->collusion_on)
        check_collusion(s);
    if (s->trade_kind) {
        if (a >= 0) {
            if ((s->move[a] | 0x0C) != DOWN) s->second_ticks = 5;
        } else if ((s->move[b & 3] | 0x0C) != UP) {
            /* (b is a player here: a store trade has a player buyer) */
            s->second_ticks = 5;
        }
    }
}

static void board_step(AuctionState *s) {                   /* FastGoodsAuction._board_step (GoodsAuction._board) */
    if (s->board_busy) {
        /* drawing the price lines: a frame a line */
        s->lines_left--;
        if (s->lines_left)
            return;
        s->board_busy = 0;
        s->lines_ack = U8(s->lines_ack + 1);
    } else if (s->lines_ack == 0) {
        if (s->drew)
            return;                     /* the auctioneer drew this frame: next frame */
        int n = place_lines(s);
        if (n) {
            s->board_busy = 1;
            s->lines_left = n;
            return;
        }
        s->lines_ack = U8(s->lines_ack + 1);
    } else {
        if (s->trade_hold == 0 && s->signal_delay == 0) {
            s->signal_delay = 0x15;     /* _blink_trading (only the figures) */
            board_countdown(s);
            return;
        }
        if (!s->board_ack && (s->board_frame & 0x80)) {
            s->board_frame = U8(s->board_frame + 8);
            apply_moves(s);
            s->board_ack = 1;
        }
    }
    if (s->trade_kind == 0 && s->clock_wait == 0 && ((s->time_left & 0x80) || s->time_left == 0))
        return;
    board_countdown(s);
}

/* ---------------------------------------------------------------- the clock */
static void clock_step(AuctionState *s) {                   /* FastGoodsAuction._clock_step (GoodsAuction._clock) */
    if (s->clock_inner) {
        if (s->clock_paused)
            return;
        s->clock_inner = 0;
    }
    if (s->trade_kind || s->clock_wait)
        return;
    s->clock_wait = s->clock_period;
    if (s->time_left & 0x80)
        return;
    s->time_left = U8(s->time_left - 1);   /* (_draw_timer: drawn after the board, it delays nothing) */
    s->clock_inner = 1;
}

/* ---------------------------------------------------------------- frames */
static int acting(AuctionState *s) {                        /* _Fast._acting */
    if (s->me_sleeping)
        return s->me_timer < 2;
    switch (s->wait_kind) {
    case WAIT_BOARD: return !s->board_busy && s->board_ack;
    case WAIT_LINES: return !s->board_busy && s->lines_ack;
    case WAIT_IDLE:  return !s->board_busy;
    case WAIT_ACK:   return s->board_ack != 0;
    case WAIT_TIMER: return !s->board_busy && s->me_timer < 2;
    default:         return 1;
    }
}

static void land_board_step(AuctionState *s);
static void rest_of_frame(AuctionState *s) {                /* _Fast._rest_of_frame: the jobs after the auctioneer */
    if (s->land) {
        /* (land: the clock took the first free place, the board a later one) */
        if (s->clock_on) clock_step(s);
        if (s->board_on) land_board_step(s);
        return;
    }
    if (s->board_on) board_step(s);
    if (s->clock_on) clock_step(s);
}

static void next_frame(Run *r) {                          /* _Fast._next_frame: the auctioneer's `yield` */
    AuctionState *s = r->st;
    rest_of_frame(s);
    s->frames++;
    while (!acting(s)) {                                  /* (_skip_frames, one frame at a time) */
        if (s->me_timer) s->me_timer--;
        s->drew = 0;
        rest_of_frame(s);
        s->frames++;
        if (s->frames - r->start_frames > FRAME_LIMIT)
            stop(r, 2);
    }
    s->drew = 0;
    if (s->me_timer) s->me_timer--;
    s->me_sleeping = 0;
}

static void sleep_frames(Run *r, int n) {                 /* _Fast._sleep: `yield n` */
    r->st->me_timer = U8(n);
    r->st->me_sleeping = 1;
    next_frame(r);
}

static void wait_flat(Run *r, int kind) {                 /* _Fast._wait_flat */
    AuctionState *s = r->st;
    s->wait_kind = kind;
    for (;;) {
        next_frame(r);
        int done;
        switch (kind) {
        case WAIT_BOARD: done = !s->board_busy && s->board_ack; break;
        case WAIT_LINES: done = !s->board_busy && s->lines_ack; break;
        case WAIT_IDLE:  done = !s->board_busy; break;
        case WAIT_ACK:   done = s->board_ack != 0; break;
        default:         done = !s->board_busy && !s->me_timer; break;
        }
        if (done) break;
    }
    s->wait_kind = 0;
}

/* ---------------------------------------------------------------- the trading */
static void log_stop(AuctionState *s, int code) {
    if (s->trade_log_len < 8)
        s->trade_log[s->trade_log_len++] = code;
}

static void raise_price_scale(AuctionState *s) {            /* GoodsAuction._raise_price_scale */
    s->best_trader = 0xFF;
    if (!s->hold_count)
        return;
    s->base_price = U16(s->base_price + s->price_step);
    s->store_bid = U16(s->store_bid + s->price_step);
    s->store_ask = U16(s->store_ask + s->price_step);
    s->hold_count = 0;
    if (!s->marker_shown) {
        s->marker_shown = 1;
        s->drew = 1;                    /* (the price marker is blanked) */
        s->store_side = U8(s->store_side - 1);
    }
}

static void find_best_bid_and_ask(AuctionState *s) {        /* GoodsAuction._find_best_bid_and_ask */
    s->best_bid = 0;
    s->asker = -1;
    s->best_ask = U16(s->store_ask + 1);
    mark_in_market(s);
    for (int j = 3; j >= 0; j--) {
        int p = s->turn_order[j];
        if (s->out[p] && !s->broke[p])          /* (no humans) */
            continue;
        if (!s->in_market[p])
            continue;
        update_price(s, p);
        if (!s->seller[p]) {
            if (s->price[p] > s->best_bid) { s->best_bid = s->price[p]; s->buyer = p; }
        } else if (s->price[p] < s->best_ask) {
            s->best_ask = s->price[p];
            s->asker = p;
        }
    }
    if (s->best_bid < s->store_bid) {
        s->best_bid = s->store_bid;
        s->buyer = -1;
    }
    if (!s->store_empty && s->store_ask < s->best_ask) {
        s->best_ask = s->store_ask;
        s->asker = -1;
    }
    if (s->store_empty && s->level && s->buyer >= 0 && s->y[s->buyer] == STORE_ASK_Y
            && s->move[s->buyer] != UP) {
        set_allowed_moves_money(s);
        for (int j = 3; j >= 0; j--) {
            int p = s->turn_order[j];
            if (p != s->buyer && s->y[p] < 0x55 && (s->move[p] | s->allowed[p]) == UP) {
                s->buyer = p;
                break;
            }
        }
    }
}

static int trade_start(AuctionState *s) {                   /* GoodsAuction._trade_start */
    s->trade_speed = 0x0C;
    s->trade_tick = 0x0C;
    s->second_ticks = 5;
    return 1;
}

static int try_trade(Run *r) {                            /* FastGoodsAuction._try_trade_flat (GoodsAuction._try_trade) */
    AuctionState *s = r->st;
    if (s->buyer >= 0 && s->asker >= 0) {
        if (s->best_bid >= s->best_ask) {
            int b = s->buyer, a = s->asker;
            s->y[b] = s->y[a];
            s->price[b] = s->price[a];
            s->lines_ack = 0;
            wait_flat(r, WAIT_IDLE);
            if (s->money[b] < s->price[a])
                return 0;
            for (int p = 3; p >= 0; p--) {
                if (s->out[p]) continue;
                if (!s->seller[p]) {
                    if (s->y[a] >= s->y[p]) { s->y[p] = s->y[a]; s->price[p] = s->price[a]; }
                } else if (s->y[a] < s->y[p]) {
                    s->y[p] = s->y[a];
                    s->price[p] = s->price[a];
                }
            }
            reset_allowed(s);
            wait_flat(r, WAIT_BOARD);
            s->drew = 1;                /* (_print_trader_prices) */
            s->trade_kind = 1;
            return trade_start(s);
        }
    }
    if (!s->store_empty && s->best_bid >= s->store_ask) {
        s->trade_kind = 0xFF;
        return trade_start(s);
    }
    if (s->store_side & 0x80)
        return 0;
    if (s->store_bid >= s->best_ask) {
        s->trade_kind = 0x80;
        return trade_start(s);
    }
    return 0;
}

static void transfer_unit(Run *r) {                       /* GoodsAuction._transfer_unit */
    AuctionState *s = r->st;
    s->colony_changed = 1;
    if (s->trade_kind != 0x80) {
        int b = s->buyer;
        s->goods[b] = U8(s->goods[b] + 1);
        s->units[b] = U8(s->units[b] + 1);
        if (s->total_short) s->total_short--;
        s->wants[b] = U8(s->wants[b] - 1);
        if (s->trade_kind == 0xFF) {
            s->stock = U8(s->stock - 1);
            if (s->stock == 0) {
                s->store_empty++;
                log_stop(s, STOP_STORE_DRY);
            }
            s->units_this_trade++;      /* _after_unit */
            s->drew = 1;
            return;
        }
    }
    if (s->trade_kind == 0x80 && s->stock != 0xFF)
        s->stock = U8(s->stock + 1);
    int a = s->asker;
    int left = U8(s->goods[a] - 1);
    s->goods[a] = left;
    s->units[a] = U8(s->units[a] + 1);
    if (s->store_stock_ai) s->store_stock_ai--;
    s->wants[a] = U8(s->wants[a] - 1);
    if (left == 0) {
        s->out[a] = 1;
        log_stop(s, STOP_SELLER_DRY);
    } else if (s->good < 2 && left == s->need[a]) {
        log_stop(s, STOP_SELLER_CRITICAL);
    }
    s->units_this_trade++;              /* _after_unit */
    s->drew = 1;
}

static void transfer_money(Run *r) {                      /* GoodsAuction._transfer_money */
    AuctionState *s = r->st;
    s->colony_changed = 1;
    if (s->trade_kind != 0x80) {
        int b = s->buyer;
        s->money[b] = U16(s->money[b] - s->price[b]);
        set_spendable(s);
        if (s->spendable[b] < s->price[b])
            log_stop(s, STOP_BUYER_BROKE);
    }
    if (s->trade_kind != 0xFF) {
        int a = s->asker;
        s->money[a] = U16(s->money[a] + s->price[a]);
    }
    int payer = s->trade_kind != 0x80 ? s->buyer : s->asker;
    if (s->units_traded != 0xFF) {
        s->units_traded++;
        s->trade_price_sum = U16(s->trade_price_sum + s->price[payer]);
    }
    /* _note("unit", ...): kept for the trace (rec's trades) */
    if (s->unit_count * 4 + 4 > (int)(sizeof s->unit_log / sizeof s->unit_log[0]))
        stop(r, 3);
    int *u = s->unit_log + s->unit_count * 4;
    u[0] = s->buyer; u[1] = s->asker; u[2] = s->price[payer]; u[3] = s->trade_kind;
    s->unit_count++;
    s->drew = 1;
}

static void trade_wait(Run *r) {                          /* FastGoodsAuction._trade_wait_flat */
    AuctionState *s = r->st;
    reset_allowed(s);
    wait_flat(r, WAIT_ACK);
    s->trade_hold = 0x18;
    s->trade_log_len = 0;
}

static void stop_messages(Run *r) {                       /* FastGoodsAuction._stop_messages_flat */
    AuctionState *s = r->st;
    reset_allowed(s);
    wait_flat(r, WAIT_ACK);
    for (int i = s->trade_log_len - 1; i >= 0; i--) {
        int code = s->trade_log[i];
        s->trade_hold = 0x14;
        if (code == STOP_BUYER_BROKE) {
            int b = s->buyer;
            if (!(s->has_strategy[b] & 4)) {    /* (human_broke_rule, bit 4: not broke, as a human) */
                s->wants[b] = 0;
                s->broke[b] = 1;
            }
        } else if (code == STOP_SELLER_CRITICAL) {
            /* (level 0, or a computer seller: every seller here - but a strategy
             * with human_critical_level, has_strategy bit 2, on Standard and
             * Tournament: only sent back up, as a human) */
            if (s->level == 0 || !(s->has_strategy[s->asker] & 2))
                s->out[s->asker] = 1;
        }
        s->drew = 1;
        reset_allowed(s);
        wait_flat(r, WAIT_ACK);
        s->trade_hold = 0x18;
    }
    int b = s->buyer;
    if (!(b >= 0 && s->broke[b])) {
        wait_flat(r, WAIT_IDLE);
        s->me_timer = 0x78;
        wait_flat(r, WAIT_TIMER);
        s->drew = 1;
    }
    for (int i = s->trade_log_len - 1; i >= 0; i--) {
        int code = s->trade_log[i];
        if (code == STOP_STORE_DRY)
            continue;
        if (code == STOP_BUYER_BROKE) {
            int b = s->buyer;
            if (s->has_strategy[b] & 4) {   /* (human_broke_rule: back down to its start, as a human) */
                s->y[b] = s->floor_y[b];
                update_price(s, b);
            }
            continue;                   /* (a computer buyer stays where it is) */
        }
        int a = s->asker;
        s->y[a] = s->top_y[a];
        update_price(s, a);
    }
    s->trade_log_len = 0;
}

static void trading(Run *r) {                             /* FastGoodsAuction._trading_flat (GoodsAuction._trading) */
    AuctionState *s = r->st;
    reset_allowed(s);
    wait_flat(r, WAIT_BOARD);
    s->units_this_trade = 0;
    int lo = 0, hi = 0;
    if (s->trade_kind != 0x80) {
        s->allowed[s->buyer] = DOWN;
        lo = s->y[s->buyer];
    }
    if (s->trade_kind != 0xFF) {
        s->allowed[s->asker] = UP;
        hi = s->y[s->asker];
    }
    s->trade_level = lo | hi;
    s->trade_hold = 0;
    s->seller_wait = 0;
    s->buyer_wait = 0;
    s->drew = 1;                        /* ("UNITS TRADED") */
    for (;;) {
        if (s->board_frame & 0x80) {
            set_allowed_moves_trading(s);
            computer_moves(r);
            s->board_ack = 0;
            wait_flat(r, WAIT_BOARD);
            mark_in_market(s);
            for (int p = 3; p >= 0; p--)
                if (!s->out[p] && s->in_market[p]) update_price(s, p);
            s->drew = 1;                /* (_print_trader_prices) */
        }
        if (s->trade_kind != 0x80 && s->seller_wait == DOWN) {
            /* the buyer pulled back */
            s->y[s->buyer] = U8(s->y[s->buyer] + 2);
            update_price(s, s->buyer);
            trade_wait(r);
            return;
        }
        if (s->trade_kind != 0xFF && s->buyer_wait == UP) {
            /* the seller pulled back */
            s->y[s->asker] = U8(s->y[s->asker] - 2);
            update_price(s, s->asker);
            trade_wait(r);
            return;
        }
        s->trade_tick = U8(s->trade_tick - 1);
        if (s->trade_tick)
            continue;
        transfer_unit(r);
        next_frame(r);
        transfer_money(r);
        sleep_frames(r, 0x2D);
        if (s->trade_log_len) {
            stop_messages(r);
            return;
        }
        s->trade_tick = s->trade_speed > 2 ? s->trade_speed : 2;
        s->second_ticks = U8(s->second_ticks - 1);
        if (s->second_ticks == 0 && s->trade_speed)
            s->trade_speed -= 2;
        wait_flat(r, WAIT_IDLE);
    }
}

static void after_trade(Run *r) {                         /* FastGoodsAuction._after_trade_flat (GoodsAuction._after_trade) */
    AuctionState *s = r->st;
    s->trade_kind = 0;
    s->board_ack = 1;
    wait_flat(r, WAIT_IDLE);
    set_spendable(s);
    set_buyer_limits(s);
    if (s->good < 2) {
        set_eagerness(s, 3);
        int a = s->asker;
        if (a >= 0 && s->wants[a] && !s->stubborn[a]) {
            s->best_bid >>= 1;
            int m = 0x41 - s->best_bid;
            if (m >= 0) {
                int roll = BELOW(s, 0x64);
                if (roll < U8(m))
                    s->stubborn[a]++;
            }
        }
    }
    /* _humans_to_start: no humans, but (mods) the human_broke_rule seats */
    for (int p = 3; p >= 0; p--)
        if (s->out[p] && (s->has_strategy[p] & 4))
            s->y[p] = s->seller[p] ? SELLER_START_Y : BUYER_START_Y;
}

static void cleanup(Run *r) {                             /* FastGoodsAuction._cleanup_flat (without _finish) */
    r->st->cleanup = 1;
    sleep_frames(r, 2);
}

static void trade(Run *r) {                               /* FastGoodsAuction._trade_flat (GoodsAuction._trade) */
    AuctionState *s = r->st;
    int g = s->good;
    for (int p = 0; p < 4; p++) s->ready[p] = 1;
    s->store_empty = 0;
    if (!s->stock) {
        s->store_empty = 1;
        int any_seller = 0, any_goods = 0;
        for (int p = 0; p < 4; p++) {
            if (s->seller[p]) any_seller = 1;
            if (s->seller[p] && s->goods[p]) any_goods = 1;
        }
        if (!any_seller || !any_goods) {
            s->drew = 1;                /* "NO SELLERS  NO AUCTION" */
            sleep_frames(r, 0x3C);
            cleanup(r);
            return;
        }
    }
    next_frame(r);
    s->store_side = 0;
    s->collusion_on = s->collusion_started = s->collusion_count = s->collusion_timer = 0;
    s->marker_shown = 0;
    for (int p = 0; p < 4; p++) {
        s->out[p] = 0;
        s->collusion_wait[p] = 0;
        s->done_flag[p] = 0;
        s->units[p] = 0;
        s->in_market[p] = 0;
        s->broke[p] = s->held_out[p] = s->stubborn[p] = 0;
    }
    s->board_ack = 0xFF;
    s->trade_log_len = 0;
    s->trade_seller = 0xFF;
    s->best_trader = 0xFF;
    s->lines_ack = 0xFF;
    s->trade_hold = 0xFF;
    s->signal_delay = 0;
    s->clock_wait = 0;
    s->time_left = 0x46;
    s->patience = 0xFA;
    s->move_limit = MOVE_LIMIT_Y;
    s->bottom_y = STORE_BID_Y;
    s->board_frame = 0;
    s->trade_kind = 0;
    s->units_traded = 0;
    s->units_this_trade = 0;
    s->trade_price_sum = 0;
    s->drew = 1;                        /* (the title) */
    set_price_range(s);
    s->price_line_top = STORE_ASK_Y;
    for (int p = 3; p >= 0; p--) {
        if (s->seller[p]) {
            s->floor_y[p] = STORE_BID_Y;
            int have = s->goods[p];
            if (!have || (s->level == 0 && g < 2 && have <= s->need[p]))
                s->out[p] = 1;
        }
    }
    /* (all four are computers) */
    int n = 0;
    for (int p = 0; p < 4; p++) n += s->seller[p] ? 1 : 0;
    s->market_kind = n == 0 ? 0xFF : (n == 4 ? 0 : 1);
    if ((s->market_kind & 0x80) && s->level == 2)
        buy_out_store(s);
    tally_supply_and_demand(s);
    for (int p = 3; p >= 0; p--)
        if (!s->seller[p]) s->y[p] = s->floor_y[p] = BUYER_START_Y;
    for (int p = 3; p >= 0; p--)
        if (s->seller[p]) s->y[p] = s->top_y[p] = SELLER_START_Y;
    s->buyer = s->asker = -1;
    s->bid_line = STORE_BID_Y;
    s->ask_line = STORE_ASK_Y;
    s->clock_period = 0x0C;
    s->clock_paused = 1;
    s->clock_on = 1;                    /* the clock's job (it runs after the placeholder) */
    sleep_frames(r, 2);
    s->cleanup = 1;                     /* (the placeholder ends: the board will take its place) */
    sleep_frames(r, 0x3C);
    s->drew = 1;                        /* (the sound) */
    s->clock_paused = 0;
    s->board_on = 1;                    /* the board's job, before the clock's */
    s->ai_first = 1;
    int skip_limits = 0;
    for (;;) {
        if (!skip_limits) {
            set_buyer_limits(s);
            set_allowed_moves(s);
        }
        skip_limits = 0;
        if (s->ai_first) {
            s->ai_first = 0;
            for (int p = 0; p < 4; p++) s->move[p] = STILL;
        } else {
            computer_moves(r);
        }
        s->board_ack = 0;
        wait_flat(r, WAIT_BOARD);
        raise_price_scale(s);
        find_best_bid_and_ask(s);
        s->lines_ack = 0;
        wait_flat(r, WAIT_LINES);
        s->drew = 1;                    /* (the traders' prices) */
        if (try_trade(r)) {
            trading(r);
            after_trade(r);
        }
        if (s->time_left & 0x80)
            break;
        if (s->store_empty && s->level && s->buyer >= 0 && s->y[s->buyer] == STORE_ASK_Y) {
            s->best_trader = s->buyer;
            set_allowed_moves_money(s);
            skip_limits = 1;
        }
    }
    if (s->units_traded && g < 2)
        s->store_price = U16(s->trade_price_sum / s->units_traded);
    reset_allowed(s);
    wait_flat(r, WAIT_ACK);
    s->drew = 1;                        /* "AUCTION IS OVER" */
    sleep_frames(r, 0x32);
    sleep_frames(r, 0x32);
    s->clock_on = 0;
    s->board_on = 0;
    cleanup(r);
}

int mule_goods_trade(AuctionState *st) {
    Run r;
    r.st = st;
    r.start_frames = st->frames;
    st->error = 0;
    st->unit_count = 0;
    if (setjmp(r.abort))
        return st->error;
    trade(&r);
    return 0;
}

/* ================================================================ the land auction
 * LandAuction (world/auction.py) as sim/fast_auction.py's FastLandAuction runs
 * it, for the colony's plot (no selling player: trade_seller is $FF, so no
 * private sale and no collusion; no humans). The auctioneer's frames are
 * flat here as in the goods auction; each frame the clock's job, then the
 * board's (_land_board). */

#define LAND_START_Y      0xA8
#define LAND_BID_LINE_Y   0x91
#define LAND_PRIVATE_Y    0x90
#define LAND_NO_BID_LINE  0x3E

static void land_board_step(AuctionState *s) {            /* FastLandAuction._board_step (LandAuction._land_board, 5:AF7E) */
    if (s->board_busy) {
        /* moving the bid line: two frames */
        s->lines_left--;
        if (s->lines_left)
            return;
        s->board_busy = 0;
        s->lines_ack = U8(s->lines_ack + 1);
    } else {
        if (s->message_done)
            return;                     /* the auctioneer prints this frame */
        if (s->lines_ack == 0) {
            s->board_busy = 1;
            s->lines_left = 2;
            return;
        }
    }
    int blink = 1;
    if (!s->board_ack) {
        if (s->board_frame & 0x80) {
            s->board_frame = U8(s->board_frame + 8);
            apply_moves(s);             /* (GoodsAuction._apply_moves; no selling player) */
            s->board_ack = 1;
        } else {
            blink = 0;
        }
    }
    if (blink && s->buyer >= 0 && s->trade_hold == 0 && s->signal_delay == 0)
        s->signal_delay = 0x0A;         /* (the leader's figure blinks) */
    if (s->buyer_wait == 0 && s->clock_wait == 0 && s->time_left == 0)
        s->buyer_wait++;
    s->board_frame = U8(s->board_frame - 1);
    if (s->signal_delay) s->signal_delay--;
    if (s->clock_wait) s->clock_wait--;
    int a_all = STILL;
    for (int p = 3; p >= 0; p--)
        if (s->in_market[p]) a_all &= s->move[p];
    int t = s->period;
    if ((a_all | 0x0C) == STILL && (s->trade_seller & 0x80))
        t >>= 2;                        /* nobody bidding pushes: 4x faster */
    s->clock_period = t;
    s->sound_count = U8(s->sound_count - 1);
}

static void land_set_spendable(Run *r) {                  /* LandAuction._set_spendable (5:A1A0) */
    AuctionState *s = r->st;
    for (int p = 3; p >= 0; p--) {
        int v = s->money[p] - s->reserve[p];
        if (v < 0) {
            if ((s->store_bid >> 8) == 0 && (s->money[p] >> 2) >= s->store_bid)
                v = s->store_bid;
            else
                v = 1;
        }
        if (s->values[p] < v)
            v = s->values[p];
        if (s->has_strategy[p] && s->strategy_move) {      /* (mods) its own limit */
            s->cb_arg = v;
            if (ask_strategy(r, p, ASK_LAND_LIMIT))
                v = s->cb_value;
        }
        s->spendable[p] = v;
    }
}

static void land_set_buyer_limits(AuctionState *s) {      /* LandAuction._set_buyer_limits */
    for (int p = 3; p >= 0; p--) {
        if (s->seller[p])
            continue;
        if (s->spendable[p] >= s->store_ask && s->price_line_top) {
            s->top_y[p] = s->price_line_top;
            s->out[p] = 0;
            continue;
        }
        int v = s->price_step != 1 ? (s->spendable[p] & 0xFFFC) : s->spendable[p];
        if (v < s->store_bid) {
            s->out[p] = 1;
            continue;
        }
        s->top_y[p] = price_to_y(s, v);
        s->out[p] = 0;
    }
}

static void find_highest_bid(AuctionState *s) {           /* LandAuction._find_highest_bid */
    mark_in_market(s);
    for (int p = 3; p >= 0; p--)
        if (!s->out[p] && s->in_market[p]) update_price(s, p);
    s->best_bid = 0;
    int ts = s->trade_seller;
    if (ts < 0x80)
        s->price[ts] = 0;
    int start = s->buyer >= 0 ? s->buyer : (BYTE(s) & 3);
    for (int i = 0; i < 4; i++) {
        int p = (start + i) & 3;
        if (s->out[p] || p == ts)
            continue;
        if (s->y[p] < LAND_BID_LINE_Y && s->price[p] > s->best_bid) {
            s->best_bid = s->price[p];
            s->buyer = p;
        }
    }
    if (s->best_bid < s->store_bid)
        s->buyer = -1;
    s->bid_line_old = s->bid_line;
    s->bid_line = s->buyer < 0 ? LAND_NO_BID_LINE : U8(s->y[s->buyer] - 0x53);
    s->lines_ack = 0;
}

static void leader_at_top(AuctionState *s) {              /* LandAuction._leader_at_top */
    int b = s->buyer;
    if (b < 0 || s->y[b] != STORE_ASK_Y || s->move[b] == UP)
        return;
    set_allowed_moves_money(s);
    int start = BYTE(s) & 3;
    for (int i = 0; i < 4; i++) {
        int p = (start + i) & 3;
        if (p == b || s->out[p] || s->y[p] >= 0x55)
            continue;
        if ((s->move[p] | s->allowed[p]) == UP) {
            s->buyer = p;
            return;
        }
    }
}

static int land_leader_move(AuctionState *s, int i, int rich) {   /* LandAuction._land_leader_move */
    int my_y = s->y[i];
    int nearest = -1, gap = 0xFF;
    for (int x = 3; x >= 0; x--) {
        if (x == i)
            continue;
        int d = U8(s->y[x] - my_y);
        if (d >= 5)
            continue;
        if (d < gap) { gap = d; nearest = x; }
        if ((s->move[x] | s->allowed[x]) == UP) {
            if (!rich || s->time_left >= 4 || (BYTE(s) & 0x80))
                return UP;
            s->held_out[i]++;
            return DOWN;
        }
    }
    if (nearest < 0)
        return my_y == LAND_PRIVATE_Y ? STILL : DOWN;
    /* (a human rival late in a rich auction: no humans here) */
    return gap < 3 ? UP : STILL;
}

static void land_computer_moves(Run *r) {                 /* LandAuction._land_computer_moves (5:A7F5) */
    AuctionState *s = r->st;
    int rich = s->best_bid >= 1000;
    for (int i = 3; i >= 0; i--) {
        if (strategy_move(r, i))
            continue;
        int m = UP;
        if (s->held_out[i]) m = DOWN;
        else if (i == s->buyer) m = land_leader_move(s, i, rich);
        s->move[i] = m | s->allowed[i];
    }
}

static void printing(Run *r) {                            /* LandAuction._printing: the board skips the frame */
    r->st->message_done = 1;
    next_frame(r);
    r->st->message_done = 0;
}

static int land_price_adjusted(int price, int step) {     /* world/auction.py land_price_adjusted (7:E15D) */
    int bottom = price - 27 * step;
    if (bottom < step)
        bottom = step;
    return U16(bottom + 12 * step);
}

static void land_auction(Run *r) {                        /* LandAuction._auctioneer (5:973F), no selling player */
    AuctionState *s = r->st;
    for (int p = 0; p < 4; p++) { s->ready[p] = 1; s->seller[p] = 0; }
    s->store_empty = 0;
    next_frame(r);
    s->store_side = 0;
    s->collusion_on = s->collusion_started = s->collusion_count = s->collusion_timer = 0;
    for (int p = 0; p < 4; p++) {
        s->out[p] = 0;
        s->collusion_wait[p] = 0;
        s->done_flag[p] = 0;
        s->units[p] = 0;
        s->in_market[p] = 0;
        s->broke[p] = s->held_out[p] = s->stubborn[p] = 0;
    }
    s->board_ack = 0xFF;
    s->trade_seller = 0xFF;
    s->best_trader = 0xFF;
    s->lines_ack = 0xFF;
    s->trade_hold = 0xFF;
    s->signal_delay = 0;
    s->time_left = 0x46;
    s->patience = 0xFA;
    s->move_limit = MOVE_LIMIT_Y;
    s->bottom_y = STORE_BID_Y;
    s->board_frame = 0;
    s->trade_kind = 0;
    s->units_traded = 0;
    for (int p = 3; p >= 0; p--)                          /* LandAuction._set_money_reserve */
        s->reserve[p] = U16(s->ai_random + 0x190);
    s->price_step = s->land_price_step;
    sleep_frames(r, 0x0A);
    /* 5:A179 */
    int price = s->land_price;
    if (!price) {
        price = s->land_price = s->land_default_price;
        s->colony_changed = 1;
    }
    s->start_price = price;
    s->store_bid = price;                                 /* the lowest bid */
    s->base_price = U16(price - 0x30);                    /* the scale's bottom (12 steps lower) */
    land_set_spendable(r);
    next_frame(r);                                        /* ("BIDS START AT") */
    next_frame(r);                                        /* (the store crates) */
    s->bid_line = LAND_NO_BID_LINE;
    s->bottom_y = LAND_START_Y;
    s->move_limit = LAND_START_Y + 1;
    for (int p = 0; p < 4; p++)
        s->floor_y[p] = s->y[p] = LAND_START_Y;
    s->phase = 1;                                         /* "bid" */
    s->buyer = -1;
    s->best_trader = 0xFF;
    s->trade_seller = 0xFF;
    s->calc_b = 0;
    s->side_balance = 0;
    s->clock_wait = 0;
    s->buyer_wait = 0;
    s->trade_hold = 0;
    s->price_line_top = STORE_ASK_Y;
    s->store_ask = y_to_price(s, STORE_ASK_Y);
    next_frame(r);
    s->clock_period = 0x0C;
    s->clock_paused = 1;
    s->clock_on = 1;                                      /* the clock's job */
    sleep_frames(r, 2);
    s->cleanup = 0;                                       /* (the placeholder and the figures: nothing here) */
    sleep_frames(r, 0x3C);
    s->clock_paused = 0;
    s->cleanup = 1;
    next_frame(r);
    s->board_on = 1;                                      /* the board's job, after the clock's */
    s->sound_count = 0x0A;
    s->ai_first = 1;
    int skip_limits = 0;
    for (;;) {
        if (!skip_limits) {
            land_set_buyer_limits(s);
            set_allowed_moves(s);
        }
        skip_limits = 0;
        if (s->ai_first) {
            s->ai_first = 0;
            for (int p = 0; p < 4; p++) s->move[p] = STILL;
        } else {
            land_computer_moves(r);
        }
        s->board_ack = 0;
        s->message_done = 0;                              /* _wait_board_land */
        wait_flat(r, WAIT_BOARD);
        /* _land_step (5:A6B4), no selling player */
        s->best_trader = 0xFF;
        printing(r);
        if (s->hold_count) {
            /* the leader at the top pushing Up raises the scale one step (_raise_scale) */
            s->base_price = U16(s->base_price + s->price_step);
            s->store_bid = U16(s->store_bid + s->price_step);
            s->store_ask = U16(s->store_ask + s->price_step);
            s->hold_count = 0;
            next_frame(r);
        }
        find_highest_bid(s);
        s->message_done = 0;                              /* _wait_lines_land */
        wait_flat(r, WAIT_LINES);
        if (s->calc_b == 0) {
            s->asker = s->buyer;
            s->calc_b = 1;
        } else {
            leader_at_top(s);
            if (s->buyer != s->asker) {
                s->asker = s->buyer;
                s->trade_hold = 0;
            }
        }
        printing(r);                                      /* (the traders' prices) */
        if (s->buyer >= 0) {
            s->message_done = 1;                          /* "HIGH BID IS $..." */
            next_frame(r);
            next_frame(r);
            s->message_done = 0;
        } else {
            printing(r);                                  /* "NO BIDS TENDERED" */
        }
        if (s->time_left & 0x80) {
            /* _clock_out (5:A543) */
            reset_allowed(s);
            s->message_done = 0;                          /* _wait_ack_land */
            wait_flat(r, WAIT_ACK);
            break;
        }
        if (s->buyer >= 0 && s->y[s->buyer] == STORE_ASK_Y) {
            s->best_trader = s->buyer;
            set_allowed_moves_money(s);
            skip_limits = 1;
        }
    }
    /* _sold (5:A585) */
    int w = s->buyer;
    s->buyer_wait = U8(s->buyer_wait + 1);
    s->message_done = 0;
    if (w >= 0)
        next_frame(r);
    sleep_frames(r, 0x3C);
    s->phase = 2;                                         /* "sold" */
    /* the colony's plot: the land price follows the sale */
    int raw = w >= 0 ? s->price[w] : U16((s->store_bid >> 1) + 0x34);
    s->land_price = land_price_adjusted(raw, s->land_price_step);
    if (w >= 0) {
        s->winner = w;
        s->sale_price = s->price[w];
        s->money[w] = U16(s->money[w] - s->sale_price);
    }
    s->colony_changed = 1;
    sleep_frames(r, 0x3C);
    s->clock_on = 0;
    s->board_on = 0;
    next_frame(r);                                        /* (the original switches back to the map's task) */
}

int mule_land_auction(AuctionState *st) {
    Run r;
    r.st = st;
    r.start_frames = st->frames;
    st->error = 0;
    st->land = 1;
    if (setjmp(r.abort))
        return st->error;
    land_auction(&r);
    return 0;
}
