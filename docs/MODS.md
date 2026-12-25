# Mods

Mods are changes beyond the original, each in its own folder under `mods/`.
With no mods on, the game is exactly the original. (The original keeps money
in 16 bits: past $65,535 it wraps round to about $0, which its prices never
come near. Some mods' can - prices without the cap, the golden wampus - so
with any mod on, money stops at $99,999 instead, and a status-screen score
of a million or more shows all its digits.)

**Turning mods on.** The game starts on the original's title screen. After
it (A on the title, as in the original), a small menu in the style of the
game's own menus asks **NORMAL PLAY** or **MODS**: **Up/Down** move the
arrow, **A** (Enter) or **Start** (P) chooses. NORMAL PLAY goes on to the
player menu and plays the original, with no mods on (the mods chosen last
time stay saved). MODS opens the mods screen: every mod with ON or OFF and a
description. **Up/Down** move the arrow (the list scrolls), **A** turns the
mod on or off, **Right** opens the mod's page with its settings: **Up/Down**
pick one, **Left/Right** change it (hold to keep changing), **B** goes back
to the list. On the list, **B** goes back to NORMAL PLAY / MODS. **Start** -
or A on PLAY - goes on to the player menu with the mods chosen. The choices
(NORMAL PLAY or MODS, which mods, their settings) are remembered for the
next start (in `mods_enabled.toml`, which is not in git); the last of
NORMAL PLAY / MODS is the one the arrow starts on. `--mods ness,species_pager`
plays with those mods and skips the NORMAL PLAY / MODS choice and the mods
screen; settings go after the mod's name, e.g.
`--mods golden_wampus:reward=2000:chance=5,terrain`. `--no-mods` plays the
original without the choice. Headless runs (`--headless`, the test and
comparison tools, recorded-input replays) never show the choice and use no
mods unless `--mods` is given: the title goes straight to the player menu,
frame for frame as in the original.

**Choosing your opponents.** With the Opponents mod (`ai_personalities`) on
(or `smart_ai`, which the tools turn on by itself), one
more screen comes after the last human has picked a colour and species:
**CHOOSE YOUR OPPONENTS**, one line per computer seat (the colours left).
**Up/Down** pick a seat, **Left/Right** (or A) go round what plays it:
ORIGINAL (the original computer), CUNNING (the cunning computer), each
personality and RANDOM - for every computer seat, 4 to 8 with `big_colony`
(seats 5-8 a line apart, in their colours). Below, the one pointed at:
its strength in stars (from the league's measured win rates; the Spoiler and
the Helper, who do not play to win, get a note instead), the species it
plays as (shown standing in the seat's colour) and what it does. **ALL** sets
every seat at once; **Start** (or A on PLAY) starts the game. The screen
starts from the Opponents mod's `computers` setting and remembers the last choice (in
`mods_enabled.toml`) until those settings change. The choice overrides the
settings for that game, seat by seat: a seat on ORIGINAL is the original
computer even with both mods on, CUNNING is the cunning computer, a
personality is that personality. (Without the screen - headless runs, the
simulations - each mod plays the seats its settings give it, by colour; a
seat both claim is the personality's.) With neither mod on there is no such
screen.

**Current mods**

| Mod | What it does | Settings (default) |
|---|---|---|
| `ai_personalities` | **Opponents** (computer personalities; the one mods-screen page for the computer players, the cunning computer of `smart_ai` included as CUNNING). A on COMPUTERS shows each opponent: name, strength in stars, species and what it does. Which opponent plays each seat is chosen on the opponent screen before the game (above), not here. It offers five personalities. The strongest, the **Neural Champion** (5 stars, Flapper), is a neural network (a 353k-parameter transformer, numpy only in the game) that makes every decision itself - the land it takes, each step of its development turn, its soil samples, its land bids and its goods-auction plans - trained by behaviour cloning on the league's best computers and then by self-play reinforcement learning (`tools/neural_full`); v9 remembers each rival's last rounds and predicts their next moves; it was trained from v8 (itself from v7, distilled from the best two nets) by reinforcement learning against a league with a small reward for each round's lead as well as the game's result: it wins about 86% of the neural evaluation's fresh games at Beginner, Standard and Tournament by turns (mostly tables of strong computers; v8's own rate or a little better, about $200 more margin a game, no worse at any difficulty) and 97% to 99% against three original computers; at a table with three v8s it wins 27.1% (v8 there 24.8%). The **Adaptive Champion** (5 stars, Flapper) was bred in a league of the advanced computers against each other (`tools/evolve_ai.py --league`): every turn it re-plans its whole farm with the cunning computer's planner - energy, smithore or crystite, whatever the forecast prices, the coming shortages and its crystite estimates say - and re-outfits M.U.L.E.s when that pays (about 10 a game); at tables of strong computers it wins 53% (fair 25%; the cunning computer 47%), against three original computers 81%. Two do not play to win, trained on the colony's total instead (`tools/evolve_colony.py`): the **Spoiler** tries to make the colony fail (hoards food and energy so the store runs dry, leaves its land idle; with three original computers on Tournament the colony total drops 44% and the colony fails 99% of the time instead of 18%) and the **Helper** plays for the colony (grows what it will lack, shares its surplus; colony total +9%, failures 18% -> 5%). The **Colony Builder** (`colony`, a note instead of stars) is the Neural Champion's network trained further by cooperative self-play (`tools/neural_full/rl_coop.py`): all four seats share one network and are rewarded only by the colony's final total; among other things it learned that only the lowest-scoring player bids in a land auction, so plots go for the starting price. Four of them make a colony total of 84,700 on 600 fresh games (Beginner, Standard, Tournament by turns; Standard 110,500, Tournament 117,100), against 61,200 for four Neural Champions and 48,900 for four original computers With the Opponents mod's WAMPUS HUNT switch on (off by default) the Colony Builder also hunts the wampus with a small network of its own: four of them then make 99,100 (Standard 129,300, Tournament 136,800).`.) The **Colony Director** (`director`, a note instead of stars) is one controller for all its seats (`strategies/central.py`): it sees every Director player's goods and money and plans their land bids, trades and store sales together for the colony total - it keeps the store short of smithore so the price climbs to $250 and every unit held scores at it, trades food and energy inside the colony at the top of the market, lifts their last price, and lets one of its players bid for land; its network (the Colony Builder's, trained further by self-play under the Director's market, `tools/central/rl_central.py`) takes the land grants and places the M.U.L.E.s. Four of them: colony total about 141,000 on Standard and 139,000 on Tournament (300 fresh games), against about 110,000 and 115,000 for four Colony Builders; a tie on Beginner, whose store gets new M.U.L.E.s every round. With WAMPUS HUNT on they also hunt the wampus.`.) The league's other personalities (Champion, Contender, Power Lord, Lucky Champion, Energy Baron, Land Shark, Trader, the hand-made archetypes, ...) are no longer offered in the game; their files stay, marked `training_only`, as opponents for the tools (`p:<id>` in the simulations and the neural training). See [docs/AI_LEAGUE.md](AI_LEAGUE.md) for every strategy's numbers and why it wins. Off (or a seat on `original`): the original computer. Each seat's personality can also be chosen on the opponent screen before the game (above). | `computers`: what every computer seat starts as on the opponent screen (and plays headless): `random` (the Neural or the Adaptive Champion), `original`, `cunning`, `neural`, `adaptive`, `spoiler`, `helper`, `colony` or `director` (random); `level` the cunning computer's sharp/ruthless (sharp); `variability` 0-60% randomness in their valuations (10%). Hidden (tools, command line): `blue`, `green`, `magenta`, `red`, `others` (seats 5-8), `default` = `computers` |
| `big_colony` | **Big colony.** Up to 8 players and a choice of planets. Players 5-8 play in yellow, cyan, orange and purple; the humans take the first seats as in the original (up to 8 humans if that many controllers are plugged in) and the rest are computers (the original computer, or the Opponents mod's). The MAP setting chooses one of the preset maps - every file in `mule_game/config/maps/` and in any mod's `maps/` folder, so adding a map is dropping a file ([Maps](DEVELOPMENT.md#maps)): ORIGINAL (the NES's 9 x 5, exactly its maps), LARGE 13 x 7 and HUGE 17 x 9 (the original's generator at that size: the river down the middle column, the town in its middle, a mountain for every four or so columns between the rivers and the town in every row, 3 crystite peaks for every 45 plots), MOUNTAINS (13 x 7, twice the mountains, mostly three-peaked, 5 crystite peaks for every 45 plots), TWO RIVERS (13 x 7, a second river valley), IRATA VALLEY (hand-made, `irata_valley`) and DELTA (hand-made, three rivers). On the mod's page a small chart of the map pointed at shows under the settings, and A on MAP opens the map page: the map's picture as the round screens draw it (half size; a generated map as one game makes it), its size and description, Left/Right through the maps. A bigger map is shown at the original's plot size, so the map screens are bigger than the NES's 256 x 240 and the window scales them to fit; the auction board gets a lane for each extra trader and the status summary a second column. Every rule sized for four players (the colony's food and energy needs, the store's stock and M.U.L.E.s, the colony's rating) is scaled by players / 4. In the land grant every computer aims at a free plot after the cursor (on a crowded big map the original's pick could be an owned plot, and that computer got none), and the humans' buttons are read every frame (with 8 seats the original's way looks only every 8 frames: a short tap was missed, a late one claimed the next plot). Measured with the simulation (10 Standard games of 8 original computers on the huge map): no seat is far behind (average places 4.0-5.3 of 8). With 4 players on the original map the game is exactly the original. | `players` 4-8 (6), `map` any preset (large) |
| `colony_stock` | **Colony stock.** Shares of the colony are sold at a **share auction**, the last auction of every round: the standard goods auction (declare, walk up and down) with shares as the good. Players trade with each other where they meet; the store sells from its float at its top line (the price + $10) and buys back at its bottom line (the price - $25). The price follows the colony's health (its worth per player against an average colony at that round, to the power 2.4, with a slow upward drift; a bigger colony is rated against its own size), closing 60% of the gap each round, times the market's mood: a random walk that keeps 75% of itself each round and takes the round's news (events, output, shortages), so optimism and gloom last a few rounds (`volatility` low/normal/wild sets its size); the status page of the auction shows the price, its move, the news and the bank's rate. In about half the games (`crash`) a **stock market crash** drops the price to 10-25%; then it recovers over a few rounds or stays broken (by the colony's health and luck). Shares count at the price in the player's goods. The computers of the AI mods (`all`: the original ones too) bid from what they expect the price to be a few rounds on. **The bank** is a building in the town's row after the pub (the street is one building longer; the land and assay offices move one along): its sign is lettered in the original signs' small font, and inside it is laid out like the corral (HAVE line, choices with the arrow). Walk up into its door like any other (no M.U.L.E.s) to borrow over 2, 4 or 6 rounds (Left/Right the amount, Up/Down the term, A take, B leave) or repay early. Each player's rate is the bank's rate (moves each round, dearer for a weak colony) plus a risk premium: lower for a player worth more than the others, higher for a poor or indebted one. Installments are taken each round's end; a missed one rolls over with a 10% penalty and blocks new loans. The bank lends from limited funds (`funds`: 10/25/40% of the players' worth, times the market's strength: tighter after a crash), first come first served; repayments and interest refill them; the menu shows THE BANK HAS $... LEFT when they are what limits, and NO FUNDS TO LEND when empty. What is left is a DEBT line taken off the total. The status screen's message adds the share price, the bank's rate and its funds. With `overdraft` a human may spend below $0 up to their credit (not on shares); the overdraft's interest is taken on the most they were below $0 in the round, so going below $0 in the development turn and selling back above it at the auction is not a free loan. Measured (120 Standard games of original computers, 50% crash): the price moves 18% a round (median; 13% before the mood), a game's high/low is x2.4 without a crash; a share bought from the store in any round and held to the end returns x0.99 on average (median x0.89, 42% gain, 8% double); buying one every round beats never buying in 46% of games; crash games x0.80, others x1.25; bought after a crash x1.10. Against the AI mods' computers, the cunning computer borrowing all it may every round changes its score by less than the games' noise (-900 to +600 in two 60-game samples): a loan is no free money. `python tools/stock_calibration.py` and `python tools/bank_balance.py` repeat it. | `volatility` low/normal/wild (normal), `crash` 0-100% of games (50%), `fee` 0/1/2/5% a share each side (0%), `max_shares` 10-100 (40), `computers` off/ai/all (ai), `loans` (the bank) on/off (on), `rates` low/normal/high: 3/5/8% (normal), `funds` low/normal/high (normal), `credit` 25/50/100% of the total (50%), `overdraft` on/off (on), `overdraft_rate` 5/10/20% (10%) |
| `crystite_market` | **Crystite market.** The store's crystite price wanders around an anchor instead of the original's fresh $50-149 each round: half of the last round's distance from the anchor stays, plus a random swing, and in some rounds a boom (x2) or bust (/2). Measured with `tools/balance.py` (60 games each): in the original a crystite M.U.L.E. on land holding crystite earns 1.7-3x what smithore earns there (crystite wins 85-99%); with the defaults the two earn about the same per M.U.L.E. (Beginner/Standard/Tournament $118/164/172 against smithore $91/155/147 a round), crystite wins 51/49/54%, with 2-6x the spread, and its price moves 63-70% a round against smithore's 0-23%. With `terrain` on (more smithore) the default leaves crystite behind (wins 31%); an anchor of about $60 should balance it. | `anchor` $20-200 ($45), `swing` 0-100% of the anchor (70%), `shocks` boom or bust chance 0-50% a round (25%) |
| `irata_valley` | **Irata Valley**, an example of a hand-made map: 11 x 7 plots drawn as letters in `mods/irata_valley/maps/irata_valley.toml` (ridges east and west, a crystite vein in the north). Copy the folder and draw your own (see [Maps](DEVELOPMENT.md#maps)); a file in a mod's `maps/` folder is also one of `big_colony`'s MAP choices. Works with any number of players (with `big_colony` on, this map replaces its map). | - |
| `factory` | **Factories.** Stand on your own plot on the map during your turn and press **Start** (P) to buy a factory there: it multiplies the plot's M.U.L.E. output (after every other bonus and the random spread), and while the mod is on one M.U.L.E. may make up to 20 units. It stays with the plot, counts its price in the land score, and computer players build one where it pays back at least twice before the game ends. Measured (40 games each): the computers build 1/7/10 a game (Beginner/Standard/Tournament), each earning about $100 more a round, paying back in 3.8/4.2/3.4 rounds. | `cost` $100-2000 ($300), `multiplier` x2-x4 (x2), `cap` 8-40 units (20) |
| `fast_game` | **Fast game.** The whole game runs faster on screen, without changing the game: each frame shown runs several of the game's own frames, whole and in order, so the computers decide, the random numbers go and the auctions trade exactly as at the original's pace for the same buttons. The land grant, the land and goods auctions (declaring, walking, the clock) and walking in a development turn (the map and the street) run at SPEED (2X: half the time), an auction whose clock runs fast because nobody trading moves at twice that again; the goods auction's status board (amounts, usage, spoilage, production) is complete at once, SHORTAGE / SURPLUS then stays a second (a press ends it); the round's event and the returning ship at EVENTS (4X); the production marks all appear at once and stay 2 seconds (or a press); a status summary's scores are up at once (no colonists walking in); the computers' turns go by at once, the map as it stands shown meanwhile (no SKIPPING screen). Doors, shops, the corral, pop-ups and the pub keep the original's pace. A human's turn clock runs on the seconds shown instead of the game's frames: a full turn lasts TURN TIME of the original's seconds (60%), so with walking twice as fast a turn leaves time for about as much as the original's (exactly when a fifth of the clock's time is spent at doors and in shops; the scripted player of `tools/human_bot.py` spends 26%, for which 63% would be exact). This changes outcomes only through the human's clock: the time left for the pub's winnings, how much a turn fits in, and a press's timing. Measured (`tools/human_bot.py`, 1 human and 3 computers, Standard, 12 rounds): 192,894 frames shown (54 minutes) without the mod, 51,158 (14 minutes) with it. Replaces the former fast computer turns and fast trading mods. | `speed` 2X/3X/4X (2X), `turn_time` 40-100% (60%), `events` 2X/4X/8X (4X), `production` instant on/off (on), `computers` quick AI on/off (on) |
| `golden_wampus` | **Golden wampus.** Each time the wampus hides on a mountain it may be golden (drawn in gold); catching it pays the reward instead of the round's $100-400. Drawn from the mod's own random numbers, so the rest of the game is unchanged. | `reward` $100-5000 ($1000), `chance` 1 in 1-50 (1 in 10) |
| `ness` | **Ness**, a ninth playable character drawn in full colour (a thin line under his feet in your colour shows whose he is). He plays like the ordinary species, starting with $1000. On the original's grid Start points at him; with the species pager he is the last page (Left once from the first). | - |
| `one_wampus_per_turn` | **One wampus a turn.** After a player catches the wampus it no longer blinks into sight (and cannot be caught) for the rest of that turn; the next turn it shows as usual. The hidden wampus still blinks and moves unseen, so the game's random numbers are those of a player who simply does not catch it again; only its blink sound is not heard. | - |
| `output_cap` | **M.U.L.E. output.** Raises the most one M.U.L.E. makes in a round from the original's 8, so energy, terrain, neighbours and luck can push a plot further. Past 8 the map shows all 8 marks and the number on the plot's bottom row. | `max_output` 8-20 (12) |
| `smart_ai` | **Cunning computers** (not listed on the mods screen: offered there as CUNNING by Opponents; the tools and `--mods smart_ai` still turn it on by itself, with these settings). The computer players think ahead. A *planner* weighs the whole farm at once with the exact production rule (the learning curve: every M.U.L.E. of a good gains a unit per 3 the player has; the neighbour bonus) and the store's price formulas with *every player's production watched* (so it grows food when the colony is going short, and does not flood a market); it never lets itself run short of food (a shortage cuts the turn). It knows the *pirates' odds* from the events seen, times its *crystite* sales against the random price (optimal stopping), buys minerals to hold when they are worth more later, and keeps money for a M.U.L.E. on every plot it owns before buying land. At land auctions it bids up to what a plot is worth and *bluffs* - walks a rival who wants the plot more up to near its limit, then drops out; in the goods auctions it trades patiently, *corners* food or energy (buys the store out when rivals are short, humans first) and *squeezes* a shortage (sells to a short buyer only at a high price, unit after unit, no undercutting). Never hunts the wampus. `ruthless` also bluffs humans (even taking the lead from them while the clock has time), lets only one cunning seller come down at a time and keeps smithore from the store while it is short of M.U.L.E.s. It reads the *crystite map* from the colony's assays (every map the planet could have made that fits them) and takes its own soil samples where they tell most; counts the food it carries over exactly and grows two units more than it needs; runs its own energy with a margin (a M.U.L.E. without energy makes nothing); fills empty plots before re-outfitting; and plays as a *Flapper* (good luck even while leading). Measured with the fast simulation (one cunning computer against three original ones, 200 games, the seat rotating; a seat's fair share is 25%): **Tournament 90%** (91.5% on a second, fresh set of 200 games; 61% before the crystite map and the food and energy fixes), **Standard 96%**. Research, model and ablations: docs/AI_STRATEGY.md. Against humans the squeeze and the corner bite harder (an energy squeeze sold at $50 a unit where the original sold at $28). Which seats are cunning can also be chosen on the opponent screen before the game (above). | `level` sharp/ruthless (sharp), `computers` all or one colour of the eight (all), `species` flapper/original/any (flapper), `land`, `market`, `development` tactics on/off (on) |
| `species_abilities` | **Species abilities.** Each original species gets a skill: Mechtron +energy, Gollumer +food, Spheroid +smithore, Humanoid +crystite from each M.U.L.E. of that good (+1, high: +2); Packer pays 25% (50%) less for M.U.L.E.s; Bonzoid wins 50% (100%) more at the pub; Flapper's good personal events pay 50% (100%) more; Leggite gets 50% (100%) more for the wampus. Extra units still stop at the output cap. Species from mods (Ness) have none. | `strength` low/high (low), `computers` on/off (on) |
| `species_pager` | The species screen shows one character at a time, twice the size, with its name and description; **Left/Right** page through them (hold to keep paging) and A picks the one shown. | - |
| `terrain` | **Terrain matters.** A mountain's smithore depends on its peaks, as in the original computer versions: 1 peak the least, 3 peaks the most, 2 peaks halfway (NES: 1 everywhere). Optionally the computer versions' other land too: mountains food 1 and energy 1, the river no smithore. | `smithore_min` 1-8 (2), `smithore_max` 1-8 (4), `computer_yields` on/off (off) |
| `uncapped_prices` | **Uncapped prices.** The store's prices lose their $250 cap (or get a higher one), so food and energy rise as far as supply and demand push them. Smithore and crystite stay at most $255 (one-byte prices in the auctions); the floors stay. | `cap` none/500/1000/2000/5000 (none) |
| `watch_computers` | **Watch the computers.** The player menu offers only **0 PLAYERS**: choose it and a difficulty, and every seat is a computer - the original computers, or with Opponents on whatever you pick for each seat on the opponent screen (the personalities, CUNNING, the Neural Champion) - and the whole game plays itself through the game's own screens, from the landing to the final scores (no colour or species screens). A watched game has all of `fast_game`'s speed-ups, whether that mod is on or not (its settings if it is on, its defaults otherwise), except that the computers' turns run at its SPEED so there is something to watch. Each status summary (after every round's auctions, and the final scores) waits once the scores are up until the watcher presses **A** or **B** (Enter or Space; PRESS ALL PLAYER BUTTONS). While watching, **+** / **-** (or a gamepad's right / left shoulder button) go round **1X, 2X, 4X, 8X** on top of the fast game's speed (shown at the top for a moment; faster runs several whole frames of the game per frame shown, silently, so the game is exactly the one at 1X), and **Tab** (Select) or **P** (Start) pauses on any screen (PAUSED), Enter/Space/Tab/P goes on; Escape quits. | `speed` the first speed 1X/2X/4X/8X (1X) |
| `wampus_difficulty` | **Wampus difficulty.** The wampus is easier or harder to catch. A preset sets five things, and each can also be set on its own (`preset`: keep the preset's): how long it stays in sight each blink and how long it hides between blinks (% of the original's), the size of the area where you touch it, where it hides each time it moves (any mountain, as the original, or a spot near you / far from you), and the chance each moment you come within 24 pixels that it slips away to a far spot. EASY: in sight 200%, hidden 50%, area 150%, near you, never slips; NORMAL: the original; HARD: 50%, 150%, 75%, far, slips 25%; VERY HARD: 25%, 200%, 50%, far, slips 50%. Its choices use the mod's own random numbers, and NORMAL plays exactly the original. Works with `golden_wampus` and `one_wampus_per_turn`. | `preset` easy/normal/hard/very hard (normal); `shows`, `hides` 25-300% (preset); `catch` 50-200% (preset); `where` anywhere/near/far (preset); `slips` 0-100% (preset) |

**Writing a mod.** Make a folder `mods/<name>/` with

* `mod.toml` - `title` (shown on the mods screen), `description` (one line),
  `version`, `default` (on before the player has chosen; normally false),
  and any settings, each a table such as

  ```toml
  [settings.reward]
  type = "int"          # "int", "choice" (choices = [...]) or "bool"
  label = "REWARD"
  help = "MONEY FOR CATCHING THE GOLDEN WAMPUS"
  default = 1000
  min = 100
  max = 5000
  step = 100
  format = "${}"
  ```

* `__init__.py` - a `setup(mod)` function that tells the game what the mod
  changes: `mod.add_species(...)` (a new species with its own graphics),
  `mod.use_map(...)` (another planet: a bigger one or a hand-made map, see
  [Maps](DEVELOPMENT.md#maps)), `mod.seat_players(n)` (up to 8 players),
  `mod.replace_scene("species_pick", ...)` (a screen of its own),
  `mod.override_config("rules", {"store": {"price_cap": 9999}})` (rule
  values from [`mule_game/config/`](../README.md#configuration)), or
  `mod.adjust("wampus_reward", fn)` (a number the game works out, such as
  M.U.L.E. output, prices or rewards, passed through `fn`); `mod.settings`
  holds the player's settings and `mod.path(...)` finds the mod's own files
  (graphics and so on);
* tests in `tests/mods/`.

The hooks are described in [docs/DEVELOPMENT.md](DEVELOPMENT.md#mods);
`mods/ness`, `mods/species_pager` and `mods/golden_wampus` are small
examples. The ideas below are
candidates for new mods.

## Future mods

Ideas for changes beyond the original, once the remake matches it. Each would
be an option, with the original rules staying the default.

* **More maps:** a river that bends (the map pictures join only down one
  column), maps that scroll, a map editor. (Bigger maps, several rivers,
  more mountains, more players and hand-made maps: `big_colony`'s presets,
  `irata_valley`.)
* **New resources:** new goods with their own M.U.L.E. outfit, terrain
  bonuses and uses (for example water or medicine), plus new shops in town.
* **More volatile market:** larger price swings, supply shocks, booms and
  crashes, and events that hit one good hard.
* **Smarter computer players:** AI that plans land, outfits and auction
  bids ahead, with difficulty levels and distinct personalities.
* **Private markets:** player-to-player trades and contracts outside the
  auctions, such as futures, loans and land leases.
* **Wampus changes:** change how the mountain wampus works further, for
  example its reward or more than one wampus (how often it shows, where it
  hides and how hard it is to catch: `wampus_difficulty`).
* **New natural disasters and events:** new planet-wide disasters alongside
  the original's (pest attack, sunspots, acid rain, meteorites, radiation,
  fire, pirates), such as earthquakes, floods, droughts, dust storms or
  volcanic eruptions, plus new good and bad personal events.
* **Computer personalities:** once the cunning computer is strong, give
  computers distinct characters and play styles with adjustable variety:
  for example an energy baron who floods the market with energy, a food
  hoarder, a crystite gambler, a land grabber, a cautious saver, or an
  erratic player who tries odd tactics, so no two games feel the same
  (a first version: `ai_personalities`; next: give them names and faces).
* **Seasons:** a summer/winter cycle; winter halves food output and doubles
  energy need.
* **Terraforming:** pay to turn a plain into river land or flatten a mountain.
* **Plot upgrades:** irrigation (+food), solar panels (+energy) and deep
  drills (+smithore), bought like the factory.
* **Random map layouts:** two rivers, mountain ranges, desert patches.
* **Fog of war:** crystite is only shown on plots you have assayed.
* **Stock market:** shares in the store whose price follows the colony.
* **Loans and interest:** borrow at the start of a round; repay with
  interest or forfeit land.
* **Insurance:** pay a premium to be covered against a disaster.
* **Trade contracts:** promise N units next round at a fixed price,
  enforced automatically.
* **Taxes:** a wealth tax paid into a fund that helps the poorest player.
* **Export ship:** an off-world buyer who pays a premium for one good in
  some rounds.
* **Team mode:** 2 vs 2 with a shared score and pooled goods.
* **Sabotage:** pay to send pests to a rival's farm, with a chance of being
  caught and fined.
* **Alliances:** two players share the neighbour bonus across their borders.
* **Handicaps:** a starting-money slider per player.
* **Hot seat:** two humans share one controller.
* **Disaster mode:** events twice as often and twice as strong.
* **Colony goals:** the ship sets a shared goal (e.g. store 50 food by round
  8); everyone loses if it is missed.
* **Wampus variants:** a pack of three, or a mega wampus boss (one that
  slips away: `wampus_difficulty`).
* **Mystery plots:** buried treasure or traps found when a M.U.L.E. is
  installed.
* **Game length:** 6, 12 or 24 rounds.
* **Turn timer:** more or less time for development turns.
* **Speed mode:** everything at double speed, auctions included.
* **Replays and saves:** save a game, watch it back, or resume from any
  round.
* **Sandbox:** start with lots of money and any plots to try strategies.
* **Stats screen:** graphs of each player's money, goods and score after the
  game.
* **News ticker:** a line reporting big moves ("BONZOID CORNERS ENERGY").
* **New music and colour-blind friendly palettes.**
* **New features:** more buildings and upgrades for plots (beyond the factory),
  more species, longer games and online multiplayer.
