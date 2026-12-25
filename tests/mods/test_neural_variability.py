"""The ai_personalities variability setting on the Neural Champion: it only
widens the near-tie window (3 x the setting) on the shipped near-tie heads,
never draws on every head."""
from __future__ import annotations

import json
import os

import pytest

from mods.ai_personalities.strategies import genome as G
from mods.ai_personalities.strategies import neural_full as NF

PATH = os.path.join(G.PERSONALITIES_DIR, "neural.json")
with open(PATH) as _f:
    SHIPPED = json.load(_f)
HEADS = tuple(SHIPPED["near_tie_heads"])


def _check(v, width):
    s = NF.strategy_from_file(PATH, seed=1, variability=v)
    assert s.temperature == pytest.approx(-width)
    assert s.temperature <= 0                       # never temperature sampling of every head
    assert s.near_heads == HEADS
    for head in HEADS:
        assert s._temp(head) == pytest.approx(-width)
    for head in ("land", "dev", "grant", "develop"):
        if head not in HEADS:
            assert s._temp(head) == 0.0


def test_variability_zero_is_the_shipped_setting():
    _check(0.0, SHIPPED["near_tie"])


def test_default_ten_percent_is_near_tie_point_three():
    _check(0.10, 0.3)


def test_thirty_percent_is_near_tie_point_nine():
    _check(0.30, 0.9)


def test_small_variability_keeps_the_files_wider_window():
    _check(0.02, SHIPPED["near_tie"])
