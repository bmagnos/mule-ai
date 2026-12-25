# M.U.L.E. (NES) rules reference

Every rule and number of the game, with where it lives in the original ROM
(`bank:address`, names from `MULE/mule_disasm/game.s`) and where it lives in
mule-game. Proof marks:

* **run** - the modern rule was compared with the original running:
  `mule-python/tools/check_world.py` (143 checks against the hardware recording
  of a 6-round Beginner game) and/or `mule-python/tools/check_prices.py`
  (whole-game store-price check, Beginner recording and a Standard game played by
  the scenario bot).
* **code** - read in the disassembly and compared with the modern code (and a unit
  test in `tests/test_rules_audit.py` where useful).

Numbers that exist as ROM tables are read from `mule_game/data/rom/assets` (the byte-exact
extracted data), not retyped.

## Species

The original reads a player's species (`player_sprite`, $6004) in these places only:

| where | what | modern | proof |
|---|---|---|---|
| 6:870E new_game_init | Humanoid (7) starts with **$600** ($0258), Flapper (5) with **$1600** ($0640), the others **$1000** | `planet.starting_money` | run (Beginner), code |
| 6:9F35 player_event | a **Flapper** can get a good personal event even while leading the colony | `events._allowed` | code |
| 6:8722/8739 | "handicap": 7, -2 Humanoid, +2 Flapper, +2 on Beginner. **Written, never read** (cur_handicap $63A4 is only stored at 6:8983) - no effect | not modelled | code |
| 6:8949 | species speech sample at the turn start | scenes | code |
| 4:80FD, 4:85F6, 5:AACD.., 6:B180, 6:B9C4, 6:BCDF.. | walking/trader/parade graphics and animations | scenes | code |

There is **no** species difference in walking speed, production, auctions or scoring.

## Difficulty

| rule | Beginner | Standard | Tournament | source | proof |
|---|---|---|---|---|---|
| rounds (`last_round`) | 6 | 12 | 12 | 6:86A6/86C4 | run (B) / code |
| players' starting food / energy | 8 / 4 | 4 / 2 | 4 / 2 | 6:862F, doubled 6:86D0 | run (B) |
| store start food / energy / smithore | 16 / 16 / 8 | 8 / 8 / 8 | 8 / 8 / 8 | 6:8657, doubled 6:86C7 | run (B, S) |
| computer players' money | species | species | **$1200** ($04B0) | 6:874A | code + test |
| land-grant cursor speed (`grant_speed_table` 6:875C) | 8 | 4 | 3 | table | code |
| auction clock (`auction_time_table` 6:8759, frames per tick) | $26, **doubled ($4C) in round 1 only** | $17 | $13 | 6:8690, 6:86CB, reset by end_round 6:8F3A | run (trace: $4C then $26) |
| production random spread width | 0 | 1 | 2 | 6:A22D (`ldy difficulty`) | run (B) / code |
| smithore price random move | none | 7 x spread(width 2) | same | 6:9BF0 | run (B, S) |
| colony land sales after the land grant | none | spread(1, width 1) plots | spread(1, width 2) | 6:882A, 6:885D | run (S) |
| store M.U.L.E.s at each development phase | 25, no smithore | built from smithore | same | `store.prepare_development` | run (B) |
| pirates take | smithore (players + store) | smithore | crystite | event_pirate_ship 6:A56E | run (B) |
| Tournament collusion in auctions | - | - | yes | 5:B2F3 tournament_collusion | run (2 humans, goods and land) |

## The planet

* 9 x 5 plots, river in column 4, town plot 22. Three crystite peaks of level 3
  (6:854B, drawn again if repeated), spread as diamonds (spread_peaks): level - distance.
  River plots hold no crystite. **run**
* Two mountain pictures per row (columns 0-3 and 5-8), picture 0-4 each, then a
  background variant 0-2 (6:8577..85BD). **run**
* **Yields per M.U.L.E. (6:85C2-8608):** plains and mountains: food 2, energy 3,
  smithore 1; river: food 4, energy 2, smithore 1. **Mountains do not change
  smithore on the NES:** the loop would set food = energy = 1 and smithore =
  mountains + 1 from `plot_list`, but `plot_list` was cleared at 6:8567 just before,
  so every plot gets smithore 1. The hardware recording confirms `plot_ore_yield`
  ($6215) is 1 on every plot. Mountains only slow walking. **run**
* Walking speed by terrain (6:B022 set_walk_terrain_speed): plains (0, $0C, 1),
  river (1, $18, 2), mountain plot (3, $30, 3) as (step mask, animation mask,
  shift) = `scenes/development.py` PLAINS/RIVER/MOUNTAIN_SPEED. **code**

## Production

* Output of a M.U.L.E. (6:95F4 plot_yield): base yield + 1 per 3 M.U.L.E.s of that
  good the owner has (learning curve) + 1 if a side neighbour of the same owner works
  the same good (at most +1), then the random spread (width = difficulty), kept 0..8
  (6:A235). Crystite: the plot's crystite level. **run** (B)
* Energy: each non-energy M.U.L.E. needs 1 energy; short players get that many
  random M.U.L.E.s switched off. **run**
* Before each auction (shown on the status bars): food - food need, then half of
  the rest spoils; energy - users, then a quarter spoils; smithore/crystite above 50
  lost; then the production is added (max 255). **run**
* Food need: 3, +1 at the food auction of rounds 4 and 8 (6:8665). **run**
* Turn time: 117 ($75) x food / need if short, + 10; 2 units per 61 frames
  (6:8498 tick_turn_timer). **run** (development turns)

## Store and prices

| item | value | source | proof |
|---|---|---|---|
| start prices food / energy / smithore / crystite | 25 / 25 / 50 / 0 | 7:C015, 7:C017 tables, 6:862A | run |
| M.U.L.E. score value | 35 (5th price entry $6103 from 7:C01D) | 6:8624 | run (scores) |
| price floors food / energy / smithore | 30 / 25 / 35, smithore 20 after the first update | 6:84FC, 6:9C1B | run |
| price cap | 250 | 6:98C7 clamp_price | run |
| store M.U.L.E.s, M.U.L.E. price | 14, $100 | 6:865F, 6:8677 | run |
| outfit prices | 25 / 50 / 75 / 100 (food, energy, smithore, crystite) | 6:8668 loop | run (scores) |
| supply/demand price | new = old/4 + 3/32 x old x (demand x 8 // supply) | 6:9833 price_from_supply | run (B, S) |
| food supply/demand | store + per player (food - need)/2 + production; demand 4 x need (+1 on rounds divisible by 4) | 6:97AD | run |
| energy supply/demand | store + per player 3/4 of (energy - users) + production; demand users + 4 | 6:97E8 | run |
| smithore | supply store/2 + store M.U.L.E.s, demand = free plots (max 4) + owned plots without M.U.L.E. (max 8); ratio kept 2..24, floor 50 for that step; then +7 x spread (byte arithmetic, `store.smithore_price_moved`), floor 20, cap 250 | 6:9BD3-9C25 | run (B, S) |
| crystite price | 50 + random 0..99 each round | 6:9C28 | run |
| store lines in an auction | food/energy: store buys at price - 15, sells at that + 35; smithore/crystite: buys at the price (crystite rounded down to 4, at least 4 steps), sells 35 steps higher (step 1, crystite 4) | 5:8842 auction_price_range | run (B, S) |
| price after an auction | food/energy: average traded price (sum // units) if anything traded; smithore/crystite unchanged | 5:9D3B | run (B, S) |
| crystite | the store keeps none after its auction | auction | run |
| M.U.L.E. building | end of round: 2 smithore each, store up to 14; M.U.L.E. price = 10 x (smithore price // 5) | 6:9B95 build_mules_and_price | run (B, S) |
| store fire | store loses its food, energy, smithore | 6:A499 event_store_fire | run (when it happens) |

## Goods auctions: who needs what

* The need table (`goods_need`, $6435; `Colony.goods_need`) is **never cleared**
  during a game. The store's energy price update writes each player's energy users
  into it (6:97F6); the food auction sets it to the food need and the energy
  auction to users + 1 (+1 more for computer players, 5:94D2) - but only before the
  last round (5:9400). The smithore and crystite auctions, and the last round's
  food and energy auctions, use whatever it holds (it decides who starts as a
  seller, the computer traders' eagerness, and when a seller must stop).
  **run** (auction scenarios: Beginner round 6 food/energy now identical tick by tick)
* Pads in auctions (goods and land): up/down count while held; A and B count only
  when newly pressed since the auction last read the pad (`read_joypad`:
  joy_new = (joy_last & $F0 & cur) ^ cur), so holding A out of the market is one
  press, not one per frame. A button already held when the auction starts is not a
  press. **code** (the recorded comparisons feed the game's own per-read presses)
* Tournament food/energy: a computer seller with a surplus under 6 (food) / 9
  (energy), while the store buys under $81, sells a random 0..surplus instead if
  its money is above its reserve - read with the player's number as a byte index
  into the table of 16-bit reserves (5:84D8), so player p gets the bytes p and
  p + 1 (`GoodsAuction._reserve_as_read`). **run** (scenarios_collusion food r2)
* Tournament collusion (5:B2F3 tournament_collusion, 5:A944 collusion, 5:8404
  end_collusion): a buyer and a seller who press A or B within 10 board frames of
  each other start a private deal: the other traders are frozen and dimmed, the
  store leaves the market (its lines are erased), "COLLUSION" blinks three times
  and the clock restarts at $32. When it runs out: "COLLUSION IS OVER", the two go
  back to their start heights, the others and the store come back and the clock
  goes on where it was. Only humans press buttons, so it takes two humans.
  `GoodsAuction._start_goods_collusion` / `_goods_collusion_over`. **run**
  (mule-python tools/scenarios_collusion.py: 2-human Tournament, four goods
  auctions with a private deal identical tick by tick)

## Personal events (start of each development turn)

`random_below(80)`; 0..21 is an event (22/80 chance), 20 tries walking down
(wrapping 0 -> 21) past events already seen this game, bad events for the bottom two
players and good ones for the leader (Flappers excepted) (6:9EF4). Amount =
|`event_amounts`| x 25 x (round // 4 + 1) (6:94BC; table 7:C742: 1 1 -1 2 -3 4 -2 -1
2 4 8 2 3 6 4 2 -6 -4 -4 -4 -1 1). Event 0 gives 3 food + 2 energy, 1 gives 2
smithore, 2 halves food, 6/7/8 are per M.U.L.E. of a kind, 20 loses the last
plot, 21 gives a free plot. Texts: `assets/text/messages.json`
(`text_7_C758_you_just_received_a`). **run** (B development turns)

## Round events (after production, not in the last round)

Pool weighted by the remaining quota (6:A2AF pick_round_event, quota table 6:A30D: pest 3, pirates 2, acid rain 3,
quake 3, sunspot 3, meteorite 2, radiation 2, fire 2). Pest: -5 food on one food
plot; pirates: smithore (crystite on Tournament); acid rain: one row food +3 /
energy -1, then everywhere food +1 / energy -1; quake: mining output halved;
sunspot: energy +3; meteorite: level-4 crystite on a random non-river plot below 3;
radiation: a M.U.L.E. runs away; fire: store stock lost. The bottom two players are
spared pest and radiation. **run** (B: picks and effects)

## Pub and wampus

* Pub: random 0 .. 2 x time left - 1 (8 bit) + `pub_round_bonus`[round // 4]
  (6:8F61: 50 100 150 200); a sum past 255 pays 250 (6:8DFA). **code**
* Wampus: `wampus_reward`[round // 4] = 100 200 300 400 (7:C532, 16-bit; 6:8B51).
  **code**
* A returned M.U.L.E. (corral, A while leading one, outfitted or not) refunds the
  M.U.L.E. price of the moment, not the outfit (4:842D). The assay office
  (Tournament: only its town reaches it) shows the plot's crystite level, 3 for 3
  or more, and the colony knows the deposit from then on (4:88CF). **run**
  (mule-python scenarios_town.py offices_r1: round-1 buy, return, assay of a
  mountain plot - money and frames identical, level 1 found in both)

## Land

* Land grant: one plot per player per round, cursor speed by difficulty (above).
* Land auction start price: the land price, $160 (`land_default_price` 5:B4AD) the
  first time; scale bottom price - $48; bids in $4 steps (`price_step_table`[5]).
* **Land price after a colony sale** (5:A612, then adjust_store_price 7:E15D): the
  winning bid, or half the start price + $52 if unsold; then **minus $60, but not
  below $52** (bottom = price - 27 x 4, at least 4; price = bottom + 48).
  `auction.land_price_after_sale`. **run** (S: sold $408 -> 348, $400 -> 340,
  $340 -> 280; unsold from 280 -> 132)
* The round's "average" (6:AB9B average_price) never changes the price in
  practice: the sale counter `turn_step` is set to $FF by every land-auction step
  (5:A75F), so the increment after a sale leaves 0 and average_price returns.
  **run** (S: count 0 every round)
* A plot sold by a player does not change the land price. **code**
* Confirmed again on the scenario bot's Standard game: sold $836 -> 776, not sold
  from 776 -> 380, sold $440 -> 380. **run**
* Bidding: the land auction is the goods auction's code with `event_id` 5
  (`auction.LandAuction`, a GoodsAuction with the land branches). Everybody but
  the selling player is a buyer at $A8; 2 pixels = $4; the scale's lowest bid
  ("BIDS START AT", `store_sell_price`) sits at the bid line $91, its bottom is
  that - $48, the top line ($54) is lowest bid + $120. A bid counts above the bid
  line; the highest (searched from the last leader on, else from a random player)
  leads if it reaches the lowest bid. Clock: $46 ticks of `auction_time` frames,
  4x faster while nobody in the bidding area pushes (not when a player sells).
  **run** (S: all 3 land auctions of the scenario bot's Standard game, the
  town tester's Standard round-1 sale and all 3 of its Tournament round-1/2
  sales identical on every tick: heights, money, clock, scale, leader, winner,
  price, land price; e.g. $836, $440, $408, $536, $624, unsold 564 -> 274)
* Each board step (5:A6B4 land_auction_step): the leader holding Up at the top
  raises the scale $4 (raise_price_scale; the jump there costs the auctioneer a
  frame); a selling player pushing Up raises it $16 and sends every bidder back to
  $A8, Down lowers it $16 (bottom at least $4). **code**
* Computer bidders (5:A7F5): everyone pushes Up unless it gave up (Down); the
  leader walks down to $90 (the lowest bid) and stays, unless a rival stands at
  most 4 pixels below it: Up if one pushes Up or is within 2 pixels, else Still.
  With the clock under 4 and a bid of $1000+, a rival pushing Up (or a close
  human) makes it give up on a coin toss. They spend money - (ai_random + $400)
  (if short: the lowest bid when under $256 and a quarter of their money covers
  it, else $1), at most the plot's worth (`ai.land_auction_values`). `ai_random`
  ($DA) is the last tie-break byte of the computers' plot choice. **run**
* Private sale (5:A6C2, "COLLUSION"): a selling player pressing A or B while some
  bidder can pay the lowest bid freezes the others; the first such player is put at
  $90, the clock restarts at $32. Pressing again passes the offer to the next one;
  past the last, "COLLUSION IS OVER" and the public auction goes on with its old
  clock. When the private clock runs out the plot goes to that bidder at its bid.
  A and B count only when newly pressed since the last reading. **run**
  (standard_sell: the human sells plot 23 at the land office in round 1; in round
  2's auction they lower the scale, start a private sale (player 2 at $90), pass it
  to player 3, who buys at $332 - identical tick by tick, 2348 ticks)
* After the sale: the winner pays, a selling player gets the money, the plot
  changes hands one frame after the auction's end. Between sales (6:9956): map
  (13 frames), 6 frames, "LAND FOR SALE / PRESS ALL PLAYER BUTTONS" (each human
  presses A or B; after 255 x 12 frames it goes on), one frame, the auction; an
  unsold plot ends the colony's sales; then map, "AUCTION IS OVER", 60 frames.
  **run** (S/T: frame-exact)

## Scoring and the end

money + land ($500 per plot + outfit price of each energy, smithore and crystite
M.U.L.E.; food M.U.L.E.s add nothing) + goods ($35 per M.U.L.E. + each good x the
store price); colony total; after round 12 rating = total // 20000: < 3 failed,
3-4 survived barely, >= 5 succeeded; FIRST FOUNDER from 3 (6:ABBB compute_scores).
Texts in `world/scoring.py`. **run** (B: scores, totals, ranking, messages)
