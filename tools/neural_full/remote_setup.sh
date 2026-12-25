#!/usr/bin/env bash
# Sets up a rented Linux GPU box (vast.ai) for the neural player's training, from
# inside a copy of the repository (the repo is private: copy it there first, e.g.
#   git bundle create mule.bundle HEAD        (on the laptop, in a checkout)
#   scp -P <port> -i ~/.ssh/<your_key> mule.bundle root@<host>:/root/
#   ssh ... 'git clone /root/mule.bundle /root/mule-game'
# then:  bash /root/mule-game/tools/neural_full/remote_setup.sh
#
# - a Python >= 3.11 venv in .venv (tomllib), numpy, cffi, torch (CUDA 12.8 wheels:
#   RTX 50xx needs them; older cards work with them too), no pygame (the sim needs none)
# - the C engine built for Linux (mule_game/sim/c_engine/libmule_engine.so)
# - smoke tests: the C engine against the Python one, torch sees the GPU, the shipped
#   net widened to inputs version 7 plays the same games move for move (maxdiff 0)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
echo "repo: $ROOT ($(git log --oneline -1 2>/dev/null || echo 'no git'))"

# ---- system packages (gcc for the engine)
if ! command -v gcc >/dev/null; then
    apt-get update -qq && apt-get install -y -qq build-essential
fi

# ---- python (a box image's venv with CUDA torch already in it: used as is)
if [ -x /venv/main/bin/python ] && /venv/main/bin/python -c 'import torch, sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    ln -sfn /venv/main .venv
fi
PY=""
for c in python3.13 python3.12 python3.11 python3; do
    if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
        PY="$c"; break
    fi
done
if [ -z "$PY" ]; then
    echo "no python >= 3.11: installing one with uv"
    python3 -m pip install -q uv || pip install -q uv
    python3 -m uv python install 3.12
    python3 -m uv venv -p 3.12 .venv
elif [ ! -e .venv ]; then
    "$PY" -m venv .venv 2>/dev/null || { apt-get install -y -qq "${PY}-venv" && "$PY" -m venv .venv; }
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -q --upgrade pip
python -m pip install -q numpy cffi
python -c 'import torch' 2>/dev/null || python -m pip install -q torch --index-url https://download.pytorch.org/whl/cu128
python -c 'import sys, numpy, torch; print("python", sys.version.split()[0], "numpy", numpy.__version__, "torch", torch.__version__, "cuda", torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else "")'

# ---- the C engine
SRC=mule_game/sim/c_engine
gcc -O2 -std=c11 -include stddef.h -fPIC -Wall -Wextra -Wno-unused-parameter -shared -o "$SRC/libmule_engine.so" \
    "$SRC/auction.c" "$SRC/traders.c" "$SRC/planner.c" "$SRC/genome.c" "$SRC/ai.c"
echo "built $SRC/libmule_engine.so"

# ---- smoke tests
NPROC=$(nproc)
MEM_GB=$(awk '/MemTotal/ {printf "%d", $2 / 1048576}' /proc/meminfo)
W_RAM=$(( MEM_GB * 85 / 100 * 100 / 85 ))       # (0.85 GB a game worker, 15% of the RAM kept free)
W_CPU=$(( NPROC - 4 ))
echo "threads $NPROC, RAM ${MEM_GB} GB -> game workers: $(( W_RAM < W_CPU ? W_RAM : W_CPU )) (RAM allows $W_RAM, threads $W_CPU)"
python tools/check_fastsim.py --games 8 --workers 4 --engine c
python tools/neural_full/widen.py --init mods/ai_personalities/personalities/neural_full.npz --fv 7 --out v8w7 \
    --check 24 --workers 8
python tools/neural_full/test_parity.py
echo "setup OK"
