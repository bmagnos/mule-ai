"""The transport ship: the colonists landing at the start of the game, the
ship leaving ("back in 6 months"), and coming back after the last round.

Ship positions are pixels (left edge, bottom line); speeds and pauses are the
original's, in frames.
"""
from __future__ import annotations

from .map_view import MapObject, MapScene

SHIP_Y = 0x88
LANDING_SOUND = "sound_18_ship_landing_and_shop_door_close"
TAKEOFF_SOUND = "sound_17_ship_takeoff_and_shop_door_open"
TAKEOFF_FRAMES = 36                # the original stands still this long while it plays

# The ship's pictures while it touches down (it folds its wings), in order.
LANDING_FRAMES = [("gfx_ship_landing", n) for n in range(1, 9)] + [
    ("gfx_ship_leaving_2", 0), ("gfx_ship_leaving", 0)]


def fly_in(scene: MapScene, *, graphic: str = "gfx_ship_landing",
           step_frames: int = 5):
    """A ship flies in from the right edge, slowing down as it nears the
    left side of the screen. Leaves it at x = 0x20. (A mod's bigger map: in
    the town's row, from the right edge to as far left of the town.)"""
    dx, dy = scene.layout.town_offset
    ship = MapObject(graphic, 0, scene.layout.width - 8, SHIP_Y + dy)
    scene.objects["ship"] = ship
    speed = 8
    while True:
        yield from scene.wait(step_frames)
        if ship.x <= 0x20 + dx:
            break
        if ship.x < 0x60 + dx:
            speed = 2 if ship.x < 0x20 + dx else 4
        ship.x -= speed
    return ship


def ship_landing(scene: MapScene):
    """The transport ship arrives and lands next to the town."""
    scene.bottom_message("TRANSPORT SHIP")
    ship = yield from fly_in(scene)
    yield from scene.play_sample(LANDING_SOUND)
    for _ in range(2):
        ship.x += 8
        yield from scene.wait(15)
    for index, (graphic, frame) in enumerate(LANDING_FRAMES):
        ship.graphic, ship.frame = graphic, frame
        if index < 8:
            ship.x += 8
        yield from scene.wait(15)
    del scene.objects["ship"]
    yield from scene.wait(10)


def ship_leaving(scene: MapScene):
    """The ship unfolds, rolls left and flies off the left edge."""
    dx, dy = scene.layout.town_offset
    ship = MapObject("gfx_ship_leaving", 0, 0x70 + dx, SHIP_Y + dy)
    scene.objects["ship"] = ship
    yield from scene.wait(10)
    ship.graphic, ship.frame = "gfx_ship_leaving_2", 0
    yield from scene.wait(10)
    for graphic, frame in reversed(LANDING_FRAMES[:8]):   # wings out again
        ship.graphic, ship.frame = graphic, frame
        ship.x -= 8
        yield from scene.wait(5)
    ship.graphic, ship.frame = "gfx_ship_landing", 0
    while True:
        ship.x -= 8
        yield from scene.wait(3)
        if ship.x < -39:                   # gone past the left edge
            break
    yield from scene.play_sample(TAKEOFF_SOUND, TAKEOFF_FRAMES)
    del scene.objects["ship"]


class LandingScene(MapScene):
    """Start of the game: "You're landing on the planet Irata." The ship
    lands, then the first status summary is shown."""

    counts_lag_frames = True

    def __init__(self, app, then):
        super().__init__(app)
        self.then = then

    def script(self):
        # Frames as the original shows them: the last screen stays 2 frames,
        # the picture is off for 14 while the planet is built, the map shows
        # for 2, the picture is off for 1 while the message is written, and
        # 60 frames later the ship appears. The original is busy building
        # the planet from the first frame to the last but one dark frame.
        self.busy(2 + 13)
        yield from self.wait(2)
        self.screen.visible = False
        yield from self.wait(14)
        self.draw_map()
        self.screen.visible = True
        yield from self.wait(2)
        self.screen.visible = False
        yield
        self.top_message(" YOU'RE LANDING ON^ THE PLANET IRATA.")
        self.screen.visible = True
        yield from self.wait(60)
        yield from ship_landing(self)
        yield from self.wait(30)
        self.busy(7)                       # the original scores the players (busy) ...
        yield from self.wait(6)            # ... into the status screen's first frames
        self.then()


class ShipLeavingScene(MapScene):
    """After the first status summary: "The ship will be back in 6 months."
    (12 on Standard and Tournament), and it takes off."""

    def __init__(self, app, then):
        super().__init__(app)
        self.then = then

    counts_lag_frames = True

    def script(self):
        self.screen.visible = False        # the original takes 13 frames to draw the map
        self.busy(13)                      # (busy all along), shows it, and 3 frames
        yield from self.wait(13)           # later sends the ship off
        self.draw_map()
        self.top_message(f" THE SHIP WILL BE^ BACK IN {self.colony.last_round} MONTHS.")
        self.screen.visible = True
        yield from self.wait(3)
        yield from ship_leaving(self)
        self.screen.visible = False        # the next screen is built with the picture off
        self.then()
