"""M.U.L.E. in modern Python.

    python main.py                       play in a window (3x)
    python main.py --scale 4 --mute
    python main.py --headless --frames 600 --pads pads.json --screenshot end.png
    python main.py --mods ness,species_pager    (play with these mods, no NORMAL/MODS choice)
    python main.py --mods golden_wampus:reward=2000:chance=5,terrain
                                                (mods with settings)
    python main.py --no-mods                    (the original game, no NORMAL/MODS choice)

After the title, windowed play asks NORMAL PLAY or MODS (when there are mods);
MODS opens the mods screen.

Keys (player 1): arrows or WASD move, Enter = A, Space / right Shift = B,
Tab = Select, P / Backspace = Start, Escape quits. Gamepads: the first one is
player 1 as well, the next ones players 2-4. Watching a 0-player game (the
watch_computers mod): + / - change the speed (1x 2x 4x 8x), Tab or P pauses.
"""
from __future__ import annotations

import argparse

from mule_game.engine.app import App, load_pads_script
from mule_game.engine.scene import Scene


class PlaceholderScene(Scene):
    """Shown when the title scene isn't written yet."""

    def enter(self):
        s = self.screen
        s.load_background_tiles("bg_font_and_summary")
        s.clear()
        s.set_palette(0, [0x01, 0x0F, 0x00, 0x30])
        s.text(6, 13, "M.U.L.E. IN PYTHON")
        s.text(5, 15, "THE TITLE SCENE IS NOT")
        s.text(5, 16, "WRITTEN YET.")


def first_scene(app: App) -> Scene:
    try:
        from mule_game.scenes.title import TitleScene
    except ModuleNotFoundError as e:
        if e.name != "mule_game.scenes.title":
            raise                   # a module the title needs is missing: show the error
        return PlaceholderScene(app)
    return TitleScene(app)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="M.U.L.E. (NES), rewritten in Python")
    ap.add_argument("--scale", type=int, default=3, help="window size: whole-number multiple of 256x240")
    ap.add_argument("--mute", action="store_true", help="no sound")
    ap.add_argument("--headless", action="store_true", help="no window, no sound; needs --frames")
    ap.add_argument("--frames", type=int, help="stop after this many frames")
    ap.add_argument("--pads", help="input script: JSON list of per-frame [p1, p2, p3, p4] button bytes")
    ap.add_argument("--screenshot", help="save the last frame as this PNG")
    ap.add_argument("--classic-species", action="store_true",
                    help="the original's 3x3 species grid even with the species pager mod (for replaying its input)")
    ap.add_argument("--mods", help="comma-separated mods to play with (folders in mods/), each with "
                                   "optional :key=value settings; skips the NORMAL PLAY / MODS choice")
    ap.add_argument("--no-mods", action="store_true",
                    help="the original game: no mods, no NORMAL PLAY / MODS choice")
    a = ap.parse_args(argv)
    if a.headless and a.frames is None:
        ap.error("--headless needs --frames")
    if a.mods is not None and a.no_mods:
        ap.error("--mods and --no-mods do not go together")
    from mule_game import modding
    known = [m.id for m in modding.discover()]
    try:
        mods, settings = modding.parse_mods_arg(a.mods) if a.mods else ([], {})
    except ValueError as e:
        ap.error(str(e))
    pads = load_pads_script(a.pads) if a.pads else None
    app = App(headless=a.headless, pads_script=pads, scale=a.scale, mute=a.mute,
              classic_species_screen=a.classic_species, mods=mods, mod_settings=settings)
    # The game starts on the title. After it comes the NORMAL PLAY / MODS
    # choice (MODS: the mods screen), unless the mods were given (or none
    # wanted), the run is headless, or there are no mods to choose from.
    app.offer_mods = a.mods is None and not a.no_mods and not a.headless and bool(known)
    app.switch_to(first_scene(app))
    app.run(a.frames)
    if a.screenshot:
        app.screenshot(a.screenshot)


if __name__ == "__main__":
    main()
