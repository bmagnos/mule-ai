"""Train the neural player (mods/ai_personalities/strategies/neural.py) by
evolution strategies in the league of advanced computers.

    python tools/train_neural.py [--minutes 120] [--workers 6] [--pairs 8] [--tables 3]
                                 [--sigma 0.05] [--lr 0.03] [--state tools/league_results/neural_es.json]
    python tools/train_neural.py --export mods/ai_personalities/personalities/<id>.json --name "..."

OpenAI-style ES: every iteration ``--pairs`` antithetic perturbations of the
weights (theta +- sigma x eps) play the same ``--tables`` tables (the same
opponents, the same planets, all four seats each), so the differences are
paired; fitness = margin over the table ($1000s) + 8 x (win - 1/4), centred
ranks; Adam on the gradient estimate. Opponents: the Adaptive Champion (the
body itself), the cunning computer (sharp, ruthless), the Contender, the
Power Lord, the Champion, other strong personalities and the adaptive
league's best, with a few original tables as a floor. Every ``--monitor``
iterations the current weights play a fixed monitor set (seeds 210000+,
paired with the body's own games there). The body: ``--body`` (default the
Adaptive Champion's genes). The state is saved every iteration; running
again resumes.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import ai_duel                                                            # noqa: E402
import ai_league as L                                                     # noqa: E402
from mods.ai_personalities.strategies import genome as G                  # noqa: E402
from mods.ai_personalities.strategies import neural as N                  # noqa: E402

STATE = os.path.join(L.RESULTS_DIR, "neural_es.json")
OPPONENTS = (("p:adaptive", 0.2), ("cunning", 0.15), ("cunning:ruthless", 0.05), ("p:contender", 0.1),
             ("p:powerlord", 0.1), ("p:champion", 0.05), ("strong", 0.1), ("hof", 0.1), ("self", 0.05),
             ("original", 0.1))
HOF_IDS = ("g01047", "g00143", "g00602", "g00759")     # the adaptive league's best (evolve_adaptive.json)
HOF: list = []                  # their specs (loaded by train())
SNAPSHOTS: list = []            # past networks (self-play), filled from the state
STRONG = ("lucky", "baron", "homestead", "broker", "crystal", "dynamo", "shark")
MONITOR_TABLES = (("p:adaptive", "cunning", "p:contender"), ("p:powerlord", "cunning:ruthless", "p:adaptive"),
                  ("p:champion", "p:adaptive", "p:baron"), ("cunning", "p:powerlord", "p:homestead"),
                  ("original", "original", "original"))
MONITOR_FIRST = 210000
WIN_WEIGHT = 8.0


def draw_table(rng: random.Random) -> list:
    out = []
    for _ in range(3):
        r = rng.random()
        for kind, w in OPPONENTS:
            r -= w
            if r <= 0:
                break
        if kind == "strong":
            out.append("p:" + rng.choice(STRONG))
        elif kind == "hof" and HOF:
            out.append(rng.choice(HOF))
        elif kind == "self" and SNAPSHOTS:
            out.append(rng.choice(SNAPSHOTS))
        elif kind in ("hof", "self"):
            out.append("p:adaptive")
        else:
            out.append(kind)
    return out


def load_hof() -> None:
    path = os.path.join(L.RESULTS_DIR, "evolve_adaptive.json")
    if not os.path.exists(path):
        return
    with open(path) as f:
        bench = json.load(f).get("league", {}).get("bench", {})
    for gid in HOF_IDS:
        if gid in bench:
            HOF.append({"label": "hof-" + gid, "genes": bench[gid]["genes"]})


def widen(old: np.ndarray, old_hidden: list, old_features: int, hidden: list, rng) -> np.ndarray:
    """Net2net: a trained one-hidden-layer network inside a wider one (new inputs and
    hidden units start with zero weight out, so it plays exactly as the old one)."""
    new = N.init_params(rng, hidden)
    oh = [h for h in old_hidden if h > 0]
    nh = [h for h in hidden if h > 0]
    if len(oh) != 1 or len(nh) != 1 or nh[0] < oh[0]:
        raise SystemExit("--warm: only one hidden layer, widened")
    k = len(N.STEERED)
    h0, h1, f0 = oh[0], nh[0], old_features
    a0 = f0 * h0
    W1o = old[:a0].reshape(h0, f0)
    b1o = old[a0:a0 + h0]
    W2o = old[a0 + h0:a0 + h0 + h0 * k].reshape(k, h0)
    b2o = old[a0 + h0 + h0 * k:]
    layers = N.unpack(new, hidden)
    W1, b1 = layers[0]
    W2, b2 = layers[1]
    W1[:h0, :] = 0.0
    W1[:h0, :f0 - 1] = W1o[:, :f0 - 1]          # (the old bias input was the last feature)
    W1[:h0, -1] = W1o[:, f0 - 1]
    b1[:h0] = b1o
    W2[:, :] = 0.0
    W2[:, :h0] = W2o
    b2[:] = b2o
    return np.concatenate([W1.ravel(), b1, W2.ravel(), b2])


def scores_of(records: list, label: str) -> dict:
    """(seed, seat) -> fitness of `label` in each record."""
    out = {}
    for r in records:
        if "error" in r:
            continue
        sc = r["scores"]
        for p, name in enumerate(r["entrants"]):
            if name != label:
                continue
            top = max(sc)
            leaders = [q for q, s in enumerate(sc) if s == top]
            win = 1 / len(leaders) if p in leaders else 0.0
            others = [s for q, s in enumerate(sc) if q != p]
            out[(r["seed"], p)] = ((sc[p] - sum(others) / len(others)) / 1000 + WIN_WEIGHT * (win - 0.25), win)
    return out


def tasks_for(spec: dict, tables: list) -> list:
    out = []
    for opps, seed in tables:
        for rot in L.rotations([spec] + list(opps)):
            out.append((rot, seed, "tournament"))
    return out


class Adam:
    def __init__(self, n, lr):
        self.m, self.v, self.t, self.lr = np.zeros(n), np.zeros(n), 0, lr

    def step(self, grad):
        self.t += 1
        self.m = 0.9 * self.m + 0.1 * grad
        self.v = 0.999 * self.v + 0.001 * grad * grad
        mh = self.m / (1 - 0.9 ** self.t)
        vh = self.v / (1 - 0.999 ** self.t)
        return self.lr * mh / (np.sqrt(vh) + 1e-8)


def train(args) -> None:
    ai_duel.low_priority()
    body = G.load(args.body)["genes"]
    hidden = [int(x) for x in str(args.hidden).split(",") if x != ""]
    n = N.n_params(hidden)
    st = {"iteration": 0, "games": 0, "seed": 300000, "history": [], "monitor": []}
    theta = N.init_params(np.random.default_rng(args.seed), hidden)
    adam = Adam(n, args.lr)
    if os.path.exists(args.state):
        with open(args.state) as f:
            st = json.load(f)
        theta = np.asarray(st["theta"])
        adam.m, adam.v, adam.t = np.asarray(st["adam_m"]), np.asarray(st["adam_v"]), st["adam_t"]
    if args.warm and not os.path.exists(args.state):
        with open(args.warm) as f:
            old = json.load(f)
        oh = old.get("hidden", [24])
        oh = [oh] if isinstance(oh, int) else oh
        theta = widen(np.asarray(old["theta"]), oh, args.warm_features, hidden, np.random.default_rng(args.seed))
        print(f"warm start from {args.warm} ({len(old['theta'])} -> {len(theta)} weights)", flush=True)
    load_hof()
    SNAPSHOTS[:] = st.get("snapshots", [])
    rng = random.Random(args.seed + st["iteration"] * 7919)
    nrng = np.random.default_rng(args.seed + st["iteration"])
    import multiprocessing as mp
    pool = mp.get_context("spawn").Pool(args.workers, initializer=L._worker_init)
    deadline = time.time() + args.minutes * 60

    def play(tasks):
        recs = list(pool.imap_unordered(L._play_task, tasks, chunksize=1))
        bad = [r for r in recs if "error" in r]
        if bad:
            print("  error:", bad[0].get("error"), bad[0].get("trace", "")[-500:], flush=True)
        st["games"] += len(recs) - len(bad)
        return recs

    def monitor():
        tables = [(opps, MONITOR_FIRST + i * 100 + s) for i, opps in enumerate(MONITOR_TABLES)
                  for s in range(args.monitor_seeds)]
        spec = {"label": "net", "genes": body, "policy": [float(x) for x in theta], "hidden": hidden}
        tasks = tasks_for(spec, tables)
        if "monitor_body" not in st:
            tasks += tasks_for({"label": "body", "genes": body}, tables)
        recs = play(tasks)
        if "monitor_body" not in st:
            st["monitor_body"] = {f"{k[0]}|{k[1]}": v for k, v in scores_of(recs, "body").items()}
        net = scores_of(recs, "net")
        base = {tuple(int(x) for x in k.split("|")): v for k, v in st["monitor_body"].items()}
        keys = [k for k in net if k in base]
        d = [net[k][0] - base[k][0] for k in keys]
        dw = [net[k][1] - base[k][1] for k in keys]
        row = [st["iteration"], st["games"], statistics.mean(d), statistics.stdev(d) / len(d) ** 0.5,
               statistics.mean(dw), statistics.mean(v[1] for v in net.values())]
        st["monitor"].append(row)
        print(f"  monitor it {row[0]}: net - body {row[2]:+.2f} +- {row[3]:.2f} fitness, win {row[4] * 100:+.1f} "
              f"points (net wins {row[5] * 100:.1f}%, {len(keys)} games)", flush=True)

    try:
        if not st["monitor"]:
            monitor()
        while time.time() < deadline:
            t0 = time.time()
            eps = nrng.standard_normal((args.pairs, n))
            sigma = args.sigma * (args.jump_mult if args.jump_every and st["iteration"] % args.jump_every
                                  == args.jump_every - 1 else 1.0)
            tables = []
            for _ in range(args.tables):
                st["seed"] += 1
                tables.append((draw_table(rng), st["seed"]))
            tasks = []
            for i in range(args.pairs):
                for sgn in (1, -1):
                    spec = {"label": f"c{i}{'+' if sgn > 0 else '-'}", "genes": body, "hidden": hidden,
                            "policy": [float(x) for x in theta + sgn * sigma * eps[i]]}
                    tasks += tasks_for(spec, tables)
            recs = play(tasks)
            f = np.zeros((args.pairs, 2))
            for i in range(args.pairs):
                for j, sgn in enumerate("+-"):
                    vals = scores_of(recs, f"c{i}{sgn}")
                    f[i, j] = statistics.mean(v[0] for v in vals.values()) if vals else 0.0
            flat = f.flatten()
            ranks = np.empty_like(flat)
            ranks[flat.argsort()] = np.arange(len(flat))
            ranks = ranks / (len(flat) - 1) - 0.5
            r = ranks.reshape(args.pairs, 2)
            grad = ((r[:, 0] - r[:, 1])[:, None] * eps).sum(0) / (args.pairs * sigma)
            grad -= args.decay * theta
            theta = theta + adam.step(grad)
            st["iteration"] += 1
            st["history"].append([st["iteration"], st["games"], float(flat.mean()), float(np.abs(f[:, 0] - f[:, 1]).mean())])
            st.update(theta=[float(x) for x in theta], adam_m=[float(x) for x in adam.m],
                      adam_v=[float(x) for x in adam.v], adam_t=adam.t, n_params=n,
                      body=args.body, hidden=hidden, steered=list(N.STEERED))
            print(f"it {st['iteration']:4d}: {len(recs)} games in {time.time() - t0:.0f}s, mean fitness "
                  f"{flat.mean():+.2f} (pair spread {np.abs(f[:, 0] - f[:, 1]).mean():.2f}), |theta| "
                  f"{np.linalg.norm(theta):.2f}, {st['games']} games", flush=True)
            if st["iteration"] % args.monitor == 0:
                monitor()
                SNAPSHOTS.append({"label": f"self-{st['iteration']}", "genes": body, "hidden": hidden,
                                  "policy": [float(x) for x in theta]})
                del SNAPSHOTS[:-6]
                st["snapshots"] = SNAPSHOTS
            with open(args.state + ".tmp", "w") as fh:
                json.dump(st, fh)
            os.replace(args.state + ".tmp", args.state)
    finally:
        pool.close()
        pool.join()


def export(args) -> None:
    with open(args.state) as f:
        st = json.load(f)
    body = G.load(args.body)
    data = {"name": args.name, "strategy": "neural",
            "description": args.description or "A neural network steering the Adaptive Champion's play.",
            "genes": body["genes"], "policy": st["theta"],
            "network": {"features": N.N_FEATURES, "hidden": st.get("hidden", N.HIDDEN), "steered": st["steered"],
                        "params": st["n_params"]},
            "origin": f"tools/train_neural.py, {st['iteration']} iterations, {st['games']} games"}
    with open(args.export, "w") as f:
        json.dump(data, f, indent=1)
        f.write("\n")
    print("wrote", args.export)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--state", default=STATE)
    ap.add_argument("--body", default=os.path.join(G.PERSONALITIES_DIR, "adaptive.json"))
    ap.add_argument("--minutes", type=float, default=120)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--pairs", type=int, default=8)
    ap.add_argument("--tables", type=int, default=3)
    ap.add_argument("--sigma", type=float, default=0.05)
    ap.add_argument("--lr", type=float, default=0.03)
    ap.add_argument("--decay", type=float, default=0.005)
    ap.add_argument("--monitor", type=int, default=10)
    ap.add_argument("--monitor-seeds", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--jump-every", type=int, default=0, help="every n-th iteration a big-sigma jump")
    ap.add_argument("--jump-mult", type=float, default=4.0)
    ap.add_argument("--warm", default="", help="start from this (narrower, one hidden layer) state, widened")
    ap.add_argument("--warm-features", type=int, default=24, help="--warm: its number of input features")
    ap.add_argument("--hidden", default="24", help="hidden layer sizes, comma separated (empty or 0: linear)")
    ap.add_argument("--export", default="")
    ap.add_argument("--name", default="Neural Champion")
    ap.add_argument("--description", default="")
    args = ap.parse_args(argv)
    if args.export:
        export(args)
    else:
        train(args)


if __name__ == "__main__":
    main()
