"""Cooperative self-play PPO: a colony of four copies of one net, every seat
rewarded by the colony's outcome (not by its rank).

All four seats play the same learning net (parameter sharing, no scripted or
league opponents). Each game gives four episodes, one per seat, and every one
of them gets the same final reward:

    R = colony_scale x (colony total / base[difficulty] - 1)
        - short_coef  x (colony shortage marks a round: food, energy, the
                         store's M.U.L.E.s - the status screen's shortages)
        - starve_coef x (the colony starved)

The colony total is the end-of-game sum of the four players' scores, the
quantity the original rates the colony by (colony total // 20000 after round
12); base[difficulty] is the mean colony total of the starting net's own
games of the first update (frozen, so the reward is stationary).

    python tools/neural_full/rl_coop.py --init <v8>.pt --out coop1 [--minutes 120]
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

import numpy as np                                                          # noqa: E402

_NETS: dict = {}
DIFFS = ("beginner", "standard", "tournament")


def _net(path):
    from mods.ai_personalities.strategies import neural_full as NF
    net = _NETS.get(path)
    if net is None or getattr(net, "_mtime", None) != os.path.getmtime(path):
        if len(_NETS) > 8:
            _NETS.clear()
        net = _NETS[path] = NF.NumpyNet(path)
        net._mtime = os.path.getmtime(path)
    return net


_HUNTS: dict = {}


def _hunt_net(path):
    from mods.ai_personalities.strategies.colony_net import HuntNet
    h = _HUNTS.get(path)
    if h is None or getattr(h, "_mtime", None) != os.path.getmtime(path):
        h = _HUNTS[path] = HuntNet(path)
        h._mtime = os.path.getmtime(path)
    return h


def expected_pub(time_left: int, rnd: int) -> float:
    """events.pub_winnings' mean: below((2t) & 255) + the round's bonus, above 255 pays 250."""
    from mods.ai_personalities.strategies.colony_net import PUB_BONUS
    n = (2 * time_left) & 0xFF
    bonus = PUB_BONUS[min(rnd // 4, 3)]
    if n <= 0:
        return float(bonus)
    k = np.arange(n) + bonus
    return float(np.where(k > 255, 250, k).mean())


def hunt_arrays(recs: list) -> dict:
    """One seat's hunt decisions with their returns: the catches' money still to
    come this turn, plus the pub's expected winnings if it stopped (a turn that
    runs out of time while hunting gets no pub), / 400."""
    n = len(recs)
    out = {"x": np.zeros((n, 16), np.float32), "a": np.zeros(n, np.int64), "logp": np.zeros(n, np.float32),
           "v": np.zeros(n, np.float32), "l": np.zeros(n, np.int64), "g": np.zeros(n, np.float32),
           "catch": 0, "decisions": n}
    rew = np.zeros(n, np.float32)
    for i, r in enumerate(recs):
        out["x"][i], out["a"][i], out["logp"][i], out["v"][i], out["l"][i] = r["x"], r["a"], r["logp"], r["v"], r["l"]
        last = i + 1 == n or recs[i + 1]["round"] != r["round"]
        if not last:
            gain = recs[i + 1]["money"] - r["money"]
            rew[i] = gain if gain > 0 else 0.0
            out["catch"] += gain > 0
        elif r["a"] == 0:
            rew[i] = expected_pub(r["time"], r["round"])
    g, acc = np.zeros(n, np.float32), 0.0
    for i in range(n - 1, -1, -1):
        last = i + 1 == n or recs[i + 1]["round"] != recs[i]["round"]
        acc = rew[i] + (0.0 if last else acc)
        g[i] = acc
    out["g"] = g / 400
    return out


def colony_stats(r, marks) -> dict:
    """The colony's outcome and mechanics of one finished game."""
    rec = r.record
    n = len(r.scores)
    total = int(sum(r.scores))
    land = [p for w in rec.get("land_bought", []) for p in w]
    mules = rec.get("mules_by_round") or [[[0] * 4] * n]
    last = mules[-1]
    # (specialization: the share of each player's M.U.L.E.s on its main good; distinct main goods)
    share, mains = [], []
    for p in range(n):
        s = sum(last[p])
        if s:
            share.append(max(last[p]) / s)
            mains.append(int(np.argmax(last[p])))
    trades = rec.get("trades", {})
    traded = {g: int(sum(t["bought"])) for g, t in trades.items()}
    return {"total": total, "rating": total // 20000, "scores": list(r.scores), "rounds": r.rounds,
            "starved": bool(r.starved), "short_food": marks[0], "short_energy": marks[1], "short_mules": marks[2],
            "land_auctions": len(land), "land_paid": int(sum(p for _, p in land)),
            "land_price": float(np.mean([p for _, p in land])) if land else 0.0,
            "plots": list(rec.get("plots", [])), "spec_share": float(np.mean(share)) if share else 0.0,
            "distinct_mains": len(set(mains)), "mules": int(sum(sum(x) for x in last)),
            "traded_p2p": traded, "money": list(r.money), "spread": int(max(r.scores) - min(r.scores))}


def designated_bidder(colony) -> int:
    """The land-auction convention: only the player with the lowest score
    (ties: the lowest number) bids; the others stay out, so the plot goes
    for the starting price and no money leaves the colony."""
    from mule_game.world import scoring
    h = colony.holdings()
    tot = [scoring.player_score(colony, pl, h).total for pl in colony.players]
    return min(range(len(tot)), key=lambda q: (tot[q], q))


class _Conv:
    def land_auction_limit(self, auction, p, spendable):
        # (the designated bidder: a limit of $1000 (bin 20), the others none)
        return 1000 if designated_bidder(auction.colony) == p else 0


def coop_strategy_class():
    from mods.ai_personalities.strategies import neural_full as NF   # noqa: F401
    from mods.ai_personalities.strategies.colony_net import ColonyStrategy

    class CoopStrategy(ColonyStrategy):
        """The net with the land-auction convention as a label (``conv`` 1:
        recorded for the auxiliary loss) or played (2)."""
        conv = 0

        def land_auction_limit(self, auction, p, spendable):
            if not self.conv:
                return super().land_auction_limit(auction, p, spendable)
            self.teacher, self.follow = _Conv(), self.conv == 2
            try:
                return super().land_auction_limit(auction, p, spendable)
            finally:
                self.teacher, self.follow = None, False

        # the market rule: smithore / crystite go to the store only at a price of
        # at least the threshold (or the units above 50, which would spoil; the
        # last round: all) - ``mconv`` 1: labels for the store / reservation
        # heads, 2: played
        mconv = 0
        market_rule: dict = {}

        def _plan(self, auction, p):
            plan = super()._plan(auction, p)
            if not self.mconv or not plan.sell or not plan.units:
                return plan
            col = auction.colony
            g = int(auction.good)
            t = self.market_rule.get(g)
            price = col.store.price[g]
            if t is None or price >= t or col.is_last_round:
                return plan
            from mods.ai_personalities.strategies.strategy import store_lines
            keep = max(0, auction._goods(p) - 50)
            bid, _ = store_lines(auction)
            need = bid + 2 * auction.price_step
            store = min(plan.store_units, keep)
            if self.mconv == 2:
                plan.store_units = store
                if store == 0:
                    plan.reservation = max(plan.reservation, need)
            if self.recorder and self.recorder[-1]["kind"] == "goods":
                rec = self.recorder[-1]
                a = rec["action"]
                lab = {"store": min(max(0, a["store"]), keep)}
                if lab["store"] == 0 and a["res"] >= 0:
                    r = a["res"]
                    while r < NF.RES_BINS - 1 and int(round(max(1, price) * NF.RES_RATIOS[r])) < need:
                        r += 1
                    lab["res"] = r
                rec["label"] = lab
            return plan
    return CoopStrategy


class _Stub:
    """A teacher answering with what the Director decided."""
    def __init__(self, plan=None):
        self.plan = plan

    def _plan(self, auction, p):
        return self.plan


def distill_class():
    """CentralStrategy (the Colony Director: tools/central) recording its decisions in
    the network's terms, as labels: its goods plans (the plan heads) and its masked
    M.U.L.E. choices (recorded against the unmasked choices, so the net learns the veto).
    ``student``: the net plays its own plans (DAgger), the Director's still the labels."""
    from mods.ai_personalities.strategies import central as CE
    from mods.ai_personalities.strategies import neural_full as NF

    class DistillCentral(CE.CentralStrategy):
        student = False

        def _plan(self, auction, p):
            plans = self._dir(auction.colony).goods_plans(auction)
            if plans is not None and p in plans:
                self.teacher, self.follow = _Stub(plans[p]), not self.student
                try:
                    mine = NF.NeuralFullStrategy._plan(self, auction, p)
                finally:
                    self.teacher, self.follow = None, False
                if self.student:
                    self._central_auction = None
                    return mine
            return super()._plan(auction, p)

        def mule_move(self, colony, player, done):
            n0 = len(self.recorder) if self.recorder is not None else 0
            full0 = np.concatenate([NF.develop_mask(colony, player, done).reshape(-1), [True]])
            if self.student:
                # the Director's choice (masked, best) as the label; the net's own move played
                import copy
                self._turn_clock(colony, player, done)
                saved = (self.recorder, self.temperature, copy.copy(self.clock))
                self.recorder, self.temperature = None, 0.0
                try:
                    t = super().mule_move(colony, player, done)
                finally:
                    self.recorder, self.temperature, self.clock = saved
                out = NF.NeuralFullStrategy.mule_move(self, colony, player, done)
                if self.recorder is not None and len(self.recorder) > n0:
                    r = self.recorder[-1]
                    npl = (len(full0) - 1) // 4
                    j = npl * 4 if t is None or t == self.PASS else t[0].index * 4 + int(t[1])
                    r["label"] = {"ptr": j}
                return out
            out = super().mule_move(colony, player, done)
            if self.recorder is not None and len(self.recorder) > n0:
                r = self.recorder[-1]
                if r["kind"] == "develop":
                    r["masks"] = dict(r["masks"], dev=full0)
                    r["label"] = {"ptr": r["action"]["ptr"]}
            return out
    return DistillCentral


def play_colony(task):
    """One game: (seed, difficulty, entrant, temperature, record). ``entrant``:
    a .npz path (four copies of the net, recording) or a play_game spec
    (four copies of it)."""
    seed, diff, ent, temperature, record = task[:5]
    roll = task[5] if len(task) > 5 else 0              # (rollout of the same game: other draws)
    conv = task[6] if len(task) > 6 else 0              # (land convention: 1 label, 2 played)
    mconv = task[7] if len(task) > 7 else 0             # (market rule: 1 label, 2 played)
    rule = dict(task[8]) if len(task) > 8 else {2: 150, 3: 90}
    hunt = task[9] if len(task) > 9 else {}             # (the wampus: on, path, temp, follow)
    hunt_recs = [[] for _ in range(4)]
    from mule_game.sim.game import play_game
    from mods.ai_personalities.strategies import neural_full as NF
    recs = [[] for _ in range(4)]
    t0 = time.time()
    try:
        if ent.endswith(".npz") and hunt.get("central") is not None:   # (distillation from the Director)
            net = _net(ent)
            cls = distill_class()
            ents = []
            for q in range(4):
                s = cls(net, seed=seed * 4 + q + roll * 1000003, options=dict(hunt["central"]),
                        temperature=temperature, recorder=recs[q] if record else None)
                s.student = bool(hunt.get("student")) and (roll % 2 == 1)
                ents.append(s)
        elif ent.endswith(".npz"):
            net = _net(ent)
            ents = []
            for q in range(4):
                s = coop_strategy_class()(net, seed=seed * 4 + q + roll * 1000003, temperature=temperature,
                                          recorder=recs[q] if record else None, teacher_id="adaptive")
                s.conv = conv
                s.mconv, s.market_rule = mconv, rule
                if hunt.get("path") and os.path.exists(hunt["path"]):
                    s.hunt_net = _hunt_net(hunt["path"])
                s.hunt_temperature = float(hunt.get("temp", temperature))
                s.hunt_follow = bool(hunt.get("follow", False))
                if hunt.get("on"):
                    s.hunt_recorder = hunt_recs[q]
                s.executor = C.CFG["run"].get("executor", "genome")
                if temperature < 0:
                    s.near_heads = ("assay", "role", "units", "store", "res", "mode")
                ents.append(s)
        elif ent.startswith("pers:"):                  # (the game's own loader: mods.ai_personalities.strategy_for)
            from mods.ai_personalities import strategy_for
            ents = []
            for q in range(4):
                s = strategy_for(ent[5:], seed * 4 + q)
                if hasattr(s, "hunt_recorder") and hunt.get("on"):
                    s.hunt_recorder = hunt_recs[q]
                ents.append(s)
        else:
            ents = [ent] * 4
        marks = [0, 0, 0]

        def obs(stage, colony, info=None):
            if stage == "round":
                sm = getattr(colony, "shortage_marks", set()) or set()
                from mule_game.world.model import Good
                marks[0] += Good.FOOD in sm
                marks[1] += Good.ENERGY in sm
                marks[2] += bool(getattr(colony, "mule_shortage", False))
        r = play_game(seed, diff, ents, engine=C.CFG["run"]["engine"], players=4, observer=obs,
                      computers_hunt_wampus=bool(hunt.get("on")))
    except Exception as e:                                          # noqa: BLE001
        return None, {"error": repr(e), "seed": seed}
    st = colony_stats(r, marks)
    st.update(seed=seed, diff=diff, roll=roll, sec=round(time.time() - t0, 2))
    if hunt.get("on"):
        ha = [hunt_arrays(h) for h in hunt_recs]
        st["catches"] = int(sum(h["catch"] for h in ha))
        st["hunt_decisions"] = int(sum(h["decisions"] for h in ha))
        if record:
            st["hunt"] = ha
    packed = None
    if record:
        packed = []
        n = 4
        for q in range(4):
            if not recs[q]:
                continue
            rs = [(r.ranks[(q + k) % n] - 1) / max(1, n - 1) if k < n else float("nan") for k in range(NF.MAXP)]
            packed.append(C.pack(recs[q], {"seed": seed, "seat": q, "ranks_slot": rs, "colony_total": st["total"]}))
    return packed, st


def init(priority, sets):
    C.worker_init(priority)
    C.CFG = C.load_config(sets)


def colony_reward(st: dict, base: dict, rl: dict) -> float:
    rounds = max(1, st["rounds"])
    shorts = (st["short_food"] + st["short_energy"] + st["short_mules"]) / rounds
    return (rl.get("colony_scale", 4.0) * (st["total"] / base[st["diff"]] - 1)
            - rl.get("short_coef", 0.3) * shorts - rl.get("starve_coef", 1.0) * st["starved"])


def colony_worth(players) -> np.ndarray:
    """The colony total at each decision, from the player tokens (total / 20000 at 16)."""
    tot = players[:, :, 16].astype(np.float32) * 20000
    return (tot * players[:, :, 0].astype(np.float32)).sum(1)


def gae(ep: dict, final: float, rl: dict, base: float = 0.0, offset: float = 0.0):
    """``final``: the episode's return; ``base``: dense potential-based shaping
    Phi = colony_scale x colony worth / base (gamma 1: the sum is unchanged
    but for Phi at the first decision); ``offset``: a baseline taken off
    (the mean return of the same game's other rollouts)."""
    n = len(ep["kind"])
    rew = np.zeros(n, np.float32)
    if base:
        phi = rl.get("colony_scale", 4.0) * colony_worth(ep["players"]) / base
        rew[:-1] = phi[1:] - phi[:-1]
        # (terminal potential = the colony's final worth: the return from a state
        #  is the colony's growth from there, plus the centred final result)
        phi_end = rl.get("colony_scale", 4.0) * float(ep["colony_total"][0]) / base
        rew[-1] = final - offset + phi_end - phi[-1]
    else:
        rew[-1] = final - offset
    v = ep["value"].astype(np.float32)
    adv = np.zeros(n, np.float32)
    last = 0.0
    g, lam = rl.get("gamma", 1.0), rl.get("gae_lambda", 0.95)
    for t in range(n - 1, -1, -1):
        nv = v[t + 1] if t + 1 < n else 0.0
        delta = rew[t] + g * nv - v[t]
        last = delta + g * lam * last
        adv[t] = last
    return adv, adv + v


def summarize(sts: list) -> dict:
    ok = [s for s in sts if "error" not in s]
    out = {"games": len(ok)}
    if not ok:
        return out
    for k in ("total", "rating", "land_price", "land_auctions", "spec_share", "distinct_mains", "mules",
              "short_food", "short_energy", "short_mules", "spread"):
        out[k] = round(float(np.mean([s[k] for s in ok])), 3)
    out["starved"] = round(float(np.mean([s["starved"] for s in ok])), 3)
    if "catches" in ok[0]:
        out["catches"] = round(float(np.mean([s.get("catches", 0) for s in ok])), 2)
    for d in DIFFS:
        v = [s["total"] for s in ok if s["diff"] == d]
        if v:
            out["total_" + d[:3]] = round(float(np.mean(v)))
    return out


def hunt_module():
    import torch.nn as nn
    from mods.ai_personalities.strategies.colony_net import HUNT_CHOICES, HUNT_HIDDEN, HUNT_IN

    class HuntTorch(nn.Module):
        def __init__(self):
            super().__init__()
            self.fc1 = nn.Linear(HUNT_IN, HUNT_HIDDEN)
            self.fc2 = nn.Linear(HUNT_HIDDEN, HUNT_HIDDEN)
            self.out = nn.Linear(HUNT_HIDDEN, len(HUNT_CHOICES) + 1)

        def forward(self, x):
            return self.out(self.fc2(self.fc1(x).relu()).relu())
    return HuntTorch()


def export_hunt(h, path):
    arrays = {k: v.detach().cpu().numpy().astype(np.float32) for k, v in h.state_dict().items()}
    tmp = path + ".tmp.npz"
    np.savez(tmp, **arrays)
    os.replace(tmp, path)


def train_hunt(h, opt, hd: list, rl: dict, u: int, dev) -> dict:
    """PPO on the hunt decisions (returns within the turn), + CE to the hand rule (annealed)."""
    import torch
    if not hd:
        return {}
    cat = {k: np.concatenate([d[k] for d in hd]) for k in ("x", "a", "logp", "g", "l")}
    if len(cat["a"]) == 0:
        return {}
    x = torch.from_numpy(cat["x"]).to(dev)
    a = torch.from_numpy(cat["a"]).to(dev)
    old = torch.from_numpy(cat["logp"]).to(dev)
    g = torch.from_numpy(cat["g"]).to(dev)
    lab = torch.from_numpy(cat["l"]).to(dev)
    bc = rl.get("bc_hunt", 1.0) * max(0.0, 1 - u / max(1, rl.get("bc_hunt_updates", 30)))
    st = {"h_pg": 0.0, "h_v": 0.0, "h_bc": 0.0, "h_ent": 0.0}
    n, nb = len(a), 0
    for _ in range(rl.get("hunt_epochs", 4)):
        perm = torch.randperm(n, device=dev)
        for s0 in range(0, n, 8192):
            i = perm[s0:s0 + 8192]
            o = h(x[i])
            lg, v = o[:, :3], o[:, 3]
            ls = lg.log_softmax(-1)
            lp = ls.gather(1, a[i][:, None])[:, 0]
            adv = (g[i] - v.detach())
            adv = (adv - adv.mean()) / (adv.std() + 1e-6)
            ratio = (lp - old[i]).clamp(-20, 20).exp()
            pg = -torch.min(ratio * adv, ratio.clamp(0.8, 1.2) * adv).mean()
            vl = ((v - g[i]) ** 2).mean()
            ce = -ls.gather(1, lab[i][:, None]).mean()
            ent = -(ls.exp() * ls).sum(-1).mean()
            loss = (pg if u >= rl.get("hunt_pg_from", 3) else 0.0) + 0.5 * vl + bc * ce - 0.003 * ent
            opt.zero_grad()
            loss.backward()
            opt.step()
            st["h_pg"] += float(pg.detach()) if hasattr(pg, "detach") else float(pg)
            st["h_v"] += float(vl)
            st["h_bc"] += float(ce)
            st["h_ent"] += float(ent)
            nb += 1
    st = {k: round(v / max(1, nb), 4) for k, v in st.items()}
    st["h_n"] = n
    st["h_stop"] = round(float((a == 0).float().mean()), 3)
    return st


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--updates", type=int, default=100000)
    ap.add_argument("--minutes", type=float, default=0)
    ap.add_argument("--first-seed", type=int, default=40_000_000)
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    cfg = C.CFG = C.load_config(a.set)
    import torch
    from mule_game.sim.priority import set_priority
    from tools.neural_full import model as Mo
    from tools.neural_full import train_bc as T
    set_priority(cfg["run"]["priority"])
    torch.set_num_threads(cfg["run"]["torch_threads"])
    rl = cfg["rl"]
    ck = C.path(cfg, "ckpt_dir")
    state_path = os.path.join(ck, a.out + "_state.json")
    net = Mo.load(a.init)
    ref = Mo.load(a.init)
    ref.eval()
    for p in ref.parameters():
        p.requires_grad_(False)
    state = {"update": 0, "seed": a.first_seed, "base": None, "log": []}
    if os.path.exists(state_path) and os.path.exists(os.path.join(ck, a.out + ".pt")):
        with open(state_path) as f:
            state = json.load(f)
        net = Mo.load(os.path.join(ck, a.out + ".pt"))
        print("resumed at update", state["update"], flush=True)
    rng = random.Random(a.first_seed + state["update"])
    ctx = mp.get_context("forkserver") if hasattr(os, "fork") else mp
    pool = ctx.Pool(cfg["run"]["workers"], initializer=init, initargs=(cfg["run"]["priority"], a.set),
                    maxtasksperchild=cfg["run"].get("max_tasks") or None)
    dev = Mo.device(cfg)
    print("device", dev, flush=True)
    net, ref = net.to(dev), ref.to(dev)
    opt = torch.optim.Adam(net.parameters(), lr=rl["lr"], eps=1e-5)
    opt_path = os.path.join(ck, a.out + "_opt.pt")
    if state["update"] and os.path.exists(opt_path):
        opt.load_state_dict(torch.load(opt_path, map_location=dev))
    adj = T.adjacency().to(dev)
    diff_w = {kv.split(":")[0]: float(kv.split(":")[1])
              for kv in str(rl.get("difficulties", "tournament:4,standard:4,beginner:2")).split(",") if ":" in kv}
    t_start = time.time()
    ema = None

    market_rule = tuple((int(kv.split(":")[0]), int(kv.split(":")[1]))
                        for kv in str(rl.get("market_rule", "2:150,3:90")).split(",") if ":" in kv)

    hunt_on = bool(rl.get("hunt", 0))
    hunt_path = os.path.join(ck, a.out + "_hunt.npz")
    hunt_cfg = {"on": hunt_on, "path": hunt_path, "temp": float(rl.get("hunt_temperature", 1.0))}
    if rl.get("central"):                       # (distil the Colony Director: "squeeze=3,..." its options)
        opts = {}
        for kv in str(rl["central"]).split(","):
            k, _, v = kv.partition("=")
            if k:
                opts[k] = int(v)
        hunt_cfg["central"] = opts
        hunt_cfg["student"] = bool(rl.get("dagger", 0))
    hunt = hopt = None
    if hunt_on:
        hunt = hunt_module().to(dev)
        if os.path.exists(hunt_path):
            hd_ = np.load(hunt_path)
            hunt.load_state_dict({k: torch.from_numpy(hd_[k]) for k in hd_.files})
        elif rl.get("hunt_init"):
            hd_ = np.load(os.path.join(C.ROOT, rl["hunt_init"]))
            hunt.load_state_dict({k: torch.from_numpy(hd_[k]) for k in hd_.files})
        hopt = torch.optim.Adam(hunt.parameters(), lr=rl.get("hunt_lr", 1e-3))

    def make_tasks(path):
        tasks = []
        k = int(rl.get("group", 1))                     # (rollouts of each game: a per-game baseline)
        for _ in range(rl["games_per_update"] // k):
            state["seed"] += 1
            d = C.draw_weighted(rng, diff_w)
            hc = hunt_cfg
            if hunt_cfg.get("on") and rng.random() < float(rl.get("hunt_off", 0.0)):
                hc = dict(hunt_cfg, on=False)               # (a game with the switch off: its default)
            for j in range(k):
                mc = int(rl.get("market_conv", 0)) if d in str(rl.get("market_diffs", "beginner,standard,tournament")) else 0
                tasks.append((state["seed"], d, path, rl["temperature"], True, j, int(rl.get("land_conv", 0)),
                              mc, market_rule, hc))
        return tasks

    logf = open(os.path.join(C.RESULTS, f"coop_{a.out}.log"), "a")
    pending = None
    try:
        while state["update"] < a.updates:
            if a.minutes and time.time() - t_start > a.minutes * 60:
                break
            u = state["update"]
            lr_now = rl["lr"]
            if rl.get("lr_updates"):
                f = min(1.0, u / rl["lr_updates"])
                lr_final = rl.get("lr_final", rl["lr"] * 0.1)
                lr_now = lr_final + (rl["lr"] - lr_final) * 0.5 * (1 + math.cos(math.pi * f))
            for g_ in opt.param_groups:
                g_["lr"] = lr_now
            cur = os.path.join(ck, f"{a.out}_cur{u % 2}.npz")
            Mo.export_npz(net, cur)
            t0 = time.time()
            if pending is None:
                pending = pool.map_async(play_colony, make_tasks(cur))
            results = pending.get()
            t_play = time.time() - t0
            pending = pool.map_async(play_colony, make_tasks(cur))
            sts = [st for _, st in results]
            ok = [(p, st) for p, st in results if p]
            if state["base"] is None:                       # (frozen: the starting net's colony totals)
                base = {}
                for d in DIFFS:
                    v = [st["total"] for _, st in ok if st["diff"] == d]
                    base[d] = float(np.mean(v)) if v else 30000.0
                state["base"] = base
                print("base", base, flush=True)
            base = state["base"]
            eps, rews = [], []
            grp: dict = {}
            for packed, st in ok:
                grp.setdefault(st["seed"], []).append(colony_reward(st, base, rl))
            dense = bool(rl.get("dense", 1))
            for packed, st in ok:
                R = colony_reward(st, base, rl)
                rews.append(R)
                g = grp[st["seed"]]
                off = float(np.mean(g)) if len(g) > 1 and rl.get("group", 1) > 1 else 0.0
                for ep in packed:
                    ep["adv"], ep["ret"] = gae(ep, R, rl, base[st["diff"]] if dense else 0.0, off)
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
            kl_coef = rl["kl_bc"] * max(0.0, 1 - u / max(1, rl["kl_bc_updates"]))
            bc_land = rl.get("bc_land", 0.0) * max(0.0, 1 - u / max(1, rl.get("bc_land_updates", 10 ** 9)))
            bc_market = rl.get("bc_market", 0.0)
            bc_all = rl.get("bc_all", 0.0)
            pg_on = 0.0 if u < int(rl.get("value_warmup", 2)) or rl.get("bc_only", 0) else 1.0   # (the value head learns the new reward first)
            t1 = time.time()
            stats = {"pg": 0.0, "v": 0.0, "ent": 0.0, "kl_bc": 0.0, "clipfrac": 0.0, "approx_kl": 0.0}
            nb = 0
            for _ in range(rl["epochs"]):
                perm = np.random.permutation(N)
                for s in range(0, N, rl["minibatch"]):
                    b = T.to_dev(T.batch_tensors(data, perm[s:s + rl["minibatch"]]), dev)
                    pl, hd = net(b["plots"], b["players"], b["glob"], b["pmask"], adj)
                    lp, ent = T.log_probs(pl, hd, b, "a_")
                    ratio = (lp - b["logp"]).clamp(-20, 20).exp()
                    adv = b["adv"]
                    pg = -torch.min(ratio * adv, ratio.clamp(1 - rl["clip"], 1 + rl["clip"]) * adv).mean()
                    vloss = ((hd["value"][:, 0] - b["ret"]) ** 2).mean()
                    d_bc = (b["bc_logp"] - lp).clamp(-2, 2)
                    klv = d_bc.exp() - 1 - d_bc
                    if rl.get("kl_skip_land", 0):           # (the labelled heads follow the rules, not the reference)
                        klv = klv * ((b["kind"] != 3) & (b["l_store"] < 0) & (b["l_res"] < 0)).float()
                    kl = klv.mean()
                    loss = pg_on * (pg - rl["entropy"] * ent.mean()) + max(kl_coef, 0.0 if pg_on else 0.5) * kl + rl["value_coef"] * vloss
                    if bc_land > 0:                         # (auxiliary: the land convention's labels)
                        lab = (b["kind"] == 3) & (b["l_land"] >= 0)
                        if lab.any():
                            ll = torch.log_softmax(hd["land"][lab], -1).gather(1, b["l_land"][lab][:, None])
                            land_ce = -ll.mean()
                            loss = loss + bc_land * land_ce
                            stats["land_ce"] = stats.get("land_ce", 0.0) + land_ce.item()
                    if bc_all > 0:                          # (distillation: every labelled head)
                        lpl, _ = T.log_probs(pl, hd, b, "l_")
                        has = torch.zeros_like(lpl, dtype=torch.bool)
                        for f in C.FIELDS:
                            has |= b["l_" + f] >= 0
                        has &= lpl.detach() > -30.0          # (a label the student's masks rule out)
                        if has.any():
                            bce = -lpl[has].mean()
                            loss = loss + bc_all * bce
                            stats["bc_all"] = stats.get("bc_all", 0.0) + bce.item()
                    if bc_market > 0:                       # (auxiliary: the market rule's labels)
                        for head, mk in (("store", "mstore"), ("res", None)):
                            lab = (b["kind"] == 4) & (b["l_" + head] >= 0)
                            if lab.any():
                                lg = hd[head][lab]
                                if mk:
                                    lg = lg.masked_fill(~b[mk][lab].bool(), -1e9)
                                ce = -torch.log_softmax(lg, -1).gather(1, b["l_" + head][lab][:, None]).mean()
                                loss = loss + bc_market * ce
                                stats[head + "_ce"] = stats.get(head + "_ce", 0.0) + ce.item()
                    if "opp" in hd and "opp" in b:
                        ol, _ = T.opp_loss(hd["opp"], b)
                        loss = loss + rl.get("opp_weight", 0.2) * ol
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
            if hunt is not None:                        # (the wampus hunt head: its own decisions and returns)
                hd = [h for _, st in ok for h in st.get("hunt", [])]
                stats.update(train_hunt(hunt, hopt, hd, rl, u, dev))
                export_hunt(hunt, hunt_path)
                if (u + 1) % rl["snapshot_every"] == 0:
                    export_hunt(hunt, os.path.join(ck, f"{a.out}_hunt_u{u + 1:04d}.npz"))
            row = {"update": u, **summarize(sts), "errors": len(results) - len(ok),
                   "reward": round(float(np.mean(rews)), 4), "samples": N, "t_wait": round(t_play),
                   "t_learn": round(time.time() - t1), "lr": float(f"{lr_now:.3g}"), "kl_coef": round(kl_coef, 4),
                   **stats}
            if len(ok) < len(results):
                row["first_error"] = next((st.get("error", "") for p, st in results if not p), "")[:200]
            state["log"].append(row)
            print(json.dumps(row), file=logf, flush=True)
            print(json.dumps(row), flush=True)
            state["update"] = u + 1
            Mo.save(net, os.path.join(ck, a.out + ".pt"))
            Mo.export_npz(net, os.path.join(ck, a.out + ".npz"))
            torch.save(opt.state_dict(), opt_path)
            if rl.get("ema", 0) > 0:
                if ema is None:
                    ema = {k: v.detach().clone().float() for k, v in net.state_dict().items()}
                else:
                    for k, v in net.state_dict().items():
                        ema[k].mul_(rl["ema"]).add_(v.detach().float(), alpha=1 - rl["ema"])
            if (u + 1) % rl["snapshot_every"] == 0:
                Mo.export_npz(net, os.path.join(ck, f"{a.out}_u{u + 1:04d}.npz"))
                if ema is not None:
                    en = Mo.build(net.meta())
                    en.load_state_dict({k: v.cpu() for k, v in ema.items()})
                    Mo.export_npz(en, os.path.join(ck, f"{a.out}_ema{u + 1:04d}.npz"))
            with open(state_path, "w") as f:
                json.dump(state, f)
    finally:
        pool.terminate()


if __name__ == "__main__":
    main()
