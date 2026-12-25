"""The constants tools/tune_smart_ai.py found by self-play (tuned.json in this
folder), applied over the modules' own values once, when the mod is first
imported. Without the file the modules' values stand."""
from __future__ import annotations

import importlib
import json
import os

TUNED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tuned.json")


def load(path: str = TUNED) -> dict:
    """Apply the tuned constants; returns them ({} without the file)."""
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        params = json.load(f).get("params", {})
    for key, value in params.items():
        name, attr = key.split(".")
        module = importlib.import_module(f"{__package__}.{name}")
        if hasattr(module, attr):
            setattr(module, attr, value)
    return params
