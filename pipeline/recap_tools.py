"""Helpers for making and checking a movie recap (see recaps/RECIPE.md).

    python -m pipeline.recap_tools sheet film.mp4 sheet.jpg 0:5200:60          # film frames with their times
    python -m pipeline.recap_tools sheet film.mp4 sheet.jpg 640:660:2 900:920:2 # closer looks, several at once
    python -m pipeline.recap_tools shots recap.json film.mp4 out/shots          # what every shot really shows
    python -m pipeline.recap_tools listen film.mp4 words.txt                    # what a sound film says, and when
    python -m pipeline.recap_tools music recap.json music/                      # downloads the recap's tracks
    python -m pipeline.recap_tools length recap.json voice/                     # how long the video will be
    python -m pipeline.recap_tools check recap.json voice/ out/                 # the finished video against the script
    python -m pipeline.recap_tools pack out/video.mp4 folder/ name              # one 1080p file under 150 MB

`listen` and `check` need faster-whisper (pip install faster-whisper, in its own virtual environment).
"""
from __future__ import annotations

import difflib
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .recap_video import FONT_FILE, LOOK, PICTURES, plan, run, shot_frames


def _still(film: str, t: float, width: int = 172) -> Image.Image:
    raw = run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", film, "-frames:v", "1", "-vf", f"scale={width}:-2",
               "-f", "image2pipe", "-c:v", "ppm", "-"]).stdout
    im = Image.new("RGB", (width, 100))
    if raw:
        import io
        im = Image.open(io.BytesIO(raw)).convert("RGB")
    _label(im, f"{t:g}")
    return im


def _label(im: Image.Image, text: str, xy=(0, 0)) -> None:
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(FONT_FILE, 14)
    box = d.textbbox((xy[0] + 2, xy[1]), text, font=font)
    d.rectangle((xy[0], xy[1], box[2] + 2, box[3] + 2), fill=0)
    d.text((xy[0] + 2, xy[1]), text, font=font, fill=(255, 255, 0))


def sheet(film: str, out: str, *ranges: str) -> None:
    times = []
    for r in ranges:
        start, end, step = map(float, r.split(":"))
        times += list(np.arange(start, end, step))
    with ThreadPoolExecutor(4) as ex:
        stills = list(ex.map(lambda t: _still(film, float(t)), times))
    w, h, cols = stills[0].width, max(s.height for s in stills), 11
    im = Image.new("RGB", (cols * w, -(-len(stills) // cols) * h))
    for k, s in enumerate(stills):
        im.paste(s, (k % cols * w, k // cols * h))
    im.save(out, quality=85)


def shots(recap: str, film: str, prefix: str) -> None:
    """First, middle and last picture of every shot, to catch title cards and pictures that miss the words."""
    r = json.loads(Path(recap).read_text(encoding="utf-8"))
    look = {**LOOK, **r.get("look", {})}
    todo = [(i, s) for i, line in enumerate(r["lines"]) for s in line["shots"]]
    with ThreadPoolExecutor(4) as ex:
        frames = list(ex.map(lambda a: shot_frames(film, a[1], 15, look), todo))
    for page in range(0, len(todo), 40):
        im = Image.new("RGB", (4 * 480, 10 * 120))
        for j, ((i, s), f) in enumerate(zip(todo[page:page + 40], frames[page:page + 40])):
            x, y = j % 4 * 480, j // 4 * 120
            for m, k in enumerate((0, 7, 14)):
                im.paste(f[k].resize((158, 118)), (x + m * 158, y))
            _label(im, f"{i}: {s[0] if isinstance(s, list) else s}", (x, y))
        im.save(f"{prefix}{page // 40}.jpg", quality=85)
    print(len(todo), "shots")


def length(recap: str, voice: str) -> float:
    rows = plan(json.loads(Path(recap).read_text(encoding="utf-8")), Path(voice))
    total = rows[-1]["start"] + rows[-1]["pictures"] / PICTURES
    story = next((r["start"] for r in rows if r["line"].get("section") and r["i"]), 0)
    print(f"video {total:.1f} s ({'ok' if 480 <= total <= 600 else 'NOT 8 to 10 minutes'}), "
          f"intro {story:.1f} s ({'ok' if 0 < story < 10 else 'NOT under 10 seconds'})")
    return total


def _sound(path: str, rate: int) -> np.ndarray:
    raw = run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768


def listen(film: str, out: str) -> None:
    from faster_whisper import WhisperModel

    model = WhisperModel("base.en", device="cpu", compute_type="int8", cpu_threads=4)
    parts, _ = model.transcribe(_sound(film, 16000), beam_size=1, vad_filter=True)
    Path(out).write_text("".join(f"{p.start:.0f} {p.text.strip()}\n" for p in parts), encoding="utf-8")


LIBRARY = "https://incompetech.com/music/royalty-free/"


def music(recap: str, folder: str) -> None:
    """Kevin MacLeod tracks, CC BY 4.0: free for monetized videos as long as the description credits them."""
    import requests

    tracks = {x["title"]: x for x in requests.get(LIBRARY + "pieces.json", timeout=60).json()}
    Path(folder).mkdir(parents=True, exist_ok=True)
    for title in dict.fromkeys(m["title"] for m in json.loads(Path(recap).read_text(encoding="utf-8"))["music"]):
        if "licenses/by/4.0" not in tracks[title]["license"]:
            raise ValueError(f"{title}: unexpected licence {tracks[title]['license']}")
        path = Path(folder) / f"{title}.mp3"
        if not path.exists():
            r = requests.get(LIBRARY + "mp3-royaltyfree/" + requests.utils.quote(tracks[title]["filename"]), timeout=120)
            r.raise_for_status()
            path.write_bytes(r.content)
        print(f'"{title}" Kevin MacLeod (incompetech.com)')


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def compare(said: list, heard: list) -> tuple[list, list]:
    """(time error of every word heard as written, the places where something else was heard)."""
    match = difflib.SequenceMatcher(None, [x[1] for x in said], [x[1] for x in heard], autojunk=False)
    errors, other = [], []
    for op, a, b, c, d in match.get_opcodes():
        if op == "equal":
            errors += [(said[a + k][0], heard[c + k][0] - said[a + k][0]) for k in range(b - a)]
        else:
            other.append((said[min(a, len(said) - 1)][0], " ".join(x[1] for x in said[a:b]),
                          " ".join(x[1] for x in heard[c:d])))
    return errors, other


NUMBERS = dict(zip("one two three four five six seven eight nine ten twenty thirty forty fifty sixty seventy eighty "
                   "ninety".split(), [*range(1, 11), *range(20, 100, 10)]))


def number(text: str) -> int | None:
    """'two hundred and fifty' -> 250; None when it is not a written-out number."""
    total = 0
    for w in text.split():
        if w == "hundred" and total:
            total *= 100
        elif w in NUMBERS:
            total += NUMBERS[w]
        elif w != "and":
            return None
    return total or None


def check(recap: str, voice: str, out: str, shortest: float = 480, longest: float = 600) -> bool:
    from faster_whisper import WhisperModel

    ok = True

    def say(good: bool, text: str) -> None:
        nonlocal ok
        ok &= good
        print("ok  " if good else "BAD ", text)

    video = str(Path(out) / "video.mp4")
    probe = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", video]).stdout)["streams"]
    long = {s["codec_type"]: float(s["duration"]) for s in probe}
    say(abs(long["video"] - long["audio"]) < 0.1, f"picture {long['video']:.1f} s, sound {long['audio']:.1f} s")
    total = length(recap, voice)
    say(abs(total - long["video"]) < 0.1 and shortest <= total <= longest, "length")

    log = subprocess.run(["ffmpeg", "-hide_banner", "-i", video, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    lufs = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", log)[-1])
    peak = float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", log)[-1])
    say(-17 < lufs < -13 and peak < -0.5, f"loudness {lufs} LUFS, peak {peak} dB")

    rows = plan(json.loads(Path(recap).read_text(encoding="utf-8")), Path(voice))
    said = [(r["start"] + a - r["lead"], _norm(t)) for r in rows for a, _, c in r["words"]
            for t in re.split(r"[\s\-]+", c) if _norm(t)]
    model = WhisperModel("base.en", device="cpu", compute_type="int8", cpu_threads=4)
    parts, _ = model.transcribe(_sound(video, 16000), word_timestamps=True, beam_size=1)
    heard = [(w.start, _norm(w.word)) for p in parts for w in p.words if _norm(w.word)]
    errors, other = compare(said, heard)
    say(len(errors) > 0.93 * len(said), f"{len(errors)} of {len(said)} words heard as written")
    for lo in range(0, int(total), 90):
        e = sorted(x for t, x in errors if lo <= t < lo + 90)
        say(bool(e) and abs(e[len(e) // 2]) < 0.15, f"from {lo} s the voice is {e[len(e) // 2] if e else 9:+.2f} s off")
    for t, a, b in other:
        if b.isdigit() and number(a) == int(b):
            continue  # the same number, heard as digits
        if len(a.split()) > 3 or not b:
            say(False, f"at {t:.0f} s: written '{a}', heard '{b}'")
        else:
            print("     ", f"{t:.0f} s: {a} / {b}")
    return bool(ok)  # numpy's own False is not `is False`, so a failed check used to end like a good one


LIMIT_MB = 150  # Sj, 27 Dec 2026: one file per recap, under this size


def pack(video: str, folder: str, name: str) -> Path:
    """One 1080p copy at the best quality that stays under LIMIT_MB, so the phone can download it."""
    Path(folder).mkdir(parents=True, exist_ok=True)
    out = Path(folder) / f"{name}.mp4"
    for crf in (23, 25, 27, 30):
        run(["ffmpeg", "-y", "-v", "error", "-i", video, "-crf", str(crf), "-c:v", "libx264", "-preset", "medium",
             "-x264-params", "aq-mode=3", "-g", "250", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
             str(out)])
        size = out.stat().st_size / 1e6
        print(out, f"{size:.0f} MB", flush=True)
        if size < LIMIT_MB:
            return out
    raise RuntimeError(f"{out} is still over {LIMIT_MB} MB")


if __name__ == "__main__":
    command = {"sheet": sheet, "shots": shots, "listen": listen, "music": music, "length": length,
                "check": check, "pack": pack}[sys.argv[1]]
    if command(*sys.argv[2:]) is False:
        sys.exit(1)
