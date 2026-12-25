# What wins M.U.L.E., and how the cunning computer plays

Research notes behind `mods/smart_ai` ("Cunning computers"): the rules that
decide who wins (from this remake's world/ code, which follows the NES
original), how the original computer players decide and where that can be
exploited, what human players recommend, and which of those ideas the
cunning computer uses - each with its measured effect in `tools/ai_duel.py`
(one cunning computer against three original ones, the cunning seat
rotating; a seat's fair share is 25%).

No wampus hunting: the cunning computer never chases the wampus (the
original computers don't either), by design.

## 1. What the score counts

`world/scoring.py`: **money + land + goods**.

* land: $500 a plot, plus the outfit price of every energy, smithore and
  crystite M.U.L.E. (food outfits are not counted - a quirk of the
  original's floating-point code);
* goods: $35 a M.U.L.E., plus every unit held x the store's price.

Consequences:

* A plot bought for less than $500 already pays, in score, before anything
  is produced on it. In the last round the original computers value a plot
  at 0 (8 x points x rounds left), so land there is nearly free.
* An energy / smithore / crystite outfit costs nothing in score (it comes
  back as land); a new M.U.L.E. costs its price less $35.
* Goods count at the store's price at the end. Smithore and crystite prices
  are not changed by the auctions' trades (food and energy end the auction
  at the average traded price), so selling a mineral to the store at its
  bid is roughly score-neutral; holding it is a bet on the next price and
  against the pirates.

## 2. The economy (world/store.py, production.py, events.py)

* **Production per M.U.L.E.** = the plot's base (plains/mountains: food 2,
  energy 3, smithore 1; river: food 4, energy 2, smithore 1 - on the NES
  mountains do *not* raise smithore; crystite: the plot's crystite level
  0..4) + **1 per 3 M.U.L.E.s of that good the owner has** (the learning
  curve: *every* M.U.L.E. of the good gains, so n M.U.L.E.s make about
  n x (base + n/3): output grows with the square of the count - the "3+
  M.U.L.E.s of a type" bonus) + **1 if any of the four neighbouring plots is
  the owner's and works the same good** (at most +1), then a random spread
  (none on Beginner, +-half on Standard, +-full on Tournament), at most 8.
* **Energy**: every non-energy M.U.L.E. uses one unit; short of it, that
  many M.U.L.E.s (random) produce nothing.
* **Food**: each player eats the colony's food need (rises at rounds 4 and
  8); short of it, the development turn is cut in proportion.
* **Spoilage**: food above the need loses half, energy above use a quarter,
  smithore and crystite above 50 units are lost.
* **Prices**: ratio = demand x 8 // supply; new = old/4 + 3/32 x old x
  ratio (ratio 8 keeps the price). Food: supply = store + half of each
  player's spare + production, demand = 4 x need. Energy: supply = store +
  3/4 of spare + production, demand = all users + 4. Food and energy have
  floors of 30 / 25, cap 250. **Smithore**: supply = store's smithore / 2 +
  its M.U.L.E.s, demand = M.U.L.E.s wanted (unmuled owned plots + up to 4
  free plots, at most 8), ratio kept within 2..24, floor 50 for that step,
  then a random +-7 x spread, floor 20. So the store always buys smithore,
  at about $36-64 at worst: smithore is an unlimited sink. **Crystite**: a
  fresh random price of 50..149 every round, whatever is sold.
* **M.U.L.E.s**: the store builds them from smithore (2 units each, up to
  14) and prices them at 10 x (smithore price // 5).
* **Round events** (after production, not in the last round): one per
  round, drawn from a pool holding pest 3, pirates 2, acid rain 3, quake 3,
  sunspot 3, meteorite 2, radiation 2, fire 2 - so the odds of each event
  follow exactly from the events already seen. **Pirates** take every
  player's smithore *and the store's* (crystite instead on Tournament) and
  that round's output of it. Pest and radiation spare the bottom two
  players.
* **Personal events**: bad ones never hit the bottom two players, good ones
  never the leader (catch-up rule). Each happens at most once a game.
* **Pub**: random 0 .. 2 x time left - 1, + 50/100/150/200 by round // 4,
  at most 250.

## 3. How the original computers decide (world/ai.py, world/auction.py)

* **Land and M.U.L.E.s**: a price forecast (two or three simulated rounds,
  everyone's goods put on the market) turned into "points" (price // 8);
  a plot's worth = min(units, 8) x points, + bonuses for food/energy it is
  short of. It installs the best gain of at least 2 points; it re-outfits
  freely. It never sells land, never chases the wampus, goes to the pub
  with the time left.
* **Land auctions**: its limit is 8 x (plot points + random 0..3) x rounds
  left (so **0 in the last round**, little in round 11), at most its money
  less $400 and a random byte; it pushes up until it leads, then drifts
  down. Exploitable: (a) it pays up to that limit, so a bluffer can walk it
  up; (b) late land is nearly free.
* **Goods auctions**: food/energy - it trades exactly its surplus/shortage,
  sellers come down at random (slower when it thinks the good is scarce),
  buyers go up at random; smithore - it sells everything once the store
  pays $50 (+1 on Tournament), otherwise only enough to get back to $1000;
  crystite - everything at $100, else for cash; it buys minerals only when
  cheap and it is rich. In the **last round it trades nothing**.
* Exploitable: it never anticipates a shortage (it reacts to the last
  status screen), never counts the pirates, never times crystite (sells all
  at 100 whatever the round), and its limits are formulas we can compute.

## 4. What human players recommend (sources)

In my own words; each line says whether the cunning computer uses it and,
where measured, its effect.

| Strategy | Source | Used? |
|---|---|---|
| Get more than your share of land (11 plots); adjacent plots for the neighbour bonus | StrategyWiki walkthrough (player's tournament notes), https://strategywiki.org/wiki/M.U.L.E./Walkthrough | yes - land bids up to the plot's worth (land valued as $500 sure + forecast earnings), neighbour bonus in every valuation |
| Specialise: the learning curve rewards many M.U.L.E.s of one good | Wikipedia (economies of scale), https://en.wikipedia.org/wiki/M.U.L.E. ; the original's formula | yes - `LEARNING_WEIGHT`, tuned |
| Convert food M.U.L.E.s to smithore/crystite by round ~10 unless food is dear; stockpile energy first | StrategyWiki walkthrough | yes, through the valuation: re-outfits when the mineral earns more over the rounds left |
| Forget smithore on Tournament (crystite pays more) | StrategyWiki walkthrough | yes - each plot's good is chosen by expected earnings (crystite at its average price) |
| Hold smithore back to cause a M.U.L.E. shortage (prices rise) | StrategyWiki walkthrough; Wikipedia | ruthless only (keeps smithore from the store while it is short of M.U.L.E.s) |
| Store's food/energy stock is limited - watch it; buying up surplus causes shortages | ctrl-alt-rees MULE.TXT, https://ctrl-alt-rees.com/archive/www.cyou.com-~richard/MULE.TXT | yes - the market corner |
| When the store and the computers are out of energy, hold your surplus: their mines stop | MULE.TXT | partly - the squeeze sells to short buyers only at a high price (selling high beats pure denial against the best of three rivals) |
| The computer chases land bids: you can make it overpay; but don't get stuck with a plot it dropped | MULE.TXT | yes - the land bluff, with a safe escape |
| Smithore is worth ~$50 at the store; never buy it from rivals above that (pirates) | speedrun.com M.U.L.E. guide notes, https://www.speedrun.com/mule/guides/s7o9k | yes - pirate odds counted in every mineral decision |
| Let others pay for assays; take the best crystite plot next | MULE.TXT | yes on Tournament via the colony's known crystite survey |
| Last month: don't sell surplus (it counts at the store's price) | MULE.TXT | yes - in the last round it sells only above the scored price and buys nothing |
| Food shortage costs time, energy shortage costs output, smithore shortage dear M.U.L.E.s | Wikipedia; NES manual | yes - premiums for own shortfalls |

## 5. Choosing the approach

Options weighed (measured on this machine, which shared its CPU with other
simulation jobs: a whole computer-only game takes 1-3.5 s):

* **Monte-Carlo rollouts with the real world/ code** (clone the colony,
  play the rest of the game with the original computers as the rivals'
  policy). The most faithful, but the auctions are emulated frame by frame:
  one rollout of the rest of a game costs 0.5-3 s, and a decision would
  need dozens - far over the 100-200 ms a decision may take in a windowed
  game. Not used for live decisions.
* **Parameter optimisation** of the hand-written constants (random search /
  evolution with seeded games). Implemented (`tools/tune_smart_ai.py`,
  writes `mods/smart_ai/tuned.json`), but the measurement noise is large:
  the margin over the best rival has a spread of ~3000 a game, so telling
  two settings 300 apart needs several hundred games each. One-at-a-time
  screens of the constants (60 games each) found nothing outside the noise
  except the structural fixes below; no tuned.json is shipped yet.
* **A model-based planner** (what the cunning computer now uses for
  development): the exact production rule and the store's exact price
  formulas as the model, searched over whole-farm outfit plans in a few
  milliseconds. Its big win came from seeing what the greedy chooser could
  not (the learning-curve steps, our own output moving the price), and from
  two failures found by tracing games round by round (below).

**What tracing whole games showed.** The cunning computer (old version)
regularly (1) ran out of food - the turn time is cut in proportion to the
food missing, and a computer with less than 35 time installs nothing, so
it went whole rounds without a new M.U.L.E. - and (2) spent all its money
on land at auction and then could not pay M.U.L.E.s for the plots it had
(10-13 plots, 5-6 M.U.L.E.s). Meanwhile the winning original players made
their money selling food at $176-250 when the colony ran short. The fixes:
a food shortage valued at what it really costs (`SHORT_FOOD_PREMIUM` 100 a
unit, and bought at the auction up to price + that), land bought only with
money left for a M.U.L.E. and outfit on every unmuled plot, and the planner
valuing food and energy at the forecast price (so it grows food when the
colony is going short).

## 6. The cunning computer's model (mods/smart_ai)

| Part | Rule it uses | Module |
|---|---|---|
| Rivals' production watched | every player's M.U.L.E.s (expected units: plot, learning curve, neighbour), stocks and needs -> the store's next food/energy price (`PriceCurve`: price as a function of our own output) | market.py |
| Economies of scale | exact: base + count // 3 for *every* M.U.L.E. of the good, +1 for an own neighbour on the same good, mods' changes, output cap; the planner searches whole farms (hill climbing from the current farm and from "all one good" starts), so it builds towards 3/6/9 | planner.py |
| Food and energy | own needs at the forecast buy price + a shortage premium (food 100 / unit: lost turn time; energy 250 since section 7c: a M.U.L.E. off); surplus at the forecast bid with our output on the market | planner.py, valuation.py |
| Pirates | exact odds from the event pool (2 of 20, one event a round, none in the last round): smithore on Beginner/Standard, crystite on Tournament; every mineral kept is discounted by them | market.py |
| Crystite timing | the price is a fresh 50..149 each round: keep while the price is below the optimal-stopping value of waiting (backward induction over the auctions left, pirates counted), sell when above | market.py, goods_auction.py |
| Speculation | buy smithore/crystite from players when it is worth more kept (pirates, later prices, the score) than its price + `SPEC_EDGE`, with at most `SPEC_BUDGET` of the money above `CASH_TARGET` | goods_auction.py |
| Land | the $500 of land is sure score (bid up to $480 for it), the M.U.L.E.'s forecast earnings at `GENUINE_SHARE`; never leaving less than a M.U.L.E. + outfit for each unmuled plot; the bluff walks rivals up to their computed limits | land_auction.py |
| Corner / squeeze | as before: buy the store out of food/energy rivals need; sell to short buyers only high, no undercutting | goods_auction.py |
| Last round | sells nothing below the scored price, buys nothing; late land (the originals value it at 0) bought up to its land value | goods_auction.py, land_auction.py |
| Crystite map | the expected level of every plot over the crystite maps still possible after the colony's assays (3 peaks, diamonds); its own soil samples where the answer moves its estimates most | crystite.py |
| Energy | its own energy planned 2 units above the M.U.L.E.s' use; a missing unit valued at $250 (a crystite M.U.L.E. dark), in the plan and at the auction | planner.py, valuation.py |
| Food carried over | the next auction's stock = (held - need) / 2 + made; food planned 2 above the need (output varies +-full on Tournament) | valuation.py, planner.py |
| Turn time | empty plots filled before any re-outfit (about 3 installs fit in a turn) | planner.py |
| Species | Flapper (good events even while leading; +$600 except on Tournament) | __init__.py |
| Wampus | never hunted (the originals don't either) | - |

Not done (and why): selling own land to an original computer that
overvalues it (the core has no hook for a computer to put a plot up for
sale; the duel harness does not simulate player land sales); buying the
store's M.U.L.E.s out to starve rivals (a M.U.L.E. costs its price less $35
in score, the rivals then re-outfit instead - not worth it on paper,
untested); end-game smithore-price manipulation (the last price is set
before the last auction from the store's smithore and M.U.L.E.s; holding
smithore back raises it for every holder, the originals hold as much).

## 7. Measurements

`tools/ai_duel.py`, one cunning computer (rotating seat) against three
original computers, games 0-99 (the seeds `ai_duel` uses), sharp unless said:

| Setting | Wins (fair share 25%) | Mean margin over the best original | Average score vs originals |
|---|---|---|---|
| Standard, before this work | 40% | -1054 | +7% |
| **Standard** | **46%** | -188 (median -261) | +12% |
| **Standard, ruthless** | **51%** | -84 (median +48) | +12% |
| **Tournament** (before: 45% of 40) | **64%** | +2799 (median +1868) | +40% |
| **Beginner** | **56%** | +142 | +9% |

The target (90% on Standard and Tournament) is **not reached** (these are the numbers before the Tournament push of section 7b).

Ablations (Standard, 60 games, seeds 1000-1059; one game's margin varies
by about 3000, so differences under ~10 points / ~500 are noise):

| Change | Wins | Mean margin |
|---|---|---|
| everything on (planner, food fix, land cash rule) | 52% | +80 |
| planner off (the old one-at-a-time M.U.L.E. choice) | 42% | -588 |
| before the food fix and the land cash rule (planner off) | 38% | -865 |
| ... and the forecast surplus price off | 42% | -852 |
| ... and the mineral timing off | 40% | -686 |
| ... and speculation off | 38% | -865 (never triggered on Standard) |
| re-outfit margin 150 instead of 40 | 58% | -108 |
| food shortage premium 200 instead of 100 | 50% | +87 |
| land: forecast earnings at 1.1 instead of 0.85 | 53% | +92 |
| energy shortage premium 80 instead of 35 | 45% | -279 |
| extreme specialisation (learning weight 2.5, no shortage premiums; old chooser) | 38% | -1614 |

Earlier ablation of the groups of tactics (old version, 100 games, seeds
0-99): all on 40%; land off 18%; market off 20%; development off 27%; all
off 25%.

## 7b. Tournament push (species, food carried over, the crystite map)

All on Tournament, one cunning computer against three original ones, the
cunning seat rotating (game n: seat n mod 4), **the same 200 seeds (0-199)
for every row** (paired: the "diff" is the mean of the per-game
differences, with its standard error), played with the fast simulation
(`mule_game/sim`, the same games as the core's). Margin: the cunning
computer's score less the best original's.

| Change (cumulative) | Wins | diff vs row above | Mean margin |
|---|---|---|---|
| before (Mechtron, old ai_duel run, seeds 0-199) | 61% | | +2,310 |
| Flapper (`species`, default now) | 62% | +1 (other games: noise) | +2,666 |
| **food/energy carried over counted exactly** (`valuation.CARRY_EXACT`) | **72.5%** | **+10.5 +- 3.6** | +5,070 |
| food planned 2 units above the need (`planner.FOOD_SAFETY = 2`) | 75% | +2.5 +- 3.6 | +4,965 |
| crystite map from every assay (`crystite.py`) + own soil samples (`ASSAY`) | 79.5% | +4.5 +- 4.2 | +5,644 |
| empty plots before re-outfits (`planner.FILL_FIRST`) | **81%** | +1.5 +- 2.7 | **+6,258** |

The final player of this section (section 7c then takes it past 90%): **Tournament 81%** (200 games, margin
+6,258, average score 25,810 vs the originals' 15,885: +62%) and **Standard
89%** (200 games, margin +4,083, average score +44%). Ablations of the final player (same 200
seeds): Mechtron instead of Flapper 79% (-2.0 +- 2.5, margin -1,059 +- 429);
no food/energy corner (buying the store out) 79% on 102 games (+0.0 +- 3.4:
it neither helps nor hurts against the original computers, who react to
shortages only after the fact).

Where the money comes from (final, Tournament, a game): crystite sold
+$11,800 (originals +$3,000), smithore +$3,200, food +$970 (originals
-$260), energy -$640; land at auctions $2,700 for 3.4 plots; pub $1,470
(originals $1,280); its turn cut short by a food shortage 2.1 rounds a game
(originals 6.2). **Still missing for 90% on Tournament**: the 19% it loses
are mostly games where an original gets the crystite peak (or 2 of them)
first, and the energy it still buys; candidates: a land-grant layout that
claims the expected crystite cluster in rounds 1-2 (before anything is
assayed the map's middle is only ~1.0 vs ~0.6 at the corners), energy
safety like the food's, and rollouts with the fast simulation for the land
decisions.

What each one is:

* **Species** (`ComputerStrategy.species`, the `species` setting). A
  species changes only the starting money (Humanoid $600, Flapper $1600,
  others $1000 - but on Tournament *every computer* starts with $1200
  whatever its species) and the Flapper's luck: the catch-up rule keeps good
  personal events from the leader, except a Flapper (events.py
  `_allowed`). So for a computer a Flapper is never worse; on Tournament
  the gain is only the luck while leading (measured: within the noise).
* **The carry-over bug.** The planner and the needs counted the food held
  now as half of it carried to the next auction; the rule
  (production.goods_before_auction) eats the need first, then half of the
  rest spoils - so it thought it had about two units of food more than it
  would, every round, and planned too little food (the same for energy:
  the M.U.L.E.s' use first, then a quarter spoils). Traces showed whole
  rounds with 0-2 food of 5 (turn time 10-50 of 127: nothing installed).
  The largest single gain of this round.
* **Food safety.** Tournament output varies by +-full: planned exactly at
  the need it falls short half the time, in a colony where the store is
  out of food from about round 5 (price $150-250). Two units above.
  (A larger shortage premium, 250 instead of 100, changed nothing.)
* **The crystite map** (`mods/smart_ai/crystite.py`). The planet puts 3
  level-3 peaks on 3 random plots and spreads each as a diamond (2 next to
  it, 1 two steps away), none on the river: one of C(45,3) = 14,190 equally
  likely maps. Every assay (public) rules maps out; the expected level of a
  plot over the maps still possible replaces the survey guesses (the
  original counts a guess at 2/3 and knows nothing before the first find).
  Only public knowledge is read (a test swaps the hidden levels and checks
  the estimate does not move). Alone it did not help (69%, -6 +- 3.7): the
  gain came with **its own soil samples** (new hook
  `ComputerStrategy.assay_plot`): the sample whose answer moves the
  estimates of its own and the free plots most (expected squared change,
  one numpy pass over the maps), none when no sample would move them
  0.05 - instead of the original's "highest guess, until 3 peaks are known".
* **Fill first.** A computer's turn has time for about three installs
  (each costs 25 + 4 a step of walking, and 35 must be left to start one);
  a re-outfit used a slot while a plot stood empty. Empty plots now come
  first. Empty plot-rounds per game: 9.6 before this round, 6.0, now 4.4 -
  of those 3.4 are plots its turn had no time left for (the land grant
  gives a plot every round, auctions about 3 more a game), 0.6 no money,
  0.3 no M.U.L.E. in the store; none left for want of a choice. A
  computer's M.U.L.E. is bought and installed in one step (world/ai.py), so
  none is ever wasted.

Tried and **rejected** (same seeds, vs the row they were tried on):

| Idea | Wins | Margin | Why it fails |
|---|---|---|---|
| **Smithore corner** (`goods_auction.ORE_CORNER`: buy the originals' smithore at about the store's bid from round 2 - the pirates take crystite on Tournament - so the store builds fewer M.U.L.E.s and the price rises) | -6.0 +- 3.5 | -1,837 | the originals' empty plots rose (11 -> 13 plot-rounds a game) but the money tied up in smithore cost more: the store's 14 M.U.L.E.s last several rounds, its price only rises once they are nearly gone, and smithore above 50 units spoils |
| surplus counted up to $250 instead of $150 | -1.0 +- 1.7 | +104 | noise |
| land: forecast earnings at 1.1 instead of 0.85 | -0.5 +- 0.9 | -399 | pays more for the same plots |
| moves ranked by gain per unit of turn time | +1.0 +- 2.4 | -351 | the near plots are not the valuable ones |
| food shortage premium 250 instead of 100 | +0.5 +- 2.9 | -234 | the carry-over fix already feeds it |

## 7c. Past 90% on Tournament: energy

Same method (seeds 0-199 paired, one cunning computer against three
original ones, seat rotating, fast simulation), and every adopted change
confirmed on a **fresh set of 200 seeds (1000-1199)**.

| Change (cumulative) | Seeds 0-199 | diff | Seeds 1000-1199 |
|---|---|---|---|
| section 7b's final player | 81.0% (+6,258) | | |
| energy planned 2 above the use (`planner.ENERGY_SAFETY = 2`) | 82.0% | +1.0 +- 3.2 | |
| ... and an energy shortage valued at $80 more a unit | 85.0% | +4.0 +- 3.3 | |
| ... at $150 | 87.0% (+8,979) | +6.0 +- 3.4 | 85.5% (+7,552) |
| **... at $250 (`valuation.SHORT_ENERGY_PREMIUM = 250`): final** | **90.0%** (+8,803) | +3.0 +- 2.8 vs $150 | **91.5%** (+8,055; +6.0 +- 2.7 vs $150) |

**Final: 90.0% and 91.5% - 90.75% over 400 games.** Standard: 96% (200 games, +7.0 +- 2.6 over the 89% before).

Why energy: every non-energy M.U.L.E. needs a unit at production, or it
makes nothing - and the cunning computer's M.U.L.E.s are mostly crystite
(3-5 units at ~$100+ each). The old premium ($35: "a unit's price") made it
plan to buy energy; the colony is often short, so it bought dear (-$640 a
game, up to -$5,000 in the games it lost) or ran M.U.L.E.s dark. A missing
unit really costs about a crystite M.U.L.E.'s output: $250.

Tried on top of the $150/$250 player and **rejected**:

| Idea | Seeds 0-199 | margin | notes |
|---|---|---|---|
| energy shortage at $400 | -6.2 +- 4.4 (96 games) | -961 | over-builds energy |
| land grant denial (`development.DENY_SHARE` 0.3: + 0.3 x the best rival's worth of the plot) | -0.5 +- 1.9 | -311 | the originals' targets are seldom the plots it wants |
| crystite valued at the optimal-stopping hold value (`CRYSTITE_HOLD_WORTH`) | +0.5 +- 1.3 | -399 | |
| walk penalty 15 instead of 6 (nearer plots: more installs a turn) | 0.0 | +8 | the same plots chosen |
| smithore valued at 0.8 / 1.0 / 0.3 of today's price (instead of 0.5) | -3.0 / -7.6 / -1.0 | -784 / -1,238 / -336 | today's high prices do not last |
| crystite sold from 1.05 of the hold value | -1.0 +- 1.4 | -423 | |
| fewer soil samples (`ASSAY_MIN_GAIN` 0.2) | 0.0 | 0 | the same samples |
| food shortage at $150 | +4.5 +- 2.2 | +584 | but **-4.5 +- 2.6** on the fresh seeds: noise |
| food shortage at $200 | +1.0 +- 2.5 | +65 | |
| land bids at 0.7 of the forecast (`GENUINE_SHARE`) | +1.0 +- 1.0 | +184 | fresh seeds -1.0 +- 1.0, +178: the same wins, a little cheaper land - a candidate |

Losses that remain (20 of 200): games where its crystite land is poor
(22 crystite M.U.L.E.-rounds a game against 39 in its wins, $5,900 of
crystite sold against $12,300) and an original rides a dear smithore
market ($8,700 of smithore). Not done: fast-sim rollouts for the land
decisions (a rollout of the rest of a game is ~0.3-0.5 s; a decision needs
dozens) and a routing of installs - the core's computer turn charges every
install as its own trip from town (4 a step + 25), so the order does not
change the time; only nearer plots would, and a higher walk penalty chose
the same plots.

## 7d. Walking on the auction board; selling late into climbing bids

**Jitter.** The mod computers (cunning and personalities) used to step up one,
down one for whole auctions: a seller's target price (falling with the
clock) lay between two board positions, and the rule "down while above
target + step - 1, up while below target" has no position between them. A
seller now stands at the position just at or below its target (down while
above it, never below the least it takes; up while a step up is still at or
below it) - exactly one position fits. Measured on two 8-player Tournament
games (cunning x2, champion, trader, shark, broker, baron, grocer; the core's
auctions, every board step): direction reversals 0.65 a second per trader
(the worst 10% over 2.4) before, 0.01 (0.05) after. The original computers
(no mods) reverse 0.01 a second - they do not jitter, and they are untouched.

**Walking together.** Before: 39% of the moves of two mod computers on one
side were level, the same way, in runs of up to 300 board steps. Every mod
computer now has a **temperament** (mods/smart_ai/motion.py): a reaction
delay, a pace (it skips some steps), now and then a short pause, a
commitment (it turns round only after wanting to for 2-4 steps), a lean of
its target path (+-1 price step at most, fading with the clock: never a
limit), and it lets a level neighbour stepping the same way go first. Drawn
per game and seat from a hash of the game generator's state (read, never
drawn: the game's random sequence is unchanged; a game replays exactly),
for the personalities from their patience and markup genes as well. Setting
``temperament`` (0-100, default 50; 0: alike). None of it applies to a
trader beyond its limits or in a trade; in the last 12 ticks, for a corner,
and within two price steps of the other side's best price (a trade in reach)
it only staggers. After: 9% level-and-same-way moves, runs of at most 6
steps (the board's own shifts while the price scale rises not counted). The
original computers walk in lockstep a lot (68% of their moves, runs of 45) -
that is the original game and stays so.

**Selling late into climbing bids** (``BidWatch``, cunning: ``BID_WAIT``;
personalities: gene ``bid_wait``, on for Lucky Champion and Energy Baron).
A food or energy seller (smithore with the store out of it) with units left,
while the best player's bid has risen 3+ steps over the last 12 board steps
and not fallen, and the buyers still in are short of more than the other
sellers and the store can give, stays above the bids; it comes down when the
bids stop rising or when only the ticks it needs to walk to the best bidder
(at its pace) + 6 (12 with other sellers) are left. Measured (cunning vs 3
originals, Tournament, games 0-99): it triggers in about a quarter of the
games; in the first such auction of each game (the same game state with and
without it) the cunning computer got $61 a unit instead of $49 (+24%), but
sold 64 units instead of 74 - $3,901 against $3,644 in all (+7%). Not done:
selling in chunks (back up after a unit while the bids still climb).

**Win rates** (one cunning vs three originals, Tournament, 300 games): 88.0%
(+$8,319 over the best original) before, 87.3% (+$8,106) with all of the
above - the same within the noise (one standard error about 2%); games 0-49:
94% before, 96% after. A middle
state with a lean of +-3 steps cost about 20 points (a seller asking a few
steps more loses sales to the originals) and is not used. Gauntlet of the
top personalities (3 originals each, 100 games each, paired): before
Lucky 76%, Champion 75%, Baron 71% (margins +7,883 / +8,715 / +8,474);
with ``bid_wait`` on for all three (an earlier temperament) 78 / 69 / 76%, so
it is on for Lucky and Baron only; final: 74 / 73 / 75% (+7,546 / +8,538 /
+8,937). The spoiler and the helper walk without a temperament
(``liveliness = -1``: their tactics were trained without it).

## 8. What would get it further

* The biggest single leaks the traces still show: plots without M.U.L.E.s
  (a computer installs at most about three M.U.L.E.s a turn; every
  re-outfit uses one of those slots), and the late-game food windfalls
  (food at $176-250 for several rounds) going to whichever original player
  happens to have the food M.U.L.E.s.
* A value model learned from self-play (final-score lead from the round's
  state) to replace the hand-set food/energy premiums and land shares;
  tune_smart_ai.py runs with hundreds of games per candidate.
* Round-level lookahead with a cheap auction model (the store's price
  update and each original's trade plan, without the frame-by-frame board)
  - fast enough to roll out the rest of the game for the land and
  development decisions.
