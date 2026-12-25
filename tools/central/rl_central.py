"""PPO for the Colony Director's network: four Director seats play each game
(the Director plans the land auctions and the goods markets, the network the
land grants, the development turns and the soil samples), every seat
rewarded by the colony's final total.

The network starts from the Colony Builder's (colony.npz) and learns under
the Director's market - smithore at $250, M.U.L.E.s at $500 - where the
Colony Builder's habits (made where smithore sold for $50) are not the best.

    R = scale x (colony total / base[difficulty] - 1) - short_coef x shortage marks a round
dense: Phi = scale x colony worth / base at each decision (potential-based);
each game is played ``group`` times (other draws), the mean return of those
is the baseline; a KL penalty to the starting net keeps it near.

    python tools/central/rl_central.py --init mods/ai_personalities/personalities/colony.npz --out dir1 \
        --workers 60 --games 480 [--opts squeeze=3] [--minutes 600]
Checkpoints: tools/central/ckpt/<out>*.npz/.pt; log: tools/league_results/central_rl_<out>.log
"""
from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402
from tools.neural_full import rl_coop as R                                  # noqa: E402

import numpy as np                                                          # noqa: E402

CK = os.path.join(C.ROOT, "tools", "central", "ckpt")
RL = {"lr": 3e-5, "clip": 0.15, "epochs": 2, "minibatch": 1024, "entropy": 0.002, "value_coef": 0.5,
      "gamma": 1.0, "gae_lambda": 0.95, "colony_scale": 4.0, "short_coef": 0.15, "starve_coef": 1.0,
      "kl": 0.3, "value_warmup": 2, "temperature": 1.0, "group": 4, "snapshot_every": 5,
      "difficulties": "tournament:4,standard:4,beginner:2", "wampus": 0.0}


def play(task):
    """One game of four Director seats on the net at ``path`` (recording)."""
    seed, diff, path, temperature, roll, opts, wampus = task
    from mule_game.sim.game import play_game
    from mule_game.world.model import Good
    from mods.ai_personalities.strategies import central as CE
    from mods.ai_personalities.strategies import neural_full as NF
    recs = [[] for _ in range(4)]
    t0 = time.time()
    try:
        net = R._net(path)
        ents = []
        for q in range(4):
            s = CE.CentralStrategy(net, seed=seed * 4 + q + roll * 1000003, options=opts, temperature=temperature,
                                   recorder=recs[q])
            ents.append(s)
        marks = [0, 0, 0]

        def obs(stage, colony, info=None):
            if stage == "round":
                sm = getattr(colony, "shortage_marks", set()) or set()
                marks[0] += Good.FOOD in sm
                marks[1] += Good.ENERGY in sm
                marks[2] += bool(getattr(colony, "mule_shortage", False))
        r = play_game(seed, diff, ents, engine="c", players=4, observer=obs, computers_hunt_wampus=bool(wampus))
    except Exception as e:                                                  # noqa: BLE001
        return None, {"error": repr(e), "seed": seed}
    st = R.colony_stats(r, marks)
    st.update(seed=seed, diff=diff, roll=roll, sec=round(time.time() - t0, 2))
    packed = []
    for q in range(4):
        if not recs[q]:
            continue
        rs = [(r.ranks[(q + k) % 4] - 1) / 3 if k < 4 else float("nan") for k in range(NF.MAXP)]
        packed.append(C.pack(recs[q], {"seed": seed, "seat": q, "ranks_slot": rs, "colony_total": st["total"]}))
    return packed, st


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--updates", type=int, default=100000)
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--games", type=int, default=96, help="games an update (group rollouts included)")
    ap.add_argument("--first-seed", type=int, default=60_000_000)
    ap.add_argument("--opts", default="squeeze=3", help="the Director's options, k=v,...")
    ap.add_argument("--rl", default="", help="overrides of RL, k=v,...")
    ap.add_argument("--device", default="")
    a = ap.parse_args(argv)
    from tools.central import runner
    opts = runner.parse_opts(a.opts)
    rl = dict(RL, **runner.parse_opts(a.rl))
    C.CFG = C.load_config([])
    import torch
    from mule_game.sim.priority import set_priority
    from tools.neural_full import model as Mo
    from tools.neural_full import train_bc as T
    set_priority("below")
    torch.set_num_threads(2)
    os.makedirs(CK, exist_ok=True)
    init = a.init if os.path.isabs(a.init) else os.path.join(C.ROOT, a.init)
    state_path = os.path.join(CK, a.out + "_state.json")
    net = Mo.load(init)
    ref = Mo.load(init)
    ref.eval()
    for p in ref.parameters():
        p.requires_grad_(False)
    state = {"update": 0, "seed": a.first_seed, "base": None, "log": []}
    if os.path.exists(state_path) and os.path.exists(os.path.join(CK, a.out + ".pt")):
        with open(state_path) as f:
            state = json.load(f)
        net = Mo.load(os.path.join(CK, a.out + ".pt"))
        print("resumed at update", state["update"], flush=True)
    rng = random.Random(a.first_seed + state["update"])
    ctx = mp.get_context("forkserver") if hasattr(os, "fork") else mp.get_context("spawn")
    pool = ctx.Pool(a.workers, initializer=R.init, initargs=("below", []), maxtasksperchild=100)
    dev = torch.device(a.device) if a.device else Mo.device(C.CFG)
    print("device", dev, "opts", opts, "rl", rl, flush=True)
    net, ref = net.to(dev), ref.to(dev)
    opt = torch.optim.Adam(net.parameters(), lr=rl["lr"], eps=1e-5)
    opt_path = os.path.join(CK, a.out + "_opt.pt")
    if state["update"] and os.path.exists(opt_path):
        opt.load_state_dict(torch.load(opt_path, map_location=dev))
    adj = T.adjacency().to(dev)
    diff_w = {kv.split(":")[0]: float(kv.split(":")[1]) for kv in str(rl["difficulties"]).split(",")}
    t_start = time.time()

    def make_tasks(path):
        tasks = []
        k = int(rl["group"])
        for _ in range(a.games // k):
            state["seed"] += 1
            d = C.draw_weighted(rng, diff_w)
            w = rng.random() < float(rl["wampus"])
            for j in range(k):
                tasks.append((state["seed"], d, path, rl["temperature"], j, opts, w))
        return tasks

    logf = open(os.path.join(C.RESULTS, f"central_rl_{a.out}.log"), "a")
    pending = None
    try:
        while state["update"] < a.updates:
            if a.minutes and time.time() - t_start > a.minutes * 60:
                break
            u = state["update"]
            cur = os.path.join(CK, f"{a.out}_cur{u % 2}.npz")
            Mo.export_npz(net, cur)
            t0 = time.time()
            if pending is None:
                pending = pool.map_async(play, make_tasks(cur), chunksize=1)
            results = pending.get()
            t_play = time.time() - t0
            pending = pool.map_async(play, make_tasks(cur), chunksize=1)
            sts = [st for _, st in results]
            ok = [(p, st) for p, st in results if p]
            if state["base"] is None:
                state["base"] = {d: float(np.mean([st["total"] for _, st in ok if st["diff"] == d] or [30000.0]))
                                 for d in R.DIFFS}
                print("base", state["base"], flush=True)
            base = state["base"]
            grp: dict = {}
            for _, st in ok:
                grp.setdefault(st["seed"], []).append(R.colony_reward(st, base, rl))
            eps, rews = [], []
            for packed, st in ok:
                Rw = R.colony_reward(st, base, rl)
                rews.append(Rw)
                g = grp[st["seed"]]
                off = float(np.mean(g)) if len(g) > 1 else 0.0
                for ep in packed:
                    ep["adv"], ep["ret"] = R.gae(ep, Rw, rl, base[st["diff"]], off)
                    eps.append(ep)
            data = C.concat(eps)
            advs = data["adv"]
            data["adv"] = ((advs - advs.mean()) / (advs.std() + 1e-8)).astype(np.float32)
            N = len(data["kind"])
            with torch.no_grad():
                bl = np.zeros(N, np.float32)
                for s in range(0, N, 2048):
                    b = T.to_dev(T.batch_tensors(data, np.arange(s, min(N, s + 2048))), dev)
                    pl, hd = ref(b["plots"], b["players"], b["glob"], b["pmask"], adj)
                    bl[s:s + 2048] = T.log_probs(pl, hd, b, "a_")[0].cpu().numpy()
                data["bc_logp"] = bl
            pg_on = 0.0 if u < int(rl["value_warmup"]) else 1.0
            t1 = time.time()
            stats = {"pg": 0.0, "v": 0.0, "ent": 0.0, "kl": 0.0, "clipfrac": 0.0}
            nb = 0
            for _ in range(int(rl["epochs"])):
                perm = np.random.permutation(N)
                for s in range(0, N, int(rl["minibatch"])):
                    b = T.to_dev(T.batch_tensors(data, perm[s:s + int(rl["minibatch"])]), dev)
                    pl, hd = net(b["plots"], b["players"], b["glob"], b["pmask"], adj)
                    lp, ent = T.log_probs(pl, hd, b, "a_")
                    ratio = (lp - b["logp"]).clamp(-20, 20).exp()
                    adv = b["adv"]
                    pg = -torch.min(ratio * adv, ratio.clamp(1 - rl["clip"], 1 + rl["clip"]) * adv).mean()
                    vloss = ((hd["value"][:, 0] - b["ret"]) ** 2).mean()
                    d_bc = (b["bc_logp"] - lp).clamp(-2, 2)
                    kl = (d_bc.exp() - 1 - d_bc).mean()
                    loss = pg_on * (pg - rl["entropy"] * ent.mean()) + rl["kl"] * kl + rl["value_coef"] * vloss
                    opt.zero_grad()
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                    opt.step()
                    with torch.no_grad():
                        stats["pg"] += pg.item()
                        stats["v"] += vloss.item()
                        stats["ent"] += ent.mean().item()
                        stats["kl"] += kl.item()
                        stats["clipfrac"] += ((ratio - 1).abs() > rl["clip"]).float().mean().item()
                    nb += 1
            stats = {k: round(v / max(1, nb), 4) for k, v in stats.items()}
            row = {"update": u, **R.summarize(sts), "errors": len(results) - len(ok),
                   "reward": round(float(np.mean(rews)), 4), "samples": N, "t_wait": round(t_play),
                   "t_learn": round(time.time() - t1), **stats}
            if len(ok) < len(results):
                row["first_error"] = next((st.get("error", "") for p, st in results if not p), "")[:200]
            state["log"].append(row)
            print(json.dumps(row), file=logf, flush=True)
            print(json.dumps(row), flush=True)
            state["update"] = u + 1
            Mo.save(net, os.path.join(CK, a.out + ".pt"))
            Mo.export_npz(net, os.path.join(CK, a.out + ".npz"))
            torch.save(opt.state_dict(), opt_path)
            if (u + 1) % int(rl["snapshot_every"]) == 0:
                Mo.export_npz(net, os.path.join(CK, f"{a.out}_u{u + 1:04d}.npz"))
            with open(state_path, "w") as f:
                json.dump(state, f)
    finally:
        pool.terminate()


if __name__ == "__main__":
    main()
