"""NORMAL PLAY or MODS (not in the original game): in windowed play, when
there are mods to choose from, this small menu comes between the title and
the player menu, drawn like the original's own menus (same screen, font,
arrow and controller timing as the player-count and difficulty menus).

* NORMAL PLAY: the original game, with no mods on (the mods chosen last time
  stay saved for next time), straight on to the player menu.
* MODS: the mods screen (scenes/mods_screen.py); its PLAY / Start goes on to
  the player menu with the mods chosen, its B comes back here.

The choice is remembered (``start`` in ``modding.SETTINGS_FILE``) and is the
highlighted item next time. Headless runs, and runs with ``--mods`` or
``--no-mods``, never show this menu (``App.offer_mods`` is off): the title
goes straight to the player menu as in the original.
"""
from __future__ import annotations

from .. import modding
from ..engine.input import Button
from .setup import (A_OR_B, LOAD_MENU_FRAMES, MENU_INPUT_INTERVAL, MENU_PALETTE, MenuScene,
                    PlayerCountScene, SetupState)

NORMAL, MODS = 0, 1


def after_title(app, state: SetupState):
    """The scene the title hands over to: this menu if the app offers mods,
    else (as in the original) the player menu."""
    if getattr(app, "offer_mods", False):
        return StartChoiceScene(app, state)
    return PlayerCountScene(app, state)


class StartChoiceScene(MenuScene):
    ITEMS = ("NORMAL PLAY", "MODS")
    CHOOSE = A_OR_B | Button.START        # (Start as well: it is the mods screen's PLAY)

    def __init__(self, app, state: SetupState, cursor: int | None = None,
                 settings_path: str | None = None):
        super().__init__(app, state)
        self.settings_path = settings_path or getattr(app, "mods_settings_path", modding.SETTINGS_FILE)
        if cursor is None:
            cursor = MODS if modding.load_start(self.settings_path) == modding.START_MODS else NORMAL
        self.cursor = cursor

    def script(self):
        # (as the player menu: the screen comes up blank while the font loads)
        yield from self.stay_blank(LOAD_MENU_FRAMES - 1, last_frame=self.place_cursor)
        self.show_menu_screen(MENU_PALETTE)
        self.draw_items()
        yield from self.choose(first_look_in=MENU_INPUT_INTERVAL - 1)
        mods = self.cursor == MODS
        try:
            modding.save_start(modding.START_MODS if mods else modding.START_NORMAL, self.settings_path)
        except OSError:
            pass                              # (a read-only folder: just not remembered)
        self.blank()
        if mods:
            self.app.switch_to(self.mods_screen())
        else:
            self.app.set_mods([])             # the original game
            self.app.switch_to(PlayerCountScene(self.app, self.state))

    def mods_screen(self):
        from .mods_screen import ModsScene
        app, state = self.app, self.state
        return ModsScene(app, then=lambda: PlayerCountScene(app, state),
                         back=lambda: StartChoiceScene(app, state, cursor=MODS,
                                                       settings_path=self.settings_path),
                         settings_path=self.settings_path, restart_clock=False)
