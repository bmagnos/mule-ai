"""Tests of the music, effects and speech (no original needed)."""
import numpy as np
import pytest

from mule_game.audio import EFFECTS, SAMPLES_PER_FRAME, SONG_NAMES, Audio
from mule_game.audio.music import SongData, song_length_frames
from mule_game.audio.synth import CPU_HZ, SAMPLE_RATE


def run(audio, frames):
    return np.concatenate([audio.samples_for_frame() for _ in range(frames)])


def test_frame_output_format():
    a = Audio()
    x = a.samples_for_frame()
    assert x.dtype == np.float32 and x.shape == (SAMPLES_PER_FRAME,) and SAMPLE_RATE == 44100
    assert np.all(np.abs(x) < 1e-6)                    # silence, and no click at power-on


@pytest.mark.parametrize("name,frames", [("title_theme", 4284), ("status_screen_theme", 4092),
                                         ("round_start_theme", 156)])
def test_song_lengths_match_the_original(name, frames):
    assert song_length_frames(SongData.load(), name) == frames


def _view_frames(view_notes):
    total = 0
    for entry in view_notes:
        if entry in ("end", "loop"):
            return total, entry
        total += int(entry.rsplit("x", 1)[1])
    return total, None


def test_sequencer_agrees_with_the_decoded_song_data():
    import json, os
    from mule_game.audio.music import MUSIC_DIR
    for name in SONG_NAMES:
        with open(os.path.join(MUSIC_DIR, name + ".json"), encoding="utf-8") as f:
            view = json.load(f)["view"]
        tri_frames, how = _view_frames(view["triangle"]["notes (frames)"])
        assert how == "end"
        assert tri_frames == song_length_frames(SongData.load(), name)


def test_song_plays_once_and_stops_without_loop():
    a = Audio()
    a.play_song("round_start_theme", loop=False)
    run(a, 155)
    assert a.is_playing("round_start_theme")
    run(a, 3)
    assert not a.is_playing("round_start_theme")


def test_song_loops_by_default():
    a = Audio()
    a.play_song("round_start_theme")
    run(a, 400)
    assert a.is_playing("round_start_theme")
    a.stop_song()
    assert not a.is_playing("round_start_theme")


def test_title_melody_starts_after_eight_bars_of_drums():
    """The square stream rests 8 x 96 frames, then plays C4 (sq2 an octave up)."""
    a = Audio()
    a.play_song("title_theme", loop=False)
    run(a, 768)
    assert a.synth.pulse1.length == 0 or a.synth.pulse1.envelope.level == 0
    run(a, 1)
    p1, p2 = a.synth.pulse1.period, a.synth.pulse2.period
    assert abs(CPU_HZ / (16 * (p1 + 1)) - 261.6) < 2          # C4
    assert abs(CPU_HZ / (16 * (p2 + 1)) - 523.3) < 4          # C5


def dominant_hz(x):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.fft.rfftfreq(len(x), 1 / SAMPLE_RATE)[np.argmax(spec[5:]) + 5]


def test_wampus_tone_pitch_and_decay():
    a = Audio()
    a.play_effect("wampus_appear")
    assert a.is_playing("wampus_appear")
    x = run(a, a.frames_of("wampus_appear"))
    expected = CPU_HZ / (16 * (0xE0 + 1))                     # about 497 Hz
    assert abs(dominant_hz(x[:8192]) - expected) < 10
    assert not a.is_playing("wampus_appear")
    tail = run(a, 10)
    assert np.sqrt(np.mean(tail ** 2)) < 0.01


def test_recordings_freeze_the_music_and_report_their_length():
    a = Audio()
    a.play_song("round_start_theme", loop=False)
    run(a, 10)
    played = a._song.frames_played
    a.play_speech("speech_00_title_intro")
    assert a.frames_of("speech_00_title_intro") == 23     # frames the original loses
    run(a, 20)
    assert a._song.frames_played == played                # sequencer paused
    run(a, 10)
    assert not a.recording_busy()
    assert a._song.frames_played > played


def test_recording_levels_are_output():
    a = Audio()
    rec = a.recordings["sound_19_meteorite"]
    assert rec.levels.max() <= 120 and rec.levels.min() >= 0 and len(rec.levels) == 6966
    a.play_effect("meteorite")
    x = run(a, 30)
    assert np.sqrt(np.mean(x ** 2)) > 0.02


def test_recordings_queue_one_after_another():
    a = Audio()
    a.play_speech("speech_color_blue")
    a.play_speech("speech_species_humanoid")
    assert a.is_playing("speech_species_humanoid")
    run(a, 25)
    assert not a.is_playing("speech_color_blue") and a.is_playing("speech_species_humanoid")


@pytest.mark.parametrize("name", sorted(EFFECTS))
def test_every_effect_plays(name):
    a = Audio()
    a.play_effect(name)
    assert a.is_playing(name)
    assert a.frames_of(name) > 0
    run(a, 2)


def test_recordings_by_file_name():
    a = Audio()
    a.play_effect("sound_15_sunspot")
    assert a.is_playing("sound_15_sunspot") and a.is_playing("sunspot")
    with pytest.raises(KeyError):
        a.play_effect("no_such_sound")


def test_mute():
    a = Audio(muted=True)
    a.play_effect("meteorite")
    assert not np.any(run(a, 5))


# ------------------------------------------------------------ sound quality
def _steady_pulse(period, frames=60):
    from mule_game.audio.synth import Synth
    s = Synth()
    p = s.pulse1
    p.set_period_low(period & 0xFF)
    p.set_volume(duty=2, volume=15, constant=True, hold=True)
    p.start_note(length_index=0, period_high=period >> 8)
    x = np.concatenate([s.render_frame() for _ in range(frames)])
    return x[len(x) - (1 << 15):], CPU_HZ / (16 * (period + 1))


@pytest.mark.parametrize("period", [0xFD, 0x35, 0x1A])
def test_pulse_has_no_aliasing(period):
    """The pulses' harmonics above 22 kHz must not fold back as inharmonic
    tones (a box filter at 44.1 kHz left them 25-35 dB down: a grainy sound)."""
    x, f0 = _steady_pulse(period)
    spec = np.abs(np.fft.rfft(x * np.blackman(len(x)))) ** 2
    freq = np.fft.rfftfreq(len(x), 1 / SAMPLE_RATE)
    k = np.round(freq / f0)
    harmonic = (k >= 1) & (np.abs(freq - k * f0) < 8 * SAMPLE_RATE / len(x))
    band = (freq > 30) & (freq < 20000)
    ratio_db = 10 * np.log10(spec[band & ~harmonic].sum() / spec[band & harmonic].sum())
    assert ratio_db < -45


def test_songs_do_not_clip_or_click():
    for name in SONG_NAMES:
        a = Audio()
        a.play_song(name, loop=False)
        x = run(a, min(a.song_frames(name), 1500))
        assert np.abs(x).max() < 0.9                       # headroom: never clipped
        assert abs(float(x.mean())) < 0.01                 # no DC
        assert np.abs(np.diff(x)).max() < 0.5              # no jumps between frames


def test_mixer_samples_fit_the_mixer_format():
    from mule_game.engine.sound_out import mixer_samples
    x = np.linspace(-1, 1, SAMPLES_PER_FRAME).astype(np.float32)
    mono = mixer_samples(x, 44100, (44100, -16, 1))
    assert mono.dtype == np.int16 and mono.shape == (SAMPLES_PER_FRAME,)
    assert mono[0] == -32767 and mono[-1] == 32767
    stereo = mixer_samples(x, 44100, (44100, -16, 2))      # same sound in both channels, same length
    assert stereo.shape == (SAMPLES_PER_FRAME, 2) and np.array_equal(stereo[:, 0], stereo[:, 1])
    assert len(mixer_samples(x, 44100, (48000, -16, 2))) == 800   # another rate: same duration


class _FakeChannel:
    def __init__(self):
        self.sound = self.queued = None
        self.sounds = []

    def get_queue(self): return self.queued
    def get_sound(self): return self.sound
    def get_busy(self): return self.sound is not None

    def queue(self, sound):
        self.sounds.append(sound)
        if self.sound is None:
            self.sound = sound
        else:
            self.queued = sound


def test_sound_stream_gives_the_channel_whole_frames_in_order():
    """Frames go to the channel unchanged, in order, always through
    Channel.queue, in sounds of at least two frames once it plays."""
    import types
    from mule_game.engine import sound_out
    channel = _FakeChannel()
    mixer = types.SimpleNamespace(get_init=lambda: (44100, -16, 1), Channel=lambda n: channel,
                                  Sound=lambda buffer: np.frombuffer(buffer, np.int16))
    stream = sound_out.SoundStream(types.SimpleNamespace(mixer=mixer), 44100)
    frames = [np.full(SAMPLES_PER_FRAME, (k + 1) / 100, np.float32) for k in range(12)]
    for k, f in enumerate(frames):
        stream.write(f)
        if k % 2 and channel.queued is not None:             # the playing sound ends
            channel.sound, channel.queued = channel.queued, None
    stream.sound_ends = 0.0                                  # (all played: the rest goes now)
    channel.sound, channel.queued = channel.queued or channel.sound, None
    stream.feed()
    sent = np.concatenate(channel.sounds + stream.pending)
    assert np.array_equal(sent, np.concatenate([sound_out.mixer_samples(f, 44100, (44100, -16, 1))
                                                for f in frames]))
    assert len(channel.sounds[0]) >= sound_out.START_FRAMES * SAMPLES_PER_FRAME
