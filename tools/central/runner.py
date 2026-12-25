"""Entrants for the central controller's tools: four seats of one kind.

    colony            the Colony Builder (colony.npz, temperature 0)
    v8                the Neural Champion (p:neural)
    central[:k=v,..]  the Colony Director (strategies/central.py), options as key=value
    <path>.npz        four copies of that net (temperature 0)
    anything else     a play_game spec, four times
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

PERS = os.path.join(ROOT, "mods", "ai_personalities", "personalities")
_NETS: dict = {}


def net(path):
    from mods.ai_personalities.strategies import neural_full as NF
    if not os.path.isabs(path):
        path = os.path.join(ROOT, path)
    n = _NETS.get(path)
    if n is None or getattr(n, "_mtime", None) != os.path.getmtime(path):
        n = _NETS[path] = NF.NumpyNet(path)
        n._mtime = os.path.getmtime(path)
    return n


def parse_opts(text: str) -> dict:
    out = {}
    for kv in filter(None, (text or "").split(",")):
        k, _, v = kv.partition("=")
        try:
            out[k] = int(v)
        except ValueError:
            try:
                out[k] = float(v)
            except ValueError:
                out[k] = v
    return out


def entrants(spec: str, seed: int, seats=(0, 1, 2, 3), other: str = "colony") -> list:
    """Four entrants: ``spec`` on ``seats``, ``other`` on the rest."""
    return [_one(spec if q in seats else other, seed, q) for q in range(4)]


def _one(spec: str, seed: int, q: int):
    from mods.ai_personalities.strategies import neural_full as NF
    if spec == "colony":
        spec = os.path.join(PERS, "colony.npz")
    if spec == "v8":
        return "p:neural"
    if spec.startswith("central"):
        from mods.ai_personalities.strategies import central as CE
        opts = parse_opts(spec.partition(":")[2])
        return CE.CentralStrategy(net(opts.pop("net", os.path.join(PERS, "colony.npz"))), seed=seed * 4 + q,
                                  options=opts)
    if spec.endswith(".npz"):
        return NF.NeuralFullStrategy(net(spec), seed=seed * 4 + q, temperature=0.0, teacher_id="adaptive")
    return spec
