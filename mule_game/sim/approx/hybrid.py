"""Hybrid simulation for the training tools: most games approximate (fast),
every so often a "rebase" on exact games (see docs/AI_LEAGUE.md, "Hybrid
simulation").

The tools take ``--sim exact|approx|hybrid`` (``add_arguments``):

* ``exact`` (default) - every game exact (the fast path, the same game as
  the core plays);
* ``approx`` - every game with the approximate auctions;
* ``hybrid`` - training/evaluation games approximate, and at the rebase
  points (``Rebase``) the candidates that matter are played exact and the
  exact results decide.

``set_mode(sim)`` also puts the game mode in the environment (``MULE_SIM``),
which ``sim.play_game`` follows when no mode is given - also in worker
processes started afterwards (they inherit the environment) - so a tool that
plays through ``play_game`` needs no other change. A game played
approximately has ``record["sim"] == "approx"``; ``is_exact(record)``.
Headline numbers (reports, exported personalities, tuned constants) must
come from exact games.
"""
from __future__ import annotations

import os

SIMS = ("exact", "approx", "hybrid")
ENV = "MULE_SIM"


def game_mode(sim: str) -> str:
    """The play_game mode of one game in this sim setting (hybrid's ordinary
    games are approximate; the rebase asks for "fast" itself)."""
    return {"exact": "fast", "fast": "fast", "approx": "approx", "hybrid": "approx", "slow": "slow"}[sim]


def set_mode(sim: str) -> str:
    """The default mode of play_game in this process and the workers it starts later."""
    mode = game_mode(sim)
    os.environ[ENV] = mode
    return mode


def env_mode() -> str | None:
    m = os.environ.get(ENV)
    return m if m in ("fast", "approx", "slow") else None


def is_exact(record: dict) -> bool:
    return record.get("sim", "exact") != "approx"


def add_arguments(ap, rebase_every: int = 5, rebase_top: int = 6) -> None:
    g = ap.add_argument_group("hybrid simulation (docs/AI_LEAGUE.md)")
    g.add_argument("--sim", choices=SIMS, default="exact",
                   help="exact games (default), approximate auctions (fast, not the exact game), or hybrid: "
                        "approximate games with exact rebases")
    g.add_argument("--rebase-every", type=int, default=rebase_every,
                   help="hybrid: rebase on exact games every this many generations / rounds / tables")
    g.add_argument("--rebase-top", type=int, default=rebase_top,
                   help="hybrid: how many of the best candidates a rebase plays exact")


class Rebase:
    """When a hybrid run rebases, and a log of how far approximate and exact
    results were apart at each rebase (the drift: when it grows, refit the
    model - tools/check_approx.py fit - and check it, check_approx.py games)."""

    def __init__(self, sim: str, every: int = 5, top: int = 6):
        self.sim = sim
        self.every = max(1, every)
        self.top = top
        self.log: list[dict] = []

    @property
    def hybrid(self) -> bool:
        return self.sim == "hybrid"

    def due(self, step: int) -> bool:
        return self.hybrid and step > 0 and step % self.every == 0

    def note(self, pairs: list[tuple[float, float]], label: str = "") -> dict:
        """``pairs``: (approximate value, exact value) of the rebased candidates."""
        n = len(pairs)
        if not n:
            return {}
        mean_a = sum(a for a, _ in pairs) / n
        mean_e = sum(e for _, e in pairs) / n
        gap = sum(abs(a - e) for a, e in pairs) / n
        rho = _spearman([a for a, _ in pairs], [e for _, e in pairs]) if n > 2 else None
        row = {"label": label, "n": n, "approx": round(mean_a, 3), "exact": round(mean_e, 3),
               "mean_abs_gap": round(gap, 3), "rank_corr": None if rho is None else round(rho, 2)}
        self.log.append(row)
        return row


def _spearman(a, b):
    def rk(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = float(pos)
        return r
    ra, rb = rk(a), rk(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return num / den if den else 1.0
