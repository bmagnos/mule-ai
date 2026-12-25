# Developer notes

How the code is organised and the conventions it follows. For the rules of the
game see [RULES.md](../RULES.md).

## Principles

* **Modern, readable Python.** Classes and dataclasses, enums, type hints,
  small functions with descriptive names, docstrings that explain the game rule.
  No NES machinery in game code (no RAM addresses, registers, banks, NMI) and no
  one-function-per-original-routine.
* **Same game.** The original is the spec. Read it in the disassembly and run
  it with the reference tools in `../mule-python/tools/` (`original_game.py`
  runs the original headless with scripted input and can log its state). Take
  numbers, formulas, tables, timings (in frames) and screen layouts from there.
* **Randomness** comes only from `colony.rng` (`world/rng.py`, the original's
  lagged-Fibonacci generator). Draw random numbers in the same order the
  original does and the same input gives the same outcomes.
* **Tests** live in `tests/test_<area>.py` and must run without the original.
  Comparisons against the original live in mule-python.
* **Changes beyond the original are mods** (`mods/`, see [Mods](#mods)). The
  core with no mods on is the original; every comparison runs that way.

## Headless runs

```python
app = App(headless=True, pads_script=[[0x80, 0, 0, 0]] * 10)
app.switch_to(TitleScene(app))
app.run(frames=600)            # or app.step(), app.run_until(lambda: ..., limit)
app.screenshot("title.png")    # 256x240 PNG
```

    python main.py --headless --frames 600 --pads pads.json --screenshot end.png

A pads file is JSON (`[[p1, p2, p3, p4], ...]`, one entry per frame) or text
(one line per frame, hex with `0x`/`$`), in the game's bit order: `$80` A,
`$40` B, `$20` Select, `$10` Start, 8 Up, 4 Down, 2 Left, 1 Right.

## Engine

`mule_game/engine/`: `App` (window, 60 fps loop, input, sound, headless runs),
`Screen` (the picture), `Scene`, `Pads`. `mule_game/assets.py` loads the
original's data by region name (`graphics`, `picture`, `stored_screen`,
`metasprite`, `table`, `song`, `sample`; all cached). Region names say what
the data is (`pic_map_mountain_owned_3`, `pic_price_line_bid_row4`); the
original's address is a source note, never the name.

**Configuration.** The original's numbers and text are not read from ROM tables but
from the TOML files in `mule_game/config/`, loaded by `mule_game/config`
(`config.rules()`, `config.animation()`, `config.palette(name)`,
`config.player_colors()`, `config.text(name)` / `config.text_position(name)`,
`config.get(file, section, key, ...)` for any single value, and `by_good` / `by_difficulty` to turn their
`food = ...` / `beginner = ...` keys into `Good` / `Difficulty` dicts):

* `rules.toml` - money, goods, prices, timings, event sizes, land yields
  (read by `world/planet.py`, `store.py`, `production.py`, `auction.py`,
  `events.py`, `scoring.py` and `scenes/town_world.py`; most into module
  constants, the ones mods change when used: see [Mods](#mods)).
* `palettes.toml` - palette sets by name for `Screen.set_palettes(name)`.
* `animation.toml` - frames of the metasprites in
  `assets/graphics/metasprites.json` for the walking characters, outfit
  signs and clock (read by `scenes/town_sprites.py`).
* `text.toml` - the messages printed from the original's data (by message
  number where the original numbers them), with the column/row of fixed texts.

Keep the values the original's (every key has a comment with its ROM
address); a new number the remake takes from the original belongs there
when it is a rule or a table a modder might want to change. mule-game keeps
only data it uses: the original's other ROM data (tables, texts, pictures the
remake does not use) is in the mule-python reference repository under
`assets/rom_data/unused/`, with descriptive names and descriptions.

Each frame the pads get the frame's buttons, a pending `switch_to` scene takes
over (`leave()` then `enter()`), then `update()` (a scene with
`starts_at_once` switched to during it takes over and updates in the same
frame: where the original goes straight on, e.g. one goods auction to the next,
a status summary to the land grant), `draw()`, the frame's audio
(always generated, even headless or muted, so audio timing never drifts), and
the picture is shown.

**Scenes** subclass `engine.scene.Scene`. Scripted sequences are generators
(`yield` = one frame; `yield from self.wait(frames)`); interactive parts read
`self.pads` in `update()`. Change screens with `self.app.switch_to(...)`.

**Screen** mimics the NES picture: a 64x30 tile background (two screens side
by side), a palette per 2x2-tile area, 32 palette entries, up to 64 sprites
(8 per scanline). It keeps what was drawn until changed. Drawing goes only
through it: `full_screen`, `text` (the game's font, `^` = next row), `number`,
`picture`, `scroll`, `sprite`, `metasprite`, `set_palettes`, `snapshot` /
`restore`, `render()`. The original never fades: it blanks the picture
(`visible = False`) while it loads a screen.

**Full-colour sprites** (used by mods, e.g. Ness in `mods/ness`) are a
separate layer: `register_image_set(name, [ImageFrame(rgba, dx, mirror)])`
once, then draw with `Screen.image` or simply `metasprite(name, frame, ...)`
(same placement: x = left edge, y = bottom row; a `palette` draws a
one-pixel marker in the player's colour under the feet; `flip_x` uses the
frame's `mirror` partner if it has one). Images are painted over the
finished NES picture in `render()` (`behind` hides them behind background
pixels); `render_indices()` and every NES pixel stay exactly as before.
`Screen.scaled_metasprite(name, frame, x, y, scale, palette, flip_x)` draws
a NES metasprite (or an image set) enlarged on the image layer, coloured with
the current sprite tiles and palettes (the species pager mod uses it).

**A mod's pace** (only when a mod asks, `ModSetup.pace`): every `App.step()`
is one frame shown (`app.steps` counts them), and `modding.frame_pace(app,
scene)` says how many of the game's frames it runs, from the scene's
`pace_phase` (`Scene` attribute, None; the phases in `modding.PACE_PHASES`:
land grant, auctions and their status board, a human's walk, a computer's
turn, the production's event, marks and results, a status summary's parade).
They are whole frames (pads, scene switch, `update`; all but the last neither
drawn nor heard, the audio moved on with `Audio.advance_frame()`, the same as
`samples_for_frame()` without making the sound), each with the step's buttons
held (newly pressed only on the first); a fractional pace is carried over. At
`modding.INSTANT` the frames run until the pace changes, every one after the
first with no buttons held: with a window as many as fit in
`INSTANT_FRAME_TIME` per shown frame (the picture as it stands), headless all
in one step; buttons held when it ends read as not held until let go
(`Pads.ignore_until_released`). So the game goes exactly as at 1x for the
same buttons (same decisions, random numbers, picture and music). `frame` and
`power_on_frames` count every frame run (the pads script rows they pass are
not read). The fast_game mod also slows or speeds the turn's clock with the
`turn_clock` adjuster (`TurnState.clock_steps`, the town's and the map's
clocks).

**Watching the computers** (only when a mod offers 0 PLAYERS,
`ModSetup.offer_zero_players`, and it was chosen: `App.watching`): with a
window, `App.run` runs `watch_speed` steps (1, 2, 4 or 8; + and -
change it; each step itself paced by the mod's pace) for each one shown, only the last shown and heard (silent above
1x), so the game is the same frame for frame as at 1x; headless runs are
never sped up. The new speed shows at the top right for `SPEED_TEXT_FRAMES`
shown frames (`App.picture()`, also used by `screenshot`). Select or Start
on controller 1 pauses on any screen (`_watch_pause`, in place of the
Select pause; PAUSED on the picture) and A, B, Select or Start goes on.

**Controller memory** (`engine/input.py`), as the original's `read_joypad`:
`Pads.read(p)` gives the directions held and the A/B/Select/Start buttons
that were up at the game's last look at that controller (`Pads.last_read`,
kept across screens; `poll(players)` reads several, `peek` looks without
counting). A scene that reads only when the original does (menus every 5
frames, the species screen, the land grant every 4, the town street, the
map turn) sets `reads_pads_itself = True` and calls `read` on those frames;
after a frame of any other scene the engine counts every pad as read (the
original's loops read every frame), so a screen's first read compares with
the last look of whichever screen took it. `held` / `pressed` (this frame /
since the previous frame) are for the rest. The auctions still keep their own short memories (they
start with the inputs cleared).

**Select pauses the game**, as in the original's controller routine, but only
where the original's loop actually calls that routine, so it is off by
default: a scene sets `select_pauses = True` (or a property, e.g. only while
the auction's SURPLUS/SHORTAGE blinks). While paused nothing runs and the
picture stays; the first new A/B/Select/Start press from a human ends the pause
and is otherwise ignored. "New" Select is against the last look
(`Pads.peek`), and the pause counts as a look at every human's controller;
a scene that reads only now and then turns `select_pauses` on only for its
read frames (the land grant). `app.power_on_frames` counts every frame, paused or
not (pads scripts and frame comparisons use it).

## World

`mule_game/world/` is plain Python with no screen. Every number comes from the
original; each rule is one function whose docstring states it in game terms.

```python
from mule_game.world import planet, production, events, store, scoring, ai, turn
from mule_game.world.model import Colony, Player, Good, Difficulty

colony = Colony(Difficulty.BEGINNER, players, rng=rng)
planet.new_game(colony)                 # map, money, goods, store, prices
planet.start_round(colony)              # round + 1
store.buy_mule(colony, player)          # -> StoreError or None
store.outfit_mule(colony, player, good) # -> StoreError or None
production.run_production(colony)
events.pick_round_event(colony); events.apply_round_event(colony, event)
store.settle_production(colony); store.build_mules(colony)
scoring.compute_scores(colony)          # scores, ranking, colony rating
```

Auctions: `world.auction.GoodsAuction(colony, good)` / `LandAuction(colony,
plot, seller)` can be stepped without a screen: call `frame(buttons)` once per
frame until `done`; `take_events()` gives what to draw.

**Fast simulation** (`mule_game/sim/`, for the tools that play many
computer-only games): `sim.play_game(seed, difficulty, entrants, species=,
mods=)` plays a whole game headless (see docs/AI_LEAGUE.md). Everything but
the auctions is the core's code as it is; the auctions are
`sim.fast_auction.FastGoodsAuction` / `FastLandAuction`, subclasses of the
core's that keep every decision (the same methods on the same frames, the
same random numbers, the strategies asked at the same points) and drop what
only shows: no events, no trader figures, the status bars and the declaring
clock without frames (nobody can act then), the board and the clock as
per-frame methods, and the frames on which the auctioneer only waits run
as countdowns (in bulk when nothing but counters change, the clock's ticks
worked out at once). In the goods auction the trading is a plain method
(`_trade_flat`: the auctioneer runs the frames itself instead of yielding
to the job loop) and the waiting frames are one loop on local variables
(`_fused`); with only original computer players their buyers' moves are
written out (`_computer_moves`). They copy a few of the core's methods
(`_trade`, `_try_trade`, `_trading`, `_after_trade`, `_stop_messages`,
`_computer_moves` / `_computer_buyer_move` / `_computer_seller_move`,
`_draw_lines` as `_place_lines`, `_board`, `_board_countdown`, `_clock`,
`_draw_timer`, `_update_price` / `_y_to_price`, `_mark_in_market`,
`_find_best_bid_and_ask`, `_set_buyer_limits`, `_set_allowed_moves`,
`_apply_moves` (its goods branch), `_goods` / `_set_goods` /
`_store_stock`, `_Jobs.frame` in `run`, the status and declaring changes):
**a change to those in world/auction.py must be made there too**. The same
holds for the original computers' valuations copied in `sim/fast_ai.py`
(`ai.forecast_values` with `_simulated_prices`, `production.produce`
simulated, `plot_output`, `plot_good_value`, `best_good_for_plot`,
`best_mule_move`, `score_land`, `land_auction_values`, the store's
`update_food_price` / `update_energy_price` /
`update_smithore_and_crystite_price`, `Colony.holdings`) and
`sim.game.development_turn` (`ai.development_turn`, `TurnClock.tick`) - `python tools/check_fastsim.py` plays games both ways and
compares the colony after every step (it must say "0 differ"). The tools
use the fast path by default and the core's
auctions with `--slow`.

**Approximate auctions** (`mule_game/sim/approx/`, training only):
`play_game(..., mode="approx")` (or `MULE_SIM=approx`, or the tools'
`--sim approx|hybrid`) plays the rest of the game as it is but the goods
and land auctions as approximate models driven by the players' own plans
(`approx/goods.py`, `approx/land.py`, numbers fitted in `approx/model.json`)
with their own random generator - not the exact game of the seed, not
replayable against it. Its records carry `"sim": "approx"`. It reads the
strategies' auction state (`_strategy_state`: the `Plan` from
`plan_goods`, the land `bluff`) and copies the fast path's status screen:
a change to a strategy's `Plan` or to the core's status/declaring must be
checked there too (`python tools/check_approx.py auctions` / `games`;
docs/AI_LEAGUE.md, "Hybrid simulation").

**C engine** (`mule_game/sim/c_engine/`, an option beside the Python fast
path, for the simulation tools only - the game itself never uses it):
`auction.c` is the goods auction's trading (`FastGoodsAuction._trade_flat`
with everything it calls) and the whole land auction of a colony plot
(`LandAuction._auctioneer` as `FastLandAuction` runs it), frame by frame;
`mule_engine.h` the state they share with Python (the fields carry the
Python attribute names); `__init__.py` the wrapper (cffi, ABI mode):
`CGoodsAuction` / `CLandAuction` copy the auction and the colony into the
C state, run it, and copy everything back. The random generator's table,
positions and count go in and out, so Python and C draw one sequence. A
seat with a mod strategy is asked from C through a callback at the same
point as in Python (`goods_move`, `land_auction_move`,
`land_auction_limit`); during the C run the auction object's class is
swapped to a "live" subclass whose attributes read the C state, so the
strategy sees exactly what it would see in Python. Selected by
`play_game(..., engine="c")` (internally `fast="c"`) and by the tools'
`--engine c`, which is their default; without the built library it plays
the Python fast path and says so once. Not covered (they run the Python
way): a plot a player sells, auctions with other than four seats, a trace
callback on a land auction (a goods auction's trace gets only the "unit"
notes).

Build: `powershell -ExecutionPolicy Bypass -File tools\build_c_engine.ps1`
(WinLibs GCC, default `%USERPROFILE%\winlibs\mingw64\bin\gcc.exe`, `-Gcc` for
another; put on PATH only inside the script). The DLL is a build output
(`.gitignore`), never committed; nobody needs a compiler to play.

Keeping it in step: **the C code mirrors the Python methods named in its
comments (the fast path's mirrored methods listed above, plus LandAuction's
`_auctioneer`, `_land_step`, `_find_highest_bid`, `_leader_at_top`,
`_land_computer_moves`, `_land_leader_move`, `_set_spendable`,
`_set_buyer_limits`, `_sold`, `land_price_adjusted`, and FastLandAuction's
`_board_step`). Any change to those must be made in `auction.c` too**, the
library rebuilt, and `python tools/check_fastsim.py --engine c` run (it plays
each game with the core's auctions, the Python fast path and the C engine
and compares all three after every step; it must say "0 differ").
`tests/test_c_engine.py` (skipped when the library is not built) checks the
shared generator and a few games. If the C state gains a field, bump
`VERSION` in `__init__.py` and `mule_engine_version()` in `auction.c`;
besides, the loader compares the shared structs' sizes (`mule_engine_layout`)
with the header's and refuses a library built from another header (games
then run in Python) - a header edited but not yet rebuilt once crashed the
tools with garbage seat slots. The
build moves a library a running simulation still has open aside
(`mule_engine.<time>.old.dll`, removed by a later build) - Windows does not
let it be overwritten.

**The mods' strategies in C** (`traders.c`, `planner.c`; `traders.py` and
`kernels.py` fill them in): with the C engine the strategies it knows move
in C, without a call back into Python, and the cunning computer's
development planner runs in C - the same results (same statements, same
order; Python floats are C doubles, `x ** y` is the C runtime's `pow`
(ucrtbase on Windows, as Python's), integers stay integers). Mirrored:

* `mods/ai_personalities/strategies/strategy.py` `GenomeStrategy.goods_move`,
  `_sell`, `_buy`, `_lean`, `land_auction_move`, the module's `price_at`;
  `helper.py` `HelperStrategy._sell` (used by `SpoilerStrategy` and
  `HelperStrategy`, which inherit the rest);
* `mods/smart_ai/goods_auction.py` `GoodsTrader.move`, `_sell`, `_buy`,
  `_lean`, `_first_squeezer`, `ShortageSqueeze.target`, `price_at`,
  `seller_step`, `buyer_step`, `shortfall`, `BidWatch.observe` / `holds`;
  `mods/smart_ai/motion.py` `mix32`, `hash_of`, `unit`, `Walker.step` /
  `_stagger` / `_trade_in_reach` / `_level_neighbour_moves` / `lean` /
  `ticks_left` (the Temperament and the game seed are drawn in Python, in
  `plan_goods`; what the Walker and the BidWatch keep is copied in and back);
  `mods/smart_ai/land_auction.py` `LandBluff.move`, `_lead`, `_drop`;
* `mods/smart_ai/planner.py` `Farm.per_round`, `cost` (the whole-dollar
  table), `value`, `climb`, `plan` (`Farm._output` and `market.PriceCurve`
  come in as tables the Python functions fill);
* `mule_game/sim/fast_ai.py` (the fast copy of `world/ai.py`) `_holdings`,
  `_forecast`, `forecast_values`, `_points`, `_worth`, `_best_good`,
  `score_land`, `best_mule_move` (`ai.c`: the original computers'
  development turns and land grant; the fingerprints also cover the core's
  `world/ai.py` functions they copy, the store's price updates,
  `production.produce` and `Colony.holdings` - a core edit sends them back
  to Python until `ai.c` is brought up to date; more than 8 players stay
  Python);
* `mule_game/world/production.py` `produce` / `plot_output` /
  `clamp_output` / `switch_off_mules` / `run_production` with
  `sim/game.py` `reveal_draws` (`ai.c` `mule_ai_produce`, through
  `game.c_production`), and `world/planet.py` `spread_crystite` /
  `crystite_diamonds` (`mule_spread_crystite`; fingerprint group
  `production`);
* `mods/ai_personalities/strategies/valuation.py` `expected_units`,
  `Needs.food_short` / `energy_short`, `forecast_price`,
  `surplus_unit_price`, `unit_values`, `mule_value_per_round`, `best_use`,
  `plot_worth`, `layout_bonus`, `can_mine` (`genome.c`), and with `smart`
  set the same of `mods/smart_ai/valuation.py` (+ `clamp`,
  `learning_spillover`, `market.forecast_price`); the colony comes in as a
  view made once per Holdings (the callers make one per decision), the
  supply and demand, the crystite bases (`crystite.expected_level`) and the
  Needs worked out by the Python functions; with a mod adjusting plot
  output (`plot_output`, `plot_production`, `max_output`) it all stays
  Python.

The plans (`plan_goods`), the limits (`land_auction_limit`), the
valuations behind them and every other strategy stay Python. A strategy
class that overrides one of the mirrored methods is recognised as not
mirrored and runs in Python, and so is a mirrored function whose source has
changed since it was mirrored: `c_engine/mirrors.py` keeps a fingerprint of
each one's source; a changed one leaves its group (genome goods / land,
cunning goods / land, planner) to Python with a notice - the games stay
right, only slower. After mirroring the change in C, print the new
fingerprints with `python -m mule_game.sim.c_engine.mirrors` and paste them
into `MIRRORED` (`tests/test_c_engine.py::test_mirrored_python_is_unchanged`
skips with the list while any differs). **Any change to a mirrored function must be
made in its C twin too** (and to what `traders.py` / `kernels.py` pass in,
if it reads a new gene or constant), the library rebuilt, and
`python tools/check_fastsim.py --py-strategies` run (each game with the C
engine twice: the strategies in Python, the reference, and in C, compared
after every step; it must say "0 differ"); `tests/test_c_engine.py` has a few
such games and checks every planner decision of a few games. The game
itself never uses any of it (the kernels are on only while
`play_game(..., engine="c")` / the tools' `--engine c` play; `traders.py`
only looks the mods up in `sys.modules`).

Two of the original's quirks are kept on purpose: food M.U.L.E.s' outfits do
not count in the land score, and the computer players' forecast leaves every
plot's `production` at its simulated value.

## Scenes and the round flow

`scenes/rounds.py` is the table of contents (`start_game(app)`,
`continue_game(app)`): new game -> landing -> status #0 -> each round: land
grant -> land auctions -> a `DevelopmentTurnScene` per player in turn order ->
production and round event -> goods auctions (smithore, crystite, food,
energy) -> M.U.L.E. building and scores -> status. After the last round it
returns to the title; a starved colony starts over. Mods may add to a round
(`ModSetup.at_round_end`: before the scores; `between_rounds`: a screen
after the status; `add_auction`: an auction after the energy auction;
`add_town_door`: a building in town). The example is `mods/colony_stock`:
`market.py` the price model, the crash and the shares (state in
`colony.mod_state["colony_stock"]`, its own `random.Random` seeded from the
planet), `share_auction.py` the share auction (a `GoodsAuction` subclass
with shares as the good, added with `add_auction`; `sim.game` plays it with
`_run_slow`), `traders.py` the computers' bids and borrowing, `scenes.py`
the auction's screen and the BANK (`add_town_door`); shares count in the
goods line through the `goods_score` adjuster, and the fundamental value is
worked out without them (no feedback). Its bank (`bank.py`): loans in the
same state, from a pool of funds that follows the market, installments at
`at_round_end`, debts through the `debt_score` adjuster (`PlayerScore.debt`,
taken off `total`; the status screen prints a DEBT line on the block's
empty fifth row only when it is not 0), the overdraft through the `credit`
adjuster, the price, rate and funds in the status message
(`status_message`).

**A mod's building in town** (`add_town_door`, a `modding.ModTownDoor`).
`town.street_buildings()` puts it in the row after the building named by
its `after` (corral, pub, land office, assay office): the street is one
building (0x20 street positions, 8 tile columns, 64 pixels) longer, the
buildings after it move one along, and every difficulty's `scroll_max` is
64 pixels more, so all of the original street stays in reach.
`TownScene.build_mod_buildings` (after `draw_street` loads the two screens)
widens the background grid (`Screen.set_background_grid`) with a copy of
the left neighbour's facade and door, and writes the mod's `sign` (two
lines, 6 letters) on its sign plate with letters made from the font into
free cells of the town's tile sheet (`Screen.set_background_tile`, from
0xD0); `exit_town` gives the grid its old size back. The player walks up
into its door like the others (`shop_in_front` over `self.buildings`);
leading a M.U.L.E. gets NO MULES ALLOWED unless `allows_mule`; otherwise
`visit(town, door)` runs as the street's script (`open_door`,
`popup_screen`, ..., `draw_street`, `close_door`). With no such mod
`self.buildings` is `BUILDINGS` and nothing is redrawn.

**A mod's auction** (`add_auction(make, scene)`): after the four goods
auctions `rounds` plays `scene(app, auction, then)` for each
`make(colony)` that is not None (`modding.mod_auction_scenes`), and
`sim.game` runs them with `_run_slow` (`modding.mod_auctions`).

**Money below $0** (a mod's `credit`). Wherever the core asks "can the
player pay?" it asks `store.spendable_money(colony, player)` (money +
credit): `store.buy_mule`, `store.outfit_mule`, the town's outfitters,
`DevelopmentTurnScene.build_on_plot`; the goods and land auctions take
`credit[p]` once at their start (`GoodsAuction.__init__`) and use
`_purse(p)` (money + credit) for a human's spendable money and the
"can the buyer pay" test of `_try_trade`; `_set_money` keeps a negative
amount (16 bits otherwise, as the original). Money paid in (`events.paid`:
good events, the pub, the wampus) keeps 16 bits only when the result is not
negative. A bad personal event still needs the money (`events._pay`).
`Screen.number` keeps a negative number's minus sign (the font has one).
With no mods the credit is 0 everywhere: every check is the original's.
The fast, approximate and C auctions know no credit: `sim.game.has_credit`
makes `run_goods_auction` / `run_land_auction` play the core's auction when
any player has credit (colony_stock gives computers none, so the
simulations stay fast).

* `title.py`, `setup.py` - title, player count, difficulty, colour and species.
* `development.py`, `town.py`, `town_world.py`, `town_sprites.py` - a
  development turn on the map and in town (corral, outfitters, pub, land and
  assay offices, the wampus, computer turns).
  Timing of a development turn, as in the original (frame-exact against the
  recording with `../mule-python/tools/compare_town.py`): the map clock takes 2
  units every 61 frames; the town clock 1 unit each 60 frames its task runs. A
  recording stops everything (script, animation, clocks) while it plays, and
  what follows it in the script happens afterwards. While a screen is built the
  picture is off (town 16 frames, map 14, corral 5, text pop-up 1, street 6) and
  the game is busy for all but the last of those frames. Text pop-ups pause
  every other task (the clock too); the corral screen does not. Select pauses
  (`select_pauses`; in town any button ends the pause). Every turn starts by
  rebuilding the map (picture off 14 frames in round 1, more as plots are owned: `map_build_frames`; then 4). Buttons in pop-ups and
  the lead-in count as pressed when not down at the previous look (the
  original's `read_joypad`), not the previous frame. The map turn keeps the
  controllers' memory itself (`reads_pads_itself`): the original looks only
  in the walk loop (every frame) and in the turn's lead-in and the wampus
  message (every 10 frames), so a button still down from a computer's
  lead-in does not start the next turn. The wampus hides where it would sit
  on a plot marker, but the original looks at sprite number <plot index>
  instead of 19 + index: it finds the marker of the plot 19 before
  (`wampus_blocked`). One fit is left: walking straight into a shop door
  costs the town clock one more frame.
* `land_grant.py`, `production.py`, `events.py`, `status.py`, `arrival.py`,
  `map_view.py` - the other round screens.
* `auction.py` - goods and land auction screens.

## Mods

`mule_game/modding.py`. A mod is a package `mods/<id>/` with a manifest
`mod.toml` (`title`, `description`, `version`, `default`, `[settings.<key>]`
tables) and `setup(mod: ModSetup)` in its `__init__.py`. Which mods are on
is decided per App: `App(mods=["ness"], mod_settings={...})` (default: none)
or `app.set_mods(ids, settings)`, which call `modding.activate(ids,
settings)`: it imports each mod (in `discover()` order, by folder name) and
runs its `setup`, replacing whatever was on before.
`modding.deactivate()` is the original again (the tests' `conftest.py` does
that around every test). `App(classic_species_screen=True)` keeps the
species pager off whatever is chosen: every run that replays the original's
recorded input (the mule-python tools) must use the original's grid, and
headless runs have no mods unless asked, so those tools are unchanged.

The hooks a mod's `setup` may use (`ModSetup`), and where the core asks:

| Hook | What it does | Where the core asks |
|---|---|---|
| `add_species(ModSpecies)` | a new species, numbered 8, 9, ... in the order added | `modding.extra_species()`, `modding.mod_species(species_or_number)` in `setup` (grid: Start points at it; `description_lines`, `place_species`, the spoken name), `town_sprites.map_standing` / `map_walking` / `player_street_graphic`, `town_world.species_speech` |
| `replace_scene(name, factory)` | a screen of its own; names in `modding.REPLACEABLE_SCENES` (now `"species_pick"`: `factory(app, state, player)`) | `modding.scene(name, default)` in `setup.species_pick_scene` |
| `override_config(file, values)` | `{section: {key: value}}` merged over `mule_game/config/<file>.toml` | `config.load(file)` (and so `config.rules()`, `config.get`) applies `modding.apply_config_overrides` (merged once, kept until the mods change) |
| `adjust(name, fn)` | a number the core works out passed through `fn(value, *context)`; several mods' functions run in load order. Names in `modding.ADJUSTABLE`: | `modding.adjusted(name, value, *context)` at: |
| | `plot_output(units, colony, plot, good, owner_number, estimate)` | `production.plot_output` (real production and the computers' estimates; before the spread and the cap) |
| | `mule_price(price, colony, player)` | `store.mule_price` (buying and returning at the corral, the corral's price display, the computers' purchases) |
| | `pub_winnings(win, colony, player)` | `events.gamble` |
| | `wampus_reward(reward, colony, player)` | `events.catch_wampus` |
| | `personal_event_money(amount, colony, player, event, bad)` | `events.personal_money` (personal events that pay or cost money) |
| | `wampus_spot(spot, colony)` | `events.place_wampus` (every time the wampus hides) |
| | `wampus_graphic((name, frame), colony)` | `DevelopmentTurnScene.draw` |
| | `wampus_shows(shows, colony, player, catches_this_turn)` | `DevelopmentTurnScene.wampus_seen` (drawing the wampus, catching it, its blink sound); `catches_this_turn` is `TurnState.wampus_catches`. A hidden wampus keeps blinking and moving unseen, so the random numbers drawn are those of a player who does not catch it |
| | `wampus_visible_time(steps, colony)` | `DevelopmentTurnScene.wampus_visible_time` in `wampus_task`: wampus steps (12 frames) it stays in sight each time it blinks in (the original: 1-4); at least 1 |
| | `wampus_hidden_time(steps, colony)` | `DevelopmentTurnScene.wampus_hidden_time`: steps out of sight before it may blink in again (in `wampus_task` 4-7, at the end of `introduction` and `wampus_caught` 0-63, and 4 after a `wampus_dodge`); 0-255 |
| | `wampus_catch_area((left, right, top, bottom), colony)` | `DevelopmentTurnScene.near_wampus`: the player touches the wampus where `x + left <= player x < x + right` and the same for y (the original: `WAMPUS_CATCH_AREA` = (-4, 8, 0, 5)); it does not blink into sight there either |
| | `wampus_hiding_place(spot, colony, player_xy)` | `DevelopmentTurnScene.place_wampus`, after `events.place_wampus` (and so after `wampus_spot`): may move it elsewhere knowing where the player is (`player_xy` None: in town). `events.wampus_spots(colony)` lists every hiding place without drawing random numbers |
| | `wampus_dodge(None, colony, wampus_xy, player_xy, seen)` | `wampus_task`, each wampus step after the touch test: an `events.WampusSpot` it slips away to (out of sight, then hidden for `wampus_hidden_time(4)`), or None (the original) |
| | `crystite_price(price, colony)` | `store.update_store_prices` (the round's real price update only, not the computers' forecasts) |
| | `crystite_forecast(price, colony)` | `ai.forecast_values` (the crystite price the computer players expect) |
| | `plot_production(units, colony, plot)` | `production.clamp_output` (after the random spread, before the cap; real production and forecasts) |
| | `max_output(units, colony, plot)` | `production.clamp_output` (the cap for that plot's M.U.L.E.) |
| | `land_score(land, colony, player)` | `scoring.player_score` |
| | `goods_score(goods, colony, player)` | `scoring.player_score` (e.g. `colony_stock`'s shares at the market price) |
| | `debt_score(0, colony, player)` | `scoring.player_score`: `PlayerScore.debt`, taken off `total` (ranking, colony total, rating); `StatusScene.print_scores` shows a DEBT line when not 0 (`colony_stock`'s loans) |
| | `status_message(message, colony)` | `scoring.compute_scores`: the message scrolled under the status screen (`colony_stock`: the share price, the bank's rate and funds) |
| | `credit(0, colony, player)` | how far below $0 the player's money may go: `store.spendable_money` (corral, outfitters, buildings), `GoodsAuction.__init__` (`credit[p]`, goods and land auctions; `sim.game.has_credit` then plays the core's auctions). `colony_stock`'s overdraft: humans only |
| | `trade_pace(1, colony, good)` | `GoodsAuction.__init__`: how many times faster an auction runs (no mod uses it now): the countdown to each unit and the pause after it, and the clock's ticks, are divided by it, and the board steps the traders every `board_period` frames (8 in the original, plus the board's own 2; at most a step every 4 frames). The land auction (a `GoodsAuction`) asks it with good 0 and walks and ticks faster too. The fast and C auctions keep the original's pace, so `sim.game.play_colony` uses the core's when it is not 1 |
| `add_building(ModBuilding)` | a building players put on their own plots; its id is kept in `Plot.building` | `modding.buildings()` / `modding.building(id)`: `DevelopmentTurnScene.build_on_plot` (a human presses Start on the map: price, `refusal`, pay), `MapScene.draw_buildings` (its `image` over the plot on every map screen), `ai.next_development_action` (phase "build" after the M.U.L.E. moves: `computer_choice`, one building a turn, an action of kind "build" / `ai.BuildOnPlot`) |
| `pace(fn)` | run the game faster on screen: `fn(app, scene)` gives the game frames per frame shown (1; a float; `INSTANT`) from the scene's `pace_phase` (`PACE_PHASES`); several mods' paces multiply | `modding.frame_pace(app, scene)` in `App.step` (see [Engine](#engine): a mod's pace) |
| `offer_zero_players(speed)` | the player menu offers only 0 PLAYERS (`watch_computers`): every seat a computer, the game watched; the last mod to say wins | `modding.zero_players()` (a `WatchMode`, None with no mods): `setup.PlayerCountScene` (0 PLAYERS the only item; it sets `App.watching`, no controller check), `DifficultyScene` (0 humans: straight to `start_first_round`, no colour or species screens), `StatusScene.wait_for_everyone` (the scores wait for controller 1's A or B), `App` (`watch_speed` / `change_watch_speed`: 1, 2, 4, 8 frames run per frame shown, + and - in the window; `_watch_pause`: Select or Start pauses on any screen; `picture()`: the speed or PAUSED on the picture), `OpponentScene` (its header and PLAY line; with 8 computers ALL and PLAY a row apart). `TitleScene` turns `App.watching` off |
| `computer_strategy(fn)` | computer players that decide for themselves: `fn(colony, player)` gives a `modding.ComputerStrategy` for that computer (or None: the original) | `modding.computer_strategy(colony, player)` (None for humans and with no mods), asked first at: `ai.land_grant_targets` / `ai.pick_best_plot` (`land_grant_plot`), `ai.best_mule_move` (`mule_move`), `LandAuction._set_spendable` (`land_auction_limit`), `LandAuction._land_computer_moves` (`land_auction_move`), `GoodsAuction._declare` after the original's plan (`plan_goods`: role and wants), `GoodsAuction._computer_moves` and its only-buyers / only-sellers branches, also while units change hands (`goods_move`), `ai.next_development_action` after the installs on Tournament (`assay_plot`: the plot to have sampled next, or `PASS`), `planet.new_game` before the starting money (`species`: the species the computer plays as - `modding.computer_species(colony, player)`; with no mods the original's Mechtron); the auctions keep them in `auction.strategies[p]` |
| `offer_opponents(*Opponent, default=fn)` | kinds of computer opponent for the opponent screen (`scenes/opponents.py`, after the last human's species, before the first round; only with a mod offering some, never headless unless `app.choose_opponents`): `modding.Opponent(id, name, description, stars, species, note, order)`; `default(colour)` the id the mod's settings give that seat (None: not this mod's) | `modding.opponent_options()`, `modding.default_opponent(colour)` (first mod in load order, else `"original"`); the screen stores `{colour: id}` in `colony.mod_state["opponents"]` (`modding.set_opponents`, kept by `planet.new_game` via `modding.kept_state`) and remembers it in `[opponents]` of the settings file (`save_opponents` / `load_opponents`: with the default it was chosen against, so a changed setting wins). The rule for strategies: `modding.opponent_choice(colony, player)` gives the seat's id (or None: no screen, use the mod's own settings by `modding.player_colour(player)`); a mod plays a seat only if the id is one it offered (`ai_personalities`: personalities, `"random"` and - unless `smart_ai` is on by itself - `"cunning"` through `smart_ai.install`; `smart_ai`: `"cunning"`), `"original"` is no mod's. The screen lists every computer seat (4-8; with more than 4 a line apart, seats 5-8 in the extra sprite palettes) |
| `use_map(PlanetMap)` | new games are played on that planet (`world/maps.py`; see [Maps](#maps)); the last mod to say wins | `modding.planet_map()` / `map_shape()` in `setup.PlayerCountScene` (kept in `SetupState.planet_map`, then `Colony.planet_map` and `Colony.shape`); `planet.new_game` asks the map for the plots |
| `seat_players(n)` | a bigger colony: 4-8 seats, the humans first and the rest computers; the last mod to say wins | `modding.colony_players()` in `setup` (the player-count menu offers 1..n, colours and species for n seats, `assign_computer_players`, `create_colony`) |
| `colony_size(players, columns, rows)` | both of the above with the original's generator on a bigger map (`maps.nes_planet`) | - |
| `at_round_end(fn)` | `fn(colony)` once a round, after the goods auctions and the store's M.U.L.E. building, just before the scores; world only, never `colony.rng` (a mod keeps its own generator in `mod_state`) | `modding.round_ended(colony)` in `RoundFlow.steps` (scenes/rounds.py) and `sim.game._play_colony` (so the simulations play it too) |
| `add_auction(make, scene)` | an auction of the mod's after the energy auction each round: `make(colony)` gives a `GoodsAuction` (or None: not this round), `scene(app, auction, then)` its screen | `modding.mod_auction_scenes(app, then)` in `RoundFlow.steps`; `modding.mod_auctions(colony)` in `sim.game._play_colony` (played with `_run_slow`) |
| `add_town_door(door)` | a building of the mod's in town (`modding.ModTownDoor`: `after`, `sign`, `allows_mule`, `visit(town, door)`), entered like the others | `modding.town_doors()` in `town.street_buildings` (`TownScene.buildings`, `scroll_max`, `build_mod_buildings`, `try_door`); see "A mod's building in town" above |
| `between_rounds(factory)` | a screen of the mod's after each status summary but the last (not when the colony failed), before the next land grant: `factory(app, then)` gives a Scene (or None), which calls `then()` when done | `modding.between_rounds_scenes(app, then)` in `RoundFlow.steps` (the simulations have no screens) |
| `settings` | the player's settings, `{key: value}` (every setting the manifest declares) | `modding.settings(mod_id)` |
| `path(*parts)` | a file in the mod's folder | - |

**Settings.** A manifest's `[settings.<key>]` tables become
`modding.Setting`s (`ModInfo.settings`, in file order): `type` "int"
(`min`, `max`, `step`), "choice" (`choices`, numbers or words), "bool" or
"map" (one of the preset maps, `world/maps.py` `presets()`: the mods screen
shows a chart of it and A opens the map page with its picture);
`default`, `label` (the mods screen shows 14 characters), `help` (a line
under the settings) and `format` (how a number is shown, e.g. `"${}"`,
`"1 IN {}"`); `hidden = true`: not on the mods screen (tools, tests and the
command line still set it; the screen keeps it at its default);
`detail = "opponents"` on a choice of opponent ids: A on it opens the
opponent page, each choice's name, stars, species and description from the
mod package's `catalogue()` (`modding.catalogue(info)`). A manifest's own
`hidden = true` keeps the whole mod off the list (`smart_ai`: the
Opponents mod, `ai_personalities`, offers its cunning computer), and
`replaced_by = "<id>"` turns that mod on instead when a remembered choice
has the hidden one on. `ModSetup.is_on(id)` tells a mod's `setup` whether
another mod is turned on with it (`ai_personalities` installs the cunning
computer itself only when `smart_ai` is not on). `Setting.moved(value, ±1)` is Left/Right (ints stop at their
ends, choices and on/off go round), `show(value)` the text, `parse(text)`
the command line's value. A bad manifest (unknown type, a default that is
not allowed) is an error at discovery. The choice is saved by
`modding.save_choice(ids, path, settings)` as

```toml
enabled = ["golden_wampus"]

[settings.golden_wampus]
reward = 1500
chance = 8
```

(every mod's settings, on or off); `load_choice` / `load_settings` read it
back (values no longer allowed fall back to the default).
`modding.parse_mods_arg("golden_wampus:reward=2000:chance=5,terrain")` is
`--mods`: `(ids, settings)`, ValueError for an unknown mod, setting or
value.

`ModBuilding` (subclass it) has `id`, `name` (messages), `image` (a
full-colour image set) and `offset` (where it stands on the plot), and
`price(colony, player)`, `refusal(colony, player, plot)` (a message, or
None) and `computer_choice(colony, player)` (the plot a computer builds on
now, or None). What a building does is the mod's own `adjust` functions
(the factory: `plot_production`, `max_output`, `land_score`). Mods keep
state between rounds in `colony.mod_state[mod_id]` (reset by a new game).

`ComputerStrategy` (subclass it) overrides only what its computer decides
differently; every method returning None leaves that decision, and the
random numbers it draws, to the original. A move is `UP` / `DOWN` /
`STILL` of world/auction.py (the core ORs in what the board allows, as for the
original's moves); `mule_move` returns `(plot, good)` or `PASS` (nothing
more this turn). The smart computers (`mods/smart_ai`) are the example: one
module per group of tactics (`development`, `land_auction`,
`goods_auction`, `valuation`), a model of the market (`market`: everyone's
production -> the store's next prices, the pirates' odds, what a mineral
kept is worth), a whole-farm development planner (`planner`: the exact
production rule searched over outfit plans), and `tuning` (constants found
by `tools/tune_smart_ai.py`, kept in `tuned.json` in the mod's folder). The
research behind it and its measurements: docs/AI_STRATEGY.md.

`ModSpecies` (subclass it) has `name`, `description` (5 lines of the species
screen), `speech` (a recording, or None: nothing said), and the graphics
`pose(direction, step)` (species screens), `street_graphic(direction,
moving, frame_count)` (town, auctions, status), `map_standing(sideways)`,
`map_walking(sideways, step)`; graphics are `(name, frame)` of a NES
metasprite or a full-colour image set. It stands in for a `Species` in
`Player.species` (`name`, `int()`); the `Species` enum stays the original's
eight. Rules that depend on the species (starting money) treat it as an
ordinary species.

Config overrides take effect where a value is read from `mule_game.config`
when it is used. Many world modules keep config values in constants at
import (`planet.STARTING_MONEY`, `events.WAMPUS_REWARD`, ...), which a mod
chosen on the mods screen comes too late to change. The values the mods
change are read when used: `store.price_cap()` (0 = no cap;
`byte_price_cap()` keeps the one-byte smithore price at most 255),
`production.max_output()`, and `planet.plot_base_yield` (rules.toml
`production.base_yield`, by terrain, read when a planet is made). A mod
that needs another one changes that place the same way (with no mods on,
`config.rules()` is the same dict, cached, and the value the same).

Adding a hook: keep them few. A new number to adjust is a line in
`modding.ADJUSTABLE` and one `modding.adjusted(...)` call where the core
works it out (the original's value passes through unchanged with no mods
on); anything else gets a name and a docstring in `ModSetup`, a query
function in `modding`, one explicit call in the core where the original's
behaviour is the default, and a line in the table above. The mods
screen is `scenes/mods_screen.py` (`ModsScene(app, then, mods, chosen,
settings_path, settings, back, restart_clock)`: the list, and a page per mod
with its on/off and settings). It is reached after the title through the
NORMAL PLAY / MODS menu, `scenes/start_choice.py` (`StartChoiceScene`, a
`MenuScene`): the title hands over to `start_choice.after_title()`, which is
the original's player menu unless `App.offer_mods` is on. `main.py` turns
that on only for windowed play without `--mods` / `--no-mods` (and with mods
in `mods/`), so headless runs and replays keep the original's frames. The
choices are kept in `modding.SETTINGS_FILE` (`mods_enabled.toml`,
gitignored: `enabled`, `start` = "normal"/"mods" via
`modding.load_start`/`save_start`, `[settings.<mod>]`). Mod tests live in `tests/mods/`.

## Maps

A new game's planet is made by a **planet map** (`mule_game/world/maps.py`),
and everything else asks the colony, never a fixed 9 x 5:

* `MapShape` (`world/model.py`, on `Colony.shape` and on each `Plot.shape`) is
  the geometry: `columns` x `rows`, the town's plot (`town`, default the
  middle), the river's column (`river`, default the middle; more rivers:
  `more_rivers`, every one in `river_columns`, the main river first), plot numbering
  (`plot.index = row * columns + column`, `colony.plot(i)`,
  `colony.plot_count`, `town_index`) and neighbours (`neighbour_cells`, side
  by side only). `ORIGINAL_MAP` is the original's 9 x 5; `shape.is_original`
  is what the fast simulation needs.
* `PlanetMap` (`maps.py`) makes the plots: `make(rng)` returns
  `plots[row][column]` and the background variant (0-2, which of the
  original's three river drawings). `NesPlanet` is the original's generator
  on any shape (`maps.ORIGINAL` on 9 x 5 draws exactly the original's random
  numbers; `maps.nes_planet(columns, rows)` for odd sizes - 3 crystite peaks
  for every 45 plots, one mountain a row for every four or so columns
  between the rivers and the town, `planet.mountain_ranges`) and takes
  parameters: `mountains` (a range a row, on different columns), `peaks`
  (crystite peaks for every 45 plots), `pictures` (the mountain pictures
  drawn from; 3 is the three-peak one). With no parameters on 9 x 5 it is
  exactly the original. `FixedPlanet` is a hand-made map. `maps.load_map(path)`
  reads either from TOML (format in `maps.py`'s docstring).
* **Presets**: `maps.presets()` - every `.toml` in `mule_game/config/maps/`
  and in any mod's `maps/` folder (mods on or off), by file name, in their
  `order`; a file that does not load is left out and said once on stderr.
  `big_colony`'s MAP setting is a setting of `type = "map"`
  (`modding.Setting.options`: the presets, found anew each time); the mods
  screen shows a chart of the map pointed at under the settings and A opens
  the map page with its picture (`scenes/map_preview.py`: `map_picture`
  draws the map with `MapScene.draw_map` on a screen of its own,
  `miniature` halves it keeping the pictures' lines, `plot_chart` is one
  coloured block a plot; a generated map is previewed as game
  `maps.PREVIEW_SEED` makes it).
* What uses the shape: production (`colony.plot_count`, neighbours), the
  computers (`ai.row_penalty_from`, land scores over every plot, land grant
  targets for n seats), events (acid rain rows, the meteorite never on the
  rivers or the town, the wampus on every mountain plot in plot order: `events._mountains`,
  its spot from the plot's column and row), the land grant (in a bigger
  colony - `ai.is_original_colony` false - the computers always aim at a
  free plot after the cursor, `ai.free_target`, the next computer without a
  plot takes the next one when they run short, and the humans' buttons are
  read every frame, `LandGrantScene.responsive_stop`; the cursor over
  every plot), the auctions (land values over every plot), the store, the
  assay, distances to town (`turn.distance_to_town`, `town_world`), the
  simulation (`new_colony(..., shape=, planet_map=)`, `play_game(...,
  players=, shape=, planet_map=)`; anything not the original's 4 seats on
  the original planet is played with the core's auctions, `is_original_size`).
* Drawing: `scenes/map_view.MapLayout(shape)` places the map: plot (c, r)'s
  bottom-left tile is (3c + 2, 4r + 9), the town at its plot, the river
  pictures down each river's column (the second river with the next of the
  three river shapes, and so on; below the original's eight pieces,
  `map_view.river_piece` goes on with pieces that join), the messages
  under the last row. The screen is as big as the map
  (`MapScene.screen_tiles()` = (3 columns + 4, 4 rows + 10) tiles: 32 x 30 for
  the original): `Scene.screen_tiles()` is applied by `App` before a scene
  starts (`Screen.resize`), and the window scales whatever size to fit
  (integer scaling when it can). Mountains use the original's five pictures,
  the town and river its own.

**How to add a map.** Drop a `.toml` file into `mule_game/config/maps/` (or
a mod's `maps/` folder): it is one of `big_colony`'s MAP choices at once,
with its preview. A generated one is a few numbers - copy
`config/maps/mountains.toml` (`columns`, `rows`, optional `town`, `rivers`,
`mountains`, `peaks`, `pictures`, plus `name`, `label` - 9 letters on the
mods page - `description`, `order`). A hand-made one is a grid of letters -
copy `config/maps/delta.toml` or `mods/irata_valley/maps/irata_valley.toml`
(`.` plains, `R` river, `T` the town, `1`-`5` a mountain picture: 3 is one
peak, 4 three, the others two), the town's column and row, optionally the
crystite levels (0-3 per plot; without them the original's random peaks).
`load_map` checks it (`check_terrain`: the size, the town where it says,
each river down a whole column - the river pictures join only down one
column - and on an even column: the NES colours the screen in 2 x 2 tiles
and a plot is 3 wide, so only there the water keeps its colour beside a
mountain, `check_rivers`). A mod can also force its map:
`mod.use_map(maps.load_map(mod.path("maps/x.toml")))` (`irata_valley`).
For a map no file can describe, subclass `PlanetMap` (or `NesPlanet`) and
return the plots from `make(rng)`, building each with `self.new_plot(column,
row, terrain, picture)` (it sets the shape and the original's base yields)
and setting `plot.crystite`; draw any random numbers from `rng` (the
colony's), so a game replays from its seed. Then `mod.use_map(MyPlanet("NAME",
MapShape(c, r)))`. A river that bends would need new river pictures in
`map_view`.

**More players** (`big_colony`, `ModSetup.seat_players`): `PlayerColor` has
8 colours (`PlayerColor.original()` the first four; `config.player_color`).
Rules sized for four players are scaled with `colony.per_seat(value)` =
value x max(n, 4) / 4 (the colony's food need, energy demand, the store's
stock and M.U.L.E.s, the M.U.L.E.s it builds, the rating divisor). The
auctions keep one of everything per seat (`auction.n`; lanes `TRADER_X` 48
pixels apart, the board `32 + 6 (n - 4)` tiles wide in
`scenes/auction.py`); the status summary shows places 5-8 in a second column
(512 pixels wide). The NES palette memory has 32 entries; `Screen` keeps 32
more beyond it: entries 32-47 four more background palettes (palettes 8-11,
area palettes 4-7), 48-63 four more sprite palettes (palettes 12-15;
`screen.player_sprite_palette(color)` gives 0-3 for the original colours,
12-15 for colours 4-7). The extra colours' palettes are in
`config/palettes.toml` after the "beyond the original" line. `Pads.PLAYERS`
is 8 (joysticks 5-8 when plugged in). With 4 players on the original map
every one of these is the original exactly (the checks below are unchanged).

## Balance measurements

`tools/balance.py` plays many whole games with four computer players and no
screens (the world rules, the real goods auctions and the computer
players' decisions, seeded so the same command gives the same games; land
auctions are left out) and reports what investments return, with any mods
on (`--mods` as in `main.py`). It runs at low priority; run one at a time.

    python tools/balance.py crystite --games 60 [--mods crystite_market:anchor=45]
    python tools/balance.py factory --games 60 [--mods factory:cost=400]
    python tools/balance.py sweep --games 30        # crystite_market settings grid

`crystite`: for every plot holding crystite, every start round and every
game, the money one more M.U.L.E. there would make to the end of the game
as smithore and as crystite, at the prices of that game's auctions, minus
the outfit; both get the same learning-curve and neighbour bonus (what the
computers' smithore M.U.L.E.s got that round) and the random spread.
Reports mean and spread per round held, how often crystite wins, and both
prices' mean and round-to-round moves. `factory`: each factory the
computer players build, its extra units x the store price each round, and
the rounds until that covers its cost; also the average score with and
without factories.

`tools/ai_duel.py` plays whole computer-only games with everything (the land
grant, the colony's land auctions, development, production and events, the
goods auctions), one seat cunning (`smart_ai`, rotating with the game
number) against three original computers, and reports the cunning player's
win rate (a seat's fair share is 25%), its margin over the best original
player and both average scores. Same seeds as balance.py.

    python tools/ai_duel.py --games 80 [--difficulty tournament] [--level ruthless]
    python tools/ai_duel.py --baseline --games 80     # all original: wins by seat
    python tools/ai_duel.py --mods smart_ai:market=off  # a group of tactics off
    python tools/ai_duel.py --set development.PLANNER=False   # one constant changed

`tools/tune_smart_ai.py` tunes the cunning computers' constants by
self-play: a (1+1) evolution strategy, every candidate playing the same
seeded games as the best so far (paired, less noisy), the games moving on
every 8 rounds; the best set goes to `mods/smart_ai/tuned.json`, which the
mod applies when imported. One game's margin varies by ~3000, so give it
many games (`--games 80` or more) and hours.

    python tools/tune_smart_ai.py --rounds 40 --games 80 [--difficulty tournament]

`tools/ai_league.py` is the computer players' league: any mix of entrants
(the original, the cunning computer, the `ai_personalities` genomes) at
tables of four, each table in all four seat rotations on one seed; it
records what every player did each game (land, M.U.L.E.s, trades, pub) and
reports ratings with intervals, win rates, a head-to-head matrix and why the
strong ones win. `tools/evolve_ai.py` evolves the personalities' genomes by
league play (MAP-Elites: the best genome of each style of play). Both are
described in [AI_LEAGUE.md](AI_LEAGUE.md).

    python tools/ai_league.py run --entrants original,cunning,p:champion --games 50
    python tools/evolve_ai.py --minutes 60          # resumes from its archive

## Audio

`audio.Audio`: `play_song(name, loop=True)`, `stop_song()`,
`play_effect(name)`, `play_speech(name)`, `is_playing(name)`,
`frames_of(name)`, `samples_for_frame()` (735 samples a frame at 44.1 kHz).
The synthesizer models the NES sound chip (two pulse voices, triangle, noise,
sample channel, mixer and output filters).

Two things the original does that scenes must copy: its **songs play once**
(pass `loop=False`), and **playing a recording freezes the game** - a scene
that plays one should stand still for `frames_of(name)` frames.
