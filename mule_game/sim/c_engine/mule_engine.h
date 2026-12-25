/* The C engine of the fast simulation (mule_game/sim/c_engine).
 *
 * This header is read twice: by the C compiler (tools/build_c_engine.ps1) and
 * by cffi (c_engine/__init__.py reads the part between CDEF-START and
 * CDEF-END as its cdef). Keep that part plain C declarations: no macros, no
 * includes, only int / long long / unsigned char fields.
 *
 * The field names are the Python attribute names of world/auction.py's
 * GoodsAuction (and sim/fast_auction.py's FastGoodsAuction: _lines_left is
 * lines_left here, me.timer is me_timer ...), so the wrapper copies them by
 * name.
 */
#ifndef MULE_ENGINE_H
#define MULE_ENGINE_H

/* CDEF-START */

/* The original's random generator (world/rng.py Random): the table of 55
 * bytes, the two positions, the count of bytes drawn. */
typedef struct MuleRng {
    unsigned char table[55];
    int first;
    int second;
    long long draws;
} MuleRng;

/* A goods trader the C code moves itself (c_engine/traders.py fills it in;
 * traders.c): kind 0 Python (the callback), 1 the genome strategy's
 * (ai_personalities: GenomeStrategy, SpoilerStrategy, HelperStrategy), 2 the
 * cunning computer's (smart_ai GoodsTrader), 3 none (goods_move returns
 * None: the original computer decides). The plan (Plan: sell, units,
 * store_units, reservation, mode 0 trade 1 corner 2 squeeze 3 speculate),
 * the constants and genes the moves read, and what the trader keeps between
 * moves (start_ask, last_base, last_rise: in and out). */
typedef struct TraderState {
    int kind;
    int sell;
    int units;
    int store_units;
    int reservation;
    int mode;
    int has_squeeze;        /* (cunning) a ShortageSqueeze */
    int ruthless;           /* (cunning) level "ruthless" */
    int helper_share;       /* (genome) HelperStrategy._sell: share_surplus on */
    int push_patience;      /* PUSH_PATIENCE */
    int start_ask;
    int last_base;
    long long last_rise;
    double full_clock;      /* FULL_CLOCK */
    double sell_patience;   /* (genome) the genes */
    double buy_patience;
    double squeeze_premium; /* genome: the gene; cunning: SQUEEZE_PREMIUM[level] */
    /* land auctions (kinds 4 genome, 5 cunning: filled after the seat's
     * land_auction_limit): the genuine limit, the bluff (genome: the
     * land_bluff gene; cunning: 1 when it bluffs), the rivals' limits known
     * so far (genome _rival_limit, cunning bluff_limit; one not known: ask
     * Python), SAFE_TICKS */
    int land_limit;
    double land_bluff;
    int rival_known[4];
    int rival_limit[4];
    int safe_ticks;
    int land_private_y;
    int land_bid_line_y;
    /* (goods) the urgency of the last move (the genome's state[6],
     * GoodsTrader.urgent: 1 HURRY 2 LIMIT; out) */
    int urgent;
    /* the walk (mods/smart_ai/motion.py Walker; has_walker 0: none): its
     * Temperament, its key (seed, seat, round, good), what it keeps (in and
     * out), URGENT_TICKS */
    int has_walker;
    int w_reaction;
    double w_pace;
    double w_pause_chance;
    int w_pause_steps;
    int w_commit;
    double w_lean;
    long long w_key[4];
    int w_steps;
    int w_last;
    int w_turn_wanted;
    int w_pause;
    int w_held;
    double w_walked;
    int urgent_ticks;
    /* the bids watched (goods_auction.BidWatch; has_watch 0: none): the
     * best bids seen, bids[0 .. bids_n) (a ring past bids_cap), BID_WAIT_RISE
     * / _WINDOW / _MARGIN */
    int has_watch;
    int bw_rise;
    int bw_window;
    int bw_margin;
    int *bids;
    int bids_n;
    int bids_cap;
} TraderState;

struct AuctionState;
/* A computer with a strategy of its own (mods), asked by the C loop (Python):
 * kind 0 goods_move(auction, p), 1 land_auction_move(auction, p),
 * 2 land_auction_limit(auction, p, st->cb_arg). Returns 1 with the answer in
 * st->cb_value, 0 for None (the original computer decides / no limit), -2
 * when Python raised. */
typedef int (*mule_strategy_fn)(struct AuctionState *st, int p, int kind);

/* One auction: a goods auction's trading (GoodsAuction._trade /
 * FastGoodsAuction._trade_flat) or a whole land auction (LandAuction).
 * Everything an outcome depends on; the Python wrapper fills it from the
 * auction object and copies it back afterwards. */
typedef struct AuctionState {
    /* ---- fixed for the auction (inputs) */
    int good;               /* 0 food, 1 energy, 2 smithore, 3 crystite */
    int level;              /* 0 Beginner, 1 Standard, 2 Tournament */
    int round;
    int last_round;
    int ai_random;          /* colony.ai_random */
    int period;             /* auction_time(colony): frames per clock tick */
    int has_strategy[4];    /* the seat's computer has a strategy (callback): bit 1;
                             * bit 2 its human_critical_level (GoodsAuction._out_at_critical_level),
                             * bit 4 its human_broke_rule (GoodsAuction.broke_as_human) */
    int seller[4];
    int need[4];
    int short_amount[4];
    int short_count[4];
    int reserve[4];
    int turn_order[4];
    mule_strategy_fn strategy_move;
    int cb_arg;             /* the callback's argument (land_auction_limit: the spendable) */
    int cb_value;           /* the callback's answer */
    TraderState trader[4];  /* (goods) the traders moved in C, by slot */
    int trader_slot[4];     /* each seat's slot (seats sharing a strategy object share one) */
    /* land auctions */
    int values[4];          /* what the plot is worth to each computer (land_auction_values) */
    int land_default_price; /* LAND_DEFAULT_PRICE */
    int land_price_step;    /* PRICE_STEP_TABLE[5] */

    /* ---- the colony (in and out) */
    int money[4];           /* players' money */
    int goods[4];           /* players' units of this good */
    int stock;              /* the store's units of this good */
    int store_price;        /* the store's price of this good (set at the end) */
    int land_price;         /* colony.store.land_price (land auctions) */
    MuleRng rng;

    /* ---- the auction (in and out: GoodsAuction's attributes) */
    int y[4];
    int out[4];
    int top_y[4];
    int floor_y[4];
    int in_market[4];
    int price[4];
    int move[4];
    int allowed[4];
    int units[4];
    int wants[4];
    int chance[4];
    int stubborn[4];
    int broke[4];
    int held_out[4];
    int spendable[4];
    int collusion_wait[4];
    int done_flag[4];
    int ready[4];

    int store_empty;
    int store_side;
    int best_bid;
    int best_ask;
    int buyer;
    int asker;
    int trade_kind;
    int market_kind;
    int patience;
    int total_short;
    int store_stock_ai;
    int scarce;
    int price_line_top;
    int bottom_y;
    int move_limit;
    int hold_count;
    int side_balance;
    int best_trader;
    int marker_shown;
    int collusion_on;
    int collusion_started;
    int collusion_count;
    int collusion_timer;
    int trade_seller;
    int time_left;
    int clock_period;
    int clock_wait;
    int clock_paused;
    int board_frame;
    int board_ack;
    int lines_ack;
    int board_busy;
    int signal_delay;
    int trade_hold;
    int seller_wait;
    int buyer_wait;
    int trade_speed;
    int trade_tick;
    int second_ticks;
    int units_traded;
    int trade_price_sum;
    int units_this_trade;
    int trade_level;
    int bid_line;
    int ask_line;
    int cleanup;
    int ai_first;
    int price_step;
    int base_price;
    int store_bid;
    int store_ask;
    /* (land auctions) */
    int message_done;
    int calc_b;
    int bid_line_old;
    int sound_count;
    int winner;
    int sale_price;
    int start_price;
    int phase;              /* land: 0 setup, 1 bid, 2 sold */
    int trade_log[8];
    int trade_log_len;
    long long frames;

    /* ---- the fast path's own (FastGoodsAuction: _lines_left, _clock_inner, the auctioneer's job) */
    int lines_left;
    int clock_inner;
    int me_timer;
    int me_sleeping;
    int drew;
    int wait_kind;
    int board_on;           /* the board's job runs */
    int clock_on;           /* the clock's job runs (goods: after the board; land: before it) */
    int land;               /* a land auction (its board, the clock first) */

    /* ---- out: every unit traded (for the trace callback: rec's trades) */
    int unit_count;
    int unit_log[8192];     /* buyer, seller, price, trade_kind per unit (2048 units) */
    int error;              /* 0 ok; 1 a strategy raised; 2 frame limit; 3 unit log full */
    int colony_changed;     /* money, goods or the store's stock changed since the wrapper last
                               copied them to Python (it clears this) */
} AuctionState;

/* The trading of one goods auction, from GoodsAuction._trade's start to the
 * end of its cleanup (not _finish). Returns st->error. */
int mule_goods_trade(AuctionState *st);

/* A whole land auction of the colony's plot (LandAuction._auctioneer, no
 * selling player), up to the frame the plot changes owner (the wrapper sets
 * plot.owner and done). Returns st->error. */
int mule_land_auction(AuctionState *st);

/* (tests) a goods trader's move in C as in an auction's board cycle:
 * 1 and *move, 0 None, -1 not a C trader. */
int mule_trader_move(AuctionState *st, int p, int *move);
int mule_land_trader_move(AuctionState *st, int p, int *move);

/* The cunning computer's development planner (mods/smart_ai/planner.py Farm;
 * planner.c), filled in by c_engine/kernels.py: n plots; goods 0-3, -1 none;
 * a plot's options are opts[opt_start[i] .. opt_start[i + 1]), its
 * neighbours on the farm nbs[nb_start[i] .. nb_start[i + 1]); its output of
 * good g with learning l and neighbour bonus b is
 * out[out_start[i * 4 + g] + l * 2 + b]; the cost of its choice g is
 * cost[i * 5 + g] (none: + 4); the store's price curves (PriceCurve) by
 * units made, the last entry standing for every larger amount. */
typedef struct FarmIn {
    int n;
    int *outfit;
    int *opt_start;
    int *opts;
    int *nb_start;
    int *nbs;
    int *out_start;
    double *out;
    double *cost;
    int *curve_food;
    int curve_food_len;
    int *curve_energy;
    int curve_energy_len;
    double price_smithore;
    double price_crystite;
    double food_need;       /* food_need + FOOD_SAFETY */
    double food_held;
    double energy_held;
    double energy_safety;   /* ENERGY_SAFETY */
    double buy_spread;      /* BUY_SPREAD */
    double food_premium;    /* valuation.SHORT_FOOD_PREMIUM */
    double energy_premium;  /* valuation.SHORT_ENERGY_PREMIUM */
    double surplus_cap;     /* valuation.SURPLUS_FORECAST_CAP */
    double left;            /* rounds left */
    int iterations;         /* ITERATIONS */
    double margin;          /* (climb: an improvement is more than this) */
} FarmIn;

/* Farm.value of an assignment; Farm.plan into plan[n] (returns 0, 1 if the
 * farm is too big for the C code). */
double mule_farm_value(const FarmIn *f, const int *assign);
int mule_farm_plan(const FarmIn *f, int *plan);

/* The genome personalities' valuations (mods/ai_personalities/strategies/
 * valuation.py; genome.c), filled in by c_engine/kernels.py: the colony's
 * plots (owner -1 none, outfit -1 none, flags 1 town 2 river, base: the
 * output a M.U.L.E. of food / energy / smithore makes, cbase: crystite as
 * the genes read it), neighbours nbs[nb_start[i] .. nb_start[i + 1]),
 * mules[good * np + player] (Holdings.mules), the prices, the genes, the
 * player's Needs. owner_override_plot (-1 none): that plot counted as owned
 * by owner_override (plot_worth's plot.owner = player). */
typedef struct GenomeCtx {
    int np;
    int level;
    int *owner;
    int *outfit;
    int *flags;
    int *base;
    double *cbase;
    int *nb_start;
    int *nbs;
    int *mules;
    double max_output;
    int price[4];               /* expected_price */
    int learning;               /* production.plot_output is not None */
    int rounds_left;
    int mule_cost;              /* max(0, mule_price - mule_value) */
    int land_value;
    double supply[2];           /* _supply_demand: food, energy */
    int demand[2];
    int store_price[2];
    int price_floor[2];
    int price_cap;
    double neighbour_weight;
    double learning_weight;
    double pref[4];
    double short_food_premium;
    double short_energy_premium;
    double surplus_keep;
    double surplus_keep_energy; /* surplus_keep + 0.15 */
    double surplus_cap;
    double horizon;
    double cluster_bonus;
    double room_bonus;
    double food_need;           /* Needs */
    double food_made;
    double food_held;
    double users;
    double energy_safety;
    double energy_made;
    double energy_held;
    int owner_override_plot;
    int owner_override;
    int smart;                  /* the cunning computer's valuation (smart_ai) */
    double crystite_worth;      /* (smart) crystite_unit_worth */
} GenomeCtx;

double mule_genome_expected_units(const GenomeCtx *c, int plot, int good, int p);
double mule_genome_mule_value(const GenomeCtx *c, int plot, int good, int p, int replacing);
double mule_genome_best_use(const GenomeCtx *c, int plot, int p, int *best_good);
double mule_genome_plot_worth(GenomeCtx *c, int p, int plot);

/* The original computer players' valuations (mule_game/sim/fast_ai.py, the
 * fast copy of world/ai.py; ai.c), filled in by c_engine/kernels.py: the
 * plots (owner / outfit -1 none, flags 1 town 2 river, base: food / energy
 * / smithore yield, crystite, crystite_survey; neighbours nbs[nb_start[i]
 * .. nb_start[i + 1]), dist: to town), the players, the store, the
 * colony's numbers and the constants. The forecast changes what the Python
 * one changes (production, the crystite revealed, prices, floors,
 * goods_need, the generator): kernels.py copies it back. */
typedef struct AiWorld {
    int n;
    int np;
    int round;
    int level;
    int last_round;
    int food_need;
    int short_food;             /* Good.FOOD in colony.shortage_marks */
    int short_energy;
    int *owner;
    int *outfit;
    int *flags;
    int *base;
    int *crystite;
    int *survey;
    int *revealed;              /* (out) 1: a crystite M.U.L.E.'s plot (survey known) */
    int *production;            /* (out) */
    int *nb_start;
    int *nbs;
    int *dist;
    int money[8];
    int goods_food[8];
    int goods_energy[8];
    int goods_need[8];          /* (in and out) */
    int price[4];               /* (in and out) */
    int floor[4];               /* (in and out) */
    int stock[4];
    int store_mules;
    int outfit_price[4];
    int mule_price;
    int max_output;
    int price_cap;
    int byte_cap;
    int simulation_floor;
    int food_floor;
    int energy_floor;
    int smithore_floor;
    int smithore_ratio_floor;
    int ratio_low;
    int ratio_high;
    int crystite_base;
    int crystite_range;
    int ai_price_limit;
    int min_gain;
    int favourite_points;
    MuleRng rng;                /* (in and out) */
    int values[4];              /* (out) the forecast's values */
} AiWorld;

void mule_ai_forecast(AiWorld *w, int rounds, int *mules, int *produced, int *total);
int mule_ai_best_mule_move(AiWorld *w, int p, const int *skip, int nskip, int *good);
void mule_ai_score_land(AiWorld *w, int *scores);
int mule_ai_produce(AiWorld *w, int *switched);
int mule_spread_crystite(int n, int columns, int rows, int *survey, int *guess);

/* The generator alone (for the tests: the same sequence as world/rng.py). */
int mule_rng_next_byte(MuleRng *rng);
int mule_rng_below(MuleRng *rng, int n);
int mule_engine_version(void);
long long mule_engine_layout(int which);

/* CDEF-END */

#define TRADER_PYTHON  0
#define TRADER_GENOME  1
#define TRADER_CUNNING 2
#define TRADER_NONE    3
#define TRADER_GENOME_LAND  4
#define TRADER_CUNNING_LAND 5
#define MODE_TRADE     0
#define MODE_CORNER    1
#define MODE_SQUEEZE   2
#define MODE_SPECULATE 3

#endif
