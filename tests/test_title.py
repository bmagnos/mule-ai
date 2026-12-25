"""Title and setup screens: flow, timings (in frames) and the colony they create.

Runs the scenes on a small fake app whose screen records what is drawn, so
the tests need neither a window nor the engine's renderer. The frame numbers
are the original's, from its recordings (see mule-python/tools/compare_title.py).
"""
import pytest

from mule_game.engine.input import Button, Pads
from mule_game.scenes import setup
from mule_game.scenes.setup import SpeciesPickScene, speech_frames
from mule_game.scenes.title import TitleScene
from mule_game.world.model import Difficulty, PlayerColor, Species

A, B, START = int(Button.A), int(Button.B), int(Button.START)
UP, DOWN, RIGHT = int(Button.UP), int(Button.DOWN), int(Button.RIGHT)


class FakeScreen:
    def __init__(self):
        self.texts = {}
        self.sprites = []
        self.visible = True
        self.calls = []

    @property
    def blank(self):
        return not self.visible

    def __getattr__(self, name):                 # tile sheets, palettes, ...
        return lambda *a, **k: self.calls.append((name, a))

    def clear(self, tile=0):
        self.texts.clear()
        self.sprites = []

    def clear_sprites(self):
        self.sprites = []

    def full_screen(self, name, second_screen=False):
        self.texts.clear()
        self.calls.append(("full_screen", (name,)))

    def text(self, col, row, text, palette=None):
        self.texts[(col, row)] = text

    def metasprite(self, name, frame, x, y, palette=None, flip_x=False):
        self.sprites.append((name, frame, x, y, palette, flip_x))

    def all_text(self):
        return " ".join(t.strip() for _, t in sorted(self.texts.items(), key=lambda kv: kv[0][::-1]))


class FakeAudio:
    def __init__(self):
        self.played = []

    def play_song(self, name, loop=True):
        self.played.append(("song", name))

    def stop_song(self):
        self.played.append(("stop", None))

    def play_speech(self, name):
        self.played.append(("speech", name))


class FakeApp:
    """Runs scenes like the engine's App: input, switch, update, draw."""

    def __init__(self, script, classic=True):
        self.screen, self.audio, self.pads = FakeScreen(), FakeAudio(), Pads()
        # (the original's recorded input needs the original's species grid)
        self.classic_species_screen = classic
        self.colony = None
        self.frame = 0
        self.scene = None
        self._next = None
        self.script = script
        self.started = None

    def switch_to(self, scene):
        self._next = scene

    def step(self):
        p = self.script[self.frame] if self.frame < len(self.script) else [0, 0, 0, 0]
        self.pads.set_frame(p)
        if self._next is not None:
            self.scene, self._next = self._next, None
            self.scene.enter()
        self.scene.update()
        self.scene.draw()
        self.frame += 1

    def run_until(self, frame):
        while self.frame <= frame:
            self.step()


def press(script, frames, buttons, player=0):
    for f in frames:
        script[f][player] |= buttons


def new_script(n=3000):
    return [[0, 0, 0, 0] for _ in range(n)]


@pytest.fixture(autouse=True)
def no_rounds(monkeypatch):
    """Record the hand-over instead of starting the real round flow."""
    def fake_start(app, state):
        app.colony = setup.create_colony(state)
        app.started = app.frame
    monkeypatch.setattr(setup, "start_first_round", fake_start)


def beginner_recording():
    """The input of the original's 1-player Beginner recording
    (ram_game_1p_beginner.trace) up to the start of the game."""
    s = new_script()
    press(s, range(300, 304), START)
    press(s, range(375, 379), START)
    press(s, [450], B)
    press(s, [527, 528], B)
    press(s, [600], B)
    press(s, [675], B)
    press(s, range(750, 757), RIGHT)
    press(s, [756], B)
    press(s, [760], RIGHT)
    press(s, [806], A | RIGHT)
    return s


def run_beginner():
    app = FakeApp(beginner_recording())
    app.switch_to(TitleScene(app))
    return app


def test_power_on_blank_then_title():
    app = run_beginner()
    app.run_until(20)
    assert app.screen.blank
    app.run_until(21)
    assert ("full_screen", ("screen_title",)) in app.screen.calls
    assert ("song", "title_theme") in app.audio.played


def test_title_draws_one_random_number_per_frame_after_254():
    app = run_beginner()
    app.run_until(274)
    rng = app.scene.state.rng
    assert rng.draws == 0
    app.run_until(449)
    assert rng.draws == 449 - 275 + 1
    app.run_until(450)                       # B: one more draw, then the menu
    assert rng.draws == 176


def test_beginner_recording_timeline():
    """Frame numbers are those at which the original's picture changes."""
    app = run_beginner()
    app.run_until(449)
    assert not app.screen.blank
    app.run_until(450)
    assert app.screen.blank                  # B pressed: the screen goes blank
    app.run_until(457)
    assert app.screen.blank and not app.screen.sprites
    app.run_until(458)                       # the player menu, cursor at 1 PLAYER
    assert "1 PLAYER" in app.screen.all_text()
    assert app.screen.sprites[0][:4] == ("gfx_title_screen", 0, 0x3C, 0x48)
    app.run_until(527)
    assert "PRESS ALL" not in app.screen.all_text()
    app.run_until(528)
    assert "PRESS ALL PLAYER BUTTONS" in app.screen.all_text()
    app.run_until(600)
    assert "BEGINNER" not in app.screen.all_text()
    app.run_until(601)
    assert "BEGINNER" in app.screen.all_text() and "PLAYER" not in app.screen.all_text()
    app.run_until(675)
    assert app.screen.blank
    app.run_until(677)
    assert app.screen.blank
    app.run_until(678)                       # colour square, blue
    assert app.screen.sprites == [("gfx_title_cursor", 0, 0x74, 0x78, 0, False)]
    app.run_until(756)
    assert app.screen.blank
    app.run_until(761)
    assert app.screen.blank
    app.run_until(762)                       # species screen, spheroid in the middle
    assert "SPHEROID" in app.screen.all_text()
    assert "ROLLDOE" in app.screen.all_text()
    nes = [sp for sp in app.screen.sprites if sp[0] != "ness_street"]   # (Ness is not NES art)
    assert len(nes) == 1 + 3                 # centre + the first three icons
    app.run_until(767)                       # the Mechtron's art arrives last
    nes = [sp for sp in app.screen.sprites if sp[0] != "ness_street"]
    assert len(nes) == 1 + 7                 # all icons but the spheroid's
    app.run_until(806)
    assert app.audio.played[-1] == ("speech", "speech_00_title_intro")
    app.run_until(835)
    assert app.audio.played[-1] == ("speech", "speech_color_blue")
    app.run_until(859)
    assert app.audio.played[-1] == ("speech", "speech_species_spheroid")
    app.run_until(900)
    assert app.started == 893                # hand-over: the round's first frame is 894
    colony = app.colony
    assert colony.difficulty is Difficulty.BEGINNER and colony.last_round == 6
    assert [p.color for p in colony.players] == list(PlayerColor.original())
    assert [p.species for p in colony.players] == [Species.SPHEROID] + [Species.MECHTRON] * 3
    assert [p.is_computer for p in colony.players] == [False, True, True, True]
    assert colony.rng is not None and colony.rng.draws == 176


def test_speech_lengths_match_the_original():
    assert speech_frames("speech_00_title_intro") == 24
    assert speech_frames("speech_color_blue") == 19
    assert speech_frames("speech_species_spheroid") == 29


def test_press_all_buttons_times_out_back_to_title():
    """The original's power-on recording (ram.trace): 2 players chosen, player 2
    never presses, so after 15 s the title comes back."""
    s = new_script()
    press(s, [600], B)                       # leaves the title
    press(s, [702], DOWN)                    # cursor to 2 PLAYERS
    press(s, [762, 763], B)                  # choose
    press(s, range(860, 864), B)             # only player 1 presses
    app = FakeApp(s)
    app.switch_to(TitleScene(app))
    app.run_until(607)
    assert app.screen.blank
    app.run_until(608)
    assert "1 PLAYER" in app.screen.all_text()
    app.run_until(703)
    assert app.screen.sprites[0][3] == 0x68  # cursor moved down on 703
    app.run_until(763)
    assert "PRESS ALL" in app.screen.all_text()
    app.run_until(1661)
    assert not app.screen.blank
    app.run_until(1662)
    assert app.screen.blank
    app.run_until(1675)
    assert app.screen.blank
    app.run_until(1676)
    assert ("full_screen", ("screen_title",)) == [c for c in app.screen.calls if c[0] == "full_screen"][-1]
    assert not app.screen.blank


def test_title_music_end_leads_to_menu():
    app = FakeApp(new_script(10))
    app.switch_to(TitleScene(app))
    app.run_until(4310)
    assert not app.screen.blank
    app.run_until(4311)
    assert app.screen.blank
    assert ("stop", None) not in app.audio.played
    app.run_until(4319)
    assert "1 PLAYER" in app.screen.all_text()


def test_menu_cursor_wraps():
    s = new_script()
    press(s, [449], UP)                      # held, but the title ignores directions
    press(s, [450], B)
    press(s, [462], UP)                      # first look at 462: wraps to 4 PLAYERS
    app = FakeApp(s)
    app.switch_to(TitleScene(app))
    app.run_until(463)
    assert app.screen.sprites[0][3] == 0x48 + 3 * 0x20


def test_two_humans_pick_in_press_order():
    s = new_script()
    press(s, [450], B)
    press(s, [462], DOWN)                    # 2 PLAYERS
    press(s, [467], A)
    press(s, [470], B)
    press(s, [471], B, player=1)             # both pressed -> difficulty at 472
    press(s, [476], DOWN)                    # look at 476: STANDARD
    press(s, [481], A)                       # chosen at 481
    # colour screen from 484; player 2 takes the first colour (blue) at 500,
    # points at the Packer when the species screen looks (504) and takes it
    # when the original looks again, 46 frames later
    press(s, [500], A, player=1)
    press(s, [504], RIGHT | UP, player=1)
    press(s, [550], B, player=1)
    app = FakeApp(s)
    app.switch_to(TitleScene(app))
    app.run_until(549)
    assert isinstance(app.scene, SpeciesPickScene) and app.scene.player == 1
    assert app.scene.species is Species.PACKER
    end = 550 + 24 + 5 + 19 + 5 + speech_frames("speech_species_packer") + 5
    app.run_until(end + 3)
    assert app.screen.blank
    app.run_until(end + 4)
    # player 1 now picks: the colour square starts at green
    assert app.screen.sprites == [("gfx_title_cursor", 0, 0x74, 0x78, 1, False)]
    p1 = end + 10
    press(s, [p1], A)
    press(s, [p1 + 4], DOWN | int(Button.LEFT))    # flapper
    press(s, [p1 + 4 + 46], A)
    app.run_until(p1 + 300)
    colony = app.colony
    assert colony.difficulty is Difficulty.STANDARD and colony.last_round == 12
    assert [p.color for p in colony.players] == [PlayerColor.GREEN, PlayerColor.BLUE,
                                                 PlayerColor.MAGENTA, PlayerColor.RED]
    assert [p.species for p in colony.players][:2] == [Species.FLAPPER, Species.PACKER]
    assert [p.is_computer for p in colony.players] == [False, False, True, True]


def test_species_walking_demo():
    """After 45 still frames the species walks: a new pose every 4 frames,
    16 poses facing each of the 4 ways, then it stands still again. While it
    walks, a button pressed between two looks is missed (as in the original).
    A pose whose art is not in sprite memory yet is skipped."""
    script = beginner_recording()
    for f in range(806, 3000):
        script[f] = [0, 0, 0, 0]
    script[808] = [A, 0, 0, 0]               # between the looks at 806 and 810: ignored
    app = FakeApp(script)
    app.switch_to(TitleScene(app))
    app.run_until(805)
    still = app.scene.objects["center"]
    poses = []
    for f in range(806, 806 + 4 * 64 + 2):
        app.run_until(f)
        poses.append(app.scene.objects["center"])
    assert app.audio.played[-1][0] != "speech"
    # The first pose's art is still being copied, so it stays still a step
    # longer (as the original does); then a new pose every 4 frames.
    assert poses[0] == still and poses[4] != still and poses[7] == poses[4]
    assert poses[64].mirrored is False and poses[192].mirrored is True    # 4th way = 2nd mirrored
    assert poses[-1] == still
