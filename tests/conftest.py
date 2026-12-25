"""Shared test set-up: the tests folder is importable (tests/mods/ uses
test_town's helpers), and every test starts and ends with no mods on (the
original game), whatever an earlier test turned on."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mule_game import modding  # noqa: E402


@pytest.fixture(autouse=True)
def original_game_by_default():
    modding.deactivate()
    yield
    modding.deactivate()
