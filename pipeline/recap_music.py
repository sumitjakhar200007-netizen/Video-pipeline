"""Dark, slow background music for the movie recaps, written note by note here (no samples, nothing to license).

D minor, one chord every 7 seconds: soft pad, deep bass, a few far-away bell notes, a low heartbeat, and a deep hit
where a new chapter starts.
"""
from __future__ import annotations

import re
import subprocess
import wave
from pathlib import Path

import numpy as np

RATE = 44100
BAR = 7.0
CUE_LUFS = -20.0  # every finished track is brought to this before the mix
CHORDS = [(38, 50, 57, 62, 65), (34, 50, 58, 62, 65), (31, 50, 55, 58, 62), (33, 49, 57, 61, 64),
          (38, 53, 57, 62, 69), (36, 48, 55, 60, 64), (34, 53, 58, 62, 65), (33, 52, 57, 61, 64)]


def hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _add(buf: np.ndarray, start: float, x: np.ndarray, pan: float = 0.0) -> None:
    i = int(start * RATE)
    x = x[:max(0, len(buf) - i)]
    buf[i:i + len(x), 0] += x * (1 - max(0, pan))
    buf[i:i + len(x), 1] += x * (1 + min(0, pan))


def _pad(notes, seconds: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    env = np.sin(np.pi * np.clip(t / seconds, 0, 1)) ** 0.7
    x = np.zeros_like(t)
    for n in notes:
        for detune in (0.996, 1.0, 1.004):
            f = hz(n) * detune
            for h, a in ((1, 1.0), (2, 0.28), (3, 0.10)):
                x += a * np.sin(2 * np.pi * f * h * t + n * h)
    return x * env / (3 * len(notes))


def _bell(note: float) -> np.ndarray:
    t = np.arange(int(4 * RATE)) / RATE
    return (np.sin(2 * np.pi * hz(note) * t) + 0.35 * np.sin(2 * np.pi * hz(note) * 2.76 * t)) * np.exp(-1.4 * t)


def _hit(seconds: float = 3.0) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    return np.sin(2 * np.pi * (34 * t + 8 * (1 - np.exp(-7 * t)))) * np.exp(-1.7 * t)


def _beat() -> np.ndarray:
    t = np.arange(int(0.4 * RATE)) / RATE
    return np.sin(2 * np.pi * (44 * t + 2 * (1 - np.exp(-25 * t)))) * np.exp(-11 * t)


def make_track(path: Path, seconds: float, chapters: list[float]) -> Path:
    rng = np.random.default_rng(1927)
    buf = np.zeros((int(seconds * RATE), 2))
    pads = [_pad(c[1:], BAR + 2.5) for c in CHORDS]
    bass = [_pad(c[:1], BAR + 1.5) for c in CHORDS]
    beat = _beat()
    k, t = 0, 0.0
    while t < seconds:
        c = CHORDS[k % len(CHORDS)]
        _add(buf, t, 0.55 * pads[k % len(CHORDS)])
        _add(buf, t, 0.42 * bass[k % len(CHORDS)])
        if k % 2:
            for _ in range(2):
                _add(buf, t + rng.uniform(0.5, BAR - 1), 0.05 * _bell(rng.choice(c[2:]) + 12), rng.uniform(-0.6, 0.6))
        if (k // 8) % 2:  # the heartbeat comes and goes
            for b in np.arange(0, BAR, 1.75):
                _add(buf, t + b, 0.30 * beat)
                _add(buf, t + b + 0.32, 0.18 * beat)
        t += BAR
        k += 1
    for c in chapters:
        _add(buf, c, 0.6 * _hit())
    n = int(3 * RATE)
    buf[:RATE] *= np.linspace(0, 1, RATE)[:, None]
    buf[-n:] *= np.linspace(1, 0, n)[:, None]
    buf *= 0.8 / np.abs(buf).max()
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes((buf * 32767).astype("<i2").tobytes())
    return path


def loudness(raw: bytes) -> float:
    """How loud 32-bit stereo sound is to the ear, in LUFS (a deep drone measures quieter than its level says)."""
    log = subprocess.run(["ffmpeg", "-hide_banner", "-f", "f32le", "-ac", "2", "-ar", str(RATE), "-i", "-", "-af",
                          "ebur128", "-f", "null", "-"], input=raw, capture_output=True, check=True).stderr.decode()
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", log)[-1])


def lay_tracks(path: Path, seconds: float, music: list[dict], sections: list[tuple[float, str]], folder: Path,
               fade: float = 2.0) -> Path:
    """Finished tracks from `folder` (<title>.mp3), one after another: each starts at its chapter and crossfades into
    the next. `at` skips into the track. All are brought to the same loudness first."""
    starts = {name: t for t, name in sections}
    cues = [(starts[m["section"]], m) for m in music]
    out = np.zeros((round(seconds * RATE), 2))
    for k, (start, m) in enumerate(cues):
        end = min(seconds, cues[k + 1][0] + fade) if k + 1 < len(cues) else seconds
        need = round((end - start) * RATE)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(m.get("at", 0)), "-t", f"{end - start:.3f}", "-i",
                              str(folder / f"{m['title']}.mp3"), "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"],
                             capture_output=True, check=True).stdout
        x = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).astype(np.float64)
        if len(x) < need - RATE // 10:
            raise ValueError(f"{m['title']} is {(need - len(x)) / RATE:.1f} s too short for its chapters")
        x = x[:need] * 10 ** ((CUE_LUFS - loudness(raw[:need * 8])) / 20)
        n = round(fade * RATE)
        ramp = np.sin(np.linspace(0, np.pi / 2, n))[:, None]
        if k:
            x[:n] *= ramp
        x[-n:] *= ramp[::-1]
        i = round(start * RATE)
        x = x[:len(out) - i]
        out[i:i + len(x)] += x
    out = np.clip(out, -0.98, 0.98)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((out * 32767).astype(np.int16).tobytes())
    return path
