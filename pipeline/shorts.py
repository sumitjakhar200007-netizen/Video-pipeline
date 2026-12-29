"""Cut a vertical YouTube Short (hook + verdict) from the scenes already made for the long video.

No new AI calls: it reuses the scene images, voice clips and subtitles. Each 16:9 image sits in the
middle of a 1080x1920 frame over a blurred copy of itself, with captions below it.
"""
from __future__ import annotations

import logging
import math
from pathlib import Path

from . import config, watermark
from .video import TAIL_PAD, _run, write_ass

log = logging.getLogger(__name__)

SHORT_W, SHORT_H = 1080, 1920
# 40s, not 58s: the Dec 2026 stats showed viewers leaving a 56s Short after 9 seconds on average (18% watched).
# A shorter Short is watched for a bigger share of its length, which is what the Shorts feed rewards.
MAX_SECONDS = float(config.env("SHORT_MAX_SECONDS", "40"))
CAPTION_MARGIN_V = 470  # captions sit just under the centred image


def pick_scenes(durations: list[float], max_seconds: float = MAX_SECONDS) -> list[int]:
    """Opening scenes (the hook) plus the closing scenes (verdict and takeaway), in order, within max_seconds.

    The ending gets up to ~40% of the time so the Short always lands on the verdict."""
    n = len(durations)
    if n == 0:
        return []
    lengths = [d + TAIL_PAD for d in durations]
    end: list[int] = []
    budget_end = 0.4 * max_seconds
    used = 0.0
    for i in range(n - 1, 0, -1):  # never take scene 0 here; it belongs to the hook
        if used + lengths[i] > budget_end and end:
            break
        if used + lengths[i] > max_seconds:
            break
        end.insert(0, i)
        used += lengths[i]
    start: list[int] = []
    for i in range(n):
        if (end and i >= end[0]) or used + lengths[i] > max_seconds:
            break
        start.append(i)
        used += lengths[i]
    if not start and lengths[0] <= max_seconds - used:
        start = [0]
    return start + end


def vertical_ass(text: str, duration: float, path: Path, overlay: str, overlay_until: float) -> None:
    """The long video's captions, re-laid out for a 1080x1920 frame."""
    write_ass(text, duration, path, overlay=overlay, overlay_until=overlay_until)
    lines = path.read_text(encoding="utf-8").splitlines()
    fields: list[str] = []
    out = []
    for line in lines:
        if line.startswith("PlayResX:"):
            line = f"PlayResX: {SHORT_W}"
        elif line.startswith("PlayResY:"):
            line = f"PlayResY: {SHORT_H}"
        elif line.startswith("Format:") and not fields and "MarginV" in line:
            fields = [f.strip() for f in line.split(":", 1)[1].split(",")]
        elif line.startswith("Style: Pop,") and "Fontsize" in fields:
            vals = line.split(":", 1)[1].split(",")
            idx = fields.index("Fontsize")
            if idx < len(vals) and vals[idx].strip().isdigit():
                vals[idx] = str(min(int(vals[idx]), 96))
                line = "Style:" + ",".join(vals)
        elif line.startswith("Style: Default,") and "MarginV" in fields:
            vals = line.split(":", 1)[1].split(",")
            idx = fields.index("MarginV")
            if idx < len(vals):
                vals[idx] = str(CAPTION_MARGIN_V)
                for side in ("MarginL", "MarginR"):
                    if side in fields:
                        vals[fields.index(side)] = "60"
                line = "Style:" + ",".join(vals)
        out.append(line)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _render(index: int, image: Path, audio: Path, audio_dur: float, scene: dict, work: Path, *,
            mark: Path | None = None, position: int = 0) -> Path:
    """mark: the watermark picture; position: the clip's place in the Short, which picks the watermark's spot."""
    dur = audio_dur + TAIL_PAD
    frames = math.ceil(dur * config.FPS)
    ass = work / f"short_{index:03d}.ass"
    vertical_ass(scene["subtitle"], audio_dur, ass, scene.get("on_screen_text") or "", dur)
    out = work / f"short_{index:03d}.mp4"
    n = max(frames - 1, 1)
    fg_h = round(SHORT_W * 9 / 16 / 2) * 2
    spot = watermark.SHORT_SPOTS[position % len(watermark.SHORT_SPOTS)]
    then = watermark.overlay([spot]) if mark else ","
    vf = (
        f"[0:v]split[src_bg][src_fg];"
        f"[src_bg]scale={SHORT_W}:{SHORT_H}:force_original_aspect_ratio=increase,crop={SHORT_W}:{SHORT_H},"
        f"boxblur=24:2,eq=brightness=-0.12,loop=-1:1:0,setpts=N/({config.FPS}*TB)[bg];"
        f"[src_fg]scale=2160:-2:flags=lanczos,zoompan=z='1+0.08*on/{n}':x='iw/2-(iw/zoom/2)':"
        f"y='ih/2-(ih/zoom/2)':d={frames}:s={SHORT_W}x{fg_h}:fps={config.FPS}[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2-120:shortest=1{then}ass={ass.name},format=yuv420p[v];"
        f"[1:a]aresample=48000,apad[a]"
    )
    _run([
        "ffmpeg", "-y", "-v", "error", "-i", str(image.resolve()), "-i", str(audio.resolve()),
        *(["-i", str(mark.resolve())] if mark else []),
        "-filter_complex", vf, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", str(config.FPS),
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", out.name,
    ], cwd=work)
    return out


def make_short(images: list[Path], audios: list[tuple[Path, float]], scenes: list[dict],
               work: Path, final: Path, hook: dict | None = None, beats: list[dict] | None = None) -> Path:
    """beats: the Short's own script (short_script.py), each {"audio", "duration", "subtitle", "on_screen_text",
    "scene"}, shown over the picture of that video scene. Without beats the Short is cut from the long video:
    hook: {"audio": Path, "duration": float, "subtitle": str, "overlay": str}. Viewers swipe within 2 seconds,
    so the Short opens with the verdict and the most surprising fact (over the verdict scene's picture)
    before the story; the scene budget shrinks to keep it under the limit."""
    work.mkdir(parents=True, exist_ok=True)
    mark = watermark.make(work, watermark.VERTICAL_HEIGHT)
    if beats:
        clips = [_render(5000 + n, images[b["scene"]], b["audio"], b["duration"],
                         {"subtitle": b["subtitle"], "on_screen_text": b.get("on_screen_text", "")}, work,
                         mark=mark, position=n)
                 for n, b in enumerate(beats)]
        return _join(clips, work, final, f"its own script ({len(beats)} beats)")
    hook_len = hook["duration"] + TAIL_PAD if hook else 0.0
    picks = pick_scenes([d for _, d in audios], MAX_SECONDS - hook_len)
    if not picks:
        raise RuntimeError("No scenes to build a Short from")
    clips = []
    if hook:
        last = picks[-1]
        clips.append(_render(9999, images[last], hook["audio"], hook["duration"],
                             {"subtitle": hook["subtitle"], "on_screen_text": hook.get("overlay", "")}, work,
                             mark=mark, position=0))
    clips += [_render(i, images[i], audios[i][0], audios[i][1], scenes[i], work, mark=mark, position=n)
              for n, i in enumerate(picks, start=len(clips))]
    return _join(clips, work, final, f"{'hook + ' if hook else ''}scenes {picks}")


def _join(clips: list[Path], work: Path, final: Path, what: str) -> Path:
    concat_list = work / "short_concat.txt"
    concat_list.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    final.parent.mkdir(parents=True, exist_ok=True)
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", concat_list.name,
          # re-encode audio: copying AAC across clips leaves a click/gap at every join
          "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(final.resolve())], cwd=work)
    log.info("Short made from %s", what)
    return final
