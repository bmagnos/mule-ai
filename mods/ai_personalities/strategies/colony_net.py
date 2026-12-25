"""The Colony Builder (personality ``colony``): the Neural Champion's network
trained for the colony's total (tools/neural_full/rl_coop.py), plus a small
network of its own for the wampus hunt.

The hunt is asked only when the game's switch lets computers hunt (the
Opponents mod's WAMPUS HUNT, off by default; ``play_game(computers_hunt_wampus=True)``
in the simulations): world/wampus.py asks ``hunt_wampus`` on every wampus
step once the turn's errands are done. The hunt head sees what a player on
the map sees - the round, the time left, the reward, where the wampus shows
now or was last seen this turn, where it waits and how far each is - and
chooses: stop (go to the pub), chase (the mountain it shows on or was last
seen on) or hold (stay at the mountain it waits at).
"""
from __future__ import annotations

import numpy as np

from .neural_full import NeuralFullStrategy, pick

HUNT_IN = 16
HUNT_CHOICES = ("stop", "chase", "hold")
HUNT_HIDDEN = 64
PUB_BONUS = (50, 100, 150, 200)


def walk_frames(colony, frm, to) -> int:
    """world/wampus.py Hunt._walk_frames: from a mountain (or the town) to ``to``."""
    from mule_game.world import wampus as W
    shape = colony.shape
    col, row = (frm.column, frm.row) if frm is not None else (shape.town_column, shape.town_row)
    return W.WALK_FRAMES_COLUMN * abs(to.column - col) + W.WALK_FRAMES_ROW * abs(to.row - row) + W.MOUNTAIN_CLIMB_FRAMES


def nearest_mountain(colony, view):
    return min(view.mountains, key=lambda m: (walk_frames(colony, view.at, m), m.index))


def hunt_inputs(colony, player, view) -> np.ndarray:
    x = np.zeros(HUNT_IN, np.float32)
    x[0] = colony.round / 12
    x[1] = min(view.time_left, 200) / 100
    x[2] = view.reward / 400
    x[3] = min(view.catches, 3) / 3
    x[4] = view.seen is not None
    x[5] = view.last_seen is not None
    x[6] = view.at is not None
    x[7] = min(view.walking, 400) / 200
    if view.seen is not None:
        x[8] = walk_frames(colony, view.at, view.seen) / 400 if view.seen is not view.at else 0.0
        x[10] = view.seen is view.at
    if view.last_seen is not None:
        x[9] = walk_frames(colony, view.at, view.last_seen) / 400 if view.last_seen is not view.at else 0.0
        x[11] = view.last_seen is view.at
    x[12] = min(player.money, 8000) / 4000
    x[13] = len(view.mountains) / 10
    x[14] = 1.0
    x[15] = PUB_BONUS[min(colony.round // 4, 3)] / 200
    return x


def hunt_teacher(view) -> int:
    """The hand rule the head starts from: chase until one catch, while 20 units of time are left."""
    return 1 if view.catches == 0 and view.time_left >= 20 else 0


class HuntNet:
    """The hunt head in numpy: two ReLU layers, then the choices' logits and a value."""

    def __init__(self, path: str):
        data = np.load(path, allow_pickle=False)
        self.w = [(data[f"{k}.weight"].astype(np.float32).T.copy(), data[f"{k}.bias"].astype(np.float32))
                  for k in ("fc1", "fc2", "out")]

    def forward(self, x: np.ndarray):
        h = x
        for i, (w, b) in enumerate(self.w):
            h = h @ w + b
            if i < 2:
                h = np.maximum(h, 0.0)
        return h[:len(HUNT_CHOICES)], float(h[len(HUNT_CHOICES)])


class ColonyStrategy(NeuralFullStrategy):
    """NeuralFullStrategy + the hunt head (only asked with the game's switch on)."""
    hunts_wampus = True
    hunt_net: HuntNet | None = None
    hunt_temperature = 0.0
    hunt_follow = False                 # (training) play the hand rule
    hunt_recorder: list | None = None

    def hunt_wampus(self, colony, player, view):
        if not view.mountains:
            return None
        x = hunt_inputs(colony, player, view)
        label = hunt_teacher(view)
        if self.hunt_net is not None:
            logits, value = self.hunt_net.forward(x)
        else:
            logits, value = np.eye(len(HUNT_CHOICES), dtype=np.float32)[label] * 5.0, 0.0
        choice, logp = pick(logits, None, self.nrng, self.hunt_temperature)
        if self.hunt_follow:
            choice = label
        if self.hunt_recorder is not None:
            self.hunt_recorder.append({"x": x, "a": choice, "logp": logp, "v": value, "l": label,
                                       "round": colony.round, "money": player.money, "time": view.time_left,
                                       "reward": view.reward})
        if choice == 0:
            return None
        if choice == 1:
            return view.seen or view.last_seen or view.at or nearest_mountain(colony, view)
        return view.at or nearest_mountain(colony, view)


def strategy_from_file(path: str, seed: int = 0, variability: float = 0.0):
    """A "neural_full" personality file (neural_full.strategy_from_file); one
    with "hunt_weights" (only the Colony Builder's) is a ColonyStrategy with
    its hunt head - which hunts only when the game's switch is on."""
    import json
    import os
    from . import neural_full
    s = neural_full.strategy_from_file(path, seed, variability)
    with open(path) as f:
        data = json.load(f)
    if data.get("hunt_weights"):
        s.__class__ = ColonyStrategy
        hp = os.path.join(os.path.dirname(path), data["hunt_weights"])
        net = _HUNT_NETS.get(hp)
        if net is None:
            net = _HUNT_NETS[hp] = HuntNet(hp)
        s.hunt_net = net
    return s


_HUNT_NETS: dict = {}
