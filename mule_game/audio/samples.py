"""Digitized sounds: the speech and the event noises.

The original stores 22 recordings at 4 bits per sample and plays one by
writing each 4-bit value, times 8, straight to the sound chip's output level,
in a timed loop: one value every 366 CPU clocks (about 4,890 per second).
While it does that the rest of the game stands still: the picture, the
timers and the music sequencer all freeze until the recording ends (the frame
interrupt still comes, and costs the loop about 68 clocks a frame).  When a
recording ends, the output level stays at its last value.
"""
from __future__ import annotations

import json
import os
import wave
from dataclasses import dataclass

import numpy as np


SOUND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "rom", "assets", "sound")
CLOCKS_PER_VALUE = 366          # the playback loop's period
FRAME_INTERRUPT_CLOCKS = 68     # the loop is held up this long once per frame
LEVEL_PER_STEP = 8              # a 4-bit value v is output as level 8*v (0-120)
WAV_STEP = 17                   # the WAV files store v as 17*v
CONSOLE_CLOCKS_PER_FRAME = 29780.5
START_OFFSET_CLOCKS = 0.1 * CONSOLE_CLOCKS_PER_FRAME


@dataclass(frozen=True)
class Recording:
    name: str
    levels: np.ndarray           # output level of each value, 0-120

    @property
    def frames(self) -> int:
        """Frames the original's game loses while this plays: the number of
        frame ticks that pass before the game runs again.  The game's event
        code starts a recording early in its frame (about a tenth of the way
        in); measured against the original this gives the exact count."""
        clocks = START_OFFSET_CLOCKS + len(self.levels) * CLOCKS_PER_VALUE
        return int(clocks // (CONSOLE_CLOCKS_PER_FRAME - FRAME_INTERRUPT_CLOCKS))


def load_recordings() -> dict[str, Recording]:
    with open(os.path.join(SOUND_DIR, "samples.json"), encoding="utf-8") as f:
        regions = json.load(f)["regions"]
    out = {}
    for region in regions:
        with wave.open(os.path.join(SOUND_DIR, region["wav"]), "rb") as w:
            raw = np.frombuffer(w.readframes(w.getnframes()), dtype=np.uint8)
        levels = (raw.astype(np.int64) // WAV_STEP) * LEVEL_PER_STEP
        out[region["name"]] = Recording(region["name"], levels)
    return out


class RecordingPlayer:
    """Plays recordings one after another (a second request waits for the
    first, as the original could never play two at once)."""

    def __init__(self, recordings: dict[str, Recording]):
        self.recordings = recordings
        self.queue: list[Recording] = []
        self._at = 0                 # next value of queue[0]
        self._next_clock = 0.0       # when it is output, in clocks from the frame start

    @property
    def playing(self) -> Recording | None:
        return self.queue[0] if self.queue else None

    def start(self, name: str) -> None:
        if not self.queue:
            self._at, self._next_clock = 0, 0.0
        self.queue.append(self.recordings[name])

    def stop(self) -> None:
        self.queue.clear()

    def frame_changes(self, span: float) -> list[tuple[float, int]]:
        """The (clock, level) output changes during the next frame of span clocks."""
        if not self.queue:
            return []
        changes = []
        t = self._next_clock + FRAME_INTERRUPT_CLOCKS
        while self.queue and t < span:
            rec = self.queue[0]
            changes.append((t, int(rec.levels[self._at])))
            self._at += 1
            t += CLOCKS_PER_VALUE
            if self._at >= len(rec.levels):
                self.queue.pop(0)
                self._at = 0
        self._next_clock = t - span
        return changes
