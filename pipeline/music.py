"""Background music made by code: an original, calm "investigation" loop for the verdict reels.

Why made here and not downloaded: a track from a library can still get a copyright claim on YouTube, Instagram or
Facebook (some free tracks are later registered with Content ID by someone else), and every licence has its own
rules. This music is written note by note below, with no samples or loops from anyone else, so the channel owns it
and there is nothing to licence or credit.

The tune: A minor, 100 beats a minute, 8 bars (Am F C G twice), soft pad, plucked arpeggio, bass, light kick, clap
and hi-hat. The same tune in every reel, so it becomes the channel's sound. Pure Python (no numpy), about a second
to make.

    python -m pipeline.music out.wav 45     # a 45 second track, faded in and out
"""
from __future__ import annotations

import array
import math
import random
import sys
import wave
from pathlib import Path

RATE = 22050          # plenty for music kept ~20 dB under the voice; ffmpeg resamples to 48 kHz when mixing
BPM = 100
BEAT = 60 / BPM
BAR = 4 * BEAT
# Chords as MIDI notes (root position, around middle C) for the 8 bars.
_AM, _F, _C, _G = (57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62)
CHORDS = [_AM, _F, _C, _G, _AM, _F, _C, _G]
LOOP_SECONDS = len(CHORDS) * BAR


def _hz(midi: int) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _add(buf: list[float], start: float, samples) -> None:
    i0 = int(start * RATE)
    n = len(buf)
    for k, x in enumerate(samples):
        i = i0 + k
        if i >= n:
            break
        buf[i] += x


def _tone(freq: float, seconds: float, amp: float, decay: float, attack: float = 0.004, bright: float = 0.25):
    n = int(seconds * RATE)
    w = 2 * math.pi * freq / RATE
    a_n = max(1, int(attack * RATE))
    rel = max(1, int(0.03 * RATE))  # short release so nothing clicks at the end of a note
    out = []
    for k in range(n):
        env = min(1.0, k / a_n) * math.exp(-decay * k / RATE)
        if k > n - rel:
            env *= (n - k) / rel
        out.append(amp * env * (math.sin(w * k) + bright * math.sin(2 * w * k)))
    return out


def _pad(chord, seconds: float, amp: float):
    """Soft chord: two slightly detuned sines per note, slow swell in and out."""
    n = int(seconds * RATE)
    freqs = [_hz(m) * d for m in chord for d in (0.997, 1.003)]
    ws = [2 * math.pi * f / RATE for f in freqs]
    swell = int(0.35 * RATE)
    out = []
    for k in range(n):
        env = min(1.0, k / swell, (n - k) / swell)
        out.append(amp * env * sum(math.sin(w * k) for w in ws) / len(ws))
    return out


def _kick(amp: float):
    n = int(0.25 * RATE)
    out, phase = [], 0.0
    for k in range(n):
        t = k / RATE
        f = 45 + 75 * math.exp(-t * 30)
        phase += 2 * math.pi * f / RATE
        out.append(amp * math.exp(-t * 14) * math.sin(phase))
    return out


def _noise(seconds: float, amp: float, decay: float, rng: random.Random, high: bool):
    n = int(seconds * RATE)
    out, prev = [], 0.0
    for k in range(n):
        x = rng.uniform(-1, 1)
        y = x - prev if high else (x + prev) / 2  # crude high-pass (hat) or low-pass (clap body)
        prev = x
        out.append(amp * math.exp(-decay * k / RATE) * y)
    return out


def make_loop() -> list[float]:
    """One loop of the tune, as floats around -1..1 (not yet normalised)."""
    rng = random.Random(7)  # fixed seed: the same tune every time
    buf = [0.0] * int(LOOP_SECONDS * RATE)
    hat = _noise(0.05, 0.05, 60, rng, True)
    clap = _noise(0.18, 0.16, 22, rng, False)
    kick = _kick(0.55)
    for bar, chord in enumerate(CHORDS):
        t0 = bar * BAR
        _add(buf, t0, _pad([m + 12 for m in chord], BAR, 0.16))
        _add(buf, t0, _tone(_hz(chord[0] - 12), BEAT * 1.8, 0.30, 2.5, bright=0.1))           # bass, beat 1
        _add(buf, t0 + 2 * BEAT, _tone(_hz(chord[0] - 12), BEAT * 1.8, 0.24, 2.5, bright=0.1))  # bass, beat 3
        arp = [chord[0] + 12, chord[1] + 12, chord[2] + 12, chord[1] + 12] * 2
        for j, note in enumerate(arp):  # eighth-note pluck
            _add(buf, t0 + j * BEAT / 2, _tone(_hz(note + 12), BEAT / 2, 0.11 if j % 2 else 0.14, 7.0))
        for b in range(4):
            if b in (0, 2):
                _add(buf, t0 + b * BEAT, kick)
            else:
                _add(buf, t0 + b * BEAT, clap)
            _add(buf, t0 + b * BEAT + BEAT / 2, hat)
    return buf


def make_track(path: Path, seconds: float, fade_in: float = 0.4, fade_out: float = 1.5) -> Path:
    """A mono 16-bit WAV of `seconds`, the loop repeated, faded in and out, peak about -1 dBFS."""
    loop = make_loop()
    n = int(seconds * RATE)
    data = [loop[k % len(loop)] for k in range(n)]
    peak = max(1e-9, max(abs(x) for x in data))
    gain = 0.89 / peak
    fi, fo = max(1, int(fade_in * RATE)), max(1, int(fade_out * RATE))
    pcm = array.array("h")
    for k, x in enumerate(data):
        env = min(1.0, k / fi, (n - k) / fo)
        pcm.append(int(max(-1.0, min(1.0, x * gain * env)) * 32767))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(pcm.tobytes())
    return path


if __name__ == "__main__":
    make_track(Path(sys.argv[1]), float(sys.argv[2]) if len(sys.argv) > 2 else LOOP_SECONDS)
