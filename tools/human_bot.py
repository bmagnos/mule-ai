"""A scripted human player for headless runs: player 1 at the controller,
deciding each frame shown from what is on screen (tests and timings, e.g. the
fast_game mod's: ``python tools/human_bot.py``).

Every round it claims the first plot the land grant cursor stops on, and in
its development turn buys a M.U.L.E. at the corral, outfits it for food,
walks it out to a plot of its own without one and installs it, walks back
to town and ends the turn at the pub (straight to the pub when it has no
plot to fill or no money). It stays out of the auctions and presses its
button wherever the game waits for one.

    BotApp(mods=[...], difficulty=Difficulty.STANDARD, humans=1).play()
        -> {"frames": game frames, "steps": frames shown, ...}

``turns`` records each of its development turns: frames shown, game frames,
and the game frames spent walking (``pace_phase`` "walk").
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mule_game import modding  # noqa: E402
from mule_game.engine.app import App  # noqa: E402
from mule_game.world import maps  # noqa: E402
from mule_game.engine.input import Button  # noqa: E402
from mule_game.scenes import rounds  # noqa: E402
from mule_game.scenes.development import DevelopmentTurnScene, plot_under, town_places  # noqa: E402
from mule_game.scenes.map_view import plot_object_position  # noqa: E402
from mule_game.scenes.title import TitleScene  # noqa: E402
from mule_game.scenes.town import BUILDINGS, OUTFITTERS, TownScene  # noqa: E402
from mule_game.world import planet  # noqa: E402
from mule_game.world.model import Colony, Difficulty, Good, Player, PlayerColor, Species  # noqa: E402
from mule_game.world.rng import Random  # noqa: E402

A, UP, DOWN, LEFT, RIGHT = (int(b) for b in (Button.A, Button.UP, Button.DOWN, Button.LEFT, Button.RIGHT))
SPECIES = [Species.HUMANOID, Species.MECHTRON, Species.PACKER, Species.FLAPPER]
CORRAL_AT = next((lo + hi) // 2 for lo, hi, name, _ in BUILDINGS if name == "corral")
PUB_AT = next((lo + hi) // 2 for lo, hi, name, _ in BUILDINGS if name == "pub")
FOOD_AT = next((lo + hi) // 2 for lo, hi, good, _ in OUTFITTERS if good is Good.FOOD)


class BotApp(App):
    def __init__(self, mods=(), mod_settings=None, difficulty=Difficulty.STANDARD, humans=1, seed=0):
        super().__init__(headless=True, mute=True, mods=list(mods), mod_settings=mod_settings)
        rng = Random.power_on()
        rng.skip(7919 * seed)
        seats = modding.colony_players()                 # (a mod's bigger colony: its seats and map)
        chosen = modding.planet_map()
        extra = {} if chosen is maps.ORIGINAL else {"shape": chosen.shape, "planet_map": chosen}
        self.colony = Colony(difficulty=difficulty, rng=rng, players=[
            Player(color=PlayerColor(i), species=SPECIES[i % 4], is_computer=i >= humans)
            for i in range(seats)], **extra)
        planet.new_game(self.colony)
        self.num_humans = humans
        self.toggle = False
        self.turn = None                     # [round, the plot it aims at, done with the M.U.L.E.]
        self.turns: dict = {}                # round -> {"steps", "frames", "walking", "clock"}

    # ---------------------------------------------------------------- the player
    def _buttons_for_frame(self):
        self.toggle = self.steps % 7 < 3          # (A 3 frames shown in 7: any look sees it go down)
        return [self.decide(), 0, 0, 0]

    def press(self) -> int:
        return A if self.toggle else 0

    def decide(self) -> int:
        scene = self._next or self.scene
        colony = self.colony
        if scene is None or colony is None:
            return 0
        me = colony.players[0]
        if isinstance(scene, (DevelopmentTurnScene, TownScene)) and scene.player is me:
            self.note_turn(scene)
            if isinstance(scene, TownScene):
                return self.in_town(scene)
            return self.on_map(scene)
        if type(scene).__name__ == "GoodsAuctionScene":
            return 0
        return self.press()

    def note_turn(self, scene):
        r = self.colony.round
        if self.turn is None or self.turn[0] != r:
            target = next((p for p in self.colony.all_plots() if p.owner is self.colony.players[0]
                           and p.outfit is None), None)
            self.turn = [r, target, target is None]
            self.turns[r] = {"steps": 0, "start": self.frame, "frames": 0, "walking_steps": 0}
        t = self.turns[r]
        t["steps"] += 1
        t["frames"] = self.frame - t["start"]
        if scene.pace_phase == "walk":
            t["walking_steps"] += 1

    def in_town(self, town) -> int:
        _r, target, done = self.turn
        done = done or (target is not None and target.outfit is not None)
        me = self.colony.players[0]
        if town.corral_cursor_y is not None:          # in the corral: buy
            return self.press()
        if town.in_place or not town.sprites_shown:
            return self.press()                       # (pop-ups end sooner)
        pos = town.street_position()
        if done or target is None:
            goal = PUB_AT
        elif not town.leading:
            goal = CORRAL_AT if me.money >= 100 and self.colony.store.mules > 0 else None
            if goal is None:
                self.turn[2] = True
                goal = PUB_AT
        elif town.event == 0:
            goal = FOOD_AT
        else:                                         # outfitted: out to the map
            return LEFT if pos < 0x90 else RIGHT
        if pos < goal - 2:
            return RIGHT
        if pos > goal + 2:
            return LEFT
        return UP

    def on_map(self, scene) -> int:
        if scene.pace_phase != "walk" or scene.walker is None:
            return self.press() if scene.pace_phase == "intro" else 0
        _r, target, done = self.turn
        w = scene.walker
        if scene.state.leading_mule and target is not None:
            if plot_under(self.colony, w.x, w.y) is target:
                return self.press()
            left, bottom = plot_object_position(target.column, target.row)
            gx, gy = left + 0x10, bottom - 0x0C
        else:
            (x0, x1, y0, y1), middle, _exits, _y = town_places(self.colony)
            gx, gy = middle, (y0 + y1) // 2
        b = 0
        b |= RIGHT if w.x < gx else LEFT if w.x > gx else 0
        b |= DOWN if w.y < gy else UP if w.y > gy else 0
        return b

    # ---------------------------------------------------------------- a game
    def play(self, limit: int = 400_000) -> dict:
        rounds.start_game(self)
        while self.steps < limit:
            self.step()
            if isinstance(self.scene, TitleScene):
                break
        else:
            raise TimeoutError("the game did not end")
        c = self.colony
        return {"frames": self.frame, "steps": self.steps, "round": c.round,
                "money": [p.money for p in c.players],
                "mules": sum(1 for p in c.all_plots() if p.owner is c.players[0] and p.outfit is not None),
                "turns": self.turns}


if __name__ == "__main__":
    import json
    for label, mods in (("original", []), ("fast_game", ["fast_game"])):
        result = BotApp(mods=mods, seed=int(sys.argv[1]) if len(sys.argv) > 1 else 0).play()
        turns = result.pop("turns")
        print(label, json.dumps(result))
        for r, t in turns.items():
            print("   round", r, t)
