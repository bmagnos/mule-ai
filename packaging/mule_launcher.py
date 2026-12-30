"""Entry point of the installed game (MULE.exe, built by packaging/mule.spec).

The same as ``python main.py`` but for a windowed app with no console: what
the game prints goes to %APPDATA%\\MULE\\mule.log, the window gets the
M.U.L.E. icon, and a crash shows a message box instead of vanishing.
"""
from __future__ import annotations

import os
import sys
import traceback

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")


def _user_dir() -> str:
    d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "MULE")
    os.makedirs(d, exist_ok=True)
    return d


def _resource(*parts: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, *parts)


def _set_window_icon() -> None:
    try:
        import pygame
        from PIL import Image
        im = Image.open(_resource("packaging", "mule.ico"))
        im = im.convert("RGBA")
        pygame.display.init()
        pygame.display.set_icon(pygame.image.frombytes(im.tobytes(), im.size, "RGBA"))
    except Exception:                                   # noqa: BLE001 - cosmetic only
        traceback.print_exc()


def _message_box(text: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "M.U.L.E.", 0x10)
    except Exception:                                   # noqa: BLE001
        pass


_running = None


def _mark_running() -> None:
    """Tell the installer the game is open (AppMutex in packaging/mule.iss), so
    an update or a removal asks to close it first instead of failing on files
    in use. Windows drops the mark when the game ends."""
    global _running
    try:
        import ctypes
        _running = ctypes.windll.kernel32.CreateMutexW(
            None, False, "MULE-5751122D-298C-4417-A25B-BFABC69CF658")
    except Exception:                                   # noqa: BLE001 - not Windows
        pass


def self_test() -> int:
    """``MULE.exe --self-test``: check the bundle (used by the release build)."""
    from mule_game import modding
    from mule_game.sim import c_engine
    mods = [m.id for m in modding.discover()]
    ok = c_engine.available()
    print(f"frozen={getattr(sys, 'frozen', False)} mods={len(mods)} ({', '.join(mods)})")
    print(f"settings file: {modding.SETTINGS_FILE}")
    print("C engine: " + ("loaded" if ok else f"NOT loaded: {c_engine.unavailable_reason()}"))
    for info in modding.discover():                      # every mod's code imports
        modding._import(info, modding.MODS_DIR)
    print("self-test " + ("passed" if ok and mods else "FAILED"))
    return 0 if ok and mods else 1


def run() -> None:
    log_path = os.path.join(_user_dir(), "mule.log")
    if sys.stdout is None or sys.stderr is None:        # windowed: no console
        log = open(log_path, "w", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    if not getattr(sys, "frozen", False):               # run from a checkout
        sys.path.insert(0, _resource())
    try:
        if "--self-test" in sys.argv:
            sys.exit(self_test())
        import main
        if "--headless" not in sys.argv:
            if getattr(sys, "frozen", False):
                _mark_running()
            _set_window_icon()
        main.main()
    except SystemExit:
        raise
    except BaseException:                               # noqa: BLE001
        traceback.print_exc()
        sys.stderr.flush()
        if "--self-test" not in sys.argv and "--headless" not in sys.argv:
            _message_box("M.U.L.E. stopped with an error.\n\nDetails are in\n" + log_path)
        sys.exit(1)


if __name__ == "__main__":
    run()
