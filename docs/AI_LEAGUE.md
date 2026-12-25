# The computer players' league

> **In the game now (2026-12):** the Opponents mod offers only the Neural
> Champion, the Adaptive Champion, the Spoiler and the Helper. Every other
> personality below stays in `mods/ai_personalities/personalities/` marked
> `"training_only": true` - the tools still play it as `p:<id>` (the fast
> sim, the league, the neural training's opponent pools), the game never
> offers it.

How the computer strategies are compared, how the personalities of the
`ai_personalities` mod were found, and what the games say about why the
strong ones win.

## Fast games (`mule_game/sim`)

    from mule_game.sim import play_game
    r = play_game(1000, "tournament", ["cunning", "p:champion", "original", my_strategy],
                  species=["flapper", None, None, None], mods=[], settings={})
    r.scores, r.ranks, r.winner, r.money, r.land, r.goods, r.record, r.seconds

One whole computer-only game, exactly the game the core plays (same seed ->
same land, trades, prices, M.U.L.E.s, pub, events, scores), with fast
auctions. Entrants per seat: `None`/`"original"`, `"cunning"`
(`"cunning:ruthless"`), `"p:<personality>"`, `"g:<genome file>"`,
`{"genes": {...}, "label": ...}`, a `modding.ComputerStrategy` object, or
a callable `fn(colony, player) -> ComputerStrategy | None`. Strategies are
asked through the same hooks at the same moments as in the real game
(`land_grant_plot`, `mule_move`, `land_auction_limit`/`_move`,
`plan_goods`, `goods_move`, `species`). `species`: one per seat (a
`Species` or its name; None = Mechtron), and a strategy's own `species()`
still wins. `fast=False` plays the same game with the core's auction
classes (the reference). `r.record` is the league's per-game record (see
below) plus `species`. Lower level: `new_colony`, `play_colony(colony,
fast, rec, observer)`, `run_goods_auction`, `run_land_auction`.

The development turns are the core's own `ai.development_turn` either way:
the turn time from the food (a shortage shortens it), walking and
installing charged to the turn clock, the pub with the time left.

`tools/check_fastsim.py` plays games both ways and compares the colony
after every step (see [How fast, and is it the same game?](#how-fast-and-is-it-the-same-game)).

## The tools

* `tools/ai_league.py` - plays many fast headless games between any mix of
  computer strategies and rates them.
* `tools/evolve_ai.py` - evolves genomes of the genome strategy
  (`mods/ai_personalities/strategies/`) by league play and keeps the best of
  each style of play.
* `tools/ai_duel.py` (one cunning computer against three original ones) and
  `tools/balance.py`.
* `tools/check_fastsim.py` - plays games with the fast auctions and with the
  core's and compares them step by step (see below).

All of them play through `mule_game/sim` with its fast auctions, run by the
C engine when it is built (`--engine python` for the Python fast path; see
[C engine](#c-engine)); `--slow` uses the core's auction classes (the same
games, frame by frame). All of
them run at low priority; the league and the search use at most two worker
processes.

### How fast, and is it the same game?

    python tools/check_fastsim.py --games 300 --workers 2
    python tools/check_fastsim.py --entrants original --games 30

Each game is played twice on the same seed (difficulty game number mod 3,
a table drawn from `original`, `cunning`, `cunning:ruthless` and seven
personalities), and the colony is compared after every step: the land
grant, each land auction, each development turn (time left, every
M.U.L.E. installed / re-outfitted and where, assays, buildings, pub
winnings or time up), production and the round event, each goods auction
(units traded, price sum), the round's scores - every player's money, goods
and species, every plot (owner, M.U.L.E., production, crystite known), the
store, the land price, the food need, the turn order and the random
generator's whole state and draw count. **300 games, 35,904 steps: all
identical** (and the frame-exact checks of the core are unchanged:
mule-python `check_world` 143/143, `compare_auction` 21/21).

Speed (CPU time per whole game, one process at idle priority, the three
ways interleaved game by game; the machine was shared, so the absolute
numbers vary by 2-3x between runs, the ratios less). "previous" is the fast
path before the trading ran its own frames:

| | core auctions | previous fast | fast | |
|---|---|---|---|---|
| goods auctions alone, original players: Beginner | | 122 ms | 62 ms | 2.0x |
| ... Standard | | 240 ms | 130 ms | 1.8x |
| ... Tournament | 1,460 ms | 230-255 ms | 150-170 ms | 1.5x |
| land auctions alone (Tournament) | 125 ms | 40-50 ms | 40-50 ms | - |
| whole game, 4 original players: Beginner | 865 ms | 336 ms | 266 ms | 3.3x core, 1.3x previous |
| ... Standard | 2,766 ms | 1,219 ms | 943 ms | 2.9x core, 1.3x previous |
| ... Tournament | 4,263 ms | 1,503 ms | 1,273 ms | 3.3x core, 1.2x previous |
| whole game, mixed tables with strategies (Tournament) | 2,090 ms | 1,285 ms | 1,199 ms | 1.7x core |

(On a quiet machine a Tournament game with original players is about
450-500 ms: goods auctions ~150, development turns ~90-100, land auctions
~40, land grant ~30, the rest ~20.)

What is left: in the goods auction the waiting frames are now cheap (one
loop on local variables, the counting-only stretches and the clock's
ticks at once); the time is the auctioneer's rules code on the ~11,000
frames a game where it acts - a board cycle every 8 frames during the
trading (the computers' moves, the best bid and ask, the price lines,
moving the traders) and every unit traded. Going much further means doing
whole board cycles at once (the computers' moves are random draws every
cycle, so only stretches where nobody can move qualify) or another
interpreter (PyPy would very likely give several times on this kind of
code; not tried, it is not installed). Outside the auctions: the
development turns' forecasts (`ai.forecast_values` / `production.produce`,
~20%) and the land grant's `score_land` (~6%). With strategies most of the
time is the strategies' own valuations (smart_ai:
`land_auction.bluff_limit`/`rival_limit` worked out again on every
land-auction move, `planner.units`/`valuation.expected_units` in the
development turns; ai_personalities: `valuation.unit_values` /
`surplus_unit_price` on every goods-auction move) - caching those per
auction is where the next big speed-up for mixed tables is.

**Second round (December):** outside the auctions the original
computers' valuations are `sim/fast_ai.py` (the forecast's simulated
production worked out once - it is the same every simulated round - and
the price updates, plot values and the land grant's scores on plain lists),
installed in place of `ai.forecast_values` / `best_mule_move` /
`score_land` / `land_auction_values` for the time of a fast game; the
development turn's waiting frames are counted at once
(`sim.game.development_turn`, `clock_frames`); the goods auction's board
cycle steps (`_find_best_bid_and_ask`, `_apply_moves`, `_set_buyer_limits`,
`_set_allowed_moves`, the sellers' moves, `_update_price`, the timer) are
written on locals; and the auctions' acting frames run the board and the
clock as plain methods. Interleaved before/after on a busy machine (two
other simulations running; same seeds, process time):

| | core auctions | before | after | |
|---|---|---|---|---|
| Beginner, 4 original players | | 355 ms | 242 ms | 1.47x |
| Standard | | 848 ms | 594 ms | 1.43x |
| Tournament | 3,410 ms | 850-884 ms | 611-622 ms | 1.4x (5.5x core) |

(Tournament on a quiet machine: about 400 ms before, under 300 ms after.)
Development turns went from ~25% of a game to ~8%, the land grant from ~8%
to ~3%; what is left is the goods auctions (~55%) and the land auctions
(~20%), i.e. the auctioneer's rules code frame by frame. Mixed tables are
dominated by the strategies' own valuations (unchanged).

**PyPy** (3.11, v7.3.23, unzipped next to the repository; the simulation
needs only the standard library): the same games, but no faster here -
after its JIT has warmed up (a few hundred games; the first takes ~4 s)
a Tournament game takes about what CPython takes (~460-550 ms vs ~500-560
ms on the same busy machine; tuning `--jit trace_limit/threshold` did not
help). The code is generator jobs, many small methods and objects per
frame, which PyPy does not speed up much. `tools/run_pypy.ps1 <tool>.py
...` runs any of the tools with it (`$env:MULE_PYPY` or `..\pypy\pypy3.11-*`).
numba would install from pip wheels (numba 0.68 / llvmlite 0.50 for
Python 3.13) but needs the auction rewritten as array code; not done.

### C engine

    powershell -ExecutionPolicy Bypass -File tools\build_c_engine.ps1     (once, and after changing the C code)
    python tools/check_fastsim.py --engine c --games 300

The auctions' frame-by-frame rules code - each goods auction's trading and
each land auction of a colony plot - can run in C (`mule_game/sim/c_engine`,
built with GCC into a DLL that is not committed). It is the same game: the
C code is the Python fast path's methods statement by statement, the random
generator's state goes in and comes back so both draw one sequence, and the
mods' strategies are still asked in Python on exactly the same frames (the C
loop calls back; the strategy sees the auction as it would in Python).
Everything else (land grant, development turns, production, the status and
declaring steps, the strategies' plans) is the Python code as it is.
`play_game(..., engine="c")`; the tools (`ai_league.py`, `evolve_ai.py`,
`ai_duel.py`) use it by default (`--engine python` for the Python fast
path); without the library they say so once and play the Python way.

**Same game:** `check_fastsim.py --engine c` plays each game three ways
(the core's auctions, the Python fast path, the C engine) and compares the
colony after every step: 300 games of all three difficulties with tables
drawn from `original`, `cunning`, `cunning:ruthless` and seven
personalities (35,928 steps) - 299 identical; the one difference (game 17,
step 0, a personality's species choice, between the core and the *Python*
fast path, before any auction) came from the personality files being edited
while the run read them; run again the game is identical all three ways.
60 more games with four original players (7,164 steps): all identical.

**Speed** (December, a busy machine; the three ways interleaved game by
game; CPU ms per whole game):

| | core auctions | Python fast | C engine | C vs fast |
|---|---|---|---|---|
| 4 original players: Beginner | 1,342 | 334 | 200 | 1.7x |
| ... Standard | 2,825 | 662 | 302 | 2.2x |
| ... Tournament | 3,444 | 735 | 323 | 2.3x (10.6x core) |
| mixed tables (strategies): Beginner | 2,802 | 1,168 | 1,136 | 1.0x |
| ... Standard | 4,906 | 2,271 | 2,131 | 1.1x |
| ... Tournament | 4,964 | 2,278 | 2,139 | 1.1x |

The auctions alone (wall time per game, 8 games each, four original
players; "in C" is the time inside the C functions):

| | Python fast: goods / land | C engine: goods / land | in C |
|---|---|---|---|
| Beginner | 149 / - ms | 16 / - ms | 2 ms |
| Standard | 315 / 96 ms | 40 / 5 ms | 5 ms |
| Tournament | 346 / 107 ms | 40 / 5 ms | 7 ms |

The auctions' frame loops are ~70x faster in C (450 ms of Python to under
7 ms); a goods auction's time is now mostly its status and declaring steps
and the plans, which stay Python. With strategies at the table the C loop
calls a strategy's `goods_move` every board cycle (~15,000 times a game),
and their own valuations (smart_ai's planner, the personalities' unit
values) are most of the game: there the C engine gains 5-10%, until those
get faster. Of a Tournament game with original players what is left is the
development turns, the land grant and the Python half of the goods
auctions.

The game itself (windowed, with humans) does not use the C engine: its
auctions are drawn and read the pads every frame and cost microseconds a
frame in Python, and the "fast computer turns" mod's skip-ahead runs the
computers' development turns (map and town scenes), which have no auction
in them - there is nothing for the C engine to do there.

**The strategies in C** (December, second step). With the C engine the
mods' strategies it knows no longer call back into Python on every move:
`c_engine/traders.c` is the genome trader (`GenomeStrategy.goods_move` /
`_sell` / `_buy`, also for the spoiler, and the helper's `_sell`) and the
cunning computer's `GoodsTrader` (with the squeeze and the ruthless
collusion), filled once an auction with the strategy's `Plan`, genes and
constants (`traders.py`), and their land-auction moves
(`GenomeStrategy.land_auction_move`, `LandBluff.move`) once their
`land_auction_limit` has run in Python. The cunning computer's development
planner (`planner.Farm.plan`: the hill climb over the whole farm) runs in C
too (`planner.c`, `kernels.py`; the plot outputs and the price curves come in
as tables the Python functions fill) - in exact and in approximate games
played with the C engine. The plans, the limits, the valuations behind them
and any other strategy stay Python; a strategy that overrides a mirrored
method, or a mirrored function whose source changed since it was mirrored
(`c_engine/mirrors.py` keeps their fingerprints), is left to Python with a
notice, so an edit to the Python reference never plays a different game in
C. `c_engine.strategies_in_c(False)` turns all of it off.

*Same game:* `check_fastsim.py --py-strategies` plays each game with the C
engine twice, the strategies in Python and in C, and compares every step:
300 games (all three difficulties, tables drawn from the original, cunning,
cunning:ruthless and all 19 personalities incl. spoiler and helper; 35,796
steps): all identical. `ai_duel.py --games 50 --difficulty tournament`
prints the same, byte for byte, with `--engine python` and `--engine c`
(90 s and 27 s).

*Speed* (CPU ms per game, a busy machine, the ways interleaved game by game,
10 games each, mixed tables of the same pool):

| | strategies in Python | goods and land moves in C | + planner in C | |
|---|---|---|---|---|
| exact, C engine: Beginner | 1,166 | 456 | 453 | 2.6x |
| ... Standard | 2,130 | 892 | 830 | 2.6x |
| ... Tournament | 1,836 | 988 | 848 | 2.2x |
| approximate, Tournament | 1,106 | (no moves) | 862 | 1.3x |
| 4 original players, Tournament | 188 | 144 | 162 | (unchanged: no strategies) |

Third step: the valuations behind the development turns, the land grant
and the land limits run in C too - the genome personalities'
`mule_value_per_round` / `plot_worth` and the cunning computer's (`genome.c`;
150 more mixed games identical with `--py-strategies`). The tools' low
priority now takes on 64-bit Windows (`mule_game/sim/priority.py`; before,
the call failed silently and the tools ran at normal priority).

Fourth step: the goods moves again in C with the new auction movement
(`motion.py` Walker, `BidWatch`, `seller_step` / `buyer_step`), 150 mixed
games identical with `--py-strategies`. Tournament, one worker, ms a game
(strategies in Python -> all in C, a busy machine):

| table | exact | approx |
|---|---|---|
| spoiler + 3 original | 160 -> 94 | 145 -> 117 |
| helper + 3 original | 355 -> 178 | 283 -> 201 |
| champion + 3 original | 410 -> 164 | 268 -> 172 |
| 4 original | 94 -> 94 | |
| cunning, champion, shark, helper | 1139 -> 316 | |

Then the game's own round (the "round loop" steps): the original
computers' development turns and land grant (`ai.c`: the forecast,
`best_mule_move`, `score_land`), the production with its draws and the
crystite spread (`ai.c`), and a cheaper Python side of the goods auctions
(the state copied to and from C through the struct's memory, the plots
counted once an auction). A game of four original players went from ~95 ms
to ~40-50 ms (a quiet machine); the spoiler table ~35-40 ms.

What is left: the auctions' Python set-up (the auction objects, status
and declare), the land grant's and land auctions' Python, the scoring, the
`land_auction_limit` calls, `crystite.best_assay` and the plans
(`plan_goods`).

The games keep every auction object alive until the game ends: the
strategies keep their per-auction state by `id(auction)`, and a new
auction getting a finished one's id (Python reuses addresses) made games
depend on memory layout (a stale land-auction bluff or rival limit carried
into the next auction). Keyed by a per-auction token instead, the
strategies would not need that.

### Hybrid simulation (`mule_game/sim/approx`)

    r = play_game(1000, "tournament", entrants, mode="approx")     # r.record["sim"] == "approx"
    python tools/evolve_ai.py --sim hybrid --rebase-every 5 --rebase-top 6 ...
    python tools/ai_league.py run --sim hybrid --rebase-every 5 ...
    python tools/check_approx.py games --tables 40 --difficulty tournament

Most training games can be played **approximately** and every so often the
candidates that matter are **rebased** on exact games. `mode="approx"` (or
`MULE_SIM=approx` in the environment, which `play_game` follows when no mode
is given) plays the same round as the exact game - land grant, development
turns, production, events, M.U.L.E. building, scores: the core's code and
the strategies' own decisions - but the auctions are approximate:

* **Goods auctions** (`approx/goods.py`): the status screen (usage,
  spoilage, production, the need), the declaring (sellers and buyers, the
  original computers' reserves and plans, every strategy's own
  `plan_goods`) and the trading's set-up are the core's code. The trading
  is a coarse board: positions on the price ladder, run 4 board cycles a
  step; the original computers step by their own rules (chance/patience,
  stubbornness, the minerals straight to the store's lines); a strategy
  walks towards the target price of the `Plan` its `plan_goods` made, as
  its `goods_move` does (the seller's price coming down as clock^sell
  patience, the buyer's going up, the store-dry rush, the shortage
  squeeze), read from its genes (smart_ai: its level) - its `goods_move`
  itself is not called; units change hands where the best bid meets the
  best ask or a store line, at the seller's price, until wants, money,
  the seller's need or the store's stock end it (the clock stands still
  meanwhile); the store out of stock and a buyer pushing at the top raise
  the scale; the clock runs 4x faster while nobody moves, and where the
  board's cycles fall in the clock's ticks is random (the last tick decides
  many squeezes).
* **Land auctions** (`approx/land.py`): the set-up and every bidder's limit
  are exact (the original computers' `spendable`, the strategies'
  `land_auction_limit` with their genuine limit and their bluff); the
  bidding is an English auction against the clock: the highest limit wins
  one $4 step above the best other bid (a bluffer's push above its own
  limit counts `land_bluff_effect` = 0.25 of the way - fitted), and the bid
  cannot climb more than `land_cycles` steps (131 Tournament, 165 Standard -
  fitted) above the lowest bid in the time, when one of the bidders still
  in gets it.
* The numbers fitted to exact games are in `approx/model.json`
  (`tools/check_approx.py fit` re-fits them on paired games).
* Random numbers: the approximate auctions draw from their own generator
  (one per game, seeded from the game's), never from the game's, so an
  approximate game is not the exact game of its seed and cannot be replayed
  against it; it is its own game, the same every time for the same seed
  and entrants (the game's own generator then runs on differently, too).

**How close** (`tools/check_approx.py`). *Auction by auction*
(`check_approx.py auctions`: exact games, the colony copied before each
auction and the approximate auction run on the copy, 24 games of every
difficulty with mixed tables of the original, smart_ai and personalities
incl. spoiler/helper, ~960 goods and ~140 land auctions): units traded and
mean prices within a few % for every good; the mean absolute error of a
player's money change per auction is ~25-35% of what it moves for food and
energy (much of it the exact game's own randomness: the original's random
steps, the personalities' jitter, whether a board cycle falls in the last
tick), ~0-5% for smithore and crystite; the mean change by kind of player
(original, smart, genome, spoiler, helper) agrees within a few dollars in
most cells (the furthest: smart_ai selling energy into an empty store,
which the approximation lets it do a little more often - energy p2p units
+15%, price +10%); land: the same winner in 86%, the same share sold, mean
price $745 / $759, mean absolute price error $21 (~3%). *Whole games* (`check_approx.py games`, 40 Tournament
tables x 4 rotations each way, 9 entrants: cunning:ruthless, cunning,
champion, baron, original, helper, shark, trader, spoiler):

| entrant | win % exact / approx | mean rank | mean margin |
|---|---|---|---|
| cunning:ruthless | 55.8 / 40.4 | 1.75 / 2.06 | +4650 / +3119 |
| cunning | 47.3 / 48.2 | 1.86 / 1.90 | +4034 / +4384 |
| p:champion | 29.8 / 27.4 | 2.25 / 2.17 | +789 / +836 |
| p:baron | 23.5 / 29.4 | 2.34 / 2.24 | +697 / +1338 |
| original | 17.2 / 23.4 | 2.38 / 2.61 | +223 / -587 |
| p:helper | 14.5 / 15.8 | 2.80 / 2.71 | -1245 / -1033 |
| p:shark | 11.5 / 17.3 | 2.94 / 2.50 | -2153 / -704 |
| p:trader | 11.8 / 7.4 | 2.88 / 2.91 | -2455 / -2483 |
| p:spoiler | 1.6 / 1.6 | 3.73 / 3.83 | -7001 / -7702 |

Rank correlation of the entrants (Spearman) **+0.95 by margin, +0.92 by
win rate**; win-rate gap mean 4.7 points, largest 15.4 (cunning:ruthless,
whose squeezes depend most on the exact clock); head-to-head the same side
ahead in 78% of 72 pairs (the pairs it flips are the close ones: champion
/ baron / original, shark / trader / helper); units traded a game within
1-8% per good and mean prices within 0-17% (energy the furthest: $50 / $58).
With 160 games each way the sampling error of a win rate is itself ~4-7
points, so the order of the top and the bottom is safe, neighbours within
~5 points are not: the rebase decides those.

**Speed.** The approximate auctions cost ~0.3-1 ms each (vs ~3 ms for the
exact Python fast path and less for the C engine with original players),
but in mixed tables most of a game is the strategies' own valuations in the
development turns and the land grant (smart_ai `planner.units` /
`per_round`, genome `valuation.expected_units` / `forecast_price` /
`mule_value_per_round`) and `config.rules()` called ~100,000 times a game -
the approximation does not touch those (they are the decisions being
trained). CPU time a game:

| CPU ms a game (busy machine) | exact, Python | exact, C engine | approx | |
|---|---|---|---|---|
| Tournament, 4 original players | 760 | 349 | 359 | 2.1x Python, 1.0x C |
| Standard, original/cunning/champion/spoiler | 2,146 | 1,833 | 1,359 | 1.6x / 1.35x |
| Tournament, same | 2,052 | 1,854 | 1,458 | 1.4x / 1.3x |
| Standard, trader/baron/cunning:ruthless/helper | 3,109 | 2,906 | 2,021 | 1.5x / 1.4x |
| Tournament, same | 3,260 | 3,115 | 2,557 | 1.3x / 1.2x |
| league tables (check_approx games, 160 each) | 2,690 | | 2,012 | 1.3x |

(`python tools/check_approx.py speed` measures it again.) That is far from
the 10-50x hoped for: a profile of an approximate mixed game has the
genome valuation (`expected_units` / `forecast_price` /
`mule_value_per_round`: ~45%), smart_ai's `planner.units` / `per_round`
(~15%), `Colony.holdings` / `plots`, `config.rules()` and the core's
development turns on top; the auctions are a few %.

So the hybrid pays off most where the auctions dominate, and for strategy
tables the next speed-up is caching the strategies' valuations (per round
and plot) and `config.rules()` - not the auctions.

**Valuation caches (December).** The same games, faster (no decision
changes; checked step by step against the code without them, below):
`config.load` keeps each file with the mods' changes until the mods change
(`ActiveMods.config_version`); the food/energy forecasts of both strategy
kinds (genome `valuation._supply_demand`, smart_ai
`market._supply_and_demand`) and smart_ai's `Needs` in `plot_worth` are
memoised per colony (`mule_game/world/memo.py`: keyed by everything they
read - who works what where (`memo.outfits`), stocks, the store's stock,
food need, round, the gene; none with a mod adjusting plot output); the
smart planner memoises each farm's value and adds its units and sums in
one pass; the crystite model memoises the maps still possible and the best
assay; `Random.skip` jumps whole 55-step sweeps of the table as a matrix
power (a game's start skips seed x 37 steps: 160 ms for seed 7000 before,
~0.2 ms now); the mods' manifests are parsed once. Before/after, the same
seeds side by side (two processes, busy machine, CPU ms a game, mixed
tables from original / cunning / cunning:ruthless / champion / shark /
spoiler / helper / baron / trader, all difficulties):

| | before | after | | identical |
|---|---|---|---|---|
| exact, Python fast path (100 games) | 1,569 | 991 | 1.58x | 100/100 |
| exact, C engine (100 games) | 1,528 | 940 | 1.63x | 100/100 |
| approx (60 games) | 954 | 493 | 1.93x | 60/60 |
| 4 original players, Tournament, C engine (30) | 218 | 148 | 1.47x | 30/30 |

What is left in a mixed exact game: the goods auctions' strategy calls
(the strategies' own `goods_move` every board cycle, and with the C engine
the call-back and auction view), the smart planner's search, the genome
`mule_value_per_round` / `plot_worth` in the land grant and development.
(Approximate games are reproducible between processes since December:
`approx_rng` seeded from `hash()` of strings, which Python randomises per
process; it now seeds from the game generator's numbers only. That changed
every approximate game once - results of approximate runs before it are not
replayable.)

**Rebase policy** (`mule_game/sim/approx/hybrid.py`; every tool takes
`--sim exact|approx|hybrid`, `--rebase-every K`, `--rebase-top N`):

* `evolve_ai.py --sim hybrid`: every generation's children and re-plays
  are approximate; every K generations (default 5) the N best of the hall
  and the cells (default 6) play a table (4 rotations, new seed) exact; an
  entry's exact results replace its approximate ones, it is marked exact
  and from then on is played exact, at the rebases only (not diluted by
  approximate games); selection, the hall and the cells use whatever each
  entry has (exact where rebased). The rebase prints the drift (mean
  approximate vs exact fitness of the newly rebased, and their rank
  correlation). `--export` takes only exact entries; `--show` marks
  approximate ones `[approx]`.
* `ai_league.py run --sim hybrid`: every table approximate plus every K-th
  table exact as well; `--sim approx`: all approximate. The records of
  approximate games carry `"sim": "approx"` (their own resume keys);
  `report` rates the exact games unless `--sim approx|all`.
* `tune_smart_ai.py --sim hybrid`: candidates are screened on approximate
  games; one that beats the best there is played exact and taken only if it
  beats the best's exact objective (tuned.json records the exact numbers).
* `ai_duel.py --sim hybrid`: the duel approximate, then every K-th game
  exact (the numbers to quote).
* All headline numbers (reports, exported personalities, tuned constants)
  come from exact games. When the drift grows (new kinds of strategies),
  re-fit (`check_approx.py fit`) and re-check (`check_approx.py games` with
  the current population as entrants). A strategy whose market play is not
  a `Plan` (`sell`, `units`, `store_units`, `reservation`, `mode`) in its
  auction state, or whose `goods_move` does more than walk to the plan's
  target, is played as the generic walker - check it before training it on
  approximate games.

### The league (`tools/ai_league.py`)

    python tools/ai_league.py run --entrants original,cunning,p:champion,p:trader --games 50
    python tools/ai_league.py run --mode gauntlet --entrants p:champion,p:baron --games 20 --difficulty tournament
    python tools/ai_league.py report --out tools/league_results/league.jsonl --md summary.md

Entrants: `original` (the original computer), `cunning[:sharp|ruthless]`
(the `smart_ai` mod's player, through the mod's own setup, so it is always
the current one), `p:<id>` (a personality file in
`mods/ai_personalities/personalities/`), `g:<path>` (any genome file).

Every game is a whole game with four computer players, without screens: the
land grant, the colony's land auctions, the development turns (M.U.L.E.s,
the pub), production and the round events, the four goods auctions - the
same runner as `tools/ai_duel.py`. A table of four entrants is played in all
four seat rotations on the same seed (common random numbers: the same
planet and the same luck for everybody), so no seat's advantage counts.
Modes: `mixed` (tables of four entrants drawn at random; a table may hold one
twice) and `gauntlet` (each entrant against three original players).

Each game is one JSON line in the results file (`--out`; resumable - a game
already there is not played again): seed, difficulty, entrants, scores,
ranks, money / land / goods, and what every player did - plots taken at the
grant (round, plot, terrain) and bought at land auctions (round, price),
M.U.L.E.s of each good every round, units and dollars bought and sold of
each good (from the auctions' own unit-by-unit trace), pub winnings, the
round events.

The report: **ratings** (Bradley-Terry on every pair of players at a table,
on the Elo scale with the mean at 1500, 95% intervals from resampling the
tables), **win %** (a seat's fair share is 25%), **win % against three
original players**, mean score and margin over the table, a **head-to-head
matrix** (how often the row outscores the column at the same table), **what
they do** (plots, land bought, the M.U.L.E. mix, money / land / goods,
minerals bought, pub) and **why** - the ways each entrant's play differs
most from the field.

Raw game files (`tools/league_results/*.jsonl`) are not in git; the
summaries (`*_summary.md`) and the search's archive (`evolve_*.json`) are.

### The genome strategy

`mods/ai_personalities/strategies/strategy.py` (`GenomeStrategy`) makes every
big decision through the core's computer-strategy hook
(`modding.ComputerStrategy`), driven by a genome of 46 numbers
(`genome.py` lists each with its range and meaning):

* production: the taste for each good, food and energy safety stocks, what a
  shortage costs, what a surplus is worth, the learning curve and neighbour
  weights, how far a guessed crystite level is trusted, the most M.U.L.E.s it
  runs, the gain a new M.U.L.E. or a re-outfit must bring, cash kept back,
  installs a turn (the time left pays at the pub), the horizon;
* land: walking penalty, the share of a plot's forecast earnings it bids,
  the margin on the land itself, the reserve, the bluff (walk a richer rival
  up, then drop out);
* market: cash target, mineral markup and when to sell to the store (the
  hold value, with the pirates' odds from the round events still in the
  pool), speculation (buy smithore/crystite below its hold value with part
  of the spare cash: cheap, no pirate ship due, money to spare), pirate
  aversion, the long-run smithore outlook, the market corner (buy the
  store's food/energy out when rivals are short), the shortage squeeze,
  seller / buyer patience, keeping smithore from a store short of
  M.U.L.E.s, selling food below the need;
* style: `noise` - a random spread on every valuation (the mod's
  variability setting raises it); `species` - the species it plays as
  (0 Mechtron like the original's computers, 5 Flapper, 7 Humanoid);
* `crystite_insight` (the cunning computer's crystite map and soil samples)
  and `carry_exact` (food/energy carried over counted exactly), off in the
  older genomes;
* the cunning computer's other lessons, off in the older genomes:
  `fill_first` (a M.U.L.E. on an empty plot before any re-outfit), the land
  layout - `cluster_bonus` ($ for each own plot next to a plot: room for the
  neighbour bonus) and `room_bonus` ($ for a plot whose best good it already
  runs: towards 3, 6, 9 of a good) -, `deny_share` (the land grant counts
  that share of what a plot is worth to the best rival) and
  `unmuled_reserve` (land bought only with money left for a M.U.L.E. on
  every empty plot). The food / energy safety stocks were genes already.

No wampus hunting (the original computers never hunt it either).

### The search (`tools/evolve_ai.py`)

    python tools/evolve_ai.py --minutes 90            # resumes from tools/league_results/evolve_standard.json
    python tools/evolve_ai.py --show
    python tools/evolve_ai.py --export 8 --min-games 24

MAP-Elites: the archive has one cell per **style of play**, measured from the
games (not the genes): mining share of the M.U.L.E.s (low / mid / high),
more energy or more food, plots bought at land auctions (about none / some
/ many), minerals bought (holder / trader). Each cell keeps the best genome
found that plays that way - the distinct local maxima. A generation makes 8
children (a parent drawn from the archive by fitness, mutated, sometimes
crossed with another elite gene group by gene group) and re-plays 3 elites
with the fewest games, so a lucky first table does not keep its cell.
Every evaluation is one table in four seat rotations on a new seed against
three opponents drawn from: original players (45%), elites of the archive
(35%), the cunning computer (10%), the hand-made archetypes (10%).
Fitness = mean margin over the other three players (in $1000s) + 2 x (win
share - 1/4). The archive is checkpointed every generation.

On Tournament (`--difficulty tournament`, archive `evolve_tournament.json`)
the style is crystite share of the M.U.L.E.s (< 40% / < 65% / more - crystite
is everybody's money crop there), the second crop (food, energy or
smithore), plots bought at land auctions (< 1.5 / < 3 / more a game),
holder / trader, and the **species** (Mechtron / Flapper / Humanoid; a
mutation of the species gene jumps between those three, the on/off genes
flip). Options: `--start all` (or ids / genome files: the first generation),
`--paired` (every genome of a generation on the same planet),
`--gauntlet 0.7` (that share of tables against three original players),
`--win-weight 8` (fitness = margin + 8 x (win share - 1/4)).

    python tools/evolve_ai.py --difficulty tournament --minutes 60 --start all --paired \
        --gauntlet 0.7 --win-weight 8 --reeval 4 --max-games 48

## Results (first run, Standard)

1,546 Standard games: the search's 1,232 (29 generations, about 250
genomes), a gauntlet of the archetypes against three original players (160)
and the start of a final mixed league (82, stopped for time). The search's
genome ids are folded into the named personalities below (all the other
evolved genomes are pooled as "other evolved"). Full tables (ratings,
head to head, what they do, why) are in
`tools/league_results/standard_summary.md`.

Caveats: `cunning` is the `smart_ai` player as it was at each game, and
that player was being rebuilt during the run (the early gauntlet's 31% win
rate is the old one, the later games mostly the new one with the outfit
planner). Most personalities have only 36-110 games: a margin's spread
across games is about $3,000, so intervals are wide; the evolved
personalities were selected on these same games (their numbers are
optimistic). Tournament was not run (no crystite on Standard for computers:
the Crystite Gambler only shows its style on Tournament).

| entrant | rating (95% CI) | games | win % (fair 25%) | margin vs table |
|---|---|---|---|---|
| cunning (smart_ai) | 1658 (1629-1702) | 444 | 52% | +2,850 |
| champion (evolved) | 1606 (1529-1652) | 36 | 39% | +1,994 |
| shark - Land Shark (evolved) | 1598 (1566-1632) | 60 | 35% | +1,352 |
| homestead - Homesteader (evolved) | 1531 (1463-1607) | 36 | 25% | +885 |
| dynamo - Power Broker (evolved) | 1525 (1452-1619) | 56 | 29% | +413 |
| erratic | 1523 (1466-1581) | 76 | 34% | +809 |
| careful | 1508 (1438-1568) | 92 | 27% | +77 |
| grabber - Land Grabber | 1501 (1443-1543) | 78 | 29% | +95 |
| broker - Ore Broker (evolved) | 1501 (1441-1556) | 74 | 23% | +53 |
| original | 1498 (1473-1523) | 2260 | 27% | +301 |
| trader | 1497 (1458-1541) | 112 | 25% | +346 |
| baron - Energy Baron | 1488 (1435-1543) | 72 | 29% | -286 |
| hoarder - Food Hoarder | 1451 (1369-1539) | 76 | 24% | -508 |
| gambler - Crystite Gambler | 1442 (1396-1481) | 84 | 24% | -484 |
| miner - Ore Miner | 1403 (1338-1459) | 100 | 16% | -1,293 |
| saver - Cautious Saver | 1321 (1180-1398) | 56 | 12% | -2,197 |

Against three original players (gauntlet, 16 games each, the first
archetype versions): careful 62%, food hoarder 50%, erratic 44%, trader /
land grabber 38%, the cunning computer of that time 31%, energy baron 25%,
crystite gambler 19%, ore miner 12%, saver 6%.

Head to head: cunning outscores the champion 50%, every other personality
62-100%; the champion outscores the original players 80%, the shark 60%.

### Why the strong ones win

* **Land at auctions, at the right price.** Every strong entrant buys
  2-3 plots a game at land auctions (original: 1.6, $900); a plot is $500
  of score plus its M.U.L.E.'s earnings, and the original computers bid
  little in late rounds. The Land Shark pays the most ($2,100 a game) and it
  pays off; the Cautious Saver's 1.1 plots and fat purse are the worst
  strategy of all.
* **Keep the M.U.L.E.s running and powered.** Strong entrants run their own
  energy (the original and the Ore Miner run 5-17% energy and pay for it:
  the miner loses $1,660 a game buying energy). The champion and the shark
  run a mixed farm (~25% food, ~33% energy, ~40-46% smithore) and come out
  ahead on *every* market (food, energy and smithore trade all net
  positive) - they sell surpluses instead of buying shortages.
* **The pub.** Ending the turn with time left pays at the pub: the
  personalities win about $1,900-2,100 a game there against the original's
  $1,500 (they spend less turn time walking: fewer re-outfits).
* **Smithore is the money crop - but not alone.** The cunning computer
  (68% smithore) sells $11,000 of smithore a game; mono-cultures without
  their own energy (Ore Miner 80%, Energy Baron 68% energy, Food Hoarder
  60% food) all lose: one good floods its own market.
* **Speculation is neutral so far.** The Ore Broker buys ~16 smithore a
  game cheap and does about as well as the original; pirates and the
  smithore price's drift back to ~$55 eat the edge.
* **Noise is not fatal.** The Erratic personality (valuations off by up
  to half) is mid-table: the game's structure (land, energy, pub) matters
  more than precise valuation.

### Best overall

The **cunning computer (`smart_ai`) is the best player found**; the best
genome (`champion`) ties it head to head (50%, few games) but is rated
lower overall. So nothing here is to be merged into the cunning player's
core yet. What the league suggests for it: the champion's mixed farm and
its own energy, and positive food/energy trading (the cunning player loses
~$2,000 a game buying energy).

## Tournament: one entrant against three original computers

(The personalities in this table are the first run's genomes; most were
re-made on Tournament since - see "Tournament personalities" below.)

Each entrant in the same 200 Tournament games (seeds 0-199, its seat
rotating: game n, seat n mod 4), the other three seats original computers,
fast simulation; a seat's fair share is 25%. Win = highest score (a tie
counts as a share); margin = its score less the best original's.

| entrant | species | crystite | wins | margin |
|---|---|---|---|---|
| **cunning (smart_ai), energy fix (AI_STRATEGY.md 7c)** | Flapper | map from every assay + own soil samples | **90.0%** (fresh seeds 1000-1199: 91.5%) | +8,803 |
| cunning before the energy fix | Flapper | same | 81.0% | +6,258 |
| cunning before the energy fix, Mechtron | Mechtron | same | 79.0% | +5,199 |
| cunning before this round (old run) | Mechtron | survey guesses | 61% | +2,310 |
| lucky - Lucky Champion (new) | Flapper | survey | 69.0% | +4,211 |
| champion | Mechtron | survey | 59.0% | +2,168 |
| crystal - Prospector (new) | Flapper | map + own soil samples | 59.0% | +1,797 |
| gambler - Crystite Gambler | Flapper (now) | trusts every guess | 36.5% | -2,441 |

Standard, the same way: cunning **96%** (200 games, margin +5,195; 89% before the energy fix).

* **Species.** A computer may now pick its species (`ComputerStrategy.species`,
  the genome's `species` gene, smart_ai's `species` setting; the original's
  computers stay Mechtrons). Only Flapper differs for a computer on
  Tournament (every computer starts with $1200 there): good personal events
  even while it leads. Worth +2 points and +$1,059 margin to the cunning
  computer (+- 429).
* **Crystite.** Two genes, `crystite_insight` (the cunning computer's
  crystite map and its choice of soil samples) and `carry_exact` (food and
  energy carried over counted the way the rules eat and spoil them - the
  bug that cost the cunning computer 10 points), are in the genome; old
  genomes keep them off. The Prospector (`crystal`: the champion's farm,
  crystite taste 1.6, the map, Flapper) ties the champion; the Lucky
  Champion (the champion + `carry_exact` + 2 food above the need + Flapper)
  beats it by 10 points. The Crystite Gambler (trusting every guess,
  holding out for high prices) loses to the original computers.
* Why the cunning computer wins on Tournament (a game, its own vs the
  originals' average): crystite sold +$11,800 vs +$3,000 (42 crystite
  M.U.L.E.-rounds vs 19), food +$970 vs -$260, its turn cut by a food
  shortage 2.1 rounds vs 6.2, plots standing empty 4.4 plot-rounds vs
  11.3, pub $1,470 vs $1,280, land bought at auctions 3.4 plots ($2,700).

## Tournament personalities (second run)

The personalities rebuilt for Tournament: the cunning computer's big wins
ported into the genome as genes, a quality-diversity search on Tournament
with the species as a gene, and nine personalities re-made from its niche
elites. Every number here is Tournament, fast simulation, one entrant
against three original computers unless said.

### The new genes, one at a time

Paired (seed n, the entrant in seat n mod 4, seeds 70000+), the Lucky
Champion of the first run as the base, ~57 games each (stopped early for
time; one game's win is 0/1, so +-5-8 points is noise):

| change to the base | wins | diff vs base (paired) | margin vs best original |
|---|---|---|---|
| base (old Lucky Champion) | 67% | | +2,912 |
| **+ crystite map and own soil samples** (`crystite_insight`) | **75%** | **+8.8 +- 8.4** | **+5,611** (+2,894) |
| + all three switches (`crystite_insight`, `fill_first`, `unmuled_reserve`) | 72% | +5.3 +- 7.7 | +5,170 |
| + money kept for a M.U.L.E. on every empty plot (`unmuled_reserve`) | 68% | +1.8 +- 5.3 | +2,950 |
| + land layout: $50 for each own neighbour (`cluster_bonus`) | 65% | -1.8 +- 6.9 | +3,149 |
| + room for 3+ of a good, $100 (`room_bonus`) | 67% | +0.0 | +2,545 |
| + empty plots before re-outfits (`fill_first`) | 65% | -1.8 +- 1.8 | +2,541 |
| + food and energy safety 3 instead of 2 | 65% | -1.8 +- 4.7 | +2,418 |
| + land grant denial, 30% of the best rival's worth (`deny_share`) | **53%** | **-14.0 +- 5.3** | +1,461 |

The crystite map is the one clear gain (+$2,900 a game); the others change
little for this genome (it already leaves few plots empty: it buys a
M.U.L.E. whenever one pays, and its land grant already favours its own good's
plots through the neighbour bonus); denial loses - it takes plots worth
less to itself. They stay genes: the search picked them up where they suit a
style (the Energy Baron and Homesteader below run `unmuled_reserve`, the Lucky
Champion a little denial, the Crystal Broker `room_bonus`).

### The search

`tools/evolve_ai.py --difficulty tournament --start all --paired --gauntlet 0.7
--win-weight 8` - 968 games, 18 generations, from the 16 personality files and
a "modern" copy of each (crystite map and exact carry-over on); 70% of the
tables against three original computers, the rest against elites, the
cunning computer and the archetypes; species a gene (Mechtron / Flapper /
Humanoid). The archive (`tools/league_results/evolve_tournament.json`) ended
with 50 styles; with the other runs here (the ablation's 565 games, a
baseline of the old personalities, 540, the final gauntlet's 1,100 and a mixed
league's 144) about 3,300 Tournament games in all.

What the search found: on Tournament **crystite is everybody's money crop**
(every elite puts 35-70% of its M.U.L.E.s on it; the originals 24%), and
**land at auctions** is the other lever (every elite buys ~3 plots a game,
the originals 1.4). The elites differ in what they grow beside the crystite
(food, energy, smithore), how much they trade, and their species.

### The personalities (Tournament gauntlet)

Each personality on the same 25 planets (seeds 120000-120024) in all four
seats against three original computers: 100 games each, paired. Wins: the
highest score (a tie shares); margin: its score less the best original's.
(+-: one standard error.)

| entrant | games | wins (fair 25%) | margin vs best original | score vs originals' mean | M.U.L.E.s F/E/S/C % | plots (bought at auction) | minerals bought | crystite / food / energy trade $ net | pub |
|---|---|---|---|---|---|---|---|---|---|
| `champion`` | 100 | 71% (+-5) | +3,792 | 22,403 vs 15,354 | 27/25/5/43 | 12.0 (3.4, $2,574) | 9.5 | +10,376 / +737 / +289 | 1,785 |
| `lucky` | 100 | 69% (+-5) | +3,186 | 22,275 vs 15,775 | 28/25/3/44 | 11.8 (2.9, $2,213) | 9.5 | +10,567 / +766 / +142 | 1,527 |
| `baron` | 100 | 68% (+-5) | +2,572 | 21,957 vs 15,581 | 30/34/2/35 | 11.8 (3.1, $2,436) | 7.3 | +9,313 / +1,987 / +1,156 | 1,805 |
| `homestead` | 100 | 62% (+-5) | +2,282 | 22,077 vs 16,046 | 28/26/3/44 | 11.6 (2.8, $2,029) | 10.4 | +10,508 / +713 / +350 | 1,792 |
| `crystal` | 100 | 60% (+-5) | +1,828 | 22,917 vs 16,957 | 18/15/1/66 | 12.4 (3.2, $2,576) | 7.1 | +14,547 / -1,366 / -1,319 | 1,737 |
| `broker` | 100 | 57% (+-5) | +1,808 | 22,199 vs 16,366 | 22/23/2/52 | 11.9 (3.0, $2,387) | 24.7 | +12,226 / -225 / -88 | 1,785 |
| `trader` | 100 | 55% (+-5) | +838 | 21,665 vs 16,796 | 19/14/1/66 | 12.2 (3.2, $2,438) | 6.3 | +14,179 / -1,318 / -1,472 | 1,718 |
| `grabber` | 100 | 52% (+-5) | +536 | 21,075 vs 17,007 | 17/15/5/64 | 12.0 (2.9, $2,291) | 1.0 | +12,261 / -1,261 / -1,024 | 1,528 |
| `shark` | 100 | 51% (+-5) | +1,054 | 21,900 vs 17,056 | 17/15/4/64 | 12.2 (3.0, $2,357) | 1.0 | +13,146 / -1,300 / -977 | 1,542 |
| `dynamo` | 100 | 51% (+-5) | +249 | 21,510 vs 16,925 | 16/22/3/59 | 12.0 (2.9, $2,213) | 7.0 | +12,845 / -1,732 / -411 | 1,565 |
| `grocer` | 100 | 45% (+-5) | -523 | 19,480 vs 16,266 | 34/8/0/57 | 11.7 (2.6, $1,942) | 26.8 | +10,641 / +603 / -1,234 | 1,720 |

Originals (a seat's average): 24% crystite M.U.L.E.s, crystite sold net
+$2,600, food +$270, energy +$60, 1.4 plots bought at auction, 10.7 plots, pub $1,300.

| id | name | species | what it is | why it wins |
|---|---|---|---|---|
| `champion` | Champion | Mechtron | the evolved all-rounder: food, energy and crystite about a third each, crystite map, ~3 plots at auction, trades a little | the most balanced books: positive on every market (crystite +$10,400, food +$740, energy +$290) and the best pub ($1,785, fewer long walks) - it never pays shortage prices |
| `lucky` | Lucky Champion | Flapper | the same farm, a touch more food, a little land denial, buys minerals cheap | as the Champion, plus a Flapper's good personal events while it leads |
| `baron` | Energy Baron | Mechtron | a third of its M.U.L.E.s on energy, food next, less crystite; buys land hard and keeps money for a M.U.L.E. on every plot | it actually wins now because it keeps a real food crop too: sells energy (+$1,160) *and* food (+$1,990) to a colony short of both, the best food/energy trader of all |
| `homestead` | Homesteader | Mechtron | balanced, self-sufficient, land only with money for its M.U.L.E.s, a high squeeze price | never hungry or powerless, sells its surplus; the crystite map and 2.8 plots a game do the rest |
| `crystal` | Prospector | Flapper | two thirds crystite, the map and its own soil samples, the colony's best crystite seller (+$14,500) | gets to the deposits first and sells at the top; loses where its thin food/energy crop forces it to buy (-$2,700) |
| `broker` | Crystal Broker | Humanoid | buys ~25 units of minerals a game below their hold value, sells them dear; `room_bonus` builds towards 3/6/9 of a good | the market and the map: +$12,200 crystite net with half its M.U.L.E.s on it |
| `trader` | Trader | Mechtron | the modern Trader: the map, corners and squeezes, buys minerals cheap | crystite (+$14,200), land; pays for thin food/energy |
| `shark` | Land Shark | Flapper | land at 1.5x its forecast earnings, bluffs richer rivals up, crystite on all of it | more land (12.2 plots) and crystite; no market tricks |
| `grabber` | Land Grabber | Mechtron | unchanged hand-made archetype: pays whatever it takes for land | on Tournament land + crystite alone already beats the originals |
| `dynamo` | Power Broker | Mechtron | unchanged evolved (first run) energy seller | a decent farm; its energy squeeze pays little on Tournament |
| `grocer` | Grocer | Flapper | a third of its M.U.L.E.s on food, little energy, buys ~27 units of minerals a game | sells food at shortage prices (+$600) and speculates; weakest of the set (its energy bill, -$1,230) |

### Quirky ones (fun, weaker - flagged)

Kept as they were (old genomes; numbers from a baseline gauntlet on seeds
90000+, 32-36 games each, plus a few on 120000+ - fewer than 100 games):

| id | name | wins vs 3 originals | what makes it weak |
|---|---|---|---|
| `erratic` | Erratic | ~39-50% | every valuation off by up to half - and still not bad: on Tournament land and crystite carry anyone |
| `gambler` | Crystite Gambler | ~44% | trusts every crystite guess, holds out for high prices, buys little land |
| `miner` | Ore Miner | ~31% | digs smithore (a third of its M.U.L.E.s) on a planet where crystite pays |
| `hoarder` | Food Hoarder | ~19% | two thirds of its M.U.L.E.s on food: sells food well (+$2,900) but floods its own market and misses the crystite |
| `saver` | Cautious Saver | ~3% | a fat purse, few M.U.L.E.s, sure gains only - the worst strategy there is |
| `careful` | Careful Colonist | ~56% | not quirky: the default genome, kept as the plain baseline |

"random" draws from every personality except the erratic one, the saver and
the colony-minded spoiler and helper.

### The old versions on Tournament (before this run)

The first run's genomes, re-checked on Tournament (baseline gauntlet, seeds
90000+, 32-36 games each, *not* the same planets as the table above, so
compare within a table only): Lucky Champion 81%, Prospector 72%, Trader
72%, Power Broker 67%, Land Grabber 64%, Energy Baron 58%, Careful 56%, Land
Shark 53%, Champion 50%, Crystite Gambler 44%, Erratic 39%, Ore Broker
36%, Ore Miner 31%, Homesteader 28%, Food Hoarder 19%, Cautious Saver 3%.
Replaced by the search's elites: Champion, Lucky Champion, Prospector,
Land Shark, Trader, Energy Baron (was an energy mono-culture: -$2,900 a game
buying food), Homesteader (28% -> 62%), Ore Broker (-> Crystal Broker); new:
Grocer. Kept: Land Grabber, Power Broker, Careful; the quirky ones above.

**Caveat**: the new genomes were selected against the old ones inside the
search (same planets, same generation), but the final gauntlet did not
re-play the old genomes on its planets, and the 25 planets of the gauntlet
are few (a planet's luck moves every entrant together: the Lucky Champion's
81% on the baseline planets vs 69% here is mostly the planets). A paired
old-vs-new gauntlet is the next thing to run.

### Mixed league (the personalities against each other)

144 Tournament games, 36 tables of four drawn at random from the eleven and the original computer, each in all four seat rotations (seeds 130000+): ratings (Bradley-Terry, Elo scale, mean 1500, 95% intervals from resampling the tables), win % at the table (fair 25%), margin over the table. Few games a pair: the head to head and the full report are in `tools/league_results/tournament_mixed_summary.md`.

| # | entrant | rating (95% CI) | games | win % | | mean score | margin vs table | colony total |
|---|---|---|---|---|---|---|---|---|
| 1 | p:broker | 1657 (1606-1703) | 32 | 38% |  | 14,993 | +1,765 | 54,676 |
| 2 | p:crystal | 1590 (1536-1645) | 32 | 31% |  | 13,832 | +1,591 | 50,553 |
| 3 | p:champion | 1584 (1527-1656) | 44 | 32% |  | 13,881 | +743 | 53,297 |
| 4 | p:homestead | 1562 (1509-1631) | 60 | 35% |  | 14,853 | +1,052 | 56,255 |
| 5 | p:dynamo | 1525 (1449-1601) | 44 | 27% |  | 14,795 | +557 | 57,509 |
| 6 | p:baron | 1510 (1411-1605) | 64 | 34% |  | 15,038 | +1,314 | 56,207 |
| 7 | p:lucky | 1484 (1422-1521) | 64 | 23% |  | 13,124 | -102 | 52,802 |
| 8 | p:trader | 1464 (1392-1544) | 48 | 21% |  | 13,766 | -576 | 56,793 |
| 9 | original | 1457 (1379-1567) | 28 | 29% |  | 16,548 | -452 | 67,548 |
| 10 | p:grabber | 1430 (1380-1508) | 56 | 18% |  | 12,578 | -1,135 | 53,716 |
| 11 | p:shark | 1400 (1315-1499) | 52 | 13% |  | 12,323 | -1,743 | 54,523 |
| 12 | p:grocer | 1336 (1257-1403) | 52 | 6% |  | 12,730 | -2,132 | 57,316 |

Against each other the ranking shifts: the market players (Crystal Broker, Prospector) do best when everybody grows crystite - they buy it from the others cheap and sell at the top - and the land buyers (Land Shark, Land Grabber) and the Grocer do worst: the land auctions are contested (every one of them bids ~3 plots' worth) and a food crop has no hungry original computers to sell to. Against original computers (the gauntlet) the balanced farms win most. The quirky Erratic and the weak ones were not in this league.


### Running more

    python tools/evolve_ai.py --minutes 120            # resumes (archive: evolve_standard.json)
    python tools/evolve_ai.py --difficulty tournament --minutes 60 --paired --gauntlet 0.7 --win-weight 8
    python tools/ai_league.py run --mode gauntlet --paired --games 25 --first-seed 120000 --difficulty tournament \
        --entrants p:champion,p:lucky,p:baron,p:homestead,p:crystal,p:broker,p:trader,p:grabber,p:shark,p:dynamo,p:grocer
    python tools/evolve_ai.py --show
    python tools/ai_league.py run --mode mixed --games 100 --first-seed 70000 \
        --entrants original,cunning,p:champion,p:shark,p:dynamo,p:homestead,p:broker,p:careful,p:grabber,p:trader,p:baron,p:hoarder,p:erratic
    python tools/ai_league.py run --mode gauntlet --games 60 --difficulty tournament --entrants cunning,p:champion,p:shark,p:gambler


## The advanced computers against each other (third run, 2026-12)

With the C engine (whole games 40-250 ms a worker) the training moved from
"one entrant against three original computers" - which the strong
computers now win 70-90% of the time - to tables of advanced computers.

### Refining the personalities against the originals (first)

`tools/evolve_ai.py --refine <ids>`: each personality on its own, a (1 + 6)
search with paired racing against three original computers (screen: the
incumbent and six mutants on the same 16 fresh planets, all four seats;
confirmation: the best two on 40 more; the species is kept and the M.U.L.E.
mix may move at most 0.25, so the personality keeps its style). The first
rounds try directed changes (the cunning computer's findings - energy
shortage at $150/$250, food at $100 -, `bid_wait`, the "modern" switches).
11 rounds (~9,000 games) before the league took over; held out (seeds
140000-140099, 400 paired games each):

| personality | change | wins vs 3 originals | margin vs best original |
|---|---|---|---|
| `shark` | crystite map, exact carry-over, fill first | 52.8% -> **58.0%** (+5.2 +- 3.4) | +1,000 -> +2,980 (+1,980 +- 626) |
| `dynamo` | the same three | 50.5% -> **61.5%** (+11.0 +- 3.3) | +885 -> +2,426 (+1,541 +- 517) |
| `lucky` | crystite map, fill first | 66.9 -> 70.5%, 68.5 -> 72.0% (800 games) | +0.7 +- 0.5 fitness: noise, not adopted |
| `grabber` | `unmuled_reserve` | 46.5 -> 45.8% | not adopted |

The energy premium the cunning computer needed (section 7c of
AI_STRATEGY.md) did not help any genome. Tuning the cunning computer itself
(`tools/tune_smart_ai.py --race`, paired racing over worker processes;
its search ranges fixed - the energy and food premiums lay outside them)
found nothing beyond noise in ~2,800 games (games 0-299: 87.3% -> 88.0%,
+0.7 +- 1.1); the spoiler search (64 games an evaluation, ~9,600 games) none
either: the elites' means regress to ~-33,000 as they gather games.

### The league (`tools/evolve_ai.py --league`)

Population training among the advanced computers:

* **Fitness at mixed tables.** Every generation draws 3 opponent tables -
  the named personalities (30-40%), the archive's elites and hall of fame
  (30-35%), the cunning computer sharp (10%) and ruthless (10%), a few
  archetypes, and 10% tables of three original computers as a floor - and
  every genome of the generation plays the same tables on the same planets in
  all four seats. Fitness = margin over the table ($1000s) + 8 x (win - 1/4).
* **Variance.** MAP-Elites style cells (crystite share x main crop x land x
  trading x species); mutation up to 0.35 of a gene's range; crossover
  across cells; 20% wild children (random genomes, heavy mutations, one-good
  specialists with switches flipped).
* **Stalls.** A fixed benchmark (the same 5 tables x 6 planets x 4 seats all
  run long) every 4 generations; after 4 benchmarks without a gain an
  exploiter phase: 8 generations with the benchmark leader at every table
  (counter-strategies pay) and 3x the wild children.
* **New tactics** (genes, 0 = off): `land_late` (the land share rises or
  falls with the round) and `leader_deny` (land grant: take the plots the
  leader wants); and the **adaptive** development below.
* **Selection on fresh planets.** The benchmark's best are biased upwards
  (the best of many on the same planets); every adopted genome was replayed
  on new planets (the benchmark's tables, seeds 170000+, 180000+, 190000+,
  200000+) paired against the reference, and against three original
  computers on seeds 140000-140099.

First league (no adaptive genes; 60 generations, ~12,000 games): two
genomes beat the Champion at strong tables - kept as personalities:

| entrant | fresh mixed tables vs Champion (480 games) | win at mixed tables | vs 3 originals (400 games) |
|---|---|---|---|
| `contender` (Contender, Flapper: an even food/energy/crystite farm, $900 purse, keeps smithore from a short store) | +2.46 +- 0.50 | 41.0% (Champion 28.7%) | 75.8% (Champion 71.5%) |
| `powerlord` (Power Lord, Flapper: energy-heavy, land early, cluster bonus, a little land denial, corners) | +2.68 +- 0.51 | 40.6% | 73.0% |

### The adaptive champion (`adaptive`)

The personalities have fixed tastes: a crystite farm stays a crystite farm
whatever the planet and the table do. The cunning computer does not - its
development is a planner (mods/smart_ai/planner.py, in C) that re-plans the
whole farm every turn. The gene **`adaptive`** (>0.5) gives a genome that
planner for its development; its knobs are genes (`plan_switch` - what a
re-outfit must gain beyond its cost -, `plan_short_energy`,
`plan_short_food`, `plan_food_safety`, `plan_energy_safety`,
`plan_smithore_now`, `plan_keep`), the rest of the genome (land grant, land
auctions, trading, assays) stays the evolved play. How it decides, each
turn:

* **what every plot should make**: all its plots searched at once (hill
  climbing from the current farm and from "every plot the same good"), each
  assignment valued over the rounds left with the exact production rule (the
  learning curve's steps at 3/6/9 of a good, the neighbour bonus);
* **food and energy** at the store's forecast price (every player's M.U.L.E.s
  and stocks counted: if the colony will be short the price will be high)
  plus a premium for a shortage of its own (evolved: $323 a missing energy
  unit, $211 food) - so it goes into energy when the colony will be short;
* **smithore** at a mix of today's price and the long-run one (evolved: 58%
  today) - dear smithore (a store out of M.U.L.E.s) pulls M.U.L.E.s to it;
* **crystite** at its expected level from every assay read against the
  planet's possible crystite maps, times its expected price;
* **a re-outfit** when the gain over the rounds left beats the outfit, the
  land score lost and `plan_switch` ($40); the next install or re-outfit is
  the step towards the plan worth most.

Seeded from ten personalities made adaptive, trained in the league
(`--force adaptive=1 --bench-set 2`: the opponents now include the
Contender, the Power Lord and the cunning computer at most benchmark
tables; ~65 generations, ~13,000 games). The winner (g00714) is the
**Adaptive Champion** (`adaptive`, 5 stars, Flapper):

| fresh planets, paired | games | Adaptive Champion | reference |
|---|---|---|---|
| mixed tables, seeds 200000+ (vs cunning) | 320 | **win 53.8%**, margin over the table +4,582 | cunning 46.9% (+1.56 +- 0.74 fitness, +6.9 +- 3.8 win points); Champion 25.6% |
| mixed tables, seeds 190000+ | 320 | win 52.8% (+7.13) | cunning 47.5% (+5.80), Contender 32.8%, Power Lord 33.8%, Champion 28.7% |
| vs 3 original computers, seeds 140000-140099 | 400 | **80.8%**, margin vs best original +6,790 | Champion 71.5% (+9.2 +- 2.9), cunning ~88% |

(Mixed tables: contender+powerlord+cunning, champion+ruthless+broker,
contender+baron+lucky, powerlord+homestead+cunning, three originals.) Making
a personality adaptive by itself is already a big step: on the first
benchmark the Power Lord went from +2.21 to +3.94 (+1.74 +- 0.59) and the
Champion from +2.34 to +4.97.

**Does its focus move?** (its share of M.U.L.E.-rounds per good, 48 games
each, and the good it ran most M.U.L.E.s on):

| table | food | energy | smithore | crystite | main good per game | re-outfits a game |
|---|---|---|---|---|---|---|
| 3 originals | 29% (16-45) | 25% (16-34) | 12% (0-59) | 34% (1-58) | crystite 24, food 16, smithore 8 | 11.2 (3-19) |
| contender + powerlord + cunning | 22% (5-40) | 24% (17-33) | **44%** (17-62) | 10% (0-55) | **smithore 40**, food 5, crystite 2, energy 1 | 8.1 (3-18) |
| Champion vs 3 originals, for comparison | 28% | 26% | 4% | 42% | crystite 30, food 9, energy 6, smithore 3 | 2.4 |

Against the original computers crystite and food pay; at a table where
three strong players all dig crystite (and sell it), its price falls and
the store's M.U.L.E. factory runs short of smithore - the planner turns to
smithore (often the colony's only big smithore producer) and keeps its
energy covered (24% in every setting). It re-outfits 8-11 times a game
(the Champion 2.4).

    python tools/evolve_ai.py --league --difficulty tournament --state tools/league_results/evolve_adaptive.json \
        --force adaptive=1 --bench-set 2 --opponents personality:0.4,elite:0.3,cunning:0.1,ruthless:0.1,original:0.1 \
        --batch 12 --tables 3 --reeval 4 --max-games 120 --workers 6 --win-weight 8 --minutes 120
    python tools/evolve_ai.py --refine shark,dynamo --minutes 60 --win-weight 8 --difficulty tournament

## Spoiler and helper: playing for (or against) the colony

Two personalities of `ai_personalities` do not play to win: the **spoiler**
(`strategies/spoiler.py`, `personalities/spoiler.json`) tries to make the
colony fail, the **helper** (`strategies/helper.py`,
`personalities/helper.json`) plays for the colony as a whole. Pick them per
seat (`spoiler` / `helper`); "random" never draws them. In the league they
are `p:spoiler`, `p:helper`; the league report now has a **colony total**
column (the mean colony total of the games an entrant was at).

### The objective

The game's own verdict: after round 12 the colony total (the four players'
scores added up) // $20,000 rates the colony - below 3 *FAILED*, 3-4
*SURVIVED...BARELY*, 5 or more *SUCCEEDED* (`world/scoring.py`; a colony
with no food or energy at all and nothing making it starves and the game
ends at once). With four original computers a Tournament colony makes
~$70,000 (rated 3, survived; 18% fail), a Standard one ~$54,000 (82% fail).
Both are trained and judged on **the colony total against the same game with
an original computer in that seat** (paired seeds: the same planet and luck
until the first different decision), not on their own score. Along the way
`tools/evolve_colony.py` also counts the rounds the status screen announces
a colony shortage of food / energy / M.U.L.E.s, the store running out of
M.U.L.E.s, the other players' development turns shortened by a food
shortage, the M.U.L.E.s at the end and starved colonies.

    python tools/evolve_colony.py evolve --objective spoil --minutes 60      # resumes its archive
    python tools/evolve_colony.py evolve --objective help --minutes 60
    python tools/evolve_colony.py test --objective spoil --games 200 [--difficulty standard] [--others cunning,original,original]
    python tools/evolve_colony.py test --subject p:champion --games 120     # any entrant in the seat, for comparison
    python tools/evolve_colony.py ablate --objective spoil --games 60       # each tactic off in turn
    python tools/evolve_colony.py show --objective help --genes
    python tools/evolve_colony.py export --objective spoil --write          # best distinct genomes -> personalities/

The search: a population of 10 (the 3 best kept, 7 children by mutation /
crossover of the best); every generation they all play the same 16 fresh
seeds (the seat rotating), fitness = the mean colony change over every game
a genome has played, so the elites keep accumulating games. Archives:
`tools/league_results/colony_{spoil,help}_tournament.json`. `--engine c`
(default) plays the auctions in the C engine (the same games); `--sim
approx|hybrid` is there (approximate auctions, the best re-played exact every
`--rebase-every` generations) but **not used**: on 7 genomes x 24 seeds the
approximate colony changes ranked the spoilers with Spearman 0.54 and the
helpers with -0.14 (the helper's surplus selling, the spoiler's hoarding are
auction play that the approximation smooths over), and it was not faster for
these tables. Training: Tournament, ~95 spoiler generations (~15,000 games)
and ~55 helper generations (~9,000 games); tests on held-out seeds
(3000-3199).

### Spoiler: tactics

Every tactic is a gene (`spoiler.SPACE`), so the search decides how much of
each it uses:

* **Land denial** - at the land grant it takes the plot the others want most
  (the original computers' own land scores), plots with known crystite and
  plots wedged between rivals (no neighbour bonus for them); a lower-ranked
  player claims first, and the spoiler is soon last.
* **Idle land** - it runs at most `max_mules` M.U.L.E.s (`wrong_fit`: the
  outfit the plot is worst at); an empty plot also counts as a M.U.L.E. the
  colony wants (dearer smithore, dearer M.U.L.E.s).
* **M.U.L.E. hogging** - with the store down to `hog_store` M.U.L.E.s it buys
  one for an empty plot, so players later in the turn find none.
* **Money burning** - re-outfits (each outfit paid is money gone; the land
  score counts only the last one) and, in the last round, everything.
* **Land auctions** - walks the leader up towards its limit and drops out, or
  buys the plot itself.
* **Food and energy hoarding** - buys and holds food and energy above its need
  (from the store and the sellers, up to a premium over the store's price)
  and never sells: the store runs dry, the others' turns get shorter (food)
  and their M.U.L.E.s are switched off (energy); what it holds spoils.
* **Smithore and crystite** - buys smithore before the store gets it and never
  sells it (no M.U.L.E.s built, a dearer M.U.L.E.); keeps its crystite.
* No wampus hunting; everything within the rules, through the strategy hooks.

The evolved spoiler (genome g369, 176 training games at -$33,350): food
buys food up to 22 units above its need whenever it has less (paying up to
$60 over the store's price; only when it already holds that much does it
sell the rest) and energy up to 10 above, and never sells energy, smithore
or crystite; runs up to 10
M.U.L.E.s, all on **energy** (its own supply for the hoard, and energy is
what the others' M.U.L.E.s need); takes the plots the others want and known
crystite; hogs the store's last 10 M.U.L.E.s; burns 4 re-outfits a turn with
the money above $1,255 and everything in the last round; bids rivals up a
little.

### Spoiler: results (held-out seeds, paired with four original computers)

| Tournament, 1 spoiler + 3 originals (200 games) | 4 originals | with the spoiler |
|---|---|---|
| colony total | 69,697 | **38,910 (-30,787, -44%, s.e. 888)** |
| colony failed / survived / succeeded | 18% / 82% / 0% | **99%** / 1% / 0% |
| rounds with a food shortage | 6.0 | 8.7 |
| rounds with an energy shortage (status screen) | 5.9 | 0.1 * |
| rounds with a M.U.L.E. shortage | 1.0 | 4.5 |
| development turns with the store out of M.U.L.E.s | 2.2 | 7.1 |
| other players' food-shortened turns | 16.7 | 21.9 |
| M.U.L.E.s at the end | 41.9 | 29.2 |
| the spoiler's own score / the others' mean | 17,397 / 17,433 | 8,832 / 10,026 |

\* The status screen counts the energy everybody holds - the spoiler's hoard
included - so the colony "has" energy while the others run short of it.

Standard (120 games): 53,959 -> 39,914 (-26%), failed 82% -> 100%. With the
cunning computer at the table (`--others cunning,original,original`, 100
games): 71,241 -> 54,821 (-23%), failed 9% -> 76%; the cunning player loses
~$3,100 (26,302 -> 23,223) but wins *more* often (89% -> 94%), the original
computers lose ~$3,200 each: the cunning player buys what it needs at any
price and stocks food, so the shortage falls on the original ones.

**Which tactics matter** (ablation, 60 games each, each tactic turned off):

| variant | colony change | vs the full spoiler | failed |
|---|---|---|---|
| full spoiler | -31,335 | | 98% |
| no food/energy hoarding (sells its surplus, holds nothing extra) | -1,424 | **+29,911** | 23% |
| no idle land (a M.U.L.E. on every plot, the best outfit) | -8,971 | **+22,364** | 43% |
| no smithore holding | -29,752 | +1,583 | 98% |
| no money burning | -31,124 | +211 | 98% |
| no land denial, no land-auction play, no M.U.L.E. hogging, crystite, species | -31,300 to -31,700 | within one s.e. | 98-100% |

Why: the colony's wealth is production, and production needs food (turn
time to install M.U.L.E.s) and energy (every non-energy M.U.L.E. uses a
unit). The original computers plan on buying what they lack from the store;
the spoiler, with its own energy crop and the money its land saves (no
M.U.L.E.s to buy), empties the store every round and sits on it. The others'
turns shrink, their M.U.L.E.s go dark, they install fewer (29 M.U.L.E.s at
the end instead of 42) and they sell less. The two tactics need each
other: hoarding without the idle land runs out of money, idle land without
the hoarding only removes its own production. The dramatic-sounding tactics
(burning money, bidding up land, hogging the last M.U.L.E.s) move a few
hundred dollars - the money is small next to a colony's production.

For humans: a human in a spoiler's game meets the same empty store - fewer
food and energy units to buy, shorter turns when short of food, and M.U.L.E.s
switched off; stock food and energy before the auctions and grow your own.

### Helper: tactics and results

The helper is the genome strategy (every genome gene trainable) with
colony-minded tactics on top (`helper.SPACE`): **produce what the colony
lacks** (`colony_weight`: before each install it forecasts the colony's
food, energy and M.U.L.E. balance and raises its taste for the goods that
will be short), **share the surplus** (food/energy above its safety stock at
the store's bid, short players first, no squeeze), **feed the store** (its
smithore to the store while the store has fewer than `mule_target`
M.U.L.E.s), **fair play** (no corners, speculation or land bluffs) and **fill
the land** (a M.U.L.E. on every plot first). Training started from the
champion's genes.

The search kept `colony_weight` and switched the four others off: they did
not change the colony total - what a helper gives the others it loses
itself (the colony total is the sum of the scores, and selling cheap only
moves money between players). The shipped `helper` has them on (same
colony total, a bit more for the others); `helper_2` was the evolved one
(removed 2026-12, with `spoiler_2`: the game keeps one spoiler and one helper).

| Tournament, 1 + 3 originals | colony total | failed | its own score | the others' mean |
|---|---|---|---|---|
| 4 originals | 69,697 | 18% | 17,397 | 17,433 |
| helper (switches on, 250 games) | +6,200 (+9%) | 5% | ~25,000 | +100 |
| helper_2 (evolved, 350 games) | +5,800 (+8%) | 6% | 24,632 | -200 |
| p:champion, for comparison (120 games) | +625 (+1%) | 14% | 22,772 | -1,529 |

(helper_2's 200-game row: 69,697 -> 76,295, s.e. 1,071; failed 18% -> 6%;
it wins 66% of its games. Ablation of `colony_weight`: -260, within noise.)
Standard (120 games): +511 (+1%; failed 82% -> 76%; food shortage rounds
5.0 -> 3.1, energy 4.7 -> 2.4) - trained on Tournament only. With the
cunning computer (100 games): +2,541 (+4%), and the cunning player's win
rate drops from 89% to 57% (the helper takes the market share it used to
win).

Why the helper beats the champion for the colony: both are strong farms, but
the champion's gains come largely out of the other players (corners,
squeezes, contested land: the others lose $1,500 each), the helper's from
production the colony did not have - the goods it was going to be short of.

### Notes

* Both walk the goods-auction board exactly as their plan says (no
  temperament, `mods/smart_ai/motion.py`): with the temperament's
  dawdling (added while they were being trained) the spoiler did -22,900
  instead of -32,800 and the helper +4,000 instead of +7,100 (40 paired
  games each) - their trades are their tactics.
* Speed: the runs started on the Python fast path at ~3.4 games/s (spoiler
  tables, 160 games / 45-50 s) and ~1.8 games/s (helper tables); restarted
  on the C engine with the valuation caches: 5-6 games/s and ~3 games/s on a
  quiet machine (both dropped to ~2.2 / ~1.3 when the other agents' runs
  filled all 8 cores at normal priority).

### After the food-need fix, and the neural track

With the sim's food need fixed (it was raised twice in rounds 4 and 8), the
Adaptive Champion re-validated on fresh seeds 230000+ (set-2 tables, 320
paired games): 52.8% wins at the mixed tables, 89% against 3 originals,
level with the cunning computer (+0.87 +- 0.72 for cunning), ~20 win points
above Contender, Power Lord and Champion. A small network steering the
Adaptive Champion's genes once a round (`strategies/neural.py`, 34 inputs,
trained by evolution strategies with `tools/train_neural.py`) did not beat
its body on held-out games in the ~11,000 games it got, so it is not shipped;
see the README.
