"""Fast game: the whole game runs faster on screen.

The game's own frames are run faster than they are shown (``ModSetup.pace``):
each frame shown runs two (SPEED 2X) or more of the game's frames, whole and
in order, so everything in them - the computers' decisions, the random
numbers, the auctions' trades - goes exactly as at the original's pace for
the same buttons held. Where the game is (the scene's ``pace_phase``) sets
how much faster:

* the land grant, the land and goods auctions (the declaring, the board,
  the clock) and walking in a human's development turn (the map and the
  town's street): SPEED (2X: in half the time);
* a goods auction's status board (the amounts, usage, spoilage and
  production bars): all at once; the finished board (SHORTAGE / SURPLUS)
  then stays about a second at the original's pace (a press ends it, as
  in the original) before the rest of it runs at once;
* an auction while its clock runs fast (the original's 4x while nobody
  trading moves): twice SPEED again;
* the round's event and the transport ship (the production screen until
  the marks): EVENTS (4X);
* the production marks: all at once (PRODUCTION on; off: EVENTS); the marks
  then stay up as long as the original's at SPEED (2 seconds at 2X, or a
  press);
* a status summary: the colonists' walk is skipped, the scores are up at
  once (the summary then waits for the players' buttons as the original);
* the computers' turns (QUICK AI on): all at once, the map shown as it
  stands while they run (no "skipping" screen); in a watched game (the
  watch_computers mod) at SPEED instead, so there is something to watch,
  times the watcher's own speed.

At the doors, in the shops, the corral and the pop-ups, while a message
holds a player on the map, and at the pub the game runs at the original's
pace: those take as many seconds as in the original. So that a turn still
leaves time for as much as the original's, the turn's clock runs on the
seconds shown (``turn_clock``): a full turn lasts TURN TIME of the
original's seconds wherever the player is, the clock counting
1 / (pace x TURN TIME) of a frame for each frame of the game. With walking
twice as fast a turn's walking takes half the seconds and the rest as many,
so a turn whose fixed-pace part is a fifth of the original's seconds does
exactly as much in 60 percent (TURN TIME's default): 0.8 / 2 + 0.2 = 0.6.
(A turn that walks more gets a little less done, one that spends more time
in the shops a little more.) The computers' turns keep the original's clock.
"""
from __future__ import annotations

from mule_game.modding import INSTANT, ModSetup

HOLD_STEPS = 60         # frames shown the finished status board stays (one second)


def setup(mod: ModSetup) -> None:
    install(mod, mod.settings)


def default_settings() -> dict:
    """This mod's settings as its manifest gives them."""
    from mule_game import modding
    return next(m for m in modding.discover() if m.id == "fast_game").defaults()


def install(mod: ModSetup, settings: dict) -> None:
    """Register the speed-ups with ``mod`` (this mod's setup, or watch_computers'
    when this mod is off: a watched game has them all)."""
    speed = int(settings["speed"])
    turn_time = int(settings["turn_time"]) / 100
    events = int(settings["events"])
    paces = {
        "land_grant": speed,
        "auction": speed,
        "auction_status": INSTANT,
        "auction_hold": 1,
        "auction_idle": 2 * speed,
        "intro": speed,
        "walk": speed,
        "computer_turn": INSTANT if settings["computers"] else speed,
        "event": events,
        "reveal": INSTANT if settings["production"] else events,
        "results": speed,
        "parade": INSTANT,
    }

    held = {"scene": None, "since": 0}         # the status board being held, from which step

    def pace(app, scene) -> float:
        phase = getattr(scene, "pace_phase", None)
        if phase is None:
            return 1
        if phase == "auction_hold":
            if held["scene"] is not scene:
                held["scene"], held["since"] = scene, app.steps
            return 1 if app.steps - held["since"] < HOLD_STEPS else INSTANT
        if phase == "computer_turn" and getattr(app, "watching", False):
            return speed                     # (a watched game: the computers are the show)
        return paces.get(phase, 1)

    def turn_clock(frames, colony, player, scene):
        if player.is_computer:
            return frames
        phase = getattr(scene, "pace_phase", None)
        shown = paces.get(phase, 1) if phase is not None else 1
        return frames / (shown * turn_time)

    mod.pace(pace)
    mod.adjust("turn_clock", turn_clock)
