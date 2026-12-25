"""Scenes: one class per screen of the game (title, town, auction, ...).

The app runs at 60 frames per second. Each frame it calls the current scene's
``update()`` once, then ``draw()`` to build the picture.

Most of M.U.L.E. is scripted sequences ("show the text, wait two seconds, play
the sound, walk the M.U.L.E. to the door"). Write those as a generator in
``script()``: every ``yield`` waits one frame, and the helpers below wait
longer or wait for a button. A scene without a script just overrides
``update()``.

Example::

    class LandingScene(Scene):
        def script(self):
            self.screen.text(5, 10, "YOU'RE LANDING ON")
            yield from self.wait(frames=120)
            self.app.switch_to(LandGrantScene(self.app))
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Iterator

if TYPE_CHECKING:
    from .app import App


class Scene:
    """Base class for every screen.

    Attributes available to subclasses:
        app     the App (switch_to, colony, audio, screen, pads)
        screen  shortcut for app.screen (the picture, see screen.py)
        pads    shortcut for app.pads (controller input, see input.py)
        audio   shortcut for app.audio (music, effects, speech)
        colony  shortcut for app.colony (the game world, see world/)
    """

    #: Whether a human's Select press pauses the game now (the engine checks
    #: it every frame; a property can turn it on only in some phases). The
    #: original pauses only while it waits in its general input routine,
    #: which certain loops call every tick (title and menus, the auctions'
    #: SURPLUS/SHORTAGE blinking, land auction, player turn, round events,
    #: status screen, "press all buttons"...), and only if that routine is the
    #: first to see the press. Elsewhere Select does nothing, so it is off by
    #: default: turn it on where the original's loop reads input that way.
    select_pauses = False

    #: Whether this scene reads the controllers itself the original's way
    #: (``pads.read`` on the frames the original looks). If not, the engine
    #: counts every frame as a look at every pad (``Pads.last_read``).
    reads_pads_itself = False

    #: Whether this scene, switched to during another scene's update, takes
    #: over in that same frame (its first update runs then) instead of the
    #: next: where the original goes straight on from one screen to the next
    #: in the same step (one goods auction to the next).
    starts_at_once = False

    #: Whether this frame was a "lag" frame: the original was busy (building a
    #: screen, playing a recording) and its frame counter did not tick. None
    #: lets the engine decide: the picture is off or a recording plays.
    lagging: bool | None = None

    #: Whether this scene is a computer player's turn that a human only
    #: watches (a development turn).
    is_computer_turn = False

    #: Where the game is, for a mod that runs it faster (``modding.PACE_PHASES``,
    #: ``modding.ModSetup.pace``); None: nowhere a mod's pace knows. Nothing in
    #: the game itself reads it.
    pace_phase: str | None = None

    def __init__(self, app: "App"):
        self.app = app
        self._script: Iterator | None = None

    # shortcuts
    @property
    def screen(self):
        return self.app.screen

    @property
    def pads(self):
        return self.app.pads

    @property
    def audio(self):
        return self.app.audio

    @property
    def colony(self):
        return self.app.colony

    def screen_tiles(self) -> tuple[int, int]:
        """The picture's size in tiles while this scene is on: the NES's 32 x 30.
        (A mod's bigger colony: the map and auction screens are bigger, see
        ``Screen.resize``; the App sets it when the scene takes over.)"""
        return 32, 30

    # lifecycle
    def enter(self) -> None:
        """Called once when the scene becomes current. Set up the screen here."""

    def leave(self) -> None:
        """Called once when another scene replaces this one."""

    def script(self) -> Iterator | None:
        """Optional generator for scripted scenes; each ``yield`` = one frame."""
        return None

    def update(self) -> None:
        """Advance one frame. The default steps ``script()``."""
        if self._script is None:
            self._script = self.script() or iter(())
        next(self._script, None)

    def draw(self) -> None:
        """Optional per-frame drawing. The screen keeps what was drawn
        earlier, so most scenes draw in enter()/script() and leave this empty."""

    # helpers for scripts
    def wait(self, frames: int) -> Iterator[None]:
        """Wait the given number of frames (60 = one second)."""
        for _ in range(frames):
            yield

    def wait_for_button(self, *buttons, player: int | None = None) -> Iterator[None]:
        """Wait until one of ``buttons`` is newly pressed (any player if None)."""
        while not self.pads.pressed_any(buttons, player):
            yield
