"""Check: the recorded (numpy) log-probabilities of the actions equal torch's."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from tools.neural_full import common as C, rl as R, train_bc as T, model as Mo
import numpy as np, torch
C.CFG = C.load_config()
net = Mo.load("tools/neural_full/ckpt/small2.pt")
packed, info = R.play_rl((123, ["p:adaptive", "original", "cunning"], 1, "tools/neural_full/ckpt/small2.npz", 1.0))
b = T.batch_tensors(packed, np.arange(len(packed["kind"])))
with torch.no_grad():
    pl, hd = net(b["plots"], b["players"], b["glob"], b["pmask"], T.adjacency())
    lp, _ = T.log_probs(pl, hd, b, "a_")
d = (lp - b["logp"]).abs().numpy()
for k in range(5):
    sel = packed["kind"] == k
    print(k, sel.sum(), d[sel].max() if sel.any() else None)
