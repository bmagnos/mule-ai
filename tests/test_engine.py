"""The engine: asset loading, the NES-style screen, input and the app loop.

The two "original frame" tests compare with checksums of frames of the
original game (taken with mule-python's tools/original_game.py, power-on,
no buttons): the title screen with the walking M.U.L.E. at frames 600 and
100 (where the M.U.L.E. is partly off the left edge).
"""
import hashlib

import numpy as np
import pytest

from mule_game import assets, config
from mule_game.engine.app import App, NoAudio, load_pads_script
from mule_game.engine.input import Button
from mule_game.engine.scene import Scene
from mule_game.engine.screen import NES_RGB, Screen, char_tile

ORIGINAL_TITLE_FRAME_600 = "139c8bf5d2bff24a508a53e7ff83220cd0f5e285f850f8f9848f8a8386b4228f"
ORIGINAL_TITLE_FRAME_100 = "3cc08fefc94921b5f42b5e7767aa2e55c8c56f76c9d85eaed1df019069cc186c"


def title_screen() -> Screen:
    s = Screen()
    s.load_background_tiles("bg_title_logo")
    s.load_sprite_tiles("sprites_characters")
    s.full_screen("screen_title")
    s.set_palettes("title_screen")
    return s


def digest(rgb) -> str:
    return hashlib.sha256(np.ascontiguousarray(rgb).tobytes()).hexdigest()


# ---------------------------------------------------------------- original frames
def test_title_frame_600_matches_original():
    s = title_screen()
    s.metasprite("gfx_title_screen", 79, 98, 160, flip_x=True)
    assert digest(s.render()) == ORIGINAL_TITLE_FRAME_600


def test_title_frame_100_matches_original_with_offscreen_cells():
    s = title_screen()
    s.metasprite("gfx_title_screen", 80, -28, 160, flip_x=True)
    assert digest(s.render()) == ORIGINAL_TITLE_FRAME_100


# ---------------------------------------------------------------- assets
@pytest.mark.parametrize("name", ["screen_title", "screen_status_summary", "screen_town_shops_left",
                                  "screen_town_shops_right", "screen_blank_menu", "screen_blank_auction"])
def test_stored_screens_unpack_like_the_preview(name):
    view = assets.region(name)["view"]
    s = assets.stored_screen(name)
    rows = np.array([[int(v, 16) for v in r.split()] for r in view["unpacked_tile_rows"]])
    assert (s.tiles == rows).all()
    attr = bytes.fromhex(" ".join(view["unpacked_attributes"]))
    assert (assets.attributes_to_areas(attr) == s.area_palettes).all()


def test_pictures_match_their_description():
    for name in assets.region_names("pic_"):
        view = assets.region(name).get("view")
        if not view or "tile_rows" not in view:
            continue
        pic = assets.picture(name)
        rows = np.array([[int(v, 16) for v in r.split()] for r in view["tile_rows"]])
        assert (pic.tiles == rows).all(), name
        assert pic.palette == view["attribute"] & 3


def test_tile_sheets():
    assert assets.graphics("sprites_characters").shape == (704, 8, 8)
    assert assets.graphics("bg_title_logo").shape == (243, 8, 8)
    assert assets.graphics("bg_town_and_store").max() <= 3


def test_metasprites_and_animation_config():
    frames = assets.metasprite("gfx_map_walk")
    assert len(frames) == 6 and frames[0].width == 12 and frames[0].rows == 1
    assert assets.metasprite_at(0xF7AA) == ("gfx_map_walk", 0)
    # every frame animation.toml names exists and has something to draw
    anim = config.animation()
    for part in ("map", "town"):
        for entry in anim[part].values():
            graphics = [v for k, v in entry.items() if k.endswith("graphic")]
            for key, value in entry.items():
                if key.endswith("graphic"):
                    continue
                name = entry.get("graphic") or entry[key.replace("walking_", "") + "_graphic"]
                for frame in value if isinstance(value, list) else [value]:
                    assert assets.metasprite(name)[frame].cells, (part, key)
            assert graphics


def test_metasprite_tile_numbers_use_attribute_bits_2_3():
    cells = assets.metasprite("gfx_title_screen")[81].cells
    assert max(c.tile for c in cells) >= 512            # parts of the M.U.L.E. are in the third quarter


def test_palette_sets():
    ps = config.palette("title_screen")
    assert ps.first == 0 and len(ps.colors) == 32
    assert config.palette("store_sprites").first == 0x14
    assert config.player_colors() == (0x21, 0x2A, 0x24, 0x26)
    with pytest.raises(KeyError):
        config.palette("player_colors")


def test_text_and_samples():
    assert config.text("corral_buy") == ["BUY A MULE"]
    assert config.text_position("corral_buy") == (11, 25)
    assert config.text_position("store_messages") is None
    assert config.get("rules", "store", "price_cap") == 250
    smp = assets.sample("speech_color_blue")
    assert smp.rate == 5000 and smp.levels.max() <= 15


# ---------------------------------------------------------------- screen
def blank_screen() -> Screen:
    s = Screen()
    s.load_background_tiles("bg_font_and_summary")
    s.load_sprite_tiles("sprites_characters")
    s.set_palette(0, [0x01, 0x0F, 0x16, 0x30])
    s.set_palette(4, [0x01, 0x0F, 0x2A, 0x30])
    s.set_palette(5, [0x01, 0x21, 0x24, 0x26])
    return s


def test_font_is_ascii_minus_0x20():
    assert char_tile(" ") == 0 and char_tile("A") == 0x21 and char_tile("0") == 0x10
    assert char_tile("a") == 0x21
    with pytest.raises(ValueError):
        char_tile("~")


def test_text_line_break_number_and_escape():
    s = blank_screen()
    s.text(2, 3, "HI^THERE", palette=1)
    assert [s.tile_at(c, 3) for c in (2, 3)] == [0x28, 0x29]
    assert s.tile_at(2, 4) == char_tile("T")
    assert s.area_palette(2, 3) == 1
    s.number(10, 5, 42, digits=4)
    assert [s.tile_at(c, 5) for c in range(10, 14)] == [0, 0, 0x14, 0x12]
    s.text(0, 6, "{5E}")
    assert s.tile_at(0, 6) == 0x3E


def test_backdrop_shows_through_pixel_zero_and_palette_mirror():
    s = blank_screen()
    s.clear()
    assert (s.render_indices() == 0x01).all()
    s.set_colors(16, [0x2C])                 # sprite palette entry 0 is the backdrop too
    assert (s.render_indices() == 0x2C).all()


def test_fade_and_hide():
    s = blank_screen()
    s.set_colors(0, [0x30])
    s.fade(1)
    assert (s.render_indices() == 0x20).all()
    s.fade(4)
    assert (s.render_indices() == 0x0F).all()
    s.fade(0)
    s.visible = False
    assert (s.render_indices() == 0x30).all()


def opaque_tile(sheet, min_pixels=64):
    return next(i for i in range(len(sheet)) if (sheet[i] != 0).sum() >= min_pixels)


def test_sprite_order_priority_and_flip():
    s = blank_screen()
    s.clear()
    sheet = assets.graphics("sprites_characters")
    t = next(i for i in range(len(sheet)) if (sheet[i] != 0).all())
    s.sprite(40, 40, t, palette=0)
    s.sprite(44, 40, t, palette=1)          # added later: behind the first one
    idx = s.render_indices()
    assert idx[40, 40] == s.colors[16 + sheet[t][0, 0]]
    assert idx[40, 46] == s.colors[16 + sheet[t][0, 6]]   # first sprite in front
    assert idx[40, 50] == s.colors[20 + sheet[t][0, 6]]
    # a "behind" sprite is hidden by opaque background
    s.clear()
    s.put_tile(10, 10, char_tile("#"))
    s.sprite(80, 80, t, behind=True)
    bg = s._background()
    idx = s.render_indices()
    for dy in range(8):
        for dx in range(8):
            want = s.colors[bg[80 + dy, 80 + dx]] if bg[80 + dy, 80 + dx] else s.colors[16 + sheet[t][dy, dx]]
            assert idx[80 + dy, 80 + dx] == want
    # flipping
    s.clear_sprites()
    s.sprite(0, 100, t, flip_x=True, flip_y=True)
    assert s.render_indices()[100, 0] == s.colors[16 + sheet[t][7, 7]]


def test_eight_sprites_per_line():
    s = blank_screen()
    s.clear()
    sheet = assets.graphics("sprites_characters")
    t = next(i for i in range(len(sheet)) if (sheet[i] != 0).all())
    for k in range(9):
        s.sprite(k * 10, 50, t)
    assert s.render_indices()[50, 80] == s.colors[0]          # the ninth is dropped
    s.sprite_limits = False
    assert s.render_indices()[50, 80] != s.colors[0]


def test_scroll_shows_second_screen_and_wraps():
    s = blank_screen()
    s.clear()
    s.put_tile(32, 0, char_tile("#"))
    s.scroll(256)
    assert (s.render_indices()[:8, :8] != 0x01).any()
    s.scroll(256 + 248)                 # columns 63, then 0 ...
    assert (s.render_indices()[:8, 8:16] == 0x01).all()


def test_metasprite_stands_on_y_and_flips():
    s = blank_screen()
    s.metasprite("gfx_map_walk", 0, 100, 120)
    xs = sorted(sp[0] for sp in s.sprites)
    ys = {sp[1] for sp in s.sprites}
    assert xs == [100, 108] and ys == {113}           # one row of 8: rows 113..120
    s.clear_sprites()
    s.metasprite("gfx_map_walk", 0, 100, 120, flip_x=True)
    assert [sp[0] for sp in s.sprites] == [108, 100] and all(sp[4] for sp in s.sprites)
    s.clear_sprites()
    s.metasprite("gfx_map_walk", 0, -4, 120)          # off the left edge: that cell is left out
    assert [sp[0] for sp in s.sprites] == [4]


def test_snapshot_restore():
    s = title_screen()
    before = digest(s.render())
    snap = s.snapshot()
    s.text(0, 0, "POP-UP")
    s.set_palette(0, [0x30, 0x30, 0x30, 0x30])
    assert digest(s.render()) != before
    s.restore(snap)
    assert digest(s.render()) == before


def test_render_is_rgb():
    rgb = title_screen().render()
    assert rgb.shape == (240, 256, 3) and rgb.dtype == np.uint8
    assert tuple(rgb[0, 0]) == tuple(NES_RGB[0x01])


# ---------------------------------------------------------------- app
class Recorder(Scene):
    def __init__(self, app, log, name, then=None):
        super().__init__(app)
        self.log, self.name, self.then = log, name, then

    def enter(self):
        self.log.append((self.app.frame, self.name, "enter"))

    def leave(self):
        self.log.append((self.app.frame, self.name, "leave"))

    def script(self):
        yield from self.wait_for_button(Button.A)
        self.log.append((self.app.frame, self.name, "A"))
        if self.then:
            self.app.switch_to(self.then)

    def draw(self):
        self.log.append((self.app.frame, self.name, "draw"))


def test_headless_frame_order_and_pads_script():
    pads = [[0, 0, 0, 0]] * 3 + [[Button.A, 0, 0, 0]] + [[0, 0, 0, 0]] * 3
    app = App(headless=True, pads_script=pads)
    log = []
    second = Recorder(app, log, "second")
    app.switch_to(Recorder(app, log, "first", then=second))
    app.run(frames=6)
    assert app.frame == 6
    assert log[0] == (0, "first", "enter")
    assert (3, "first", "A") in log
    assert log.index((4, "first", "leave")) < log.index((4, "second", "enter")) < log.index((4, "second", "draw"))
    assert len(app.last_samples) > 0


def test_run_until_and_screenshot(tmp_path):
    app = App(headless=True)
    app.switch_to(Scene(app))
    assert app.run_until(lambda: app.frame == 10) == 10
    path = tmp_path / "shot.png"
    app.screenshot(str(path))
    from PIL import Image
    assert Image.open(path).size == (256, 240)


def test_audio_stub_falls_back_to_silence():
    class Stub:
        def samples_for_frame(self):
            raise NotImplementedError
    app = App(headless=True)
    app.audio = Stub()
    app.step()
    assert isinstance(app.audio, NoAudio)


def test_pads_script_files(tmp_path):
    p = tmp_path / "pads.txt"
    p.write_text("0x80 0 0 0\n$01\n# comment\n4,8\n")
    assert load_pads_script(str(p)) == [[0x80, 0, 0, 0], [1], [4, 8]]
    j = tmp_path / "pads.json"
    j.write_text("[[128, 0], 1]")
    assert load_pads_script(str(j)) == [[128, 0], [1]]


def test_bonzoid_town_frames():
    # the Bonzoid's walking frames ($EBF8-$ECAD) sit between the pictures
    assert assets.metasprite_at(0xEBF8) == ("gfx_bonzoid_town", 0)
    assert assets.metasprite_at(0xECA0) == ("gfx_bonzoid_town", 12)
    bonzoid = assets.metasprite("gfx_bonzoid_town")[0]
    assert (bonzoid.width, bonzoid.height, len(bonzoid.cells)) == (16, 24, 6)
    assert config.animation()["town"]["bonzoid"]["graphic"] == "gfx_bonzoid_town"
    s = blank_screen()
    s.metasprite("gfx_bonzoid_town", 0, 100, 100)
    assert len(s.sprites) == 6


def test_metasprite_left_edge_rule():
    # the original leaves out a cell whose left edge is off screen (x < 0),
    # and draws one starting exactly at x = 0
    s = blank_screen()
    s.metasprite("gfx_map_walk", 0, -8, 120)
    assert [sp[0] for sp in s.sprites] == [0]
    s.clear_sprites()
    s.metasprite("gfx_map_walk", 0, -2, 120)
    assert [sp[0] for sp in s.sprites] == [6]


class Counter(Scene):
    select_pauses = True

    def __init__(self, app):
        super().__init__(app)
        self.updates = 0
        self.presses = []

    def update(self):
        self.updates += 1
        if self.pads.pressed(0, Button.A):
            self.presses.append(self.app.frame)


def test_select_pauses_until_a_button_and_eats_that_press():
    S, A_ = int(Button.SELECT), int(Button.A)
    pads = [0] * 5 + [S | int(Button.B)] + [S] * 10 + [0] * 4 + [A_] * 3 + [0] * 5
    app = App(headless=True, pads_script=pads)
    scene = Counter(app)
    app.switch_to(scene)
    app.run(frames=5)
    assert (scene.updates, app.frame) == (5, 5)
    app.run(frames=15)                        # Select pressed at 5: paused until the A at 20
    assert app.paused and scene.updates == 5 and app.frame == 5
    assert app.power_on_frames == 20
    app.run(frames=1)                         # A ends the pause, the game goes on ...
    assert not app.paused and scene.updates == 6 and app.frame == 6
    app.run(frames=7)
    assert scene.presses == []                # ... and that A press is not seen (not later either)
    # held directions don't end it; a second Select does
    app.pads_script += [S] + [int(Button.LEFT)] * 3 + [S] + [0]
    app.run(frames=4)
    assert app.paused
    app.run(frames=2)
    assert not app.paused


def test_select_pause_is_off_unless_the_scene_reads_input_that_way():
    app = App(headless=True, pads_script=[0, int(Button.SELECT), 0])
    app.switch_to(Scene(app))
    app.run(frames=3)
    assert not app.paused and app.frame == 3


def test_select_pause_only_for_humans_and_where_the_scene_allows():
    S = int(Button.SELECT)
    app = App(headless=True, pads_script=[[0, 0]] + [[0, S]] * 3)
    app.switch_to(Counter(app))
    app.run(frames=4)                         # player 2 is not human (1 human by default)
    assert not app.paused and app.frame == 4
    app = App(headless=True, pads_script=[0, S, 0])
    scene = Counter(app)
    scene.select_pauses = False
    app.switch_to(scene)
    app.run(frames=3)
    assert not app.paused and scene.updates == 3


def test_pads_read_remembers_the_last_look():
    """The original's read_joypad: A/B/Select/Start count only if they were
    up at the previous look (not the previous frame); directions while held."""
    from mule_game.engine.input import Pads
    pads = Pads()
    pads.set_frame([0x80 | 0x08])
    assert pads.read(0) == 0x88              # A new, Up held
    pads.set_frame([0x80 | 0x08])
    pads.set_frame([0x80 | 0x08])
    assert pads.read(0) == 0x08              # A still held since the last look
    pads.set_frame([0])                      # let go and press again between looks
    pads.set_frame([0x80])
    assert pads.read(0) == 0x00              # the tap is missed: held at both looks
    pads.set_frame([0])
    assert pads.peek(0) == 0 and pads.read(0) == 0
    pads.set_frame([0x40])
    assert pads.read(0) == 0x40


def test_scenes_that_do_not_read_count_as_reading_every_frame():
    from mule_game.engine.app import App
    from mule_game.engine.scene import Scene
    app = App(headless=True, pads_script=[[0x80, 0, 0, 0]] * 3 + [[0, 0, 0, 0]])
    app.switch_to(Scene(app))
    app.run(frames=2)
    assert app.pads.last_read[0] == 0x80     # A was seen held: not new at the next read
    app.step()
    assert app.pads.read(0) == 0


def test_a_changed_background_is_never_shown_from_the_old_frame():
    """The frame cache must notice every new background picture. Keyed by
    the picture's id(), a rebuilt picture that got the freed old one's id
    brought back the old frame (watching at 8x left SURPLUS off the screen)."""
    import random
    s = Screen()
    s.load_background_tiles("bg_font_and_summary")
    s.set_palette(0, [0x0F, 0x30, 0x30, 0x30])
    rng = random.Random(1)
    for _ in range(300):
        s.render()
        for _ in range(rng.randrange(1, 4)):    # (frames not shown: rebuilt, freed, its id free again)
            s.text(rng.randrange(30), rng.randrange(28), rng.choice("ABCDEFGH"))
            s._background()
        expected = np.take(NES_RGB, s.render_indices(), axis=0)
        assert (s.render() == expected).all()
