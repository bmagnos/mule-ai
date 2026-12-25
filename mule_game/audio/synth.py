"""A small synthesizer that sounds like the NES sound chip.

Five voices, as on the console: two pulse waves, a triangle, a noise
generator and a "sample level" (the 7-bit output level the game sets directly
when it plays digitized speech).  The voices are mixed with the console's
non-linear mixer and passed through its output filters.

Time is counted in CPU clocks (1,789,773 per second) because every pitch and
duration of the original is expressed in them.  A frame of audio is 1/60 s:
``render_frame()`` returns 735 float32 samples at 44,100 Hz.

How the output is computed: each voice is a sequence of constant levels that
steps every ``step_clocks`` clocks (a pulse steps through its 8-step duty
pattern, the triangle through its 32-step ramp, the noise through the bits of
its shift register).  Between frame-sequencer clocks nothing else changes, so
the exact average level of a voice over each output sample follows from the
running sum of its pattern (``_StepWave.average``).  That is done at four
times the output rate (176,400 Hz), the averages are mixed there, and the mix
is brought down to 44,100 Hz by a sharp low-pass (``_Decimator``).  A box
filter alone at 44,100 Hz lets the pulses' high harmonics fold back as
inharmonic tones about 25-35 dB down (a grainy sound on high notes); the
oversampling and the low-pass put them below about -70 dB.
"""
from __future__ import annotations


import numpy as np

CPU_HZ = 1_789_773
SAMPLE_RATE = 44_100
FRAMES_PER_SECOND = 60
SAMPLES_PER_FRAME = SAMPLE_RATE // FRAMES_PER_SECOND          # 735
CLOCKS_PER_FRAME = CPU_HZ / FRAMES_PER_SECOND                 # 29829.55
CLOCKS_PER_SAMPLE = CPU_HZ / SAMPLE_RATE                      # 40.58
OVERSAMPLE = 4
FINE_SAMPLES_PER_FRAME = SAMPLES_PER_FRAME * OVERSAMPLE       # 2940
CLOCKS_PER_FINE_SAMPLE = CLOCKS_PER_SAMPLE / OVERSAMPLE       # 10.15

# The frame sequencer (4-step mode) clocks envelopes and the triangle's linear
# counter four times per 29829 clocks ("quarter frames"), length counters and
# sweeps twice ("half frames").  The console's frame is 29780.5 clocks, ours
# (1/60 s) 29829.55, so the sequencer is stretched by their ratio: measured in
# frames, notes then last exactly as long as on the console, and the sequencer
# drifts against the frame the same way (that decides whether a note's length
# runs out just before the next note or a little earlier).
CONSOLE_CLOCKS_PER_FRAME = 29780.5
_STRETCH = CLOCKS_PER_FRAME / CONSOLE_CLOCKS_PER_FRAME
SEQUENCER_PERIOD = 29829 * _STRETCH
QUARTER_FRAME_CLOCKS = tuple(c * _STRETCH for c in (7457, 14913, 22371, 29829))
HALF_FRAME_CLOCKS = (QUARTER_FRAME_CLOCKS[1], QUARTER_FRAME_CLOCKS[3])

# Note durations: a length index (0-31) selects how many half frames a note sounds.
LENGTH_COUNTS = (10, 254, 20, 2, 40, 4, 80, 6, 160, 8, 60, 10, 14, 12, 26, 14,
                 12, 16, 24, 18, 48, 20, 96, 22, 192, 24, 72, 26, 16, 28, 32, 30)

DUTY_PATTERNS = (                      # 12.5 %, 25 %, 50 %, 75 %
    (0, 1, 0, 0, 0, 0, 0, 0),
    (0, 1, 1, 0, 0, 0, 0, 0),
    (0, 1, 1, 1, 1, 0, 0, 0),
    (1, 0, 0, 1, 1, 1, 1, 1),
)
TRIANGLE_RAMP = tuple(range(15, -1, -1)) + tuple(range(16))
NOISE_PERIODS = (4, 8, 16, 32, 64, 96, 128, 160, 202, 254, 380, 508, 762, 1016, 2034, 4068)


# --------------------------------------------------------------- step waves
class _StepWave:
    """A level that steps through a repeating pattern every ``step_clocks``.

    ``position`` is the current step, ``until_step`` the clocks left before the
    next one.  ``average(edges)`` gives the mean level between consecutive
    times in ``edges`` (clocks from now) and moves the wave to the last edge.
    """

    def __init__(self, pattern):
        self.set_pattern(pattern)
        self.position = 0
        self.until_step = 1.0

    def set_pattern(self, pattern) -> None:
        self.levels = np.asarray(pattern, dtype=np.float64)
        self.length = len(self.levels)
        self.running = np.concatenate(([0.0], np.cumsum(self.levels)))
        self.period_sum = float(self.running[-1])

    def _sum_steps(self, n):
        """Sum of the levels of steps 0 .. n-1 of the repeating pattern."""
        whole, part = np.divmod(n, self.length)
        return whole * self.period_sum + self.running[part]

    def _area(self, t, step_clocks):
        """Integral of the level from now to each time in t (clocks)."""
        p, u = self.position, self.until_step
        after = np.maximum(t - u, 0.0)
        steps = (after // step_clocks).astype(np.int64)
        q = p + 1 + steps                         # the step each time falls in
        whole, part = np.divmod(q, self.length)
        done = whole * self.period_sum + self.running[part] - float(self._sum_steps(p + 1))
        return (self.levels[p] * np.minimum(t, u) + done * step_clocks
                + self.levels[part] * (after - steps * step_clocks))

    def area(self, t, step_clocks):
        """Integral from now to each time in t; then advance to t[-1]."""
        out = self._area(t, step_clocks)
        self.advance(t[-1], step_clocks)
        return out

    def held_level(self) -> float:
        return float(self.levels[self.position % self.length])

    def advance(self, clocks: float, step_clocks: float) -> None:
        if clocks < self.until_step:
            self.until_step -= clocks
            return
        steps = int((clocks - self.until_step) // step_clocks) + 1
        self.position = (self.position + steps) % self.length
        self.until_step += steps * step_clocks - clocks


# ------------------------------------------------------------------ voices
class Envelope:
    """Volume: either constant, or a decay 15 -> 0 one step per
    (rate + 1) quarter frames, optionally looping."""

    def __init__(self):
        self.constant = True
        self.volume = 0          # the constant volume, or the decay rate
        self.loop = False
        self.restart = False
        self.decay = 0
        self.divider = 0

    def set(self, volume: int, constant: bool, loop: bool) -> None:
        self.volume, self.constant, self.loop = volume & 15, constant, loop

    def quarter_frame(self) -> None:
        if self.restart:
            self.restart, self.decay, self.divider = False, 15, self.volume
        elif self.divider:
            self.divider -= 1
        else:
            self.divider = self.volume
            if self.decay:
                self.decay -= 1
            elif self.loop:
                self.decay = 15

    @property
    def level(self) -> int:
        return self.volume if self.constant else self.decay


class PulseVoice:
    """Square wave with a duty cycle, an envelope, a length counter and a
    sweep unit.  ``period`` is the 11-bit timer: frequency = CPU/(16*(period+1))."""

    def __init__(self, negate_extra: int):
        self.envelope = Envelope()
        self.wave = _StepWave(DUTY_PATTERNS[0])
        self.duty = 0
        self.period = 0
        self.length = 0
        self.hold_length = False          # length counter halted (= envelope loop)
        self.sweep_on = False
        self.sweep_rate = 0
        self.sweep_down = False
        self.sweep_shift = 0
        self.sweep_divider = 0
        self.sweep_reload = False
        self._negate_extra = negate_extra  # pulse 1 subtracts one more when sweeping down

    # settings
    def set_volume(self, duty: int, volume: int, constant: bool, hold: bool) -> None:
        """Duty pattern, volume (constant, or envelope decay rate), and whether
        the note holds (length counter and envelope loop)."""
        if duty != self.duty:
            self.duty = duty
            self.wave.set_pattern(DUTY_PATTERNS[duty])
        self.hold_length = hold
        self.envelope.set(volume, constant, hold)

    def set_sweep(self, on: bool, rate: int, down: bool, shift: int) -> None:
        self.sweep_on, self.sweep_rate, self.sweep_down, self.sweep_shift = on, rate, down, shift
        self.sweep_reload = True

    def set_period_low(self, low: int) -> None:
        self.period = (self.period & 0x700) | low

    def start_note(self, length_index: int, period_high: int) -> None:
        """Set the top period bits, load the note length, restart the duty
        pattern and the envelope (what writing the note's last byte does)."""
        self.period = (self.period & 0xFF) | ((period_high & 7) << 8)
        self.length = LENGTH_COUNTS[length_index & 31]
        self.wave.position = 0
        self.envelope.restart = True

    # frame sequencer
    def _sweep_target(self) -> int:
        change = self.period >> self.sweep_shift
        if self.sweep_down:
            return self.period - change - self._negate_extra
        return self.period + change

    def silent(self) -> bool:
        # the sweep unit mutes the voice when its target would overflow, even
        # when sweeping is off (shift 0 doubles the period: low notes are mute)
        return (self.length == 0 or self.period < 8 or self._sweep_target() > 0x7FF
                or self.envelope.level == 0)

    def half_frame(self) -> None:
        if self.length and not self.hold_length:
            self.length -= 1
        if (self.sweep_divider == 0 and self.sweep_on and self.sweep_shift
                and self.period >= 8 and self._sweep_target() <= 0x7FF):
            self.period = max(self._sweep_target(), 0)
        if self.sweep_divider == 0 or self.sweep_reload:
            self.sweep_divider, self.sweep_reload = self.sweep_rate, False
        else:
            self.sweep_divider -= 1

    def sound(self) -> tuple[float, float | None]:
        """(clocks per step, volume) of what the voice plays now."""
        return 2.0 * (self.period + 1), 0.0 if self.silent() else float(self.envelope.level)


class TriangleVoice:
    """Triangle wave (no volume control).  Sounds while both its length counter
    and its linear counter (a finer duration, in quarter frames) are running;
    otherwise it stops where it is and holds that level."""

    def __init__(self):
        self.wave = _StepWave(TRIANGLE_RAMP)
        self.period = 0
        self.length = 0
        self.linear = 0
        self.linear_load = 0
        self.hold = False               # control flag: halts the length counter, keeps reloading
        self.reload = False

    def set_linear(self, hold: bool, count: int) -> None:
        self.hold, self.linear_load = hold, count & 0x7F

    def set_period_low(self, low: int) -> None:
        self.period = (self.period & 0x700) | low

    def start_note(self, length_index: int, period_high: int) -> None:
        self.period = (self.period & 0xFF) | ((period_high & 7) << 8)
        self.length = LENGTH_COUNTS[length_index & 31]
        self.reload = True

    def quarter_frame(self) -> None:
        if self.reload:
            self.linear = self.linear_load
        elif self.linear:
            self.linear -= 1
        if not self.hold:
            self.reload = False

    def half_frame(self) -> None:
        if self.length and not self.hold:
            self.length -= 1

    def sound(self) -> tuple[float, float | None]:
        """(clocks per step, 1), or volume None when stopped: then the ramp
        holds its current level."""
        running = self.length and self.linear and self.period >= 2
        return self.period + 1.0, 1.0 if running else None


class _NoiseOrbits:
    """The noise shift register's sequence of output bits, precomputed.  In
    long mode (tap 1) every non-zero state is on one cycle of 32767; in short
    mode (tap 6) the state lies on a cycle of 93 (or 31)."""

    def __init__(self):
        self._cache: dict[int, tuple[list[int], dict[int, int], np.ndarray]] = {}

    @staticmethod
    def step(state: int, short: bool) -> int:
        tap = 6 if short else 1
        return (state >> 1) | (((state ^ (state >> tap)) & 1) << 14)

    def orbit(self, state: int, short: bool):
        key = (short, state)
        for (s, _), value in self._cache.items():
            if s == short and state in value[1]:
                return value
        states = [state]
        nxt = self.step(state, short)
        while nxt != state:
            states.append(nxt)
            nxt = self.step(nxt, short)
        index = {s: i for i, s in enumerate(states)}
        sounding = np.array([1 - (s & 1) for s in states], dtype=np.float64)   # bit 0 clear = sound
        value = (states, index, sounding)
        self._cache[key] = value
        return value


_ORBITS = _NoiseOrbits()


class NoiseVoice:
    """Pseudo-random noise from a 15-bit shift register, with an envelope and a
    length counter.  ``short`` mode repeats after 93 steps (a metallic tone)."""

    def __init__(self):
        self.envelope = Envelope()
        self.period = NOISE_PERIODS[0]
        self.short = False
        self.length = 0
        self.hold_length = False
        self.state = 1
        self._orbit = None
        self.wave = None
        self._set_orbit()

    def _set_orbit(self) -> None:
        states, index, sounding = _ORBITS.orbit(self.state, self.short)
        self._orbit = (states, index)
        self.wave = _StepWave(sounding)
        self.wave.position = index[self.state]

    def _sync_state(self) -> None:
        self.state = self._orbit[0][self.wave.position % len(self._orbit[0])]

    def set_volume(self, volume: int, constant: bool, hold: bool) -> None:
        self.hold_length = hold
        self.envelope.set(volume, constant, hold)

    def set_tone(self, short: bool, period_index: int) -> None:
        self.period = NOISE_PERIODS[period_index & 15]
        if short != self.short:
            self._sync_state()
            until = self.wave.until_step
            self.short = short
            self._set_orbit()
            self.wave.until_step = until

    def start_note(self, length_index: int) -> None:
        self.length = LENGTH_COUNTS[length_index & 31]
        self.envelope.restart = True

    def half_frame(self) -> None:
        if self.length and not self.hold_length:
            self.length -= 1

    def sound(self) -> tuple[float, float | None]:
        return float(self.period), float(self.envelope.level) if self.length else 0.0


# ------------------------------------------------------------------- mixer
class _Filters:
    """The console's output stage: a ~90 Hz high-pass  y[n] = a (y[n-1] + x[n] - x[n-1]),
    a = 0.996, then a ~14 kHz low-pass  l[n] = l[n-1] + 0.815 (y[n] - l[n-1]).
    Both are run a frame at a time in closed form (no per-sample loop)."""
    HIGH = 0.996
    LOW = 0.815
    _N = SAMPLES_PER_FRAME
    _rise = HIGH ** -np.arange(_N, dtype=np.float64)              # a^-k
    _fall = HIGH ** np.arange(1, _N + 1, dtype=np.float64)        # a^(n+1)
    _low_kernel = LOW * (1 - LOW) ** np.arange(24)               # the low-pass's impulse response
    _low_decay = (1 - LOW) ** np.arange(1, _N + 1)

    def __init__(self):
        self.last_x = 0.0
        self.high_y = 0.0
        self.low_y = 0.0

    def run(self, x: np.ndarray) -> np.ndarray:
        d = np.diff(x, prepend=self.last_x)
        y = self._fall * (self.high_y + np.cumsum(d * self._rise))
        out = np.convolve(y, self._low_kernel)[:len(y)] + self._low_decay * self.low_y
        self.last_x, self.high_y, self.low_y = float(x[-1]), float(y[-1]), float(out[-1])
        return out


class _Decimator:
    """176,400 Hz -> 44,100 Hz: a Kaiser-windowed sinc low-pass (passes up to
    about 19 kHz, at least 75 dB down from 25 kHz, so nothing audible folds
    back), evaluated only at the kept samples.  It keeps the last
    ``TAPS - 1`` input samples between frames."""
    TAPS = 40 * OVERSAMPLE
    CUTOFF = 22_050.0                 # -6 dB point, Hz

    def __init__(self, level: float = 0.0):
        n = np.arange(self.TAPS) - (self.TAPS - 1) / 2
        fc = self.CUTOFF / (SAMPLE_RATE * OVERSAMPLE)
        h = 2 * fc * np.sinc(2 * fc * n) * np.kaiser(self.TAPS, 8.0)
        self.taps = (h / h.sum())[::-1].copy()
        self.history = np.full(self.TAPS - 1, float(level))

    def run(self, x: np.ndarray) -> np.ndarray:
        buf = np.concatenate((self.history, x))
        self.history = buf[len(buf) - (self.TAPS - 1):]
        # output k uses inputs (k+1)*OVERSAMPLE-1 .. back TAPS samples
        n_out = len(x) // OVERSAMPLE
        start = OVERSAMPLE - 1
        view = np.lib.stride_tricks.as_strided(
            buf[start:], shape=(n_out, self.TAPS),
            strides=(buf.strides[0] * OVERSAMPLE, buf.strides[0]))
        return view @ self.taps


OUTPUT_GAIN = 1.6        # the same overall level the reference recordings use


def mix(pulse1, pulse2, triangle, noise, sample_level):
    """The non-linear mixer (levels 0-15, sample level 0-127), output 0..~1."""
    pulses = pulse1 + pulse2
    with np.errstate(divide="ignore"):
        pulse_out = np.where(pulses > 0, 95.88 / (8128.0 / np.maximum(pulses, 1e-9) + 100.0), 0.0)
        tnd = triangle / 8227.0 + noise / 12241.0 + sample_level / 22638.0
        tnd_out = np.where(tnd > 0, 159.79 / (1.0 / np.maximum(tnd, 1e-12) + 100.0), 0.0)
    return pulse_out + tnd_out


class Synth:
    """The five voices, the frame sequencer, the mixer and the filters."""

    def __init__(self):
        self.pulse1 = PulseVoice(negate_extra=1)
        self.pulse2 = PulseVoice(negate_extra=0)
        self.triangle = TriangleVoice()
        self.noise = NoiseVoice()
        self.sample_level = 0            # 0-127
        self._sequencer_clock = 0.0      # clocks since the frame sequencer's period began
        self._frame_start = 0.0          # fractional clock carried between frames
        self._filters = _Filters()
        # the output stage has long since settled on the idle level (the
        # triangle rests at the top of its ramp): start without a click
        idle = float(mix(0.0, 0.0, self.triangle.wave.held_level(), 0.0, 0.0))
        self._filters.last_x = idle
        self._decimator = _Decimator(idle)
        offsets = np.arange(FINE_SAMPLES_PER_FRAME + 1) * CLOCKS_PER_FINE_SAMPLE
        self._edges = offsets            # (oversampled) sample boundaries of one frame (clocks)

    # frame sequencer
    def _sequencer_events(self, span: float):
        """(time, is_half_frame) of the sequencer clocks within the next span
        clocks, then (span, None) for the end of the frame."""
        events = []
        base = -self._sequencer_clock
        while base < span:
            for c in QUARTER_FRAME_CLOCKS:
                if 0 <= base + c < span:
                    events.append((base + c, c in HALF_FRAME_CLOCKS))
            base += SEQUENCER_PERIOD
        return events + [(span, None)]

    def _clock(self, half: bool) -> None:
        self.pulse1.envelope.quarter_frame()
        self.pulse2.envelope.quarter_frame()
        self.noise.envelope.quarter_frame()
        self.triangle.quarter_frame()
        if half:
            self.pulse1.half_frame()
            self.pulse2.half_frame()
            self.triangle.half_frame()
            self.noise.half_frame()

    def render_frame(self, sample_changes=()) -> np.ndarray:
        """One frame (1/60 s) of output.  ``sample_changes`` is a sorted list of
        (clock within the frame, level 0-127) for the sample voice.

        The frame is cut at the sequencer clocks; a voice's area is computed
        once for each stretch in which what it plays stays the same."""
        edges = self._edges
        span = float(edges[-1])
        voices = (self.pulse1, self.pulse2, self.triangle, self.noise)
        running = [np.zeros(len(edges)) for _ in voices]   # area up to each sample edge
        carried = [0.0] * len(voices)                       # area up to the stretch start
        since = [0.0] * len(voices)                         # where the stretch started
        playing = [v.sound() for v in voices]
        for cut, half in self._sequencer_events(span):
            if half is not None:
                self._clock(half)
            for k, voice in enumerate(voices):
                now = voice.sound() if half is not None else None
                if now == playing[k]:
                    continue
                start = since[k]
                lo = int(np.searchsorted(edges, start, "right"))
                hi = int(np.searchsorted(edges, cut, "right"))
                t = np.append(edges[lo:hi], cut) - start
                a = self._area(voice.wave, playing[k], t)
                running[k][lo:hi] = carried[k] + a[:-1]
                carried[k] += a[-1]
                since[k], playing[k] = cut, now
        self._sequencer_clock = (self._sequencer_clock + span) % SEQUENCER_PERIOD
        p1, p2, tri, noise = (np.diff(r) / CLOCKS_PER_FINE_SAMPLE for r in running)
        fine = mix(p1, p2, tri, noise, self._sample_average(sample_changes))
        out = self._filters.run(self._decimator.run(fine)) * OUTPUT_GAIN
        return np.clip(out, -1.0, 1.0).astype(np.float32)

    def skip_frame(self, sample_changes=()) -> None:
        """One frame passes without output (a fast-forward): the frame
        sequencer still clocks the envelopes and length counters, and the
        sample voice takes its last level, so notes end when they would."""
        span = float(self._edges[-1])
        for _, half in self._sequencer_events(span):
            if half is not None:
                self._clock(half)
        self._sequencer_clock = (self._sequencer_clock + span) % SEQUENCER_PERIOD
        if sample_changes:
            self.sample_level = int(sample_changes[-1][1])

    @staticmethod
    def _area(wave: _StepWave, sound, t):
        """Area under a voice from the stretch start to each time in t."""
        step, volume = sound
        if volume is None:                       # stopped: holds its level
            return wave.held_level() * t
        if volume == 0.0:
            wave.advance(t[-1], step)
            return np.zeros_like(t)
        return wave.area(t, step) * volume

    def _sample_average(self, changes) -> np.ndarray:
        """Mean sample level over each output sample.  The running area of a
        level that changes in steps is piecewise linear, so it interpolates."""
        if not changes:
            return np.full(FINE_SAMPLES_PER_FRAME, float(self.sample_level))
        times = np.array([0.0] + [t for t, _ in changes] + [float(self._edges[-1])])
        levels = np.array([self.sample_level] + [v for _, v in changes], dtype=np.float64)
        area = np.concatenate(([0.0], np.cumsum(levels * np.diff(times))))
        self.sample_level = int(levels[-1])
        return np.diff(np.interp(self._edges, times, area)) / CLOCKS_PER_FINE_SAMPLE
