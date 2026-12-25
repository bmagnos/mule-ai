"""The Neural Champion in the real game: the scenes, headless, with the
ai_personalities mod's computers set to it (torch blocked: the game must not
need it). Screenshots every few rounds go to screenshots/neural_full/.

    python tools/neural_full/smoke_scene.py [--humans 0] [--frames 400000]
"""
from __future__ import annotations

import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)


class _NoTorch:
    def find_spec(self, name, *a):
        if name == "torch" or name.startswith("torch."):
            raise ImportError("torch is blocked in the game smoke test")
        return None


sys.meta_path.insert(0, _NoTorch())

from mule_game.engine.app import App                                         # noqa: E402
from mule_game.scenes.setup import SetupState, start_first_round             # noqa: E402
from mule_game.world.model import Difficulty, PlayerColor, Species          # noqa: E402
from mule_game.world.rng import Random                                       # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--humans", type=int, default=0)
    ap.add_argument("--frames", type=int, default=600000)
    ap.add_argument("--opponents", default="neural")
    a = ap.parse_args(argv)
    out = os.path.join(ROOT, "screenshots", "neural_full")
    os.makedirs(out, exist_ok=True)
    app = App(headless=True, mute=True)
    app.set_mods(["ai_personalities"], {"ai_personalities": {"computers": a.opponents}})
    app.choose_opponents = False
    state = SetupState(rng=Random.power_on(), humans=a.humans, difficulty=Difficulty.TOURNAMENT)
    for p in range(a.humans):
        state.colors[p], state.species[p] = PlayerColor(p), Species.HUMANOID
    start_first_round(app, state)
    t0 = time.time()
    seen_round, shots, shoot_at = -1, [], None
    frames = 0
    while frames < a.frames:
        app.step()
        frames += 1
        colony = getattr(app, "colony", None)
        if colony is None:
            continue
        if colony.round != seen_round:
            seen_round = colony.round
            if seen_round in (1, 4, 8, 12):
                shoot_at = frames + 1500          # (a while into the round: past the fade)
        if shoot_at is not None and frames == shoot_at:
            shoot_at = None
            path = os.path.join(out, f"round{seen_round:02d}.png")
            app.screenshot(path)
            shots.append(path)
        if colony.round >= colony.last_round and type(app.scene).__name__.lower().find("score") >= 0:
            break
        if getattr(colony, "rating", None) is not None and colony.round >= colony.last_round:
            break
    path = os.path.join(out, "end.png")
    app.screenshot(path)
    shots.append(path)
    colony = app.colony
    from mods.ai_personalities import _players
    kinds = sorted({type(s).__name__ for s in _players.values() if s is not None})
    print(f"frames {frames} in {time.time() - t0:.0f} s; round {colony.round}/{colony.last_round}; "
          f"scene {type(app.scene).__name__}; strategies {kinds}; torch loaded: {'torch' in sys.modules}")
    print("money", [p.money for p in colony.players], "plots", [len(list(p.plots)) for p in colony.players])
    print("screenshots", shots)


if __name__ == "__main__":
    main()
