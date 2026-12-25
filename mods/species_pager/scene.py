"""The pager species screen (replaces setup.SpeciesPickScene, the
original's 3x3 grid)."""
from __future__ import annotations

from typing import Iterator

import numpy as np

from mule_game import modding
from mule_game.engine.input import Button
from mule_game.engine.screen import ImageFrame, register_image_set
from mule_game.scenes.setup import (
    A_OR_B, COLOR_PALETTES, LOAD_SPECIES_SCREEN_FRAMES, SPECIES_STILL_FRAMES, WALK_STEP_FRAMES,
    WALK_STEPS_PER_DIRECTION, SetupState, SpeciesPickScene, character_frame, description_lines)
from mule_game.world.model import Species

# One character at a time, twice the size of its sprite, centred; Left/Right
# page through them in this order (a ring): the original's eight, then the
# species of other mods.
FIGURE_SCALE = 2
FIGURE_X = 0x80 - 8 * FIGURE_SCALE       # left edge of a 16-pixel-wide figure, centred
FIGURE_BOTTOM = 0x77                     # the figure stands on this pixel row
HEADER = (8, 3, "PICK YOUR SPECIES")
# The paging arrows: white triangles, drawn twice their size either side
# of the figure, level with its middle.
ARROWS = "pager_arrows"
ARROW_SCALE = 2
ARROW_LEFT_X, ARROW_RIGHT_X, ARROW_BOTTOM = 0x5A, 0x9E, 0x63
PAGE_NUMBER_ROW = 24
NAME_ROW, DESCRIPTION_ROW = 17, 18
PAGE_REPEAT_DELAY = 24                   # holding Left/Right pages again after this ...
PAGE_REPEAT_INTERVAL = 12                # ... and then every this many frames


def species_pages() -> tuple:
    """The pages: the original's eight species, then any added by mods."""
    return tuple(Species) + modding.extra_species()


def _arrow_frames() -> list[ImageFrame]:
    rows = 7
    left = np.zeros((rows, 4, 4), np.uint8)
    for r in range(rows):
        width = 4 - abs(r - rows // 2)          # 1, 2, 3, 4, 3, 2, 1
        left[r, 4 - width:] = (0xFF, 0xFE, 0xFF, 0xFF)
    return [ImageFrame(left), ImageFrame(np.ascontiguousarray(left[:, ::-1]))]


register_image_set(ARROWS, _arrow_frames())


class PagerSpeciesPickScene(SpeciesPickScene):
    """One human chooses a species and confirms with A or B.

    One character at a time stands in the middle, twice its sprite size, in
    the player's colour (a full-colour mod species in its own colours), with
    its name and description below; Left and Right page to the previous /
    next (wrapping around; held, they page again after a moment). A new
    page's character stands still for 3/4 s, then walks facing each way in
    turn for about a second each (a new pose every 4 frames), then starts
    over."""

    def __init__(self, app, state: SetupState, player: int):
        super().__init__(app, state, player)
        self.pages = species_pages()
        self.page = 0
        self.pose = (0, 0)                  # (facing 0-3, walking pose 0-7)
        self.shown_frames = 0
        self.held_frames = 0

    def script(self):
        # The colour screen blanked on the frame of the press; 3 more blank
        # frames, then the screen comes up.
        yield from self.stay_blank(LOAD_SPECIES_SCREEN_FRAMES - 3)
        self.show_page(0)
        self.select_pauses = True        # read through the pausing input routine
        yield from self.choose_species()
        self.select_pauses = False
        yield from self.announce()
        self.finish()

    # --- the screen
    def show_page(self, page: int) -> None:
        self.page = page % len(self.pages)
        self.species = self.pages[self.page]
        self.shown_frames = 0
        self.pose = (0, 0)
        s = self.screen
        self.show_menu_screen(COLOR_PALETTES[self.color])
        s.text(*HEADER)
        name = self.species.name
        s.text((33 - len(name)) // 2, NAME_ROW, name)
        for i, line in enumerate(description_lines(self.species)):
            s.text(0, DESCRIPTION_ROW + i, line)
        number = f"{self.page + 1}/{len(self.pages)}"
        s.text((33 - len(number)) // 2, PAGE_NUMBER_ROW, number)
        s.text(8, 26, "PRESS YOUR BUTTON")
        s.text(12, 27, "TO SELECT")

    def draw(self) -> None:
        super().draw()
        if self.species is not None and self.screen.visible:
            facing, step = self.pose
            added = modding.mod_species(self.species)
            if added is not None:
                name, frame, mirrored = added.pose(facing, step)
            else:
                name, frame, mirrored = character_frame(int(self.species), facing, step)
            self.screen.scaled_metasprite(name, frame, FIGURE_X, FIGURE_BOTTOM, FIGURE_SCALE,
                                          palette=3, flip_x=mirrored)
            self.screen.image(ARROWS, 0, ARROW_LEFT_X, ARROW_BOTTOM, scale=ARROW_SCALE)
            self.screen.image(ARROWS, 1, ARROW_RIGHT_X, ARROW_BOTTOM, scale=ARROW_SCALE)

    def animate(self) -> None:
        """Still for SPECIES_STILL_FRAMES, then 16 poses facing each way."""
        t = self.shown_frames % (SPECIES_STILL_FRAMES + 4 * WALK_STEPS_PER_DIRECTION * WALK_STEP_FRAMES)
        if t < SPECIES_STILL_FRAMES:
            self.pose = (0, 0)
        elif (t - SPECIES_STILL_FRAMES) % WALK_STEP_FRAMES == 0:
            k = (t - SPECIES_STILL_FRAMES) // WALK_STEP_FRAMES
            self.pose = (k // WALK_STEPS_PER_DIRECTION, self.walking_pose())

    # --- choosing
    def choose_species(self) -> Iterator[None]:
        """Returns on the frame A or B takes the shown species."""
        while True:
            buttons = self.controller.look(self.player)
            if buttons & A_OR_B:
                return
            step = self.page_step()
            if step:
                self.show_page(self.page + step)
            self.animate()
            yield
            self.shown_frames += 1

    def page_step(self) -> int:
        """-1 / +1 when Left / Right is newly pressed, or held long enough to
        repeat; else 0."""
        pads, p = self.pads, self.player
        for button, step in ((Button.LEFT, -1), (Button.RIGHT, 1)):
            if pads.pressed(p, button):
                self.held_frames = 0
                return step
            if pads.held(p, button):
                self.held_frames += 1
                late = self.held_frames - PAGE_REPEAT_DELAY
                return step if late >= 0 and late % PAGE_REPEAT_INTERVAL == 0 else 0
        self.held_frames = 0
        return 0
