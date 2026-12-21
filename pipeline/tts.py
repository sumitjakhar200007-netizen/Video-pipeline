"""Hinglish voiceover with free Microsoft Edge neural voices."""
from __future__ import annotations

import asyncio
import logging
import subprocess
import time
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


def _trim(raw: Path, path: Path) -> Path:
    """Cut the voice's own lead-in and trailing silence so every scene joins with the same short pause."""
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-af", TRIM, "-ar", "24000", "-ac", "1",
                        str(path)], check=True)
        if media_duration(path) >= 0.5:
            return path
    except (subprocess.CalledProcessError, ValueError) as exc:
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
            path = _trim(path, out_dir / f"scene_{i:03d}.wav")
        dur = media_duration(path)
        if dur < 0.5:
            raise TTSFailed(f"Voiceover for scene {i} is too short ({dur:.2f}s)")
        results.append((path, dur))
    return results
