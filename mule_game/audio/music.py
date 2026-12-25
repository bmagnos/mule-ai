"""The three songs and the sequencer that plays them, as the original does.

A song has three note streams: one "square" stream played by both pulse
voices (the second voice twelve semitones higher), one triangle stream and
one noise (drum) stream that all three songs share.  A stream is a list of
(note, length) byte pairs:

* note 0 is a rest; note $FF jumps back to the start of the stream;
* the length byte selects a duration from ``note_lengths`` (frames), and the
  same byte, used as the voice's length index, makes the note stop sounding by
  itself after exactly that time; length $FF ends the song.

When any voice reaches the end of the song the whole song stops: all four
voices are silenced.  In the three songs the triangle stream ends first (the
square streams would loop), so each song plays once.

How each voice plays a note (the original's choices):

* pulses: 12.5 % duty, constant volume 7 (8 for notes >= $80), sweep off.  A
  rest sets volume 0.  Notes whose period is over $3FF are muted by the sweep
  unit, as on the console.
* triangle: the note sounds for twice its length in quarter frames (half its
  length in frames); lengths of 64 frames and more hold until the next note.
* noise: the note byte gives the noise pitch (and short mode in bit 7); every
  note, rests included, restarts a fast-decaying envelope.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from .synth import Synth

MUSIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "rom", "assets", "music")
SONG_NAMES = ("title_theme", "status_screen_theme", "round_start_theme")
SECOND_PULSE_TRANSPOSE = 12
END_OF_STREAM = 0xFF


def _read(name: str) -> dict:
    with open(os.path.join(MUSIC_DIR, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def _region_bytes(region: dict) -> bytes:
    return bytes.fromhex(" ".join(region["bytes"]))


@dataclass
class SongData:
    """The note data of all songs: one address space (streams of different
    songs run on into each other's bytes) plus where each stream starts."""
    memory: dict[int, int] = field(default_factory=dict)
    starts: dict[str, int] = field(default_factory=dict)
    period_bytes: bytes = b""        # the period table, two bytes per note
    note_frames: bytes = b""         # note duration in frames, by length byte

    @classmethod
    def load(cls) -> "SongData":
        data = cls()
        tables = {r["name"]: r for r in _read("note_tables")["regions"]}
        data.period_bytes = _region_bytes(tables["note_periods"])
        data.note_frames = _region_bytes(tables["note_lengths"])
        region_at: dict[str, int] = {}
        views = {}
        for song in SONG_NAMES:
            doc = _read(song)
            for region in doc["regions"]:
                address = int(region["address"].lstrip("$"), 16)
                region_at[region["name"]] = address
                for i, b in enumerate(_region_bytes(region)):
                    data.memory[address + i] = b
            views[song] = doc["view"]
        for song, view in views.items():
            for voice, info in view.items():
                data.starts[f"{song}:{voice}"] = region_at[info["starts_at"]]
        return data

    def period_of(self, note_index: int) -> int:
        """Period for a doubled note number (0-255), read as the original does:
        low byte at 2n, high bits at 2n+1 of the period table."""
        table = self.period_bytes
        lo = table[note_index] if note_index < len(table) else 0
        hi = table[note_index + 1] if note_index + 1 < len(table) else 0
        return lo | ((hi & 7) << 8)

    def frames_of(self, length_byte: int) -> int:
        return self.note_frames[length_byte] if length_byte < len(self.note_frames) else 0


class _Stream:
    """Reads one note stream: returns (note, length byte) pairs; restarts at
    note $FF."""

    def __init__(self, data: SongData, start: int):
        self.data, self.start, self.at = data, start, start

    def next_pair(self) -> tuple[int, int]:
        note = self.data.memory.get(self.at, END_OF_STREAM)
        if note == END_OF_STREAM:
            self.at = self.start
            note = self.data.memory.get(self.at, END_OF_STREAM)
        length = self.data.memory.get(self.at + 1, END_OF_STREAM)
        self.at += 2
        return note, length


class SongPlayer:
    """Plays one song on the synth, one call to ``step_frame`` per frame."""

    def __init__(self, data: SongData, synth: Synth, name: str):
        self.name, self.data, self.synth = name, data, synth
        self._streams = {
            "pulse1": _Stream(data, data.starts[f"{name}:square"]),
            "pulse2": _Stream(data, data.starts[f"{name}:square"]),
            "triangle": _Stream(data, data.starts[f"{name}:triangle"]),
            "noise": _Stream(data, data.starts[f"{name}:noise"]),
        }
        self._wait = {voice: 0 for voice in self._streams}
        self.finished = False
        self.frames_played = 0

    def step_frame(self) -> None:
        """Advance one frame: every voice whose note is over starts its next one."""
        if self.finished:
            return
        for voice in ("pulse1", "pulse2", "triangle", "noise"):
            if self._wait[voice] > 0:
                self._wait[voice] -= 1
            if self._wait[voice] == 0:
                note, length = self._streams[voice].next_pair()
                if not self._play(voice, note, length):
                    self.stop()
                    return
                self._wait[voice] = self.data.frames_of(length)
                if self._wait[voice] == 0:          # a zero length would stall the original
                    self._wait[voice] = 256
        self.frames_played += 1

    def _play(self, voice: str, note: int, length: int) -> bool:
        """Start one note.  Returns False at the end of the song."""
        s, data = self.synth, self.data
        if voice in ("pulse1", "pulse2"):
            pulse = s.pulse1 if voice == "pulse1" else s.pulse2
            pulse.set_sweep(False, 0, False, 0)
            if note:
                if voice == "pulse2":
                    note = (note + SECOND_PULSE_TRANSPOSE) & 0xFF
                index = (note * 2) & 0xFF
                pulse.set_volume(duty=0, volume=8 if note & 0x80 else 7, constant=True, hold=False)
                pulse.set_period_low(data.period_of(index) & 0xFF)
            else:
                index = 0
                pulse.set_period_low(0)
                pulse.set_volume(duty=0, volume=0, constant=True, hold=False)
            if length == END_OF_STREAM:
                return False
            pulse.start_note(length_index=length & 31, period_high=data.period_of(index) >> 8)
            return True
        if voice == "triangle":
            if note:
                index = (note * 2) & 0xFF
                tri = s.triangle
                tri.set_period_low(data.period_of(index) & 0xFF)
                tri.start_note(length_index=1, period_high=data.period_of(index) >> 8)
                count = (data.frames_of(length) * 2) & 0xFF    # quarter frames; bit 7 = hold
                tri.set_linear(hold=bool(count & 0x80), count=count & 0x7F)
            else:
                s.triangle.set_linear(hold=False, count=0)
            return length != END_OF_STREAM
        # noise
        if note:
            s.noise.set_volume(volume=0, constant=False, hold=False)
            s.noise.set_tone(short=bool(note & 0x80), period_index=note & 15)
        else:
            s.noise.set_tone(short=False, period_index=0)
            s.noise.set_volume(volume=0, constant=False, hold=False)
        if length == END_OF_STREAM:
            return False
        s.noise.start_note(length_index=0)
        return True

    def stop(self) -> None:
        """End the song: the original sets all four voices' volume settings to
        0 (pulses and noise to a zero-rate envelope, the triangle's counter to 0)."""
        s = self.synth
        s.pulse1.set_volume(duty=0, volume=0, constant=False, hold=False)
        s.pulse2.set_volume(duty=0, volume=0, constant=False, hold=False)
        s.triangle.set_linear(hold=False, count=0)
        s.noise.set_volume(volume=0, constant=False, hold=False)
        self.finished = True


def song_length_frames(data: SongData, name: str) -> int:
    """How many frames the song plays before it ends by itself."""
    player = SongPlayer(data, Synth(), name)
    while not player.finished and player.frames_played < 100_000:
        player.step_frame()
    return player.frames_played
