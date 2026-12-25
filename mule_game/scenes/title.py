"""The title screen: "Mindscape presents M.U.L.E.", the copyright lines, the
title music, and a M.U.L.E. walking across the screen from left to right,
again and again.

A or B on controller 1 (accepted after the first 254 frames), or the end of
the music, leads to the player menu (scenes/setup.py). There is no demo.
(In windowed play with mods to choose from, a NORMAL PLAY / MODS menu comes
first: scenes/start_choice.py.)

While the title waits for the button it draws one random number per frame,
as the original does, so the colony's random numbers depend on how long the
title was shown (the same frame count gives the same game).
"""
from __future__ import annotations

from .setup import A_OR_B, MULE_SPRITE_SET, SetupScene, SetupState

POWER_ON_BLANK_FRAMES = 21   # the original shows only the backdrop while it starts up
IGNORE_BUTTONS_FRAMES = 254  # the title ignores the buttons (and draws no numbers) this long
TITLE_THEME_FRAMES = 4290    # the title music's length; when it ends, the menu comes
WALKER_STEP_FRAMES = 8       # the M.U.L.E. moves 2 pixels every 8 frames
WALKER_STEP_PIXELS = 2
WALKER_START_X = -48         # it enters from the left ...
WALKER_END_X = 256           # ... and starts again once it is past the right edge
WALKER_Y = 0xA0
WALKER_FACING = 3            # facing right
CLOCK_AT_TITLE = 2           # the original's animation clock when the title first shows


def new_random_generator():
    """The original's random-number generator as it is when the title starts."""
    from ..world.rng import Random
    return Random.power_on()


def draw_random_number(generator) -> None:
    generator.next_byte()


class TitleScene(SetupScene):
    def __init__(self, app, state: SetupState | None = None, blank_frames: int = POWER_ON_BLANK_FRAMES):
        power_on = state is None
        if state is None:
            state = SetupState(rng=getattr(app, "rng", None) or new_random_generator())
        super().__init__(app, state)
        self.power_on = power_on
        self.shown_for = -1
        self.blank_frames = blank_frames
        self.walker_x = WALKER_START_X
        app.watching = False          # (a mod's 0 PLAYERS: a watched game is over)

    def script(self):
        if self.power_on:
            self.screen.set_palette(0, [0x00, 0x00, 0x00, 0x00])   # grey backdrop at power-on
        self.state.art.reset()                 # the title reloads the sprite art
        yield from self.stay_blank(self.blank_frames, last_frame=self.walker_enters)
        if self.power_on:
            self.state.clock = CLOCK_AT_TITLE
        self.show_title()
        if self.audio is not None:
            self.audio.play_song("title_theme", loop=False)

        self.shown_for = shown_for = 0
        music_over = False
        while True:
            if shown_for >= IGNORE_BUTTONS_FRAMES:
                draw_random_number(self.state.rng)
                if shown_for >= TITLE_THEME_FRAMES:
                    music_over = True
                    break
                if self.controller.look(0) & A_OR_B:
                    break
            if shown_for % WALKER_STEP_FRAMES == WALKER_STEP_FRAMES - 1:
                self.walker_steps()
            shown_for += 1
            self.shown_for = shown_for
            yield

        if not music_over and self.audio is not None:
            self.audio.stop_song()
        self.blank()
        from .start_choice import after_title    # (the player menu; in windowed play
        self.app.switch_to(after_title(self.app, self.state))   # with mods: NORMAL PLAY / MODS first)

    def show_title(self) -> None:
        self.screen.load_background_tiles("bg_title_logo")
        self.screen.load_sprite_tiles("sprites_characters")
        self.screen.full_screen("screen_title")
        self.screen.set_palettes("title_screen")
        self.screen.visible = True

    # The walking M.U.L.E.
    def walker_enters(self) -> None:
        if self.power_on:
            self.state.clock = CLOCK_AT_TITLE - 1
        self.walker_x = WALKER_START_X
        # The picture comes on now; the title's colours take one of the
        # frame's two art copies.
        self.state.art.start_frame(picture_on=True)
        self.state.art.copied_this_frame = 1
        self.walker_steps()

    def walker_steps(self) -> None:
        if self.walker_x >= WALKER_END_X:
            self.walker_x = WALKER_START_X
        self.walker_x += WALKER_STEP_PIXELS
        self.place_character("walker", MULE_SPRITE_SET, WALKER_FACING, self.walking_pose(),
                             self.walker_x, WALKER_Y, slot=1)
