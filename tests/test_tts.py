"""Voiceover retries: run with `python -m pytest -q`. No network: the Edge voice is replaced by a fake."""
import re

import pytest

from pipeline import config, tts


def _scenes(n):
    return [{"narration_tts": f"scene {i}", "subtitle": f"scene {i}"} for i in range(n)]


@pytest.fixture
def fake(monkeypatch):
    """Fake voice that fails according to `plan[(scene, voice)]` = number of failures before it works (-1 = never)."""
    state = {"plan": {}, "calls": [], "sleeps": []}

    async def speak(text, path, voice=None):
        i = int(re.search(r"\d+", text).group())
        state["calls"].append((i, voice))
        left = state["plan"].get((i, voice), 0)
        if left:
            state["plan"][(i, voice)] = left - 1 if left > 0 else -1
            raise RuntimeError("closed the connection (close code 1006)")
        path.write_bytes(b"x" * 2_000)

    monkeypatch.setattr(config, "OFFLINE_TEST", False)
    monkeypatch.setattr(config, "TTS_VOICE", "main-voice")
    monkeypatch.setattr(config, "TTS_FALLBACK_VOICE", None)
    monkeypatch.setattr(tts, "_speak", speak)
    monkeypatch.setattr(tts, "_trim", lambda raw, path, tight=False: raw)
    monkeypatch.setattr(tts, "media_duration", lambda p: 2.0)
    monkeypatch.setattr(tts.time, "sleep", lambda s: state["sleeps"].append(s))
    return state


def test_short_outage_mid_video_is_ridden_out(fake, tmp_path):
    # The 14 Dec run died here: scene 36 kept failing for ~30 s of retries.
    fake["plan"][(36, "main-voice")] = 4
    out = tts.synthesize(_scenes(49), tmp_path)
    assert len(out) == 49
    assert fake["sleeps"] == [5, 15, 30, 60]


def test_gives_up_after_all_waits(fake, tmp_path):
    fake["plan"][(2, "main-voice")] = -1
    with pytest.raises(tts.TTSFailed, match="scene 2"):
        tts.synthesize(_scenes(5), tmp_path)
    assert fake["sleeps"] == list(tts.RETRY_WAITS)
    assert sum(fake["sleeps"]) <= 8 * 60  # one scene can't hold a run for more than ~7 minutes
    assert sum(1 for c in fake["calls"] if c[0] == 2) == len(tts.RETRY_WAITS) + 1


def test_waiting_for_the_whole_video_is_capped(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "RETRY_BUDGET_S", 60)
    for i in range(10):
        fake["plan"][(i, "main-voice")] = 3  # each scene needs 5+15+30 s of waits
    with pytest.raises(tts.TTSFailed, match="scene 1"):
        tts.synthesize(_scenes(10), tmp_path)
    assert sum(fake["sleeps"]) <= 60


def test_backup_voice_only_for_first_scene(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TTS_FALLBACK_VOICE", "backup-voice")
    fake["plan"][(0, "main-voice")] = -1
    out = tts.synthesize(_scenes(3), tmp_path)
    assert len(out) == 3
    assert [c for c in fake["calls"] if c[0] > 0] == [(1, "backup-voice"), (2, "backup-voice")]


def test_no_voice_switch_halfway(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TTS_FALLBACK_VOICE", "backup-voice")
    fake["plan"][(3, "main-voice")] = -1
    with pytest.raises(tts.TTSFailed, match="scene 3"):
        tts.synthesize(_scenes(5), tmp_path)
    assert (3, "backup-voice") not in fake["calls"]


def test_offline_mode_never_waits(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OFFLINE_TEST", True)
    monkeypatch.setattr(tts, "_silent", lambda s, p: p.write_bytes(b"x"))
    tts.synthesize(_scenes(3), tmp_path)
    assert fake["sleeps"] == [] and fake["calls"] == []


def test_voice_rate_and_fallback_can_be_given_per_call(monkeypatch, tmp_path):
    # The verdict reels pass their own voice, so Hinglish and English reels can be made in one run.
    calls = []

    async def speak(text, path, voice=None, rate=None):
        calls.append((voice, rate))
        if voice == "en-main":
            raise RuntimeError("closed the connection (close code 1006)")
        path.write_bytes(b"x" * 2_000)

    monkeypatch.setattr(config, "OFFLINE_TEST", False)
    monkeypatch.setattr(tts, "_speak", speak)
    monkeypatch.setattr(tts, "_trim", lambda raw, path, tight=False: raw)
    monkeypatch.setattr(tts, "media_duration", lambda p: 2.0)
    monkeypatch.setattr(tts, "RETRY_WAITS", ())
    out = tts.synthesize(_scenes(2), tmp_path, voice="en-main", rate="+5%", fallback="en-backup", lang="en")
    assert len(out) == 2
    assert calls == [("en-main", "+5%"), ("en-backup", "+5%"), ("en-backup", "+5%")]


def _tone_clip(path, parts):
    """parts: (seconds, volume); volume 0 is silence."""
    import subprocess
    inputs, labels = [], ""
    for i, (sec, vol) in enumerate(parts):
        src = f"sine=frequency=220:sample_rate=24000:duration={sec},volume={vol}" if vol else f"anullsrc=r=24000:cl=mono,atrim=duration={sec}"
        inputs += ["-f", "lavfi", "-i", src]
        labels += f"[{i}:a]"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
                    f"{labels}concat=n={len(parts)}:v=0:a=1", str(path)], check=True)
    return path


def _volume(path, start, length):
    import re, subprocess
    out = subprocess.run(["ffmpeg", "-hide_banner", "-ss", str(start), "-t", str(length), "-i", str(path), "-af",
                          "volumedetect", "-f", "null", "-"], capture_output=True, text=True).stderr
    return float(re.search(r"mean_volume: (-?[\d.]+)", out).group(1))


def test_tight_trim_shortens_stops_and_lifts_quiet_lines(tmp_path):
    # two sentences with the voice's 0.9 s stop between them, the second one 8 dB quieter
    raw = _tone_clip(tmp_path / "raw.wav", [(2, 1.0), (0.9, 0), (2, 0.4)])
    plain = tts._trim(raw, tmp_path / "plain.wav")
    tight = tts._trim(raw, tmp_path / "tight.wav", tight=True)
    assert 4.8 < tts.media_duration(plain) < 5.0
    assert 4.3 < tts.media_duration(tight) < 4.6  # only the stop got shorter, no speech was cut
    assert _volume(plain, 0.5, 1) - _volume(plain, 3.4, 1) > 7
    assert _volume(tight, 0.5, 1) - _volume(tight, 3.0, 1) < 4


def test_tight_trim_keeps_short_breaths(tmp_path):
    raw = _tone_clip(tmp_path / "raw.wav", [(1, 1.0), (0.15, 0), (1, 1.0)])
    assert abs(tts.media_duration(tts._trim(raw, tmp_path / "t.wav", tight=True)) - 2.15) < 0.06
