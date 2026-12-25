#!/usr/bin/env bash
# On the laptop (Git Bash): every 10 minutes, copy the rented box's new checkpoints and
# results into a local checkout's tools/neural_full/ckpt/ and tools/league_results/ (and
# its runs/ logs into tools/neural_full/runs_remote/). Only files changed since the last
# pull are sent (a marker file on the box).
#
#   bash tools/neural_full/pull_remote.sh <host> <port> [dest checkout] [key]
#   e.g. bash tools/neural_full/pull_remote.sh 123.45.67.89 41022   (into this checkout)
set -uo pipefail
HOST=$1
PORT=$2
DEST=${3:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}
KEY=${4:-$HOME/.ssh/<your_key>}
REMOTE=${REMOTE:-/root/mule-game}
EVERY=${EVERY:-600}
SSH=(ssh -i "$KEY" -p "$PORT" -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 "root@$HOST")
mkdir -p "$DEST/tools/neural_full/ckpt" "$DEST/tools/league_results" "$DEST/tools/neural_full/runs_remote"
while true; do
    # the files changed since the last pull (all of them the first time), as a tar stream
    "${SSH[@]}" "cd $REMOTE && M=.pull_mark && touch \$M.new && \
        { find tools/neural_full/ckpt -maxdepth 1 -type f \( -name 'f7*' -o -name 'v8w7*' \) \( -name '*.npz' -o -name '*.pt' -o -name '*.json' \) ! -name '*_cur*' ! -name '*.tmp.npz' \$( [ -f \$M ] && echo -newer \$M ); \
          find tools/league_results -maxdepth 1 -type f \( -name 'neural_full_eval_f7*' -o -name 'neural_full_f7*' \) \$( [ -f \$M ] && echo -newer \$M ); \
          find runs -maxdepth 1 -type f \$( [ -f \$M ] && echo -newer \$M ) 2>/dev/null; } > \$M.list && \
        tar cf - -T \$M.list && mv \$M.new \$M" > /tmp/mule_pull.tar
    if [ -s /tmp/mule_pull.tar ]; then
        tmp=$(mktemp -d)
        tar xf /tmp/mule_pull.tar -C "$tmp"
        [ -d "$tmp/tools/neural_full/ckpt" ] && cp -p "$tmp"/tools/neural_full/ckpt/* "$DEST/tools/neural_full/ckpt/"
        [ -d "$tmp/tools/league_results" ] && cp -p "$tmp"/tools/league_results/* "$DEST/tools/league_results/"
        [ -d "$tmp/runs" ] && cp -p "$tmp"/runs/* "$DEST/tools/neural_full/runs_remote/"
        echo "$(date +%H:%M) pulled $(tar tf /tmp/mule_pull.tar | wc -l) files"
        rm -rf "$tmp"
    else
        echo "$(date +%H:%M) nothing new (or the box did not answer)"
    fi
    sleep "$EVERY"
done
