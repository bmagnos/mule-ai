"""The application: owns the screen, input, audio and the game world, and runs
the current scene once per frame (60 per second).

THIS IS THE CONTRACT scenes use (``switch_to``, ``colony``, ``screen``,
``pads``, ``audio``, ``frame``). Owner: engine agent, who implements the
window, the 60 fps loop and headless running (for tests and the comparison
tools: ``App(headless=True, pads_script=[...]).run(frames=N)``).

Each frame, in this order:

1. the pads get this frame's buttons (keyboard/gamepads, or the script),
2. a scene asked for with ``switch_to`` becomes current (old ``leave()``,
   new ``enter()``),
3. ``scene.update()``, then ``scene.draw()``,
4. the frame's audio is taken from ``audio.samples_for_frame()`` (and played
   unless headless or muted), the picture is shown, ``frame`` goes up by one.

The Select pause (as in the original's input routine): when a human player
newly presses Select while the scene's ``select_pauses`` is true, the game
stops: no scene update or draw, ``frame``
stays, the picture stays as it is and the music stops moving on (notes
already sounding go on as the sound chip would play them). It ends on the
first frame a human newly presses A, B, Select or Start; on that frame the
game goes on, but the buttons of every human read as not held (so that
press does nothing else). ``power_on_frames`` counts every frame, paused or
not (the pads script is read by it). "Newly" is as the original's input
routine sees it: not held at the game's last look at that controller
(``Pads.peek``); while paused the game keeps looking.

The controllers' memory (``Pads.last_read``, the original's last look at
each pad): a scene whose ``reads_pads_itself`` is true reads with
``Pads.read`` when the original does; after a frame of any other scene every
pad counts as read (the original's loops read every frame).

A mod's pace (only when a mod asks, see ``modding.ModSetup.pace``): each
``step()`` is one frame shown, and the mod says how many of the game's
frames it runs (``modding.frame_pace``, from the scene's ``pace_phase``):
whole frames (pads, scene switch, update; all but the last neither drawn nor
heard, the audio moved on with ``audio.advance_frame()``), every one with
this step's buttons held (newly pressed only on the first), the last one
shown and heard. A fractional pace is carried over from step to step. At
``modding.INSTANT`` the frames run until the pace changes, every frame after
the first with no buttons held (with a window: as many as fit in
``INSTANT_FRAME_TIME``, then the picture as it stands; headless all in one
step); when it ends the buttons held then count only once let go
(``Pads.ignore_until_released``). So the game goes exactly as at 1x.
``frame`` and ``power_on_frames`` count every frame run (the pads script
rows they pass over are not read), ``steps`` the frames shown.

Watching the computers (only when a mod offers 0 PLAYERS,
``modding.ModSetup.offer_zero_players``, and a game with no humans
started: ``watching``, set by ``rounds.start_game``): the watcher's speed, ``watch_speed`` (1, 2, 4 or 8; + and -
change it, ``change_watch_speed``), is how many whole frames run for each
one shown (the last one is shown and heard; above 1x the sound is off), so
the game goes exactly as at 1x; the new speed shows at the top of the
picture for a moment (``picture``). Select or Start pauses on any screen
(``_watch_pause``; the picture says ``PAUSED_TEXT``) and A, B, Select or
Start goes on. With nobody watching none of this happens.
"""
from __future__ import annotations

from typing import Callable

import numpy as np

from .input import Button, Pads
from .scene import Scene
from .screen import Screen

FPS = 60
INSTANT_FRAME_TIME = 0.012  # (a mod's INSTANT pace) seconds of the game's frames per shown frame
INSTANT_LIMIT = 200_000     # (headless) frames an INSTANT stretch may run in one step
SPEED_TEXT = "SPEED {}X"     # shown when the watcher changes the speed ...
SPEED_TEXT_FRAMES = 90      # ... for this many shown frames
PAUSED_TEXT = "PAUSED"      # (watching) shown while paused


class NoAudio:
    """Stands in when the audio package can't be used: silent, never playing."""
    SAMPLE_RATE = 44_100

    def play_song(self, name, loop=True): pass
    def stop_song(self): pass
    def play_effect(self, name): pass
    def play_speech(self, name): pass
    def is_playing(self, name): return False
    def samples_for_frame(self): return np.zeros(self.SAMPLE_RATE // FPS, np.float32)


def make_audio(mute: bool):
    try:
        from ..audio import Audio
        return Audio(muted=mute) if _accepts_muted(Audio) else Audio()
    except (ImportError, NotImplementedError):
        return NoAudio()


def _accepts_muted(cls) -> bool:
    import inspect
    try:
        return "muted" in inspect.signature(cls).parameters
    except (TypeError, ValueError):
        return False


class App:
    def __init__(self, headless: bool = False, pads_script=None, scale: int = 3, mute: bool = False,
                 classic_species_screen: bool = False, mods=(), mod_settings=None):
        self.screen = Screen()      # engine.screen.Screen
        self.audio = make_audio(mute or headless)
        self.pads = Pads()
        self.colony = None          # world.model.Colony, created when a game starts
        self.frame = 0              # frames the game has run (not counting Select pauses)
        self.power_on_frames = 0    # every frame since power-on, paused or not
        self.ticks = 0              # the original's frame counter: frames that weren't lag frames
        self.paused = False         # in a Select pause
        self.num_humans: int | None = None   # set by setup; else the colony's humans, else 1
        self.scene: Scene | None = None
        self._next: Scene | None = None
        self.headless = headless
        # the original's 3x3 species grid even if the species pager mod is
        # chosen (runs replaying the original's recorded input need it)
        self.classic_species_screen = classic_species_screen
        self.mods: list[str] = []
        self.set_mods(mods, mod_settings)
        # After the title, ask NORMAL PLAY or MODS (scenes/start_choice.py)?
        # Only main.py turns this on, for windowed play: headless runs and
        # replays go from the title straight to the player menu.
        self.offer_mods = False
        self.pads_script = list(pads_script) if pads_script is not None else None
        self.scale = max(1, int(scale))
        self.mute = mute
        self.running = True
        self.last_samples = None    # the audio of the last frame (for tests)
        self.steps = 0              # frames shown (a mod's pace runs several frames per step)
        self._pace_carry = 0.0      # (a mod's fractional pace) frames carried to the next step
        self._instant = False       # in a mod's INSTANT stretch (ModSetup.pace)
        # a game with no humans, watched (a mod's 0 PLAYERS: set by rounds.start_game)
        self.watching = False
        self._watch_speed: int | None = None    # (None: the mod's first speed)
        self._speed_text_left = 0               # shown frames the speed stays on the picture
        self._overlay_boxes: dict[str, np.ndarray] = {}   # the speed / PAUSED boxes, by text
        self._shown = True                      # this frame is shown (not a sped-up one)
        self._platform = None if headless else Platform(self.scale, mute)

    def switch_to(self, scene: Scene) -> None:
        """Make ``scene`` current from the next frame on."""
        self._next = scene

    def set_mods(self, ids, settings=None) -> None:
        """Turn on exactly the mods ``ids`` (folder names in mods/; none: the
        original game), with their ``settings`` ({mod id: {key: value}};
        defaults for the rest). See mule_game/modding.py."""
        from .. import modding
        ids = [i for i in ids if not (self.classic_species_screen and i == "species_pager")]
        self.mods = modding.activate(ids, settings)

    # --- running ---------------------------------------------------------
    def step(self) -> None:
        """Run one frame shown: exactly one frame of the game, or with a mod's
        pace (``modding.ModSetup.pace``) several."""
        buttons = self._buttons_for_frame()
        self.pads.set_frame(buttons)
        self.steps += 1
        pace = self._pace()
        if pace == 1 and not self._instant:
            self._pace_carry = 0.0
            self._run_frame()
            return
        self._paced_frames(buttons, pace)

    def _run_frame(self, shown: bool = True) -> None:
        """The frame's work once the pads have its buttons. ``shown`` False:
        a fast-forwarded frame, neither shown nor heard."""
        if self._watch_pause() if self.watching else self._select_pause():
            self._output(self._paused_samples())
            self.power_on_frames += 1
            return
        if self._next is not None:
            self._take_next_scene()
        if self.scene is not None:
            self.scene.update()
            # A scene that starts at once takes over in the frame it is
            # switched to (the original went straight on, no frame between).
            while self._next is not None and getattr(self._next, "starts_at_once", False):
                self._take_next_scene()
                self.scene.update()
            if shown:                         # (a skipped frame is never seen: no drawing)
                self.scene.draw()
            if not self._lag_frame():
                self.ticks = (self.ticks + 1) & 0xFF
            if not getattr(self.scene, "reads_pads_itself", False):
                self.pads.mark_read(range(Pads.PLAYERS))
        advance = getattr(self.audio, "advance_frame", None)
        if not shown and advance is not None:
            advance()
            self.frame += 1
            self.power_on_frames += 1
            return
        try:
            samples = self.audio.samples_for_frame()
        except NotImplementedError:          # the audio package is still a stub
            self.audio = NoAudio()
            samples = self.audio.samples_for_frame()
        if shown:
            self._output(samples)
        self.frame += 1
        self.power_on_frames += 1

    def _take_next_scene(self) -> None:
        if self.scene is not None:
            self.scene.leave()
        self.scene, self._next = self._next, None
        self.screen.resize(*self.scene.screen_tiles())   # (the NES's 32 x 30 but for a mod's big colony)
        self.scene.enter()

    # --- a mod's pace --------------------------------------------------------
    def _pace(self) -> float:
        """Frames to run for this one shown: 1 with no mods, or paused."""
        if self.paused:
            return 1
        from .. import modding
        return modding.frame_pace(self, self._next or self.scene)

    def _paced_frames(self, buttons, pace: float) -> None:
        """Run the frames of one shown frame at ``pace`` (see the module's
        notes): all but the last unseen and unheard."""
        import time
        from .. import modding
        instant = pace >= modding.INSTANT
        if instant:
            first, self._instant = not self._instant, True
            self._pace_carry, count = 0.0, None
            stop_at = None if self._platform is None else time.perf_counter() + INSTANT_FRAME_TIME
        else:
            first = True
            self._instant = False
            self._pace_carry += pace
            count = max(1, int(self._pace_carry))
            self._pace_carry -= count
        k, ended = 0, False
        while True:
            if k:
                self.pads.set_frame(buttons if not instant else [0] * Pads.PLAYERS)
            elif instant and not first:
                self.pads.set_frame([0] * Pads.PLAYERS)
            last = count is not None and k == count - 1
            self._run_frame(shown=last)
            k += 1
            if last:
                return
            if self.paused or not self.running:
                break
            if instant:
                if self._pace() < modding.INSTANT:
                    ended = True
                    break
                if stop_at is not None and time.perf_counter() >= stop_at:
                    break
                if stop_at is None and k >= INSTANT_LIMIT:
                    break
        if instant and (ended or self.paused):
            self._instant = False
            self.pads.ignore_until_released(buttons)
        if self.scene is not None:           # (the picture as the last frame left it)
            self.scene.draw()
        self._output(np.zeros(NoAudio.SAMPLE_RATE // FPS, np.float32))

    def _busy(self) -> bool:
        """Is the original busy: the picture off (a screen being built) or a
        recording playing?"""
        busy = getattr(self.audio, "recording_busy", None)
        return (not self.screen.visible) or bool(busy and busy())

    def _lag_frame(self) -> bool:
        """Was this a frame where the original's counter stood still? The scene
        says so when it knows; otherwise the original is busy: the picture is
        off (a screen being built) or a recording plays."""
        lag = getattr(self.scene, "lagging", None)
        if lag is None:
            lag = self._busy()
        return bool(lag)

    def _output(self, samples) -> None:
        self.last_samples = samples
        if not self._shown:                  # (watching faster: a frame not shown)
            return
        if self._platform is not None:
            if self.watch_speed == 1:
                self._platform.play(samples)
            self._platform.present(self.picture())
        if self._speed_text_left:
            self._speed_text_left -= 1

    # --- watching the computers (a mod's 0 PLAYERS) --------------------------
    @property
    def watch_speed(self) -> int:
        """Frames run for each one shown: 1 unless the computers are watched."""
        from .. import modding
        mode = modding.zero_players()
        if not self.watching or mode is None:
            return 1
        return self._watch_speed or mode.speed

    def change_watch_speed(self, step: int) -> None:
        """The next (``step`` 1) or previous (-1) speed of 1x, 2x, 4x, 8x,
        going round; shown on the picture for a moment. Only while watching."""
        from .. import modding
        if not self.watching or modding.zero_players() is None:
            return
        speeds = modding.WATCH_SPEEDS
        k = speeds.index(self.watch_speed) if self.watch_speed in speeds else 0
        self._watch_speed = speeds[(k + step) % len(speeds)]
        self._speed_text_left = SPEED_TEXT_FRAMES

    def picture(self):
        """The picture as shown: the game's, with the watcher's new speed on
        it for a moment."""
        rgb = self.screen.render()
        if self.watching and self.paused:
            text = PAUSED_TEXT
        elif self._speed_text_left:
            text = SPEED_TEXT.format(self.watch_speed)
        else:
            return rgb
        box = self._overlay_boxes.get(text)
        if box is None:                      # white on black in the game's font, drawn once
            s = Screen()
            s.load_background_tiles("bg_font_and_summary")
            s.set_palette(0, [0x0F, 0x30, 0x30, 0x30])
            s.text(1, 1, text)
            box = self._overlay_boxes[text] = np.array(s.render()[2:22, 0:8 * (len(text) + 2)])
        out = np.array(rgb)
        x = out.shape[1] - box.shape[1] - 8            # (top right, whatever the picture's width)
        out[8:8 + box.shape[0], x:x + box.shape[1]] = box
        return out

    def _watch_pause(self) -> bool:
        """(Watching) Select or Start, newly pressed on controller 1, pauses
        on any screen; A, B, Select or Start goes on (and does nothing else).
        True while the game stands still."""
        resume = (Button.A, Button.B, Button.SELECT, Button.START)
        if self.paused:
            if any(self.pads.pressed(0, b) for b in resume):
                self.paused = False
                self.pads.hide_buttons([0])
                return False
            return True
        if self.pads.pressed(0, Button.SELECT) or self.pads.pressed(0, Button.START):
            self.paused = True
            return True
        return False

    # --- the Select pause --------------------------------------------------
    def human_pads(self) -> range:
        """The controllers of the human players (players 1..n are humans)."""
        n = self.num_humans
        if n is None:
            n = len(self.colony.humans) if self.colony is not None else 1
        return range(max(1, min(n, Pads.PLAYERS)))

    def _select_pause(self) -> bool:
        """Start, keep or end a Select pause; True while the game stands still."""
        humans = self.human_pads()
        if self.paused:
            # Which new presses end the pause: A/B/Select/Start, unless the scene
            # says otherwise (the original's town loop resumes on any button).
            scene = self._next or self.scene
            resume = getattr(scene, "select_resume_buttons",
                             (Button.A, Button.B, Button.SELECT, Button.START))
            ended = any(self.pads.pressed(p, b) for p in humans for b in resume)
            self.pads.mark_read(humans)          # (the pause loop keeps reading)
            if ended:
                self.paused = False
                self.pads.hide_buttons(humans)
                return False
            return True
        scene = self._next or self.scene
        if (scene is not None and getattr(scene, "select_pauses", False)
                and any(self.pads.peek(p) & Button.SELECT for p in humans)):
            self.paused = True
            self.pads.mark_read(humans)
            return True
        return False

    def _paused_samples(self):
        """Sound during a pause: the sound chip keeps playing what it was
        playing, but nothing moves the music on."""
        hold = getattr(self.audio, "samples_while_paused", None)
        if hold is not None:
            return hold()
        synth = getattr(self.audio, "synth", None)
        if synth is not None and hasattr(synth, "render_frame") and not getattr(self.audio, "muted", False):
            return synth.render_frame()
        return np.zeros(NoAudio.SAMPLE_RATE // FPS, np.float32)

    def run(self, frames: int | None = None) -> None:
        """Run ``frames`` frames (forever if None, until the window closes or
        Escape). With a window the loop is held to 60 frames per second;
        headless it runs as fast as it can."""
        n = 0
        while self.running and (frames is None or n < frames):
            speed = self.watch_speed if self._platform is not None else 1
            for k in range(speed):           # (watching faster: frames not shown first)
                self._shown = k == speed - 1
                self.step()
                n += 1
                if not self.running or (frames is not None and n >= frames):
                    break
            self._shown = True
            if self._platform is not None:
                for step in self._platform.take_speed_keys():
                    self.change_watch_speed(step)
                self.running = self.running and self._platform.wait_frame()
        if self._platform is not None and not self.running:
            self._platform.close()

    def run_until(self, done: Callable[[], bool], limit: int = 1_000_000) -> int:
        """Run frames until ``done()`` is true (checked after each frame);
        returns the number of frames run. Raises if ``limit`` is reached."""
        for n in range(1, limit + 1):
            self.step()
            if done():
                return n
        raise TimeoutError(f"not done after {limit} frames")

    def screenshot(self, path: str) -> None:
        """Save the current picture (256x240, unscaled; a mod's bigger map
        or auction board bigger) as a PNG."""
        from PIL import Image
        Image.fromarray(self.picture()).save(path)

    # --- input -----------------------------------------------------------
    def _buttons_for_frame(self) -> list[int]:
        if self.pads_script is not None:
            if self.power_on_frames < len(self.pads_script):
                row = self.pads_script[self.power_on_frames]
                return [int(row)] if isinstance(row, int) else [int(b) for b in row]
            if self._platform is None:
                return [0, 0, 0, 0]
        if self._platform is not None:
            buttons, self.running = self._platform.poll()
            return buttons
        return [0, 0, 0, 0]


# ---------------------------------------------------------------- the window
KEYS = {
    # player 1: arrows or WASD to move, Enter = A (the main button),
    # Space or right Shift = B, Tab = Select, P or Backspace = Start
    "up": Button.UP, "w": Button.UP,
    "down": Button.DOWN, "s": Button.DOWN,
    "left": Button.LEFT, "a": Button.LEFT,
    "right": Button.RIGHT, "d": Button.RIGHT,
    "return": Button.A, "enter": Button.A,
    "space": Button.B, "right shift": Button.B,
    "tab": Button.SELECT,
    "p": Button.START, "backspace": Button.START,
}
# gamepads (SDL joystick numbering, Xbox-style layout): bottom face button = A,
# right and left face buttons = B, Back/View = Select, Start/Menu = Start
PAD_BUTTONS = {0: Button.A, 1: Button.B, 2: Button.B, 6: Button.SELECT, 7: Button.START}
# watching the computers (a mod's 0 PLAYERS): faster / slower; gamepad: right / left shoulder
SPEED_KEYS = {("+", "=", "[+]", "]"): 1, ("-", "[-]", "["): -1}
SPEED_PAD_BUTTONS = {5: 1, 4: -1}
STICK_DEAD_ZONE = 0.5


class Platform:
    """The pygame window, keyboard, gamepads and sound output."""

    def __init__(self, scale: int, mute: bool):
        import os
        os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
        import pygame
        self.pg = pygame
        self.mute = mute
        if not mute:            # (the mixer takes exactly the synth's format: see sound_out)
            from .sound_out import DEVICE_BUFFER
            try:
                pygame.mixer.pre_init(_audio_rate(), -16, 1, DEVICE_BUFFER, allowedchanges=0)
            except TypeError:                       # (pygame 1)
                pygame.mixer.pre_init(_audio_rate(), -16, 1, DEVICE_BUFFER)
        pygame.init()
        pygame.display.set_caption("M.U.L.E.")
        self.window = pygame.display.set_mode((Screen.WIDTH * scale, Screen.HEIGHT * scale),
                                              pygame.RESIZABLE)
        self.frame_surface = pygame.Surface((Screen.WIDTH, Screen.HEIGHT))
        self.clock = pygame.time.Clock()
        self.key_codes = {pygame.key.key_code(name): b for name, b in KEYS.items()
                          if _known_key(pygame, name)}
        self.held_keys: set[int] = set()
        self.speed_keys: list[int] = []     # + / - presses (watching: the speed)
        self.speed_key_codes = {k: step for names, step in SPEED_KEYS.items() for name in names
                                if _known_key(pygame, name) for k in [pygame.key.key_code(name)]}
        self.pads = {}
        for i in range(pygame.joystick.get_count()):
            self._add_pad(i)
        self.sound = None                       # engine.sound_out.SoundStream
        self.next_frame_time = None
        if not mute:
            from .sound_out import open_stream
            self.sound = open_stream(pygame, _audio_rate())

    def _add_pad(self, index: int) -> None:
        js = self.pg.joystick.Joystick(index)
        self.pads[js.get_instance_id()] = js

    # input
    def poll(self) -> tuple[list[int], bool]:
        pg = self.pg
        running = True
        for ev in pg.event.get():
            if ev.type == pg.QUIT:
                running = False
            elif ev.type == pg.KEYDOWN:
                if ev.key == pg.K_ESCAPE:
                    running = False
                if ev.key in self.speed_key_codes:
                    self.speed_keys.append(self.speed_key_codes[ev.key])
                self.held_keys.add(ev.key)
            elif ev.type == pg.JOYBUTTONDOWN and ev.button in SPEED_PAD_BUTTONS:
                self.speed_keys.append(SPEED_PAD_BUTTONS[ev.button])
            elif ev.type == pg.KEYUP:
                self.held_keys.discard(ev.key)
            elif ev.type == pg.JOYDEVICEADDED:
                self._add_pad(ev.device_index)
            elif ev.type == pg.JOYDEVICEREMOVED:
                self.pads.pop(ev.instance_id, None)
            elif ev.type == pg.VIDEORESIZE:
                self.window = pg.display.set_mode(ev.size, pg.RESIZABLE)
        buttons = [0] * Pads.PLAYERS
        for key in self.held_keys:
            buttons[0] |= self.key_codes.get(key, 0)
        # the first gamepad is player 1 too (with the keyboard), the next ones players 2-4
        # (up to 8 with a mod's bigger colony)
        for n, js in enumerate(sorted(self.pads.values(), key=lambda j: j.get_instance_id())[:Pads.PLAYERS]):
            buttons[n] |= _pad_buttons(js)
        return buttons, running

    def take_speed_keys(self) -> list[int]:
        """The + (1) and - (-1) presses since the last call."""
        keys, self.speed_keys = self.speed_keys, []
        return keys

    # output
    def present(self, rgb: np.ndarray) -> None:
        pg = self.pg
        fh, fw = rgb.shape[:2]                  # (256x240; a mod's bigger map or board more)
        if self.frame_surface.get_size() != (fw, fh):
            self.frame_surface = pg.Surface((fw, fh))
        pg.surfarray.blit_array(self.frame_surface, rgb.swapaxes(0, 1))
        ww, wh = self.window.get_size()
        k = min(ww // fw, wh // fh)             # whole-number scaling ...
        if k >= 2 or (k == 1 and fw == Screen.WIDTH):
            w, h = fw * k, fh * k
        else:                                   # ... a bigger picture: as large as fits
            f = min(ww / fw, wh / fh)
            w, h = max(1, int(fw * f)), max(1, int(fh * f))
        self.window.fill((0, 0, 0))
        self.window.blit(pg.transform.scale(self.frame_surface, (w, h)), ((ww - w) // 2, (wh - h) // 2))
        pg.display.flip()

    def play(self, samples) -> None:
        """Queue one frame of sound (mono floats -1..1 at the synth's rate)."""
        if self.sound is not None and samples is not None:
            self.sound.write(samples)

    def wait_frame(self) -> bool:
        """Hold the loop to 60 frames a second. With sound, the sound card's
        clock decides: the next frame comes a little sooner when less than
        sound_out.TARGET_FRAMES of sound waits, later when more does (the
        PC's and the card's clocks never quite agree; this keeps the sound
        continuous without stretching it)."""
        import time
        from .sound_out import TARGET_FRAMES
        now = time.perf_counter()
        if self.next_frame_time is None or now - self.next_frame_time > 0.1:
            self.next_frame_time = now              # (fell behind: carry on from here)
        step = 1.0 / FPS
        if self.sound is not None and self.sound.sounding:
            error = self.sound.queued_seconds() - TARGET_FRAMES / FPS
            step += min(max(0.1 * error, -0.004), 0.004)
        self.next_frame_time += step
        wait = self.next_frame_time - time.perf_counter()
        if wait > 0:
            time.sleep(wait)
        return True

    def close(self) -> None:
        if self.sound is not None:
            self.sound.close()
        self.pg.quit()


def _pad_buttons(js) -> int:
    b = 0
    for i, flag in PAD_BUTTONS.items():
        if i < js.get_numbuttons() and js.get_button(i):
            b |= flag
    x = y = 0.0
    if js.get_numhats():
        hx, hy = js.get_hat(0)
        x, y = hx, -hy
    if js.get_numaxes() >= 2 and x == 0 and y == 0:
        x, y = js.get_axis(0), js.get_axis(1)
    if x < -STICK_DEAD_ZONE:
        b |= Button.LEFT
    elif x > STICK_DEAD_ZONE:
        b |= Button.RIGHT
    if y < -STICK_DEAD_ZONE:
        b |= Button.UP
    elif y > STICK_DEAD_ZONE:
        b |= Button.DOWN
    return int(b)


def _known_key(pygame, name: str) -> bool:
    try:
        pygame.key.key_code(name)
        return True
    except ValueError:
        return False


def _audio_rate() -> int:
    try:
        from ..audio import SAMPLE_RATE
        return int(SAMPLE_RATE)
    except ImportError:
        return NoAudio.SAMPLE_RATE


def load_pads_script(path: str) -> list[list[int]]:
    """Read a pads script: JSON (a list of per-frame [p1, p2, p3, p4] or p1
    numbers) or text (one frame per line, up to four numbers; hex with 0x or
    $). Bytes are in the game's bit order: $80 A, $40 B, $20 Select,
    $10 Start, 8 Up, 4 Down, 2 Left, 1 Right."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if text.lstrip().startswith("["):
        import json
        rows = json.loads(text)
        return [[int(r)] if isinstance(r, int) else [int(v) for v in r] for r in rows]
    out = []
    for line in text.splitlines():
        line = line.split("#")[0].strip()
        if line:
            out.append([int(v.replace("$", "0x"), 0) for v in line.replace(",", " ").split()])
    return out

