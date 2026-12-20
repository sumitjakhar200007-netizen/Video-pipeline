"""Our own background music (pipeline/music.py): made by code, so it needs no licence."""
import wave

from pipeline import music


def _read(path):
    with wave.open(str(path)) as w:
        return w.getframerate(), w.getnchannels(), w.readframes(w.getnframes())


def test_track_has_the_asked_length_and_is_not_silent(tmp_path):
    p = music.make_track(tmp_path / "m.wav", 5.0)
    rate, ch, raw = _read(p)
    assert ch == 1 and abs(len(raw) / 2 / rate - 5.0) < 0.01
    samples = memoryview(raw).cast("h")
    peak = max(abs(x) for x in samples)
    assert 20000 < peak <= 32767  # about -1 dBFS, never clipped
    assert samples[0] == 0  # fades in from silence


def test_track_is_the_same_every_time(tmp_path):
    a = _read(music.make_track(tmp_path / "a.wav", 3.0))[2]
    b = _read(music.make_track(tmp_path / "b.wav", 3.0))[2]
    assert a == b


def test_longer_than_one_loop_repeats(tmp_path):
    rate, _, raw = _read(music.make_track(tmp_path / "l.wav", music.LOOP_SECONDS * 2 + 3, fade_in=0, fade_out=0))
    s = memoryview(raw).cast("h")
    n = int(music.LOOP_SECONDS * rate)
    assert s[n + 1000:n + 3000].tolist() == s[1000:3000].tolist()
