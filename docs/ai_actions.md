# What a player can do, and what a computer strategy can choose

Every option a human player has in the game (NES rules, `mule_game/world`
and `mule_game/scenes`), and whether a mod's computer strategy
(`modding.ComputerStrategy`: `mods/ai_personalities`, `mods/smart_ai`, the
Neural Champion `neural_full`, ...) can choose it, in which engine and by
which hook.

Engines: **core** = the game's own classes (world/auction.py, world/ai.py,
the scenes; also `play_game(fast=False)`); **fast** = the fast simulation
(sim/fast_auction.py, sim/game.py); **C** = `play_game(engine="c")`
(sim/c_engine: the goods-auction trading and the colony's land auctions in C,
strategies asked through the callback `_ask`; everything else is the fast
path's Python).

With no mods - and for strategies that do not use the new hooks - the game is
the original's: `tools/check_fastsim.py --engine c` and the tests compare.
The original's computers never hunt the wampus; a strategy may only with the
colony's switch on (off by default).

| Phase | Human option | Strategy | Engines | Hook |
|---|---|---|---|---|
| Land grant | Claim the plot under the cursor | yes | all | `land_grant_plot(colony, player, from_plot)` |
| Land grant | Claim nothing (let the cursor pass) | no (dominated: land is worth $500 of score and costs nothing) | - | - |
| Land auction (bidder) | Push up / down / stand | yes | all (C: callback; genome/cunning land traders in traders.c) | `land_auction_move(auction, p)` -> UP / DOWN / STILL |
| Land auction (bidder) | Drop below the bid line and come back in | yes (a buyer who can pay is let back in every step, `LandAuction._set_buyer_limits`) | all | `land_auction_move` |
| Land auction (bidder) | Bid with all its money | yes | all | `land_auction_limit(auction, p, spendable)` (any limit; the original keeps ai_random + $400 back) |
| Development | Put a plot up for sale at the land office (mark it, go back) | **new** | all (the player sales are auctioned before the colony's plots, every level, as LandAuctionsScene) | `land_sale_plot(colony, player)` -> plot / None |
| Land auction (selling player) | Up: raise the scale $16 (bidders sent back); Down: lower it $16; stand | **new** | core, fast; C plays a player's sale with the fast path | `land_auction_move` for `p == auction.selling_player` (None: stands still) |
| Land auction (selling player) | A/B: private sale ("COLLUSION") to the first bidder who can pay; A/B again: offer it to the next | **new** | core, fast (C plays a player's sale with the fast path) | `button_press(auction, p)` -> True, asked for the seller with the moves |
| Development | Buy a M.U.L.E., outfit it, install it | yes | all | `mule_move(colony, player, done)` -> `(plot, good)` |
| Development | Re-outfit an installed M.U.L.E. (pick it up, outfitter, put it back) | yes | all | `mule_move` -> `(plot, good)` on a plot with a M.U.L.E. (pays the outfit) |
| Development | Move a M.U.L.E. to another own plot (swap with the one there), re-outfit on the way or not | **new** | all | `mule_move` -> `(MOVE, from_plot, to_plot, good or None)` |
| Development | Take a M.U.L.E. back to the corral for the M.U.L.E. price | **new** | all | `mule_move` -> `(SELL, plot)` |
| Development | Lead a M.U.L.E. off / press on another's plot (it runs away) | no (dominated: loses the M.U.L.E.) | - | - |
| Development | Buy a M.U.L.E. and give it straight back | no (no effect) | - | - |
| Development | Soil sample at the assay office (Tournament) | yes | all | `assay_plot(colony, player)` -> plot / PASS |
| Development | Soil sample on Beginner / Standard (the office is open on every level) | **new** (opt-in) | all | `assay_every_level = True` (then `assay_plot` is asked on every level) |
| Development | End the turn at the pub (gamble the time left) | yes (always, once done) | all | `mule_move` -> PASS, then `assay_plot` PASS |
| Development | Let the time run out without the pub | no (dominated: the pub never pays less than nothing) | - | - |
| Development | Walk anywhere (the time it takes) | as the original's computers: charged by distance (`turn.walk_cost`), no free walk | all | - |
| Development | Hunt the wampus (walk to a mountain, touch it while it shows) | **new** (opt-in twice; off by default) | all (the development turn is Python in every engine, the approximate one too) | `hunts_wampus = True` + `hunt_wampus(colony, player, view)` -> mountain plot / None, and the colony's switch: `play_game(computers_hunt_wampus=True)` or the Opponents mod's WAMPUS HUNT (ON/OFF, default OFF). The original's computers never hunt |
| Development | (mods) put up a building | the building's `computer_choice`, not the strategy | all | `ModBuilding.computer_choice` |
| Start | (mods) species | yes | all | `species(colony, player)` |
| Goods auction | Declare: push up (seller) / down (buyer) any frame while the clock runs, as often as wanted | **new** | all (C: the declaring is the fast path's Python) | `declare_role(auction, p, left)` -> 1 / 0 / None, each clock frame |
| Goods auction | Plan: role and amount before the clock | yes | all | `plan_goods(auction, p)` (sets `auction.role[p]`, `auction.wants[p]`) |
| Goods auction | Spend all its money (no reserve) | yes | all | `plan_goods`: `auction.reserve[p] = 0`, `auction.spendable[p] = auction._purse(p)` (tested) |
| Goods auction | Move up / down / stand (both buttons: stand) | yes | all (C: callback; genome/cunning traders in traders.c) | `goods_move(auction, p)` -> UP / DOWN / STILL (or-ed with `allowed`) |
| Goods auction | Trade with the store or a player (who is at the line decides) | yes (by position, as a human) | all | `goods_move` |
| Goods auction | "SELLER AT CRITICAL LEVEL!" (Standard/Tournament): sent back up, may go down again and sell below its need | **new** (opt-in) | all (C: `has_strategy` bit 2) | `human_critical_level = True` (Beginner: out, as for humans; the original's computers: always out) |
| Goods auction | "BUYER'S STRAPPED FOR CASH!": sent back down to its start, may bid again as far as its money goes (out to its start once it cannot pay the store's bid) | **new** (opt-in) | all (C: `has_strategy` bit 4) | `human_broke_rule = True` (the original's computers: marked broke, wants 0, walk down for the rest of the auction) |
| Goods auction | Tournament: press A/B within 10 frames of a buyer/seller ("COLLUSION", a private deal: the others and the store frozen, a $32 clock) | **new** | core; the fast path and the C engine play a Tournament goods auction with a seat that presses by the core's auction (`sim.game.run_goods_auction`) | `button_press(auction, p)` -> True, asked with the moves (Tournament goods auctions only); `goods_move` keeps moving the colluders |
| Goods auction | Skip the SURPLUS/SHORTAGE blinking (A/B) | no (display only: computer-only games skip it anyway) | - | - |

`modding.ComputerStrategy` (mule_game/modding.py) describes each hook.

## The new hooks (all off unless a strategy asks)

* `ComputerStrategy.declare_role(self, auction, p, left) -> 1 | 0 | None` -
  asked on each of the `world.auction.declare_frames(colony)` frames
  (13 x half the auction clock's tick - 1: 493 on Beginner's first round,
  246 on Beginner after it, 142 on Standard, 116 on Tournament) on which a human's stick is read,
  after the original's plan and `plan_goods`, in seat order. 1 seller, 0
  buyer (sets `auction.role[p]` and `auction.seller[p]`, as a human's push),
  None keeps it. `left`: calls still to come (0 on the last). Only asked if
  the strategy's class overrides it (`modding.declares_itself`). The
  strategy may also set `auction.wants[p]` there. The other players' current
  declarations are `auction.seller`.
* `ComputerStrategy.human_critical_level = True` - the human's rule at
  "SELLER AT CRITICAL LEVEL!" (`GoodsAuction._out_at_critical_level`).
* `ComputerStrategy.mule_move` may answer `(self.MOVE, from_plot, to_plot,
  good_or_None)` or `(self.SELL, plot)` (`world.ai._strategy_mule_errand`;
  steps `ai.MoveMule` / `ai.SellMule`). A move that cannot be made (not its
  plots, no M.U.L.E. on `from_plot`, a mining M.U.L.E. onto the river, the
  outfit unaffordable) ends its M.U.L.E. moves for the turn, as PASS. Time:
  a move is two install trips, a sale one.
* `ComputerStrategy.assay_every_level = True`.
* `ComputerStrategy.button_press(self, auction, p) -> bool` - True is A/B
  pressed (`auction.ready[p] = 0`, as `_read_inputs` sets a human's), False
  not. Asked once a board cycle right after the moves (where the humans'
  buttons are read), only if the class overrides it, and only where a press
  does something: Tournament goods auctions (collusion, 5:A944 /
  `_check_collusion`: a buyer and a seller pressing within 10 frames) and
  the land auction of a plot the strategy sells (the private sale,
  `_land_step` / `_private_sale_step`). In a goods collusion the colluding
  strategy's `goods_move` is still asked (the original's computers stand
  still). The fast path and the C engine have no collusion: a Tournament
  goods auction with a pressing seat is played by the core's auction (exact,
  about 5x slower than the C engine); player land sales are the fast path's
  in both.
* `ComputerStrategy.human_broke_rule = True` - "BUYER'S STRAPPED FOR CASH!"
  as for a human (`GoodsAuction.broke_as_human`): not marked broke, sent
  back down to its floor, out (to its start) once its money is below the
  store's bid; the money check is the human's: `_set_buyer_limits` keeps
  every buyer below what it can pay, and `_set_allowed_moves_*` lets it only
  go down when it cannot pay the next step. Pair it with `plan_goods`
  setting `reserve[p] = 0` to bid with all its money as a human.
* `ComputerStrategy.land_sale_plot(self, colony, player) -> Plot | None` -
  after the M.U.L.E. moves, with at least the assay's minimum time left;
  asked again until None (one plot a trip, an assay trip's time each; step
  `ai.LandForSale`). The plot is auctioned at the next land auctions with
  the player as seller; `land_auction_move` moves it as the seller.

## The wampus (world/wampus.py)

* Switch (off by default): `colony.computers_hunt_wampus` - set by
  `play_game(..., computers_hunt_wampus=True)` in the simulations, or by the
  Opponents mod's setting WAMPUS HUNT (`ai_personalities` setting `wampus`,
  ON/OFF) through the `computers_hunt_wampus` adjust. Off: the hook is never
  asked and nothing is drawn (games identical).
* Opt-in: `ComputerStrategy.hunts_wampus = True` and its own
  `hunt_wampus(self, colony, player, view) -> Plot | None`. Asked when the
  turn's errands are done (before the pub), on every wampus step (12 frames):
  the mountain plot to wait at (one of `view.mountains`), None to stop and go
  to the pub. `view` (`WampusView`): `mountains`, `seen` (the mountain it is
  in sight on now, else None), `last_seen` (this turn), `at` (where it waits
  or walks to), `walking` (frames still to walk), `time_left`, `catches`,
  `reward` (the round's: $100-400).
* The wampus runs exactly as during a human's walk (`wampus_task`,
  `wampus_caught`): the turn start's hiding place and hidden time, its
  steps, blinks, moves, the mods' wampus adjusts and the random numbers in
  the same order; a catch pays `events.catch_wampus` and hides it again.
  What a computer's walking is: 24 frames a column and 32 a row from the
  town (or the mountain it waited at) plus 36 up the mountain, the clock
  running; it waits beside the spots (where the wampus can still show) and
  catches it when it shows on its mountain while it waits there. With no
  time left the turn ends without the pub. Steps: `wampus.WampusCaught`.

## The approximate simulation

`sim/approx` (`--sim approx|hybrid`) models none of the auction options a
strategy opts into (`declare_role`, `button_press`, `human_critical_level`,
`human_broke_rule`): its goods auction refuses such a seat with a
`ValueError` naming them (`modding.human_options`). The development options
(M.U.L.E. moves and sales, samples, land sales) are the exact Python code in
every simulation, and a player's land sale is always auctioned exactly; so is
the wampus hunt (part of the development turn).
