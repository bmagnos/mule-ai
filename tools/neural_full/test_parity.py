"""Check the numpy forward pass equals the torch model's."""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import numpy as np, torch
from tools.neural_full import model as Mo
from mods.ai_personalities.strategies import neural_full as NF
from mods.ai_personalities.strategies import genome as G
from mods.ai_personalities.strategies.strategy import GenomeStrategy
from mule_game.sim.game import play_game

torch.manual_seed(0)
net = Mo.Net(128, 4, 3)
for p in net.parameters():
    p.data += 0.05 * torch.randn_like(p)
path = os.path.join(ROOT, "tools", "neural_full", "_parity.npz")
Mo.export_npz(net, path)
nn_ = NF.NumpyNet(path)
rec = []
genes = G.load(NF.ADAPTIVE_FILE)["genes"]
s = NF.NeuralFullStrategy(nn_, seed=1, recorder=rec, teacher=GenomeStrategy(genes, seed=1), teacher_id="adaptive")
s.follow = True
t0 = time.time()
play_game(900001, "tournament", [s, "original", "original", "original"], engine="c")
print("game", time.time() - t0, "params", sum(p.numel() for p in net.parameters()))
worst = 0
for r in rec[:30]:
    o = r["obs"]
    a, b = nn_.forward(o)
    with torch.no_grad():
        ta, tb = net(torch.tensor(o["plots"])[None], torch.tensor(o["players"])[None], torch.tensor(o["glob"])[None],
                     torch.tensor(o["pmask"])[None], torch.tensor(o["adj"]))
    worst = max(worst, float(np.abs(ta[0].numpy() - a).max()))
    for k in b:
        worst = max(worst, float(np.abs(tb[k][0].numpy() - b[k]).max()))
print("max diff", worst)
t0 = time.time()
for r in rec[:50]:
    nn_.forward(r["obs"])
print("forward ms", (time.time() - t0) / 50 * 1000)
os.remove(path)
