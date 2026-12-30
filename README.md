# M.U.L.E. with trained AI opponents

A re-implementation of the NES M.U.L.E. (1990), rebuilt from the ROM and used
as an environment for training game-playing agents:

- **Evolved players:** rule-based strategies with a 57-gene genome, searched
  with MAP-Elites.
- **Neural Champion:** a 362k-parameter transformer trained with imitation
  learning, DAgger and league PPO.
- **Cooperative agents:** players that maximise the colony's total score
  instead of their own.
- **Fast simulator and C engine:** headless, and verified to play games
  identical to the full game.

With no mods enabled the game plays like the original. The AI opponents, up
to 8 players, new maps and the rest are optional mods.

## Install (Windows)

1. **Code → Download ZIP** and extract it, or clone the repo.
2. Run **`Install MULE.exe`**. No Python or admin rights needed.
3. **Install → Finish.** The game launches and a desktop shortcut is created.

To update, run the new `Install MULE.exe` the same way: it says which version
you have, updates it and keeps your settings.

The installer is unsigned, so Windows SmartScreen may warn: **More info →
Run anyway**.

Controls: arrows/WASD move, Enter = A, Space = B, P = Start, Tab = Select,
Esc quits. Gamepads are supported. See [docs/PLAYING.md](docs/PLAYING.md)
and [RULES.md](RULES.md).

## Evolved players

`GenomeStrategy` (`mods/ai_personalities/strategies/`) makes every decision
from a 57-gene genome. The genes cover production preferences, food and
energy reserves, land bidding, auction patience, market cornering, and
style. Each gene has a range and a default.

**Search** (`tools/evolve_ai.py`):

- **Method:** MAP-Elites, with one archive cell per play style. Style is
  measured from behaviour, not from the genes: mining share, food vs energy,
  land bought at auction, and trade volume.
- **Children:** a fitness-weighted parent, Gaussian mutation per gene, and
  optional crossover with another elite by gene group.
- **Fitness:** mean margin over the other three players plus a win bonus.
  Every evaluation is played in all four seat rotations.
- **Replays:** under-sampled elites are replayed each generation.
- **League runs:** every child in a generation plays the same tables, and
  20% of the children are wild: random genomes or single-good specialists.
- **Exploiter phase:** when the fixed benchmark plateaus, the current leader
  is seated at every table.

| Run | Size | Result |
|---|---|---|
| Standard archive | 29 generations, 1,232 games | initial personalities |
| Tournament archive | 18 generations, 968 games | initial personalities |
| First league | 60 generations, ~12k games | ~41% wins at tables of strong computers |
| Adaptive league | ~65 generations, ~13k games | Adaptive Champion: 53.8% at those tables, 80.8% vs three original computers |

**Spoiler and Helper** (`tools/evolve_colony.py`) are optimised for the
change in colony total. The Spoiler reduces it by 44%. The Helper raises it
by 9% and cuts colony failures from 18% to 5%.

The evolved players are the Neural Champion's imitation teachers and most of
its league opponent pool.

## Neural Champion

**Architecture** (`tools/neural_full/model.py`):

- **Tokens:** 45 plot tokens, 8 player tokens and 1 colony/decision token.
- **Embedding:** a linear embedding per token type, to d = 96.
- **Transformer:** 2 pre-LayerNorm blocks, 4 heads, MLP width 256, full
  attention.
- **Learned attention biases:** per head, for adjacent plots and for
  plot-owner pairs.
- **Size:** 362k parameters in the main network.
- **Inference:** pure numpy, ~0.9 ms per forward pass on a laptop CPU, and
  within 1e-6 of PyTorch.

**Inputs** are restricted to information a human player has:

- **Plot:** terrain, owner, M.U.L.E. and output, crystite knowledge and
  estimates, per-good yield for the acting player, and adjacency structure.
- **Player:** money, goods, M.U.L.E.s, score and trend, rank, and a 4-round
  history of actions.
- **Colony:** round, difficulty, store stock and prices, price forecast,
  8 rounds of price history, and event odds.

The input schema went through 8 versions. Each checkpoint reads only the
schema it was trained on.

**Outputs:**

- **Per-plot logits:** land grant, development, and assay.
- **An MLP head:** stop decisions, land-auction limit (41 bins), and the
  goods-auction plan: side, quantity, and reservation price (48 log-spaced
  bins).
- **Value and auxiliary heads:** value, price prediction, and opponent rank.
- **Masking:** illegal actions are masked.

**Training:**

| Stage | Details |
|---|---|
| Imitation | 1,500 teacher games, 153k decisions. Per-head cross-entropy plus value and price losses. lr 8e-4, OneCycle. |
| DAgger | The policy plays and the teachers relabel the states it visits. Land regret per pick 1,955 → 1,305. |
| PPO | GAE (γ = 1, λ = 0.95), clip 0.15, KL to the imitation policy annealed over training, lr 1e-4 → 1e-5 cosine. EMA weights in later versions. |
| League | Recent snapshots plus 25 scripted opponents with PFSP weighting. The previous champion is always included. |
| Reward | Final rank and margin, plus potential-based per-round shaping (~10% of the return). |
| Compute | 48 games per update on a laptop at first; later 384–1,200 games per update on rented GPU machines, 3–5 s per update. |

**Evaluation:**

- **Paired seeds:** candidate and incumbent play the same seat of the same
  games.
- **Screen, then confirm:** a candidate is screened on one seed block and
  confirmed on a held-out block of 2,000–6,000 games.
- **Ship criteria:** no regression at any difficulty, and at least par win
  rate against three copies of the previous version.

| Version | Change | Result |
|---|---|---|
| v1 | imitation | 51.5% wins vs the Adaptive Champion's 45.0% |
| v2 | DAgger | 51.0% vs 45.0%, lower land regret |
| v3 | PPO | 60.5% vs 45.5% |
| v4 | layout features | 67.4% on a held-out 2,000-game block |
| v5 | 384-game updates on GPU | +19 points over v4 |
| v6 | EMA weights | +4.5 points over v5 |
| v7 | distillation from the two best nets | 84% vs v6's 65% |
| v8 | opponent-history features | +1.6 to +2.0 points over v7 |
| v9 | per-round shaping | +200 margin over v8; 27.1% vs 24.8% par against three v8s |

v9 wins ~86% of games in the evaluation mix and 97–99% against three
original computers.

## Cooperative agents

**Colony Builder** (`tools/neural_full/rl_coop.py`):

- **Setup:** one shared network in all four seats, rewarded on the colony's
  final total.
- **Learned conventions:** for example, only the lowest-scoring player bids
  in land auctions.
- **Further training:** distilled from the Director, then trained again with
  PPO.

**Colony Director** (`mods/ai_personalities/strategies/central.py`):

- **Setup:** a central controller for all seats.
- **Planner:** a scripted planner runs the market: a single land bidder,
  internal food and energy trades, holding back smithore to keep its price
  up, and a final-round price push.
- **Network:** a PPO-trained network chooses land and development.

| Four players of | Colony total (mean over 3 difficulties) |
|---|---|
| original computers | 48,904 |
| Neural Champion v8 | 61,165 |
| Colony Builder | 84,661 |
| Colony Director | 101,755 |

## Simulator and C engine

- **Simulator:** `mule_game/sim` runs the full rules headless.
- **Verification:** `tools/check_fastsim.py` runs each game in both the
  simulator and the full game and compares the complete state, RNG
  included, after every step.
- **C engine:** auctions and the original computer players are ported to C
  (~3,000 lines, via cffi), mirroring the Python logic.
- **Check:** in a 300-game run across all difficulties, all three
  implementations produce identical games.
- **Speed:** the C path is ~2.2x faster than the Python fast path and ~10x
  faster than the full game code.

## Origin of the remake

The remake builds on two earlier projects:

1. **A disassembly:** a custom 6502 disassembler, guided by emulator
   code/data logs, produces source that reassembles to a byte-identical ROM
   (~17k instructions, 374 routines named).
2. **A recompilation to Python:** all 595 routines are recompiled into
   Python, which runs the original headless and matches the emulator's RAM
   nearly frame for frame.

This codebase is a readable rewrite verified against that reference tick by
tick: rules, store prices and auctions match.

## Running from source

    pip install -r requirements.txt
    python main.py

Flags: `--scale N`, `--mute`, `--headless --frames N`, `--mods a,b`,
`--no-mods`. Tests: `python -m pytest -q tests`. The installer is built by
the *release* workflow (PyInstaller and Inno Setup).

## Layout

| Path | Contents |
|---|---|
| `mule_game/world/` | game rules: colony, map, store, production, events, auctions, scoring, computer players |
| `mule_game/scenes/`, `engine/`, `audio/` | screens, game loop, sound |
| `mule_game/sim/` | fast simulator and C engine |
| `mule_game/config/` | original game constants and text as TOML |
| `mods/` | mods, including the AI opponents |
| `tools/` | evolution, neural training, Director, verification |
| `docs/` | [AI league](docs/AI_LEAGUE.md), [AI strategy](docs/AI_STRATEGY.md), [developer notes](docs/DEVELOPMENT.md), [mods](docs/MODS.md), [playing](docs/PLAYING.md) |

## Known differences

- **Timing:** a few frame-level drifts remain. One changes an outcome: a
  land-grant cursor one frame late in one scripted Beginner game.
- **Not yet verified against the original:** wampus captures in scripted
  games, 3–4 human games, and some Tournament auction edge cases.

## Mods

All off by default. Enable them from the mods screen after the title, or
with `--mods`. See [docs/MODS.md](docs/MODS.md).

| Mod | Effect |
|---|---|
| `ai_personalities` | per-seat opponent selection (Neural Champion, Adaptive Champion, Colony Builder, Colony Director, others), wampus-hunt toggle |
| `smart_ai` | stronger scripted computer with whole-farm planning |
| `big_colony` | up to 8 players, larger maps |
| `watch_computers` | computer-only games at up to 8x |
| `colony_stock` | bank loans and a share auction |
| `crystite_market` | volatile crystite prices |
| `factory`, `output_cap`, `uncapped_prices` | economy changes |
| `terrain`, `irata_valley` | alternate map rules, a hand-made map |
| `species_abilities`, `species_pager`, `ness` | species changes, a ninth character |
| `fast_game`, `golden_wampus`, `one_wampus_per_turn`, `wampus_difficulty` | pacing and wampus variants |
