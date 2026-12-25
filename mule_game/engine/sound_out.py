"""Sound output: the game's mono frames of sound, played without a break.

The synth makes 735 samples (mono, 44,100 Hz, float -1..1) every frame.
``SoundStream`` sends them to the sound card exactly as made, through one
pygame.mixer channel: the mixer is opened in that format (mono, 16-bit, the
synth's rate; SDL converts for the card), or if it insists on another, the
samples are converted to it.

Two things used to spoil the sound here:

* the mixer was asked for mono but allowed to choose, and on Windows it opened
  in stereo: each frame of mono samples was then played as half as many stereo
  ones - an octave too high, folded (aliased), and silent half of every frame;
* frames were handed to a mixer channel one sound at a time, which ran dry
  whenever a frame was late, and anything over 0.1 s waiting was thrown away.

Now the frames waiting are joined into sounds of two frames or more, given
to the channel whenever its queue is free (one sound plays, one waits), the time of sound left is tracked
(and corrected by the card's own clock each time a waiting sound starts), and
the frame pacing (Platform.wait_frame) follows it: the game runs on the sound
card's clock, about ``TARGET_FRAMES`` of sound wait, and the queue neither
runs dry nor overflows.  If it does run dry (a frame that took far too long),
it starts again once ``START_FRAMES`` frames have gathered.
"""
from __future__ import annotations

import time

import numpy as np

FPS = 60
DEVICE_BUFFER = 512           # samples per callback (11.6 ms)
START_FRAMES = 2              # frames gathered before the sound (re)starts
MIN_SOUND_FRAMES = 2          # frames joined into each sound given to the channel (when there is time)
TARGET_FRAMES = 4             # frames of sound kept waiting (67 ms)
MAX_SECONDS = 0.25            # more than this waiting (the game not pacing itself): drop the oldest


class SoundStream:
    """Frames of sound played back to back on a pygame.mixer channel."""

    def __init__(self, pygame, rate: int):
        self.pg = pygame
        self.rate = rate
        self.format = pygame.mixer.get_init()          # (rate, size, channels)
        self.channel = pygame.mixer.Channel(0)
        self.pending: list[np.ndarray] = []
        self.pending_samples = 0
        self.sound_ends = 0.0           # perf_counter time the mixer's sound runs out
        self.queued_length = 0          # samples in the sound waiting behind the playing one

    def write(self, samples) -> None:
        frame = mixer_samples(samples, self.rate, self.format)
        self.pending.append(frame)
        self.pending_samples += len(frame)
        while self.pending_samples > MAX_SECONDS * self.format[0] and len(self.pending) > 1:
            self.pending_samples -= len(self.pending.pop(0))
        self.feed()

    def feed(self) -> None:
        """Give the waiting frames to the channel as one sound if its queue
        is free.  Always through Channel.queue: it plays at once when the
        channel has nothing, and when a sound has just ended and the waiting
        one is about to start (on the audio thread) it waits its turn, where
        Channel.play would cut in."""
        self._observe()
        if not self.pending or self.channel.get_queue() is not None:
            return
        rate = self.format[0]
        idle = self.channel.get_sound() is None
        if idle and self.pending_samples < START_FRAMES * rate / FPS:
            return
        # a one-frame sound waiting would leave the next frame only its own
        # length to arrive in: gather two while the playing sound lasts
        # past the next frame for certain
        now = time.perf_counter()
        if (not idle and self.pending_samples < MIN_SOUND_FRAMES * rate / FPS
                and self.sound_ends - now > 1.0 / FPS + 0.006):
            return
        chunk = np.concatenate(self.pending)
        self.pending, self.pending_samples = [], 0
        self.channel.queue(self.pg.mixer.Sound(buffer=chunk.tobytes()))
        if idle:
            self.sound_ends, self.queued_length = now, 0
        else:
            self.queued_length = len(chunk)
        self.sound_ends = max(self.sound_ends, now) + len(chunk) / rate

    def _observe(self) -> None:
        rate = self.format[0]
        now = time.perf_counter()
        if self.channel.get_queue() is not None:
            self.sound_ends = max(self.sound_ends, now + self.queued_length / rate)
        else:
            if self.queued_length:
                self.sound_ends = min(self.sound_ends, now + self.queued_length / rate)
            if self.channel.get_sound() is None:
                self.sound_ends = min(self.sound_ends, now)

    def queued_seconds(self) -> float:
        self.feed()
        left = max(0.0, self.sound_ends - time.perf_counter())
        return left + self.pending_samples / self.format[0]

    @property
    def sounding(self) -> bool:
        """Is the channel playing (not waiting to start)?"""
        return self.channel.get_sound() is not None

    def close(self) -> None:
        pass


def mixer_samples(samples, rate: int, mixer_format) -> np.ndarray:
    """One frame of mono float sound (-1..1, at ``rate``) as a mixer's
    samples: its rate, sample format and channel count (each channel the same)."""
    s = np.clip(np.asarray(samples, np.float32), -1.0, 1.0)
    mix_rate, size, channels = mixer_format
    if mix_rate != rate and len(s):             # (only if the mixer would not take our rate)
        n = max(1, int(round(len(s) * mix_rate / rate)))
        s = np.interp(np.arange(n) * (rate / mix_rate), np.arange(len(s)), s).astype(np.float32)
    if size == 32:
        out = s
    elif size == 8:
        out = (s * 127 + 128).astype(np.uint8)
    elif size == -8:
        out = (s * 127).astype(np.int8)
    elif size == 16:
        out = (s * 32767 + 32768).astype(np.uint16)
    else:
        out = (s * 32767).astype(np.int16)
    if channels > 1:
        out = np.repeat(out[:, None], channels, axis=1)
    return np.ascontiguousarray(out)


def open_stream(pygame, rate: int):
    """The sound output, or None (no sound card).  Call after pygame.init()
    (with pygame.mixer.pre_init(rate, -16, 1, DEVICE_BUFFER, allowedchanges=0))."""
    if not pygame.mixer.get_init():
        return None
    return SoundStream(pygame, rate)
