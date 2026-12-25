"""Music, sound effects and speech, sounding like the original.

THIS IS THE CONTRACT scenes use. Owner: audio agent.

Names: songs are "title_theme", "status_screen_theme", "round_start_theme";
speech and effect names are the files in assets/sound (e.g. "speech_color_blue",
"sound_19_meteorite"); short tone effects get descriptive names chosen by the
audio agent and listed in its README section.

Everything runs on the game's frame clock: call ``samples_for_frame()`` once
per frame (60 per second); it returns that frame's 735 samples (44,100 Hz,
mono float32, -1..1).

The original froze the whole game while it played a recording (speech and
most effects): ``frames_of(name)`` tells a scene how long to stand still to do
the same, and the music sequencer here pauses meanwhile, as it did there.
The original's songs play once; pass ``loop=False`` to get that.
"""
from __future__ import annotations

import numpy as np

from .effects import EFFECTS, RecordedEffect, ToneEffect
from .music import SONG_NAMES, SongData, SongPlayer, song_length_frames
from .samples import RecordingPlayer, load_recordings
from .synth import CLOCKS_PER_FRAME, SAMPLE_RATE, SAMPLES_PER_FRAME, Synth

__all__ = ["Audio", "SAMPLE_RATE", "SAMPLES_PER_FRAME", "EFFECTS", "SONG_NAMES"]


class Audio:
    def __init__(self, muted: bool = False, volume: float = 1.0):
        self.synth = Synth()
        self.songs = SongData.load()
        self.recordings = load_recordings()
        self.recording_player = RecordingPlayer(self.recordings)
        self.muted = muted
        self.volume = volume
        self._song: SongPlayer | None = None
        self._song_loops = False
        self._tone: tuple[str, int] | None = None     # (effect name, frames left)

    # ------------------------------------------------------------ songs
    def play_song(self, name: str, loop: bool = True) -> None:
        """Start a song from its beginning (replacing any song playing).
        ``loop=False`` plays it once, as the original does."""
        if name not in SONG_NAMES:
            raise KeyError(f"no song called {name!r}")
        self._song = SongPlayer(self.songs, self.synth, name)
        self._song_loops = loop

    def stop_song(self) -> None:
        """Stop the song and silence its voices, as the original does."""
        if self._song is not None and not self._song.finished:
            self._song.stop()
        self._song = None

    def song_frames(self, name: str) -> int:
        """How long the song plays (frames) before it ends by itself."""
        return song_length_frames(self.songs, name)

    # ---------------------------------------------- effects and speech
    def play_effect(self, name: str) -> None:
        """Play a sound effect: a name from ``EFFECTS`` (``"shop_door_open"``,
        ``"wampus_appear"`` ...) or any recording's file name."""
        effect = EFFECTS.get(name)
        if isinstance(effect, ToneEffect):
            self._play_tone(name, effect)
        elif isinstance(effect, RecordedEffect):
            self.recording_player.start(effect.recording)
        elif name in self.recordings:
            self.recording_player.start(name)
        else:
            raise KeyError(f"no sound effect called {name!r}")

    def play_speech(self, name: str) -> None:
        """Say one of the speech recordings (``"speech_color_blue"`` ...).  A
        second request waits until the first has finished."""
        if name not in self.recordings:
            raise KeyError(f"no recording called {name!r}")
        self.recording_player.start(name)

    def frames_of(self, name: str) -> int:
        """How many frames a recording, effect or song lasts.  For a recording
        this is how long the original froze the game while it played."""
        effect = EFFECTS.get(name)
        if isinstance(effect, ToneEffect):
            return effect.frames
        if isinstance(effect, RecordedEffect):
            name = effect.recording
        if name in self.recordings:
            return self.recordings[name].frames
        if name in SONG_NAMES:
            return self.song_frames(name)
        raise KeyError(f"no sound called {name!r}")

    def recording_busy(self) -> bool:
        """True while a recording plays (the original's game would be frozen)."""
        return self.recording_player.playing is not None

    def _play_tone(self, name: str, tone: ToneEffect) -> None:
        pulse = self.synth.pulse1
        pulse.set_period_low(tone.period & 0xFF)
        pulse.set_volume(duty=tone.duty, volume=tone.decay_rate, constant=False, hold=False)
        pulse.start_note(length_index=tone.length_index, period_high=tone.period >> 8)
        self._tone = (name, tone.frames)

    # ------------------------------------------------------------ state
    def is_playing(self, name: str) -> bool:
        """Is this song, recording or effect sounding (or waiting to)?"""
        if name in SONG_NAMES:
            return self._song is not None and self._song.name == name and not self._song.finished
        if self._tone is not None and self._tone[0] == name:
            return True
        effect = EFFECTS.get(name)
        recording = effect.recording if isinstance(effect, RecordedEffect) else name
        return any(r.name == recording for r in self.recording_player.queue)

    def stop_all(self) -> None:
        """Silence everything (stops the song, drops queued recordings)."""
        self.stop_song()
        self.recording_player.stop()
        self._tone = None

    # ------------------------------------------------------------ output
    def samples_for_frame(self):
        """The audio produced during the last frame (mono float array) for the
        platform layer to play or a test to record."""
        changes = self._step_frame()
        out = self.synth.render_frame(changes)
        if self.muted:
            return np.zeros(SAMPLES_PER_FRAME, np.float32)
        if self.volume != 1.0:
            out = out * np.float32(self.volume)
        return out

    def advance_frame(self) -> None:
        """A frame passes unheard (the engine's fast-forward): songs,
        effects and recordings move on exactly as in ``samples_for_frame``,
        but no sound is made (much quicker)."""
        self.synth.skip_frame(self._step_frame())

    def _step_frame(self):
        """Move songs, tones and recordings on by a frame; the sample
        voice's level changes during it."""
        if self._song is not None and not self.recording_busy():
            self._song.step_frame()
            if self._song.finished and self._song_loops:
                self._song = SongPlayer(self.songs, self.synth, self._song.name)
                self._song.step_frame()
        if self._tone is not None:
            name, left = self._tone
            self._tone = (name, left - 1) if left > 1 else None
        return self.recording_player.frame_changes(CLOCKS_PER_FRAME)
