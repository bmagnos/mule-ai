"""Train the goods-board head on auction rollout labels (auction_rollouts.py):
the head's logit for each choice, less follow's, learns that choice's dollar
advantage over follow / ``scale`` (so a gate of g logits = deviate only when
the predicted advantage is over g * scale dollars). The trunk is untouched.

    python tools/neural_full/train_ao.py --init ckpt/X.npz --data runs/ao_*.npz --out ckpt/Y
"""
from __future__ import annotations

import argparse
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import numpy as np
import torch
import torch.nn.functional as F

from tools.neural_full import model as M


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", required=True)
    ap.add_argument("--data", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--scale", type=float, default=20.0)
    ap.add_argument("--clip", type=float, default=10.0)
    ap.add_argument("--steps", type=int, default=6000)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--batch", type=int, default=512)
    ap.add_argument("--wd", type=float, default=1e-4)
    ap.add_argument("--holdout", type=float, default=0.1)
    ap.add_argument("--fresh", action="store_true", help="re-initialise the head first")
    args = ap.parse_args()
    files = sorted({f for p in args.data for f in glob.glob(p)})
    X, C, V = [], [], []
    for f in files:
        d = np.load(f)
        if "x" not in d.files:
            continue
        X.append(d["x"].astype(np.float32)); V.append(d["v"].astype(np.float32))
        C.append(d["ctx"].astype(np.float32) if d["ctx"].ndim == 2 and d["ctx"].shape[0] == len(d["x"]) else None)
    use_ctx = all(c is not None for c in C)
    X = np.concatenate(X); V = np.concatenate(V)
    C = np.concatenate(C) if use_ctx else None
    ok = ~np.isnan(V).any(1)
    X, V = X[ok], V[ok]
    C = C[ok] if use_ctx else None
    A = np.clip((V[:, 1:] - V[:, :1]) / args.scale, -args.clip, args.clip)
    n = len(X)
    rng = np.random.default_rng(0)
    idx = rng.permutation(n)
    nh = int(n * args.holdout)
    te, tr = idx[:nh], idx[nh:]
    print(f"{len(files)} files, {n} decisions ({nh} held out), context {'on' if use_ctx else 'off'}")
    net = M.load(args.init)
    if args.fresh:
        net._add_board(follow_bias=0.0)
    for p in net.parameters():
        p.requires_grad_(False)
    params = [p for k, p in net.named_parameters() if k.startswith("board_")]
    for p in params:
        p.requires_grad_(True)
    opt = torch.optim.AdamW(params, lr=args.lr, weight_decay=args.wd)
    tX, tA = torch.from_numpy(X), torch.from_numpy(A)
    tC = torch.from_numpy(C) if use_ctx else None

    def pred(ii):
        lg, _ = net.board_forward(tX[ii], tC[ii] if use_ctx else None)
        return lg[:, 1:] - lg[:, :1]

    def held(gates=(0.0, 0.25, 0.5, 1.0)):
        with torch.no_grad():
            d = pred(te).numpy()
        adv = V[te, 1:] - V[te, :1]
        best = np.maximum(adv.max(1), 0)
        out = []
        for g in gates:
            pick = np.where(d.max(1) > g, d.argmax(1), -1)
            gain = np.where(pick >= 0, adv[np.arange(len(te)), np.maximum(pick, 0)], 0.0)
            out.append(f"gate {g}: ${gain.mean():+.2f} ({np.mean(pick >= 0):.2f} deviate)")
        return f"oracle ${best.mean():.2f}; " + ", ".join(out)
    print("before:", held())
    for step in range(args.steps):
        ii = torch.from_numpy(rng.choice(tr, size=min(args.batch, len(tr))))
        loss = F.smooth_l1_loss(pred(ii), tA[ii])
        opt.zero_grad(); loss.backward(); opt.step()
        if (step + 1) % 1000 == 0:
            print(f"step {step + 1} loss {loss.item():.4f}; held out: {held()}", flush=True)
    M.save(net, args.out + ".pt", {"ao_scale": args.scale})
    M.export_npz(net, args.out + ".npz")
    print("wrote", args.out + ".npz")


if __name__ == "__main__":
    main()
