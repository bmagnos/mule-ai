# Simulations

Computer-only games used to measure, balance and train strategies. Nothing
here is needed to play: every AI strategy is a mod and is off unless chosen
on the mods screen (MODS on the title menu).

| What | Where (being moved into this folder) |
|---|---|
| Fast, exact game simulation (`play_game`) | `mule_game/sim/` |
| League: many games between strategies, ratings, head-to-head | `tools/ai_league.py` |
| Strategy evolution (personalities) | `tools/evolve_ai.py` |
| Colony-objective evolution (spoiler / helper) | `tools/evolve_colony.py` |
| 1 strategy vs 3 original computers | `tools/ai_duel.py` |
| Cunning-computer tuning | `tools/tune_smart_ai.py` |
| Economy balance (crystite, factory) | `tools/balance.py` |
| Exact-simulation check against the real game | `tools/check_fastsim.py` |
| Results and summaries | `tools/league_results/` |

Write-ups: [docs/AI_LEAGUE.md](../docs/AI_LEAGUE.md) (how to run, results,
speed, hybrid simulation) and [docs/AI_STRATEGY.md](../docs/AI_STRATEGY.md)
(what wins and why).

The scripts and results move here once the agents currently running
simulations finish, so their running jobs aren't disturbed.
