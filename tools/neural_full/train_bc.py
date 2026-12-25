"""Behaviour cloning: train the network to choose what the teachers chose
(collect.py's shards), with the value head learning the game's final result
and an auxiliary head next round's store prices.

    python tools/neural_full/train_bc.py --data bc0 [--data dag1 ...] --out bc1 [--init ckpt.pt] [--epochs 6]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C                                   # noqa: E402

import numpy as np                                                          # noqa: E402
import torch                                                                # noqa: E402
import torch.nn.functional as F                                             # noqa: E402

from tools.neural_full import model as Mo                                   # noqa: E402
from mods.ai_personalities.strategies import neural_full as NF             # noqa: E402

NEG = -1e9


def load_data(prefixes, data_dir) -> dict:
    parts = []
    for pre in prefixes:
        for f in sorted(glob.glob(os.path.join(data_dir, pre + "_*.npz"))):
            with np.load(f) as d:
                part = {k: d[k] for k in d.files}
                if part["plots"].shape[2] < NF.FP:               # (older shards: fewer plot inputs)
                    pl = part["plots"]
                    part["plots"] = np.concatenate([pl, np.zeros(pl.shape[:2] + (NF.FP - pl.shape[2],), pl.dtype)], 2)
                if part["players"].shape[2] < NF.FPL:            # (older shards: no players' memory)
                    y = part["players"]
                    part["players"] = np.concatenate([y, np.zeros(y.shape[:2] + (NF.FPL - y.shape[2],), y.dtype)], 2)
                if part["glob"].shape[1] < NF.FG:                # (older shards: fewer colony inputs)
                    g = part["glob"]
                    part["glob"] = np.concatenate([g, np.zeros((len(g), NF.FG - g.shape[1]), g.dtype)], 1)
                if "b_act" in part and "b_head" not in part:   # (before the land head: all goods board)
                    part["b_head"] = np.zeros(len(part["b_act"]), np.int8)
                parts.append(part)
    common = set.intersection(*(set(p) for p in parts))
    d = C.concat([{k: p[k] for k in common} for p in parts])
    fix_features(d)
    return d


def fix_features(d) -> None:
    """Data recorded before the feature fixes of neural_full.py: the same clips."""
    pl = d["players"]
    pl[..., 38:42] = np.clip(pl[..., 38:42], 0, 4)
    pl[..., 59] = np.arcsinh(pl[..., 2].astype(np.float32) * 2)
    np.clip(pl, -12, 12, out=pl)
    g = d["glob"]
    for b in range(4):
        base = 52 + b * 16 + 12
        g[:, base:base + 4] = np.clip(g[:, base:base + 4], 0, 4)
    np.clip(g, -12, 12, out=g)


def adjacency() -> torch.Tensor:
    from mule_game.sim.game import new_colony
    from mule_game.world.model import Difficulty
    colony = new_colony(1, Difficulty.TOURNAMENT)
    m = np.zeros((NF.NPLOT, NF.NPLOT), np.float32)
    for pl in colony.all_plots():
        for n in colony.neighbours(pl):
            m[pl.index, n.index] = 1
    return torch.tensor(m)


def to_dev(b, dev):
    """The batch's tensors on the learner's device (a no-op on the CPU)."""
    if dev is None or dev.type == "cpu":
        return b
    return {k: v.to(dev, non_blocking=True) for k, v in b.items()}


def batch_tensors(d, idx):
    b = {k: torch.from_numpy(np.ascontiguousarray(d[k][idx])) for k in
         ("kind", "plots", "players", "glob", "pmask", "mptr", "munits", "mstore", "aux")}
    for k in ("plots", "players", "glob", "pmask"):
        b[k] = b[k].float()
    for f in C.FIELDS:
        b["l_" + f] = torch.from_numpy(d["l_" + f][idx].astype(np.int64))
        b["a_" + f] = torch.from_numpy(d["a_" + f][idx].astype(np.int64))
    for k in ("rank", "margin", "logp", "value", "ret", "adv", "bc_logp", "opp", "opp_rank"):
        if k in d:
            b[k] = torch.from_numpy(d[k][idx].astype(np.float32))
    return b


MIRROR = np.array([(i // 9) * 9 + 8 - i % 9 for i in range(NF.NPLOT)])     # left <-> right (town, river: the middle)


def mirror_batch(b, which: torch.Tensor) -> None:
    """The map mirrored left <-> right for the samples ``which``: the plots
    reordered, their column flipped, the pointers' masks and choices moved."""
    if not which.any():
        return
    perm = torch.from_numpy(MIRROR)
    idx = which.nonzero().squeeze(1)
    pl = b["plots"][idx][:, perm]
    pl[:, :, 6] = 1 - pl[:, :, 6]
    b["plots"][idx] = pl
    m = b["mptr"][idx].clone()
    P = NF.NPLOT
    kind = b["kind"][idx]
    dev = kind == 1
    m2 = m.clone()
    m2[:, :P] = m[:, :P][:, perm]
    m2[dev, :P * 4] = m[dev, :P * 4].view(-1, P, 4)[:, perm].reshape(-1, P * 4)
    b["mptr"][idx] = m2
    for pre in ("l_", "a_"):
        v = b[pre + "ptr"][idx].clone()
        out = v.clone()
        g = (kind != 1) & (v >= 0) & (v < P)
        out[g] = perm[v[g]]
        d = dev & (v >= 0) & (v < P * 4)
        out[d] = perm[v[d] // 4] * 4 + v[d] % 4
        b[pre + "ptr"][idx] = out


def return_of(rank, margin, cfg) -> np.ndarray:
    return cfg["rl"]["reward_rank"] * (2.5 - rank) / 1.5 + cfg["rl"]["reward_margin"] * margin / 10000.0


def head_logits(plot_logits, heads, b):
    """The logits each kind's pointer chooses among (masked), [B, PTR]."""
    B, P, _ = plot_logits.shape
    out = plot_logits.new_full((B, C.PTR), NEG)
    kind = b["kind"]
    g = kind == 0
    out[g, :P] = plot_logits[g, :, 0]
    d = kind == 1
    out[d, :P * 4] = plot_logits[d, :, 1:5].reshape(-1, P * 4)
    out[d, P * 4] = heads["pass_dev"][d, 0]
    a = kind == 2
    out[a, :P] = plot_logits[a, :, 5]
    out[a, P] = heads["pass_assay"][a, 0]
    mask = b["mptr"].bool()
    return out.masked_fill(~mask, NEG)


def log_probs(plot_logits, heads, b, which="a_"):
    """Log-probability of the actions ``which`` ("a_": taken, "l_": labels) per
    sample (factored for goods) and the entropy."""
    kind = b["kind"]
    B = kind.shape[0]
    lp = plot_logits.new_zeros(B)
    ent = plot_logits.new_zeros(B)

    def add(sel, logits, target):
        nonlocal lp, ent
        if sel.any():
            ls = F.log_softmax(logits[sel], -1)
            t = target[sel].clamp(min=0)
            ok = (target[sel] >= 0).float()
            lp = lp.index_add(0, sel.nonzero().squeeze(1), ls.gather(1, t[:, None]).squeeze(1) * ok)
            p = ls.exp()
            e = -(p * ls.clamp(min=-30)).sum(-1) * ok
            ent = ent.index_add(0, sel.nonzero().squeeze(1), e)

    ptr = head_logits(plot_logits, heads, b)
    add(kind <= 2, ptr, b[which + "ptr"])
    add(kind == 3, heads["land"], b[which + "land"])
    g = kind == 4
    add(g, heads["role"], b[which + "role"])
    add(g, heads["units"].masked_fill(~b["munits"].bool(), NEG), b[which + "units"])
    add(g, heads["store"].masked_fill(~b["mstore"].bool(), NEG), b[which + "store"])
    add(g, heads["res"], b[which + "res"])
    add(g, heads["mode"], b[which + "mode"])
    return lp, ent


def board_batch(d, idx, dev=None):
    """(Inputs version 7) a batch of in-auction decisions (the ``b_`` arrays)."""
    if "c_ctx" in d and d["c_ctx"].shape[1]:         # (each sample's auction context; -1: none -> zeros)
        ci = d["b_ctx"][idx]
        ctx = d["c_ctx"][np.maximum(ci, 0)].astype(np.float32)
        ctx[ci < 0] = 0
    else:
        ctx = None
    b = {"head": torch.from_numpy(d["b_head"][idx].astype(np.int64)) if "b_head" in d else None,
         "feat": torch.from_numpy(d["b_feat"][idx].astype(np.float32)),
         "label": torch.from_numpy(d["b_label"][idx].astype(np.int64)),
         "act": torch.from_numpy(d["b_act"][idx].astype(np.int64))}
    for k in ("logp", "value", "adv", "ret", "bc_logp"):
        if "b_" + k in d:
            b[k] = torch.from_numpy(d["b_" + k][idx].astype(np.float32))
    if ctx is not None:
        b["ctx"] = torch.from_numpy(ctx)
    if b["head"] is None:
        del b["head"]
    return to_dev(b, dev)


def board_log_probs(net, b, which="act"):
    """Log-probability of the board choices ``which`` (act / label), entropy, value."""
    logits, value = net.board_forward(b["feat"], b.get("ctx"))
    K = len(NF.LAND_CHOICES)                            # (one logit row for both heads: goods' 5th masked)
    logits = torch.cat([logits, logits.new_full((len(logits), K - logits.shape[1]), NEG)], 1)
    if "head" in b and getattr(net, "land", False) and bool((b["head"] == 1).any()):
        ll, lv = net.land_forward(b["feat"], b.get("ctx"))
        land = (b["head"] == 1)
        logits = torch.where(land[:, None], ll, logits)
        value = torch.where(land, lv, value)
    if "head" in b and getattr(net, "decl", False) and bool((b["head"] == 2).any()):
        dl, dv = net.decl_forward(b["feat"], b.get("ctx"))
        dl = torch.cat([dl, dl.new_full((len(dl), K - dl.shape[1]), NEG)], 1)
        dec = (b["head"] == 2)
        logits = torch.where(dec[:, None], dl, logits)
        value = torch.where(dec, dv, value)
    ls = F.log_softmax(logits, -1)
    t = b[which].clamp(min=0)
    lp = ls.gather(1, t[:, None]).squeeze(1)
    ent = -(ls.exp() * ls.clamp(min=-30)).sum(-1)
    return lp, ent, value, logits


def board_bc_loss(net, b, cfg):
    lp, _, value, logits = board_log_probs(net, b, "label")
    ok = (b["label"] >= 0).float()
    loss = -(lp * ok).sum() / ok.sum().clamp(min=1)
    st = {"board_acc": float(((logits.argmax(-1) == b["label"]).float() * ok).sum() / ok.sum().clamp(min=1))}
    if "ret" in b:
        vl = F.mse_loss(value, b["ret"])
        st["board_value_mse"] = vl.item()
        loss = loss + cfg["bc"]["value_weight"] * vl
    return loss, st


def opp_loss(pred, b):
    """The opponent model's loss (rivals only: slots 1..): each one's next round
    (MSE over the NF.MEMF summary) and final rank; with accuracies that show
    whether it reads them - a plot taken next round, the side it trades each good on."""
    tgt, rank = b["opp"], b["opp_rank"]
    seat = torch.zeros_like(b["pmask"])
    seat[:, 1:] = 1
    ok = (b["pmask"] * seat) > 0
    m = ok[:, :, None] & ~torch.isnan(tgt)
    t = torch.nan_to_num(tgt)
    p = pred[:, :, :NF.MEMF]
    mse = ((p - t) ** 2 * m).sum() / m.sum().clamp(min=1)
    mr = ok & ~torch.isnan(rank)
    rl = ((pred[:, :, NF.MEMF] - torch.nan_to_num(rank)) ** 2 * mr).sum() / mr.sum().clamp(min=1)
    st = {"opp_mse": mse.item(), "opp_rank_mae": float(((pred[:, :, NF.MEMF] - torch.nan_to_num(rank)).abs() * mr).sum()
                                                       / mr.sum().clamp(min=1))}
    with torch.no_grad():
        mp = m[:, :, 0]
        if mp.any():
            st["opp_acc_plot"] = float(((p[:, :, 0] > 1 / 6) == (t[:, :, 0] > 1 / 6))[mp].float().mean())
            st["opp_base_plot"] = float((t[:, :, 0] <= 1 / 6)[mp].float().mean())      # (always "no plot")
        ms = m[:, :, 12:16] & (t[:, :, 12:16].abs() > 0.05)
        if ms.any():
            st["opp_acc_side"] = float(((p[:, :, 12:16] > 0) == (t[:, :, 12:16] > 0))[ms].float().mean())
    return mse + rl, st


def bc_loss(net, b, adj, cfg, smooth=0.0):
    pl, hd = net(b["plots"], b["players"], b["glob"], b["pmask"], adj)
    kind = b["kind"]
    losses, stats = {}, {}

    def ce(name, sel, logits, target):
        sel = sel & (target >= 0)
        if not sel.any():
            return
        lg = logits[sel]
        t = target[sel]
        ls = F.log_softmax(lg, -1)
        nll = -ls.gather(1, t[:, None]).squeeze(1)
        if smooth:
            valid = (lg > NEG / 2).float()
            uni = -(ls.clamp(min=-50) * valid).sum(-1) / valid.sum(-1).clamp(min=1)
            nll = (1 - smooth) * nll + smooth * uni
        losses[name] = nll.mean()
        stats[name + "_acc"] = (lg.argmax(-1) == t).float().mean().item()
        stats[name + "_n"] = int(sel.sum())

    ptr = head_logits(pl, hd, b)
    for k, name in ((0, "grant"), (1, "develop"), (2, "assay")):
        ce(name, kind == k, ptr, b["l_ptr"])
    ce("land", kind == 3, hd["land"], b["l_land"])
    g = kind == 4
    ce("role", g, hd["role"], b["l_role"])
    # (the masks of the label's own choices: a DAgger state's recorded masks follow the net's role)
    ar = torch.arange(NF.UNIT_BINS, device=kind.device)[None]
    have = (b["glob"][:, 132] * 20).round().clamp(0, NF.UNIT_BINS - 1)
    lu = (b["l_role"][:, None] != 1) | (ar <= have[:, None])
    lu = lu | (ar == b["l_units"].clamp(min=0)[:, None])         # (never mask the label itself)
    lsm = ar <= b["l_units"].clamp(min=0)[:, None]
    ce("units", g, hd["units"].masked_fill(~lu, NEG), b["l_units"])
    ce("store", g, hd["store"].masked_fill(~lsm, NEG), b["l_store"])
    ce("res", g, hd["res"], b["l_res"])
    ce("mode", g, hd["mode"], b["l_mode"])
    if (kind == 3).any():
        sel = (kind == 3) & (b["l_land"] >= 0)
        if sel.any():
            stats["land_mae$"] = float((hd["land"][sel].argmax(-1) - b["l_land"][sel]).abs().float().mean() * NF.LAND_STEP)
    if "opp" in hd and "opp" in b:
        ol, ost = opp_loss(hd["opp"], b)
        losses["opp"] = 0.5 * ol
        stats.update(ost)
    total = sum(losses.values())
    if "ret" in b:
        v = hd["value"][:, 0]
        vl = F.mse_loss(v, b["ret"])
        stats["value_mse"] = vl.item()
        total = total + cfg["bc"]["value_weight"] * vl
    aux = b["aux"]
    ok = ~torch.isnan(aux)
    if ok.any():
        al = F.mse_loss(hd["aux"][ok], aux[ok]) * 25
        stats["aux_mse"] = al.item()
        total = total + cfg["bc"]["aux_weight"] * al
    return total, losses, stats


def evaluate(net, d, idx, adj, cfg, bs=512, dev=None):
    net.eval()
    agg, n = {}, {}
    with torch.no_grad():
        for s in range(0, len(idx), bs):
            b = to_dev(batch_tensors(d, idx[s:s + bs]), dev)
            _, _, st = bc_loss(net, b, adj, cfg)
            for k, v in st.items():
                if k.endswith("_n"):
                    continue
                w = st.get(k.replace("_acc", "_n"), 1) if k.endswith("_acc") else len(b["kind"])
                agg[k] = agg.get(k, 0) + v * w
                n[k] = n.get(k, 0) + w
    net.train()
    return {k: round(agg[k] / n[k], 4) for k in agg}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", action="append", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--init", default=None)
    ap.add_argument("--epochs", type=int, default=None)
    ap.add_argument("--kinds", default=None, help="train only on these decision kinds (grant,develop,assay,land,goods)")
    ap.add_argument("--mirror", action="store_true", help="augment: the map mirrored left <-> right")
    ap.add_argument("--max-samples", type=int, default=0, help="keep the newest N samples (0: all)")
    ap.add_argument("--board-only", action="store_true",
                    help="(inputs version 7) train only the in-auction decision's head; the rest stays as it is")
    ap.add_argument("--set", action="append", default=[])
    a = ap.parse_args(argv)
    cfg = C.load_config(a.set)
    from mule_game.sim.priority import set_priority
    set_priority(cfg["run"]["priority"])
    torch.set_num_threads(cfg["run"]["torch_threads"])
    torch.manual_seed(0)
    dev = Mo.device(cfg)
    print("device", dev, flush=True)
    d = load_data(a.data, C.path(cfg, "data_dir"))
    d["ret"] = return_of(d["rank"], d["margin"], cfg).astype(np.float32)
    N = len(d["kind"])
    NB = len(d["b_act"]) if "b_act" in d else 0
    if NB:
        d["b_ret"] = return_of(d["b_rank"], d["b_margin"], cfg).astype(np.float32)
        bval = (d["b_seed"].astype(np.int64) % 20) == 0
        btr_idx, bva_idx = np.flatnonzero(~bval), np.flatnonzero(bval)
        print(f"{NB} in-auction decisions; labels {np.bincount(d['b_label'][d['b_label'] >= 0], minlength=4)}", flush=True)
    print(f"{N} samples; kinds {np.bincount(d['kind'], minlength=5)}", flush=True)
    seeds = d["seed"].astype(np.int64)
    val = (seeds % 20) == 0
    tr_idx, va_idx = np.flatnonzero(~val), np.flatnonzero(val)
    if a.kinds:                                     # (only these decisions: e.g. goods)
        keep = np.isin(d["kind"], [NF.KINDS.index(k) for k in a.kinds.split(",")])
        tr_idx, va_idx = tr_idx[keep[tr_idx]], va_idx[keep[va_idx]]
        print(f"kinds {a.kinds}: {len(tr_idx)} train, {len(va_idx)} val", flush=True)
    if a.max_samples and len(tr_idx) > a.max_samples:
        tr_idx = tr_idx[-a.max_samples:]
    adj = adjacency().to(dev)
    net = Mo.load(a.init) if a.init else Mo.Net(cfg["model"]["d"], cfg["model"]["heads"], cfg["model"]["layers"],
                                                 cfg["model"]["mlp"], cfg["model"].get("fv", 1))
    net = Mo.widen(net, int(cfg["model"].get("fv", 1)))
    print("params", sum(p.numel() for p in net.parameters()), "fv", net.fv, flush=True)
    net = net.to(dev)
    params = ([p for k, p in net.named_parameters() if k.startswith(("board_", "land_", "decl_"))] if a.board_only
              else list(net.parameters()))
    opt = torch.optim.AdamW(params, lr=cfg["bc"]["lr"], weight_decay=cfg["bc"]["weight_decay"])
    epochs = a.epochs or cfg["bc"]["epochs"]
    bs = cfg["bc"]["batch"]
    steps = epochs * (len(tr_idx) // bs)
    if a.board_only:                                # (steps over the in-auction decisions instead)
        bs = int(cfg["bc"].get("board_batch", 1024))
        steps = epochs * max(1, len(btr_idx) // bs)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=cfg["bc"]["lr"], total_steps=max(1, steps), pct_start=0.05)
    ck_dir = C.path(cfg, "ckpt_dir")
    rng = np.random.default_rng(0)
    t0 = time.time()
    hist = []
    for ep in range(epochs):
        perm = rng.permutation(tr_idx)
        run = {}
        if a.board_only:
            bperm = rng.permutation(btr_idx)
            for i in range(len(bperm) // bs):
                bb = board_batch(d, bperm[i * bs:(i + 1) * bs], dev)
                loss, bst = board_bc_loss(net, bb, cfg)
                opt.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(params, 1.0)
                opt.step()
                sched.step()
                run["board"] = loss.item() if "board" not in run else run["board"] * 0.98 + loss.item() * 0.02
                run["board_acc"] = bst["board_acc"] if "board_acc" not in run else run["board_acc"] * 0.98 + bst["board_acc"] * 0.02
                if i % 500 == 0:
                    print(f"ep {ep} it {i} " + " ".join(f"{k} {v:.4f}" for k, v in run.items())
                          + f" {time.time() - t0:.0f}s", flush=True)
            perm = perm[:0]
        for i in range(len(perm) // bs):
            b = batch_tensors(d, perm[i * bs:(i + 1) * bs])
            if a.mirror:
                mirror_batch(b, torch.rand(len(b["kind"])) < 0.5)
            b = to_dev(b, dev)
            loss, losses, st = bc_loss(net, b, adj, cfg, cfg["bc"]["label_smoothing"])
            if NB and getattr(net, "board", False):     # (and a batch of in-auction decisions)
                bb = board_batch(d, rng.choice(btr_idx, int(cfg["bc"].get("board_batch", 1024))), dev)
                bl, bst = board_bc_loss(net, bb, cfg)
                loss = loss + float(cfg["bc"].get("board_weight", 1.0)) * bl
                losses["board"] = bl
                st.update(bst)
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
            opt.step()
            sched.step()
            # (running means: the first of each is the value itself, not an average with 0)
            for k, v in [("loss", loss.item())] + [(k, v.item()) for k, v in losses.items()]:
                run[k] = v if k not in run else run[k] * 0.98 + v * 0.02
            for k, v in st.items():
                if k.endswith("_acc"):
                    run[k] = v if k not in run else run[k] * 0.98 + v * 0.02
            if i % 200 == 0:
                print(f"ep {ep} it {i} " + " ".join(f"{k} {v:.3f}" for k, v in run.items())
                      + f" {time.time() - t0:.0f}s", flush=True)
        ev = evaluate(net, d, va_idx, adj, cfg, dev=dev) if not a.board_only else {}
        if NB and getattr(net, "board", False) and len(bva_idx):
            net.eval()
            with torch.no_grad():
                acc, mse, cnt = 0.0, 0.0, 0
                for s in range(0, len(bva_idx), 8192):
                    bb = board_batch(d, bva_idx[s:s + 8192], dev)
                    _, bst = board_bc_loss(net, bb, cfg)
                    k = len(bb["label"])
                    acc += bst["board_acc"] * k
                    mse += bst.get("board_value_mse", 0) * k
                    cnt += k
            net.train()
            ev["board_acc"] = round(acc / max(1, cnt), 4)
            ev["board_value_mse"] = round(mse / max(1, cnt), 4)
        hist.append({"epoch": ep, **ev})
        print("VAL", json.dumps(hist[-1]), flush=True)
        Mo.save(net, os.path.join(ck_dir, a.out + ".pt"), {"val": ev})
        Mo.export_npz(net, os.path.join(ck_dir, a.out + ".npz"))
    with open(os.path.join(ck_dir, a.out + ".json"), "w") as f:
        json.dump({"data": a.data, "samples": N, "history": hist}, f, indent=1)


if __name__ == "__main__":
    main()
