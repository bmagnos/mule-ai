"""Reinforcement learning (PPO with GAE) for the neural player, from a
behaviour-cloned start, in a league: each update the net plays
``games_per_update`` games (one seat, sampling its choices) against tables
drawn from the opponent pool (every personality, the cunning computer, the
originals, its own past snapshots), re-weighted towards the opponents that
beat it (prioritised fictitious self-play, with a floor for every type).

Reward: the final result (rank and margin over the best rival) plus a small
dense shaping - the change of its score relative to the rivals' mean between
decisions - annealed to zero. Loss: clipped PPO + value + entropy bonus +
a KL penalty to the behaviour-cloned policy (annealed).

    python tools/neural_full/rl.py --init tools/neural_full/ckpt/bc3.pt --out rl1 [--updates 200] [--eval-every 10]
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402

import numpy as np                                                          # noqa: E402

_NETS: dict = {}


def play_rl(task):
    seed, table, seat, net_path, temperature = task[:5]
    difficulty = task[5] if len(task) > 5 else C.CFG["run"]["difficulty"]
    from mule_game.sim.game import play_game
    from mods.ai_personalities.strategies import neural_full as NF
    net = _NETS.get(net_path)
    if net is None or getattr(net, "_mtime", None) != os.path.getmtime(net_path):
        if len(_NETS) >= int(C.CFG["run"].get("max_nets", 10)):
            _NETS.clear()
        net = _NETS[net_path] = NF.NumpyNet(net_path)
        net._mtime = os.path.getmtime(net_path)
    rec: list = []
    me = NF.NeuralFullStrategy(net, seed=seed * 4 + seat, temperature=temperature, recorder=rec,
                               teacher_id="adaptive")
    me.executor = C.CFG["run"].get("executor", "genome")
    t0 = time.time()
    try:
        ents = [C.opponent_entrant(x, seed, q, _NETS) for q, x in enumerate(table)]
        rl_ = C.CFG["rl"]
        orng = random.Random(seed * 13 + 5)
        if rl_.get("opp_temp_random", 0) and orng.random() < float(rl_["opp_temp_random"]):
            for e in ents:                          # (exploration variance: the nets at the table at a random temperature)
                if isinstance(e, NF.NeuralFullStrategy):
                    e.temperature, e.near_heads = orng.random(), None
        ents.insert(seat, me)
        mods, settings = C.draw_mods(seed) if len(task) > 6 and task[6] else ((), None)
        r = play_game(seed, difficulty, ents, engine=C.CFG["run"]["engine"], players=len(ents),
                      mods=mods, settings=settings)
    except Exception as e:                                          # noqa: BLE001
        return None, {"error": repr(e), "seed": seed}
    out = C.outcome(r, seat)
    beat: dict = {}
    for q, spec in enumerate(table):
        qs = q if q < seat else q + 1
        v = 1.0 if r.scores[seat] > r.scores[qs] else (0.5 if r.scores[seat] == r.scores[qs] else 0.0)
        beat.setdefault(C.label_of(spec), []).append(v)
    n = len(r.scores)                                   # (final rank of each seat, in my slot order: 0 first .. 1 last)
    rs = [(r.ranks[(seat + k) % n] - 1) / max(1, n - 1) if k < n else float("nan") for k in range(NF.MAXP)]
    style = C.style_of(r, seat, C.CFG["rl"].get("style", ""))     # (a diversity member's style score, 0..1)
    packed = C.pack(rec, dict(out, seed=seed, seat=seat, ranks_slot=rs, style=style)) if rec else None
    return packed, {"seed": seed, "style": round(style, 3), "table": [C.label_of(x) for x in table], "seat": seat, "beat": beat,
                    "sec": round(time.time() - t0, 2), **out}


def init(priority, sets):
    C.worker_init(priority)
    C.CFG = C.load_config(sets)


def rel_of(players) -> np.ndarray:
    """My score less the rivals' mean, from the player tokens (total / 20000 at 16)."""
    tot = players[:, :, 16].astype(np.float32) * 20000
    present = players[:, :, 0].astype(np.float32)
    others = (tot[:, 1:] * present[:, 1:]).sum(1) / np.maximum(1, present[:, 1:].sum(1))
    return tot[:, 0] - others


_NB = None


def block_potential(plots: np.ndarray, k: tuple) -> np.ndarray:
    """Phi of each decision's board, from the plot tokens (slot 0 = me):
    k[0] x my largest block of side-joined plots + k[1] x my same-good
    side-joined pairs + k[2] x my plots' expected $/round / 100 + k[3] x my
    completed threes of a good (the learning curve)."""
    global _NB
    if _NB is None:
        _NB = [[j for j in (i - 9, i + 9, i - 1 if i % 9 else -1, i + 1 if i % 9 != 8 else -1) if 0 <= j < 45]
               for i in range(45)]
    own = plots[:, :, 9].astype(np.float32) > 0.5
    good = np.argmax(plots[:, :, 18:23].astype(np.float32), axis=2)              # 4: none
    out = np.zeros(len(plots), np.float32)
    for t in range(len(plots)):
        mine = set(np.nonzero(own[t])[0].tolist())
        best, seen = 0, set()
        for i in mine:
            if i in seen:
                continue
            stack, n = [i], 0
            seen.add(i)
            while stack:
                x = stack.pop()
                n += 1
                for j in _NB[x]:
                    if j in mine and j not in seen:
                        seen.add(j)
                        stack.append(j)
            best = max(best, n)
        pairs = sum(1 for i in mine if good[t, i] < 4 for j in _NB[i] if j > i and j in mine and good[t, j] == good[t, i])
        money = float(sum(plots[t, i, 40 + good[t, i]] for i in mine if good[t, i] < 4)) * 4.0
        triples = sum(int(np.sum(good[t, list(mine)] == g)) // 3 for g in range(4)) if mine else 0
        out[t] = k[0] * best + k[1] * pairs + k[2] * money + (k[3] * triples if len(k) > 3 else 0.0)
    return out


def final_reward(ep: dict, cfg) -> float:
    rl = cfg["rl"]
    seats = float(ep["n"][0]) if "n" in ep else 4.0     # (1st +1 .. last -1, any number of seats)
    return rl["reward_rank"] * (1 - 2 * (float(ep["rank"][0]) - 1) / (seats - 1)) + rl["reward_margin"] * float(ep["margin"][0]) / 1e4


def board_advantages(ep: dict, cfg):
    """(Inputs version 7) the in-auction decisions' own stream: each one's reward is
    what its steps earned over the store's price (rl.board_shaping per $10,000), the
    last one gets the game's final reward too; GAE over the board head's values."""
    nb = len(ep.get("b_act", ()))
    if not nb:
        return np.zeros(0, np.float32), np.zeros(0, np.float32)
    rl = cfg["rl"]
    rew = float(rl.get("board_shaping", 0.5)) * ep["b_rew"].astype(np.float32) / 1e4
    rew[-1] += final_reward(ep, cfg)
    v = ep["b_value"].astype(np.float32)
    adv = np.zeros(nb, np.float32)
    last = 0.0
    g, lam = rl["gamma"], float(rl.get("board_lambda", rl["gae_lambda"]))
    for t in range(nb - 1, -1, -1):
        nv = v[t + 1] if t + 1 < nb else 0.0
        delta = rew[t] + g * nv - v[t]
        last = delta + g * lam * last
        adv[t] = last
    return adv, adv + v


def advantages(ep: dict, cfg, shaping: float, block: float = 0.0):
    """Rewards, GAE advantages and returns of one episode (decisions in order)."""
    n = len(ep["kind"])
    rl = cfg["rl"]
    final = final_reward(ep, cfg)
    rew = np.zeros(n, np.float32)
    if shaping:
        rel = rel_of(ep["players"])
        nxt = np.append(rel[1:], ep["rel"][0])
        rew += shaping * (nxt - rel) / 1e4
    if block:                       # potential-based: gamma 1, Phi(end) = 0 - the optimum is unchanged
        rl_k = rl.get("block_k", (0.1, 0.05, 0.02, 0.1))
        phi = block_potential(ep["plots"], rl_k)
        rew += block * (np.append(phi[1:], 0.0) - phi)
    if rl.get("style_w") and "style" in ep:     # (diversity league: a bonus for playing the member's style)
        final += float(rl["style_w"]) * (float(ep["style"][0]) - 0.5)
    rew[-1] += final
    v = ep["value"].astype(np.float32)
    adv = np.zeros(n, np.float32)
    last = 0.0
    g, lam = rl["gamma"], rl["gae_lambda"]
    for t in range(n - 1, -1, -1):
        nv = v[t + 1] if t + 1 < n else 0.0
        delta = rew[t] + g * nv - v[t]
        last = delta + g * lam * last
        adv[t] = last
    return adv, adv + v


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--opponents", default=None, help="the opponent pool instead of the config's: key=weight,...")
    ap.add_argument("--widen", type=int, default=0, help="new inputs version for the --init net (zero weights)")
    ap.add_argument("--init", required=True)
    ap.add_argument("--bc", default=None, help="the BC reference for the KL penalty (default: --init)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--updates", type=int, default=100000)
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--eval-every", type=int, default=10)
    ap.add_argument("--eval-games", type=int, default=120)
    ap.add_argument("--first-seed", type=int, default=300000)
    ap.add_argument("--no-overlap", dest="overlap", action="store_false")
    ap.add_argument("--add-opponents", default=None, help="added to the pool: key=weight,... (e.g. net:<path>=2)")
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    cfg = C.CFG = C.load_config(a.set)
    import torch
    from mule_game.sim.priority import set_priority
    from tools.neural_full import model as Mo
    from tools.neural_full import train_bc as T
    from tools.neural_full import evaluate as E
    set_priority(cfg["run"]["priority"])
    torch.set_num_threads(cfg["run"]["torch_threads"])
    rl = cfg["rl"]
    ck = C.path(cfg, "ckpt_dir")
    state_path = os.path.join(ck, a.out + "_state.json")
    net = Mo.load(a.init)
    ref = Mo.load(a.bc or a.init)
    if a.widen:
        net, ref = Mo.widen(net, a.widen), Mo.widen(ref, a.widen)
    ref.eval()
    for p in ref.parameters():
        p.requires_grad_(False)
    state = {"update": 0, "seed": a.first_seed, "snapshots": [], "beat": {}, "log": [], "evals": []}
    if os.path.exists(state_path) and os.path.exists(os.path.join(ck, a.out + ".pt")):
        with open(state_path) as f:
            state = json.load(f)
        net = Mo.load(os.path.join(ck, a.out + ".pt"))
        if a.widen:
            net = Mo.widen(net, a.widen)
        print("resumed at update", state["update"], flush=True)
    base_w = {k: v for k, v in cfg["opponents"].items() if k not in ("pfsp", "floor")}
    if a.opponents:                                 # (only these: e.g. an exploiter of one net)
        base_w = {kv.rsplit("=", 1)[0]: float(kv.rsplit("=", 1)[1]) for kv in a.opponents.split(",")}
    if a.add_opponents:
        base_w.update({kv.rsplit("=", 1)[0]: float(kv.rsplit("=", 1)[1]) for kv in a.add_opponents.split(",")})
    rng = random.Random(a.first_seed + state["update"])
    # (the game workers start before the learner touches the GPU: they play on the CPU with numpy)
    ctx = mp.get_context(cfg["run"]["mp_start"]) if cfg["run"].get("mp_start") else mp
    pool = ctx.Pool(cfg["run"]["workers"], initializer=init, initargs=(cfg["run"]["priority"], a.set),
                    maxtasksperchild=cfg["run"].get("max_tasks") or None)   # (recycled: a game worker grows)
    dev = Mo.device(cfg)
    print("device", dev, flush=True)
    net, ref = net.to(dev), ref.to(dev)
    train = rl.get("train", "all")                  # (all | heads: board/land only | trunk: heads held at follow)
    heads = ("board_", "land_", "decl_")
    if train == "trunk":
        with torch.no_grad():
            for nm in ("board_out", "land_out", "decl_out"):
                if hasattr(net, nm):
                    getattr(net, nm).bias[0] = 30.0
    for k, p in net.named_parameters():
        if (train == "heads" and not k.startswith(heads)) or (train == "trunk" and k.startswith(heads)):
            p.requires_grad_(False)
    opt = torch.optim.Adam([p for p in net.parameters() if p.requires_grad], lr=rl["lr"], eps=1e-5)
    opt_path = os.path.join(ck, a.out + "_opt.pt")
    if state["update"] and os.path.exists(opt_path):
        try:
            opt.load_state_dict(torch.load(opt_path, map_location=dev))
        except Exception as e:                                       # noqa: BLE001
            print("optimizer state not restored:", e, flush=True)
    adj = T.adjacency().to(dev)
    t_start = time.time()
    ema = None
    pending = None

    # (difficulty of each game: rl.difficulties "tournament:4,standard:4,beginner:2")
    diff_w = {kv.split(":")[0]: float(kv.split(":")[1]) for kv in str(rl.get("difficulties", "")).split(",") if ":" in kv}
    players_w = {kv.split(":")[0]: float(kv.split(":")[1]) for kv in str(rl.get("players", "")).split(",") if ":" in kv}

    def make_tasks(weights):
        # (the opponent weights, PFSP: more of who beats it, never below the floor)
        w = dict(base_w)
        if cfg["opponents"].get("pfsp"):
            floor = cfg["opponents"]["floor"]
            for k in w:
                b = state["beat"].get(k)
                if b and b[1] >= 10:
                    p_beat = b[0] / b[1]
                    w[k] = base_w[k] * (floor + (1 - floor) * min(1.0, 2 * (1 - p_beat)))
        tasks = []
        for _ in range(rl["games_per_update"]):
            state["seed"] += 1
            # (seats a game: rl.players "4:6,5:1,..." - mostly 4; 5-8 on the original map)
            n = int(C.draw_weighted(rng, players_w)) if players_w else 4
            diff = C.draw_weighted(rng, diff_w) if diff_w else cfg["run"]["difficulty"]
            mods = rng.random() < float(rl.get("mods_frac", 0.0))   # (some games with random mods on)
            temp = rl["temperature"]
            if rng.random() < float(rl.get("explore_frac", 0.0)):     # (exploration variance: some games hotter)
                temp = float(rl.get("explore_temp", 1.3))
            tasks.append((state["seed"], C.draw_table(rng, w, state["snapshots"], n - 1), rng.randrange(n), weights,
                          temp, diff, mods))
        return tasks

    logf = open(os.path.join(C.RESULTS, f"neural_full_{a.out}.log"), "a")
    try:
        while state["update"] < a.updates:
            if a.minutes and time.time() - t_start > a.minutes * 60:
                break
            u = state["update"]
            # (learning rate: constant, or decayed (cosine) to lr_final over lr_updates)
            lr_now = rl["lr"]
            if rl.get("lr_updates"):
                import math
                f = min(1.0, u / rl["lr_updates"])
                lr_final = rl.get("lr_final", rl["lr"] * 0.1)
                lr_now = lr_final + (rl["lr"] - lr_final) * 0.5 * (1 + math.cos(math.pi * f))
            for g_ in opt.param_groups:
                g_["lr"] = lr_now
            # -- games of the weights now go on playing while this update learns from the
            #    last batch (played by the weights one update older: PPO's ratio corrects it)
            cur = os.path.join(ck, f"{a.out}_cur{u % 2}.npz")
            Mo.export_npz(net, cur)
            t0 = time.time()
            if pending is None:
                pending = pool.map_async(play_rl, make_tasks(cur))
            results = pending.get()
            t_play = time.time() - t0
            pending = pool.map_async(play_rl, make_tasks(cur)) if a.overlap else None
            eps, infos = [], []
            for packed, info in results:
                infos.append(info)
                if packed is not None:
                    eps.append(packed)
            shaping = rl["shaping"] * (1.0 if rl.get("shaping_fixed") else
                                       max(0.0, 1 - u / max(1, rl["shaping_updates"])))
            block = rl.get("block", 0.0) * max(0.0, 1 - u / max(1, rl.get("block_updates", 60)))
            for ep in eps:
                ep["adv"], ep["ret"] = advantages(ep, cfg, shaping, block)
                if "b_act" in ep:
                    ep["b_adv"], ep["b_ret"] = board_advantages(ep, cfg)
            rc = {"r_final": [], "r_round": [], "r_auction": []}     # (the reward components, per game)
            for ep in eps:
                rc["r_final"].append(final_reward(ep, cfg))
                if shaping and "players" in ep:
                    rel = rel_of(ep["players"])
                    rc["r_round"].append(shaping * (float(ep["rel"][0]) - float(rel[0])) / 1e4)
                if "b_rew" in ep:
                    rc["r_auction"].append(float(rl.get("board_shaping", 0.5)) * float(ep["b_rew"].sum()) / 1e4)
            rstats = {}
            for k, v in rc.items():
                if v:
                    rstats[k + "_mean"] = round(float(np.mean(v)), 4)
                    rstats[k + "_abs"] = round(float(np.mean(np.abs(v))), 4)
            data = C.concat(eps)
            advs = data["adv"]
            data["adv"] = ((advs - advs.mean()) / (advs.std() + 1e-8)).astype(np.float32)
            NB = len(data["b_act"]) if "b_act" in data and getattr(net, "board", False) else 0
            if NB:
                ba = data["b_adv"]
                data["b_adv"] = ((ba - ba.mean()) / (ba.std() + 1e-8)).astype(np.float32)
            N = len(data["kind"])
            with torch.no_grad():                       # the BC policy's log-probs (KL penalty)
                bl = np.zeros(N, np.float32)
                for s in range(0, N, 2048):
                    b = T.to_dev(T.batch_tensors(data, np.arange(s, min(N, s + 2048))), dev)
                    pl, hd = ref(b["plots"], b["players"], b["glob"], b["pmask"], adj)
                    bl[s:s + 2048] = T.log_probs(pl, hd, b, "a_")[0].cpu().numpy()
                data["bc_logp"] = bl
                if NB and getattr(ref, "board", False):
                    bbl = np.zeros(NB, np.float32)
                    for s in range(0, NB, 65536):
                        bb = T.board_batch(data, np.arange(s, min(NB, s + 65536)), dev)
                        bbl[s:s + 65536] = T.board_log_probs(ref, bb, "act")[0].cpu().numpy()
                    data["b_bc_logp"] = bbl
            kl_coef = rl["kl_bc"] * max(0.0, 1 - u / max(1, rl["kl_bc_updates"]))
            t1 = time.time()
            stats = {"pg": 0.0, "v": 0.0, "ent": 0.0, "kl_bc": 0.0, "clipfrac": 0.0, "approx_kl": 0.0}
            nb = 0
            for _ in range(0 if train == "heads" else rl["epochs"]):   # (heads only: no trunk PPO)
                perm = np.random.permutation(N)
                for s in range(0, N, rl["minibatch"]):
                    b = T.to_dev(T.batch_tensors(data, perm[s:s + rl["minibatch"]]), dev)
                    pl, hd = net(b["plots"], b["players"], b["glob"], b["pmask"], adj)
                    lp, ent = T.log_probs(pl, hd, b, "a_")
                    ratio = (lp - b["logp"]).clamp(-20, 20).exp()
                    adv = b["adv"]
                    pg = -torch.min(ratio * adv, ratio.clamp(1 - rl["clip"], 1 + rl["clip"]) * adv).mean()
                    vloss = ((hd["value"][:, 0] - b["ret"]) ** 2).mean()
                    d_bc = (b["bc_logp"] - lp).clamp(-2, 2)          # (a rare action: no runaway gradient)
                    kl = (d_bc.exp() - 1 - d_bc).mean()
                    loss = pg + rl["value_coef"] * vloss - rl["entropy"] * ent.mean() + kl_coef * kl
                    if "opp" in hd and "opp" in b:      # (the opponent model: the rivals' next round, final rank)
                        ol, ost = T.opp_loss(hd["opp"], b)
                        loss = loss + rl.get("opp_weight", 0.2) * ol
                        for k_, v_ in ost.items():
                            stats[k_] = stats.get(k_, 0.0) + v_
                    opt.zero_grad()
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                    opt.step()
                    with torch.no_grad():
                        stats["pg"] += pg.item()
                        stats["v"] += vloss.item()
                        stats["ent"] += ent.mean().item()
                        stats["kl_bc"] += kl.item()
                        stats["clipfrac"] += ((ratio - 1).abs() > rl["clip"]).float().mean().item()
                        stats["approx_kl"] += (b["logp"] - lp).mean().item()
                    nb += 1
            stats = {k: round(v / max(1, nb), 4) for k, v in stats.items()}
            if NB and train != "trunk":                 # (the in-auction decisions: PPO on their own stream)
                bst = {"b_pg": 0.0, "b_v": 0.0, "b_ent": 0.0, "b_kl": 0.0, "b_clip": 0.0}
                bn = 0
                bmb = int(rl.get("board_minibatch", 8192))
                for _ in range(rl["epochs"]):
                    perm = np.random.permutation(NB)
                    for s in range(0, NB, bmb):
                        bb = T.board_batch(data, perm[s:s + bmb], dev)
                        lp, ent, value, _ = T.board_log_probs(net, bb, "act")
                        ratio = (lp - bb["logp"]).clamp(-20, 20).exp()
                        adv = bb["adv"]
                        pg = -torch.min(ratio * adv, ratio.clamp(1 - rl["clip"], 1 + rl["clip"]) * adv).mean()
                        vloss = ((value - bb["ret"]) ** 2).mean()
                        loss = pg + rl["value_coef"] * vloss - float(rl.get("board_entropy", rl["entropy"])) * ent.mean()
                        if "bc_logp" in bb:
                            d_bc = (bb["bc_logp"] - lp).clamp(-2, 2)
                            kl = (d_bc.exp() - 1 - d_bc).mean()
                            loss = loss + kl_coef * kl
                            bst["b_kl"] += kl.item()
                        opt.zero_grad()
                        loss.backward()
                        torch.nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                        opt.step()
                        bst["b_pg"] += pg.item()
                        bst["b_v"] += vloss.item()
                        bst["b_ent"] += ent.mean().item()
                        bst["b_clip"] += ((ratio - 1).abs() > rl["clip"]).float().mean().item()
                        bn += 1
                stats.update({k: round(v / max(1, bn), 4) for k, v in bst.items()})
                stats["b_samples"] = NB
                stats["b_follow"] = round(float(np.mean(data["b_act"] == 0)), 3)
                if "b_head" in data:                    # (the share of each head's choices that are not "follow")
                    for h, nm in ((0, "goods"), (1, "land"), (2, "decl")):
                        sel = data["b_head"] == h
                        if sel.any():
                            stats[f"b_dev_{nm}"] = round(float(np.mean(data["b_act"][sel] != 0)), 3)
            stats.update(rstats)
            ok = [i for i in infos if "error" not in i]
            for i in ok:
                for k, vals in i["beat"].items():
                    b = state["beat"].setdefault(k, [0.0, 0.0])
                    b[0] = b[0] * 0.995 + sum(vals)
                    b[1] = b[1] * 0.995 + len(vals)
            row = {"update": u, "games": len(ok), "errors": len(infos) - len(ok),
                   "win": round(float(np.mean([i["win"] for i in ok])), 3),
                   "margin": round(float(np.mean([i["margin"] for i in ok]))),
                   "rank": round(float(np.mean([i["rank"] for i in ok])), 3),
                   "style": round(float(np.mean([i.get("style", 0) for i in ok])), 3),
                   "samples": N, "t_wait": round(t_play), "t_learn": round(time.time() - t1),
                   "s_update": round(time.time() - t0),
                   "lr": float(f"{lr_now:.3g}"), "kl_coef": round(kl_coef, 4), "shaping": round(shaping, 3), "block": round(block, 3), **stats}
            if len(ok) < len(infos):
                row["first_error"] = next(i for i in infos if "error" in i)["error"][:200]
            state["log"].append(row)
            print(json.dumps(row), file=logf, flush=True)
            print(json.dumps(row), flush=True)
            state["update"] = u + 1
            if (u + 1) % rl["snapshot_every"] == 0:
                snap = os.path.join(ck, f"{a.out}_snap{u + 1:04d}.npz")
                Mo.export_npz(net, snap)
                state["snapshots"] = (state["snapshots"] + [snap])[-int(rl.get("league", 8)):]
            Mo.save(net, os.path.join(ck, a.out + ".pt"))
            Mo.export_npz(net, os.path.join(ck, a.out + ".npz"))
            torch.save(opt.state_dict(), opt_path)
            if rl.get("ema", 0) > 0:                    # (an average of the recent weights: steadier to ship)
                if ema is None:
                    ema = {k: v.detach().clone().float() for k, v in net.state_dict().items()}
                else:
                    for k, v in net.state_dict().items():
                        ema[k].mul_(rl["ema"]).add_(v.detach().float(), alpha=1 - rl["ema"])
                if (u + 1) % rl["snapshot_every"] == 0:
                    en = Mo.build(net.meta())
                    en.load_state_dict({k: v.cpu() for k, v in ema.items()})
                    Mo.save(en, os.path.join(ck, f"{a.out}_ema{u + 1:04d}.pt"))
                    Mo.export_npz(en, os.path.join(ck, f"{a.out}_ema{u + 1:04d}.npz"))
            if a.eval_every and (u + 1) % a.eval_every == 0:
                ev_path = os.path.join(ck, a.out + "_eval.npz")
                Mo.export_npz(net, ev_path)
                res = E.run(ev_path, a.eval_games, cfg, a.set, 0.0, pool=pool)
                ev = {"update": u + 1, "net": res["net"], "adaptive": res["adaptive"], "diff": res["paired_diff"]}
                state["evals"].append(ev)
                print("EVAL", json.dumps(ev), file=logf, flush=True)
                print("EVAL", json.dumps(ev), flush=True)
                score = res["net"]["win"][0] + res["net"]["margin"][0] / 40000
                if state.get("best_eval") is None or score > state["best_eval"]:
                    state["best_eval"] = score
                    state["best_update"] = u + 1
                    Mo.save(net, os.path.join(ck, a.out + "_best.pt"))
                    Mo.export_npz(net, os.path.join(ck, a.out + "_best.npz"))
            with open(state_path, "w") as f:
                json.dump(state, f)
    finally:
        pool.close()
        pool.join()


if __name__ == "__main__":
    main()
