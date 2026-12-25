"""The simulation tools' processes at a low priority (they only use spare CPU).

On 64-bit Windows the process handle must be typed as a pointer: ctypes'
default int return type cuts the pseudo-handle (-1) and SetPriorityClass
fails silently - the tools then ran at normal priority."""
from __future__ import annotations

import os

_CLASSES = {"idle": 0x40, "below": 0x4000}


def set_priority(level: str = "below") -> bool:
    """This process at ``level`` ("below" normal or "idle"); True if it took."""
    try:
        if os.name == "nt":
            import ctypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            k.SetPriorityClass.restype = ctypes.c_int
            return bool(k.SetPriorityClass(k.GetCurrentProcess(), _CLASSES[level]))
        os.nice(19 if level == "idle" else 10)
        return True
    except Exception:                                   # noqa: BLE001
        return False
