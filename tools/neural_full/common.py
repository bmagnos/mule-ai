"""Shared pieces of the neural player's tools: the config, worker processes,
opponent tables, games with a recorded seat, and packing records into arrays."""
from __future__ import annotations

import os
import random
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import numpy as np                                                            # noqa: E402

from mods.ai_personalities.strategies import neural_full as NF               # noqa: E402

CONFIG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.toml")
RESULTS = os.path.join(ROOT, "tools", "league_results")
PERSONALITIES = os.path.join(ROOT, "mods", "ai_personalities", "personalities")


CFG: dict = {}


def load_config(sets=()) -> dict:
    with open(CONFIG, "rb") as f:
        cfg = tomllib.load(f)
    for s in sets or ():
        key, value = s.split("=", 1)
        sec, k = key.split(".", 1)
        try:
            value = tomllib.loads(f"v = {value}")["v"]
        except tomllib.TOMLDecodeError:
            pass
        cfg.setdefault(sec, {})[k] = value
    return cfg


def path(cfg, key) -> str:
    p = os.path.join(ROOT, cfg["run"][key])
    os.makedirs(p, exist_ok=True)
    return p


def worker_init(priority="below"):
    from mule_game.sim.priority import set_priority
    set_priority(priority)
    try:
        import torch
        torch.set_num_threads(1)
    except ImportError:
        pass


def teacher_genes(name: str) -> dict:
    from mods.ai_personalities.strategies import genome as G
    return G.load(os.path.join(PERSONALITIES, name + ".json"))["genes"]


def draw_weighted(rng: random.Random, weights: dict):
    total = sum(weights.values())
    r = rng.random() * total
    for k, w in weights.items():
        r -= w
        if r <= 0:
            return k
    return k


def draw_table(rng: random.Random, weights: dict, snapshots=(), n=3) -> list:
    """Three opponents from the pool (``self``: a past snapshot of the net, a
    path; with none yet: the adaptive champion)."""
    out = []
    for _ in range(n):
        k = draw_weighted(rng, weights)
        if k == "self":
            k = ("snap", rng.choice(snapshots)) if snapshots else "p:adaptive"
        elif isinstance(k, str) and k.startswith("net:"):            # a fixed net (the shipped one, an exploiter)
            k = ("fixed", os.path.join(ROOT, k[4:]) if not os.path.isabs(k[4:]) else k[4:], k)
        out.append(k)
    return out


def opponent_entrant(spec, seed: int, seat: int, nets: dict):
    """An entrant for play_game (a snapshot: a NeuralFullStrategy)."""
    if isinstance(spec, (tuple, list)) and spec[0] in ("snap", "fixed"):
        if spec[1] not in nets and not os.path.exists(spec[1]):        # (a league member not saved yet)
            return "p:adaptive"
        net = nets.get(spec[1])
        if net is None:
            net = nets[spec[1]] = NF.NumpyNet(spec[1])
        s = NF.NeuralFullStrategy(net, seed=seed * 4 + seat, temperature=0.5 if spec[0] == "snap" else -0.3,
                                  teacher_id="adaptive", name="snapshot" if spec[0] == "snap" else "fixed")
        if spec[0] == "fixed":                          # (as shipped: near-tie variety off the land heads)
            s.near_heads = ("assay", "role", "units", "store", "res", "mode")
        return s
    return spec


def label_of(spec) -> str:
    if isinstance(spec, (tuple, list)):
        return "self" if spec[0] == "snap" else spec[2]
    return str(spec)


# ---------------------------------------------------------------- records -> arrays
PTR = NF.NPLOT * 4 + 1          # the widest pointer (develop: 45 x 4 + pass)
FIELDS = ("ptr", "land", "role", "units", "store", "res", "mode")


def pack(records: list, extra: dict) -> dict:
    """Records of one seat's game (NeuralFullStrategy.recorder) as arrays;
    ``extra``: per-game values repeated on every sample (final margin ...).
    The in-auction decisions (kind "board", inputs version 7) are a stream of
    their own: the ``b_`` arrays (``b_at``: how many other decisions came first)."""
    board = [r for r in records if r["kind"] == "board"]
    ctxs = [r["ctx"] for r in records if r["kind"] == "board_ctx"]
    at, k = [], 0
    for r in records:
        if r["kind"] == "board":
            at.append(k)
        elif r["kind"] != "board_ctx":
            k += 1
    records = [r for r in records if r["kind"] not in ("board", "board_ctx")]
    n = len(records)
    out = {
        "kind": np.zeros(n, np.int8),
        "plots": np.zeros((n, NF.NPLOT, NF.FP), np.float16),
        "players": np.zeros((n, NF.MAXP, NF.FPL), np.float16),
        "glob": np.zeros((n, NF.FG), np.float16),
        "pmask": np.zeros((n, NF.MAXP), np.uint8),
        "mptr": np.zeros((n, PTR), np.uint8),
        "munits": np.ones((n, NF.UNIT_BINS), np.uint8),
        "mstore": np.ones((n, NF.UNIT_BINS), np.uint8),
        "logp": np.zeros(n, np.float32),
        "value": np.zeros(n, np.float32),
        "round": np.zeros(n, np.int8),
    }
    for f in FIELDS:
        out["a_" + f] = np.full(n, -1, np.int16)
        out["l_" + f] = np.full(n, -1, np.int16)
    for i, r in enumerate(records):
        o = r["obs"]
        out["kind"][i] = NF.KINDS.index(r["kind"])
        out["plots"][i] = o["plots"]
        out["players"][i] = o["players"]
        out["glob"][i] = o["glob"]
        out["pmask"][i] = o["pmask"]
        out["round"][i] = int(round(float(o["glob"][0]) * 12))
        m = r["masks"]
        for key in ("plot", "dev", "assay"):
            if key in m:
                out["mptr"][i, :len(m[key])] = m[key]
        if "units" in m:
            out["munits"][i] = m["units"]
            out["mstore"][i] = m["store"]
        for f, v in r["action"].items():
            out["a_" + f][i] = v
        if r["label"]:
            for f, v in r["label"].items():
                out["l_" + f][i] = v if v is not None else -1
        out["logp"][i] = r["logp"]
        out["value"][i] = r["value"]
    aux = np.full((n, 4), np.nan, np.float32)
    rounds = out["round"]
    for i in range(n):
        later = np.flatnonzero(rounds[i + 1:] > rounds[i])
        if len(later):
            aux[i] = out["glob"][i + 1 + later[0], 10:14]
    out["aux"] = aux
    if True:
        # (opponent model, inputs version 6) each player's next round as its memory will hold it
        # (the newest summary at the first decision of a later round), and its final rank
        opp = np.full((n, NF.MAXP, NF.MEMF), np.nan, np.float16)
        for i in range(n):
            later = np.flatnonzero(rounds[i + 1:] > rounds[i])
            if len(later):
                opp[i] = out["players"][i + 1 + later[0], :, 64:64 + NF.MEMF]
        out["opp"] = opp
        rs = np.asarray(extra.get("ranks_slot", [np.nan] * NF.MAXP), np.float32)
        out["opp_rank"] = np.tile(rs[None], (n, 1))
    for k, v in extra.items():
        if k == "ranks_slot":
            continue
        out[k] = np.full(n, v, np.float32)
    nb = len(board)
    out["b_feat"] = np.zeros((nb, NF.BF), np.float16)
    out["b_act"] = np.zeros(nb, np.int8)
    out["b_label"] = np.full(nb, -1, np.int8)
    out["b_logp"] = np.zeros(nb, np.float32)
    out["b_value"] = np.zeros(nb, np.float32)
    out["b_rew"] = np.zeros(nb, np.float32)            # $ the decision's steps earned over the store's price
    out["b_at"] = np.asarray(at, np.int32)
    out["b_head"] = np.asarray([r.get("head", 0) for r in board], np.int8)     # (0 goods board, 1 land auction)
    width = next((len(c) for c in ctxs if c is not None), 0)
    out["c_ctx"] = np.zeros((len(ctxs), width), np.float16)      # (each auction's trunk context, once)
    for i, c in enumerate(ctxs):
        if c is not None:
            out["c_ctx"][i] = c
    out["b_ctx"] = np.asarray([r.get("ctx_i", -1) for r in board], np.int32)
    for i, r in enumerate(board):
        out["b_feat"][i] = r["obs"]["board"]
        out["b_act"][i] = r["action"]["board"]
        if r["label"]:
            out["b_label"][i] = r["label"]["board"]
        out["b_logp"][i] = r["logp"]
        out["b_value"][i] = r["value"]
        out["b_rew"][i] = r.get("s_end", 0) - r.get("s0", 0)
    for k in ("rank", "margin", "seed", "n", "win"):
        if k in extra:
            out["b_" + k] = np.full(nb, extra[k], np.float32)
    return out


def concat(parts: list) -> dict:
    keys = parts[0].keys()
    if "c_ctx" in keys:                             # (board samples index their game's contexts: offset them)
        width = max(p["c_ctx"].shape[1] for p in parts)
        off = 0
        parts = [dict(p) for p in parts]
        for p in parts:
            c = p["c_ctx"]
            if c.shape[1] < width:
                p["c_ctx"] = np.concatenate([c, np.zeros((len(c), width - c.shape[1]), c.dtype)], 1)
            p["b_ctx"] = np.where(p["b_ctx"] >= 0, p["b_ctx"] + off, -1).astype(np.int32)
            off += len(c)
    return {k: np.concatenate([p[k] for p in parts]) for k in keys}


def outcome(result, seat: int) -> dict:
    scores = result.scores
    best_other = max(s for q, s in enumerate(scores) if q != seat)
    others = [s for q, s in enumerate(scores) if q != seat]
    return {"score": scores[seat], "margin": scores[seat] - best_other, "rank": result.ranks[seat], "n": len(scores),
            "rel": scores[seat] - sum(others) / len(others),
            "win": 1.0 if result.ranks[seat] == 1 else (0.5 if result.ranks[seat] < 2 else 0.0)}


# Mods a training game may have on (the original map and seats: map-changing and
# strategy-replacing / UI mods are left out).
TRAIN_MODS = ("colony_stock", "crystite_market", "factory", "fast_trading", "golden_wampus", "ness",
              "one_wampus_per_turn", "output_cap", "species_abilities", "species_pager", "uncapped_prices",
              "wampus_difficulty")


def draw_mods(seed: int):
    """A random set of mods and settings for game ``seed`` (as tools/fuzz_mods.py draws them)."""
    import random
    from mule_game import modding
    rng = random.Random(seed * 7919 + 13)
    known = {m.id: m for m in modding.discover()}
    chosen = [known[i] for i in TRAIN_MODS if i in known and rng.random() < 0.35]
    if not chosen and known:
        chosen = [known[rng.choice([i for i in TRAIN_MODS if i in known])]]
    settings = {}
    for m in chosen:
        values = {}
        for st in m.settings:
            if st.type == "bool":
                values[st.key] = rng.random() < 0.5
            elif st.type == "int":
                values[st.key] = rng.randrange(st.min, st.max + 1, st.step)
            else:
                values[st.key] = rng.choice(list(st.options))
        settings[m.id] = values
    if "ai_personalities" in settings:                  # (the computers' wampus hunt: never in the training)
        settings["ai_personalities"]["wampus"] = False
    return [m.id for m in chosen], settings


def style_of(r, seat: int, style: str) -> float:
    """How much a seat's game was of a style (0..1): "land" (plots), "crystite" (its M.U.L.E.s),
    "energy" (energy M.U.L.E.s and sales), "market" (goods traded)."""
    if not style:
        return 0.0
    rec = r.record
    mules = rec["mules_by_round"][-1][seat] if rec.get("mules_by_round") else [0, 0, 0, 0]
    tot = max(1, sum(mules))
    if style == "land":
        return min(1.0, len(rec["land_bought"][seat]) / 8 + sum(mules) / 40)
    if style == "crystite":
        return mules[3] / tot
    if style == "energy":
        return mules[1] / tot
    if style == "market":
        vol = sum(t["sold"][seat] + t["bought"][seat] for t in rec["trades"].values())
        return min(1.0, vol / 60)
    return 0.0
