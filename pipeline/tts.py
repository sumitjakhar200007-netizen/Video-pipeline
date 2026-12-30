"""Hinglish voiceover with free Microsoft Edge neural voices."""
from __future__ import annotations

import array
import asyncio
import logging
import math
import subprocess
import time
import wave
from pathlib import Path

from . import config
from .voice import normalize_tts, normalize_tts_en

log = logging.getLogger(__name__)


class TTSFailed(RuntimeError):
    pass


def media_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(out)


async def _speak(text: str, path: Path, voice: str | None = None, rate: str | None = None) -> None:
    import edge_tts  # imported lazily so offline tests do not need it

    comm = edge_tts.Communicate(text, voice or config.TTS_VOICE, rate=rate or config.TTS_RATE)
    await comm.save(str(path))


def _silent(seconds: float, path: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", f"{seconds:.2f}",
         "-c:a", "libmp3lame", "-b:a", "48k", str(path)],
        check=True,
    )


TRIM = ("silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.05,areverse,"
        "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.05,areverse")


# Inside a scene the Hindi voice stops about 0.9 s after most sentences, longer than the pause between two scenes, so a
# punch line lands late. TIGHT leaves about 0.4 s.
TIGHT = "silenceremove=stop_periods=-1:stop_duration=0.2:stop_silence=0.2:stop_threshold=-50dB"
# The voice says some lines much more quietly than the rest ("Na pair, na neend" was 7 dB down on 28 Dec). Each sentence
# gets one steady gain that takes it most of the way to LEVEL_DB, so the stress inside a sentence stays as spoken.
LEVEL_DB, LEVEL_SHARE, LEVEL_MAX_DB = -18.0, 0.8, 8.0


def _level(path: Path) -> None:
    """Even out the loudness from sentence to sentence, in place. The length does not change."""
    with wave.open(str(path)) as w:
        params, pcm = w.getparams(), array.array("h", w.readframes(w.getnframes()))
    step = params.framerate // 50  # 20 ms
    power = [sum(v * v for v in pcm[i:i + step]) / step for i in range(0, len(pcm), step)]
    quiet = (32768 * 10 ** (-45 / 20)) ** 2
    spans, start, gap = [], None, 0  # spoken stretches, split where the voice stops for 0.24 s or more
    for i, p in enumerate(power + [0.0] * 12):
        if p > quiet:
            start, gap = (i if start is None else start), 0
        elif start is not None:
            gap += 1
            if gap >= 12:
                spans.append((start, i - gap + 1))
                start = None
    if not spans:
        return
    gains = []
    for a, b in spans:
        db = 10 * math.log10(sum(power[a:b]) / (b - a) / 32768 ** 2)
        gain = 10 ** (max(-LEVEL_MAX_DB, min(LEVEL_MAX_DB, (LEVEL_DB - db) * LEVEL_SHARE)) / 20)
        peak = max(abs(v) for v in pcm[a * step:b * step]) or 1
        gains.append(min(gain, 0.95 * 32767 / peak))
    # change from one gain to the next in the middle of the silence between two sentences
    edges = [0] + [(spans[i][1] + spans[i + 1][0]) // 2 * step for i in range(len(spans) - 1)] + [len(pcm)]
    for gain, a, b in zip(gains, edges, edges[1:]):
        for i in range(a, b):
            pcm[i] = max(-32768, min(32767, round(pcm[i] * gain)))
    with wave.open(str(path), "wb") as w:
        w.setparams(params)
        w.writeframes(pcm.tobytes())


def _trim(raw: Path, path: Path, tight: bool = False) -> Path:
    """Cut the voice's own lead-in and trailing silence so every scene joins with the same short pause. `tight` also
    shortens the stops between sentences and evens out the loudness. The clip's length is measured after this, so
    pictures and captions follow it."""
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-af",
                        f"{TRIM},{TIGHT}" if tight else TRIM, "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le",
                        str(path)], check=True)
        if media_duration(path) >= 0.5:
            if tight:
                _level(path)
            return path
    except (subprocess.CalledProcessError, ValueError, wave.Error) as exc:
        log.warning("Silence trim failed for %s: %s", raw.name, exc)
    return raw


# The free Edge voice service sometimes drops for a few minutes (close code 1006, rate limiting). A scene's voice is
# retried with growing waits (about 7 minutes in all) before the video is given up, and a cap on the waiting for the
# whole video keeps a service that keeps dropping from running into the workflow's time limit.
RETRY_WAITS = (5, 15, 30, 60, 120, 180)  # seconds before attempts 2, 3, ...
RETRY_BUDGET_S = 20 * 60


def synthesize(scenes: list[dict], out_dir: Path, voice: str | None = None, rate: str | None = None,
               fallback: str | None = None, lang: str | None = None) -> list[tuple[Path, float]]:
    """`voice`, `rate`, `fallback` and `lang` override the format's settings (the verdict reels pass their own, so
    Hinglish and English reels can be made in one run). Left out, everything is as before."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    main_voice = voice or config.TTS_VOICE
    backup = fallback if voice else config.TTS_FALLBACK_VOICE
    voice = main_voice
    waited = 0.0
    for i, scene in enumerate(scenes):
        path = out_dir / f"scene_{i:03d}.mp3"
        clean = normalize_tts_en if lang == "en" else normalize_tts
        text = clean(scene["narration_tts"]) or scene["narration_tts"].strip()
        if config.OFFLINE_TEST:
            _silent(max(2.0, len(scene["subtitle"].split()) / 2.4), path)
        else:
            last = None
            # The backup voice (English only) is tried only for the first scene, and then kept for the whole video
            # so the voice never changes halfway.
            voices = [voice] + ([backup] if i == 0 and backup and voice == main_voice else [])
            done = False
            for v in voices:
                for attempt in range(len(RETRY_WAITS) + 1):
                    if attempt:
                        pause = RETRY_WAITS[attempt - 1]
                        if waited + pause > RETRY_BUDGET_S:
                            break
                        log.warning("Voiceover for scene %d failed (%s); trying again in %ds", i, last, pause)
                        time.sleep(pause)
                        waited += pause
                    try:
                        asyncio.run(_speak(text, path, v, rate) if rate else _speak(text, path, v))
                        if path.exists() and path.stat().st_size > 1_000:
                            done = True
                            break
                        last = "empty audio"
                    except Exception as exc:  # noqa: BLE001 - network/websocket errors vary by version
                        last = exc
                if done:
                    if v != voice:
                        log.warning("Voice %s failed (%s); using %s for this video", voice, last, v)
                        voice = v
                    break
            if not done:
                raise TTSFailed(f"Voiceover failed for scene {i}: {last}")
            path = _trim(path, out_dir / f"scene_{i:03d}.wav", tight=(lang or config.lang()) != "en")
        dur = media_duration(path)
        if dur < 0.5:
            raise TTSFailed(f"Voiceover for scene {i} is too short ({dur:.2f}s)")
        results.append((path, dur))
    return results
