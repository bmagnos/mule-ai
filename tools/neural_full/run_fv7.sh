#!/usr/bin/env bash
# Inputs version 7 (the in-auction decision) on a big rented box, after remote_setup.sh.
#
#   bash tools/neural_full/run_fv7.sh data   # DAgger data, the fixed executor labelling (2 rounds), board-head BC
#   bash tools/neural_full/run_fv7.sh land   # the land head: widen f7bc1, DAgger data with both heads, BC -> f7bc2
#   bash tools/neural_full/run_fv7.sh check  # the BC'd net vs the shipped v8 (paired, 2,400 mixed games)
#   bash tools/neural_full/run_fv7.sh rl     # 4 PPO lines (big batch), in the background, logs in runs/
#   bash tools/neural_full/run_fv7.sh screen # every 15 min: each line's newest EMA vs v8 on 2,400 fresh mixed games
#   bash tools/neural_full/run_fv7.sh confirm <ckpt.npz>   # two fresh 6,000-game mixed blocks + 3,000 originals
#
# W: game workers in all (default: by RAM, 0.85 GB each, and threads - 4). Lines share them.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
# shellcheck disable=SC1091
[ -f .venv/bin/activate ] && source .venv/bin/activate
mkdir -p runs
NPROC=$(nproc)
MEM_GB=$(awk '/MemTotal/ {printf "%d", $2 / 1048576}' /proc/meminfo)
W_RAM=$(( MEM_GB * 85 / 100 * 100 / 85 ))
W_CPU=$(( NPROC - 4 ))
W=${W:-$(( W_RAM < W_CPU ? W_RAM : W_CPU ))}
export CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-0}     # (one GPU for the learners here; rl lines spread over NGPU)
LINES=${LINES:-4}
CK=tools/neural_full/ckpt
V8=mods/ai_personalities/personalities/neural_full.npz
COMMON=(--set 'run.mp_start="forkserver"' --set run.max_tasks=12 --set run.max_nets=10 --set 'run.priority="below"')
MIX="beginner,standard,tournament"

case "${1:-}" in
data)
    [ -f $CK/v8w7.npz ] || python tools/neural_full/widen.py --init $V8 --fv 7 --out v8w7 --check 24 --workers 8
    # round 0: v8 plays (its board head only follows the executor); the executor's moves are the labels
    python tools/neural_full/collect.py --mode dagger --net $CK/v8w7.npz --beta 0 --temperature -0.3 \
        --games ${GAMES0:-8000} --first-seed 40000000 --difficulties $MIX --out f7d0 --workers "$W" \
        --set model.fv=7 "${COMMON[@]}" 2>&1 | tail -3
    python tools/neural_full/train_bc.py --data f7d0 --init $CK/v8w7.pt --board-only --out f7bc0 --epochs 4 \
        --set model.fv=7 --set bc.board_batch=4096 --set bc.lr=1e-3 2>&1 | grep -E "VAL|samples|decisions"
    # round 1 (DAgger): the BC'd board head plays, the executor labels what it reaches
    python tools/neural_full/collect.py --mode dagger --net $CK/f7bc0.npz --beta 0 --temperature -0.3 \
        --games ${GAMES1:-6000} --first-seed 41000000 --difficulties $MIX --out f7d1 --workers "$W" \
        --set model.fv=7 "${COMMON[@]}" 2>&1 | tail -3
    python tools/neural_full/train_bc.py --data f7d0 --data f7d1 --init $CK/v8w7.pt --board-only --out f7bc1 --epochs 4 \
        --set model.fv=7 --set bc.board_batch=4096 --set bc.lr=1e-3 2>&1 | grep -E "VAL|samples|decisions"
    ;;
land)
    # the land auction's head: f7bc1 widened (land head "follows"), DAgger data with both heads, board-only BC
    python tools/neural_full/widen.py --init $CK/f7bc1.pt --fv 7 --out f7bc1L --check 0
    python tools/neural_full/collect.py --mode dagger --net $CK/f7bc1L.npz --beta 0 --temperature -0.3 \
        --games ${GAMES2:-6000} --first-seed 42000000 --difficulties $MIX --out f7d2 --workers "$W" \
        --set model.fv=7 "${COMMON[@]}" 2>&1 | tail -2
    python tools/neural_full/train_bc.py --data f7d1 --data f7d2 --init $CK/f7bc1L.pt --board-only --out f7bc2 --epochs 2 \
        --set model.fv=7 --set bc.board_batch=4096 --set bc.lr=1e-3 2>&1 | grep -E "VAL|samples|decisions"
    ;;
fv8)
    # inputs version 8 (what a human sees + the declaring clock's head): v8 widened (plays as v8), then PPO
    python tools/neural_full/widen.py --init $V8 --fv 8 --out v8w8 --check ${CHECK:-24} --workers 24
    ;;
check)
    NET=${2:-$CK/f7bc2.npz}
    python tools/neural_full/evaluate.py --net $V8 --games 2400 --mix --workers "$W" --temperature 0 \
        --set eval.first_seed=5000000 --name f7_v8_S50 "${COMMON[@]}" > runs/eval_v8_S50.out
    python tools/neural_full/evaluate.py --net "$NET" --games 2400 --mix --workers "$W" --temperature 0 \
        --set eval.first_seed=5000000 --name "f7_$(basename "$NET" .npz)_S50" "${COMMON[@]}" > "runs/eval_$(basename "$NET" .npz)_S50.out"
    python tools/neural_full/fresh_compare.py f7_v8_S50 "f7_$(basename "$NET" .npz)_S50"
    ;;
rl)
    INIT=${2:-$CK/f7init.pt}
    PER=$(( W / LINES ))
    # (line: name lr board_shaping board_entropy temperature)
    P=${PREFIX:-f7rl}
    SPECS=("${P}A 1e-4 0.5 0.003 1.0" "${P}B 1e-4 1.0 0.006 1.1" "${P}C 5e-5 0.5 0.003 1.0" "${P}D 7e-5 0.25 0.01 1.2")
    for k in $(seq ${FIRST:-0} $(( ${FIRST:-0} + LINES - 1 ))); do
        read -r NAME LR BS BE TEMP <<< "${SPECS[$k]}"
        LR=${LR_SET:-$LR}; BE=${BE_SET:-$BE}; BS=${BS_SET:-$BS}
        CUDA_VISIBLE_DEVICES=$(( k % ${NGPU:-6} )) nohup python tools/neural_full/rl.py --init "$INIT" --bc "$INIT" --out "$NAME" --eval-every 0 \
            --first-seed $(( 50000000 + k * 1000000 )) --add-opponents "net:$V8=${V8W:-12}" \
            --set run.workers=$PER "${COMMON[@]}" --set run.torch_threads=4 \
            --set rl.games_per_update=${GPU_GAMES:-1200} --set rl.minibatch=4096 --set rl.board_minibatch=16384 \
            --set rl.lr=$LR --set rl.lr_updates=400 --set rl.lr_final=1e-5 --set rl.ema=0.95 \
            --set rl.snapshot_every=10 --set rl.league=12 --set rl.kl_bc_updates=100 --set rl.shaping=0.0 \
            --set rl.temperature=$TEMP --set rl.explore_frac=0.15 --set rl.explore_temp=1.4 --set rl.opp_temp_random=0.5 \
            --set rl.board_shaping=$BS --set rl.board_entropy=$BE \
            --set 'rl.players="4:6,5:1,6:1,7:1,8:1"' --set 'rl.difficulties="tournament:3,standard:4,beginner:3"' \
            --set rl.mods_frac=0.07 --set rl.train=\"${TRAIN:-all}\" ${EXTRA:-} > "runs/$NAME.out" 2>&1 &
        echo "started $NAME ($PER workers) pid $!"
    done
    ;;
screen)
    # every 15 min: the newest EMA of each line vs v8, 2,400 fresh mixed games (same seeds every time)
    [ -f tools/league_results/neural_full_eval_f7_v8_S51.json ] || \
        python tools/neural_full/evaluate.py --net $V8 --games 2400 --mix --workers "${SW:-48}" --temperature 0 \
            --set eval.first_seed=5100000 --name f7_v8_S51 "${COMMON[@]}" > runs/eval_v8_S51.out
    while true; do
        for f in $(ls -t $CK/${PREFIX:-f7rl}?_ema*.npz 2>/dev/null | awk -F_ema '{print $1}' | sort -u); do
            NEW=$(ls -t "${f}"_ema*.npz | head -1)
            NAME="f7_$(basename "$NEW" .npz)_S51"
            [ -f "tools/league_results/neural_full_eval_${NAME}.json" ] && continue
            python tools/neural_full/evaluate.py --net "$NEW" --games 2400 --mix --workers "${SW:-48}" --temperature 0 \
                --set eval.first_seed=5100000 --name "$NAME" "${COMMON[@]}" > "runs/eval_${NAME}.out" 2>&1
            python tools/neural_full/fresh_compare.py f7_v8_S51 "$NAME" | tee -a runs/screen.log
        done
        sleep 900
    done
    ;;
confirm)
    NET=$2
    N=$(basename "$NET" .npz)
    for B in 52 53; do
        [ -f tools/league_results/neural_full_eval_f7_v8_C$B.json ] || \
            python tools/neural_full/evaluate.py --net $V8 --games 6000 --mix --workers "$W" --temperature 0 \
                --set eval.first_seed=${B}00000 --name f7_v8_C$B "${COMMON[@]}" > runs/eval_v8_C$B.out
        python tools/neural_full/evaluate.py --net "$NET" --games 6000 --mix --workers "$W" --temperature 0 \
            --set eval.first_seed=${B}00000 --name "f7_${N}_C$B" "${COMMON[@]}" > "runs/eval_${N}_C$B.out"
        python tools/neural_full/fresh_compare.py f7_v8_C$B "f7_${N}_C$B" | tee -a runs/confirm.log
    done
    [ -f tools/league_results/neural_full_eval_f7_v8_O54.json ] || \
        python tools/neural_full/evaluate.py --net $V8 --games 3000 --mix --originals --workers "$W" --temperature 0 \
            --set eval.first_seed=5400000 --name f7_v8_O54 "${COMMON[@]}" > runs/eval_v8_O54.out
    python tools/neural_full/evaluate.py --net "$NET" --games 3000 --mix --originals --workers "$W" --temperature 0 \
        --set eval.first_seed=5400000 --name "f7_${N}_O54" "${COMMON[@]}" > "runs/eval_${N}_O54.out"
    python tools/neural_full/fresh_compare.py f7_v8_O54 "f7_${N}_O54" | tee -a runs/confirm.log
    ;;
*)
    sed -n 2,11p "$0"
    ;;
esac
