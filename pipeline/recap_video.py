"""Movie recap video from real frames of a film that is out of copyright (recaps/<id>.json).

    python -m pipeline.recap_video recaps/metropolis-1927.json film.mp4 voice_dir/ out/ [music_dir/]

Nothing is generated: every picture is a frame of the film, shown at 5 pictures a second like stop motion, over the
recap's voice lines (recap_voice.py) and our own music (recap_music.py). The channel's see-through watermark jumps to
a new place at every shot change. A shot is a start time in seconds, or [start, seconds] when only that much of the
film may be used (a title card comes next); such a shot plays slower if the line needs more time.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import wave
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

W, H = 1920, 1080
RATE = 48000          # of the sound
PICTURES = 5          # pictures a second
FPS = 25              # of the video file; each picture is held for FPS / PICTURES frames
# How a film is read, unless the recap's own "look" says otherwise: the size its frames are read at, the part without
# the print's black edges, and how fast it plays (old silent prints run slow; sound films need 1.0). An optional "lift" brightens
# night shots (see lift()).
LOOK = {"size": [640, 480], "crop": [10, 6, 630, 470], "speed": 1.25}
WATERMARK_ALPHA = 78       # of 255
FONT = "Inter"
FONT_FILE = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"
# Watermark places (left, top) as shares of the free space; never where the captions are.
SPOTS = [(0.13, 0.08), (0.87, 0.30), (0.50, 0.27), (0.14, 0.52), (0.86, 0.08), (0.50, 0.44), (0.13, 0.30),
         (0.86, 0.56)]
ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{f},56,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,5,2,2,200,200,60,1
Style: Say,{f},60,&H0066E0FF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,6,2,2,220,220,70,1
Style: Pop,{f},104,&H0000E6FF,&H00FFFFFF,&H00000000,&HA0000000,-1,0,0,0,100,100,2,0,1,8,3,8,100,100,70,1
Style: Film,{f},38,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,4,1,7,210,100,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, **kw)
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace")[-1500:])
    return p


def ts(t: float) -> str:
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def captions(text: str, words: list, lead: float, end: float, max_words: int = 7) -> list[tuple[float, float, str]]:
    """Caption chunks timed by the voice's own word times. The caption shows the script's words; the voice reports
    some of them differently (numbers), so chunks are matched by their share of letters between known word times."""
    tokens = text.split()
    chunks, cur = [], []
    for k, tok in enumerate(tokens):
        cur.append(tok)
        left = len(tokens) - k - 1
        if (len(cur) >= max_words and left > 2) or (len(cur) >= 3 and tok[-1] in ".,!?:" and left != 1):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    norm = lambda s: "".join(c for c in s.lower() if c.isalnum())
    starts, j = [], 0  # start time of each token, found by walking both lists together
    for tok in tokens:
        key, hit = norm(tok), None
        for m in range(j, min(j + 4, len(words))):
            got = norm(words[m][2])
            if got and key and (got == key or key.startswith(got) or got.startswith(key)):
                hit = m
                break
        starts.append(words[hit][0] - lead if hit is not None else None)
        if hit is not None:
            j = hit + 1
    out, pos = [], 0
    for c in chunks:
        known = next((s for s in starts[pos:pos + len(c)] if s is not None), None)
        out.append([known, " ".join(c)])
        pos += len(c)
    out[0][0] = 0.0
    for k in range(1, len(out)):
        if out[k][0] is None or out[k][0] <= out[k - 1][0]:
            out[k][0] = out[k - 1][0] + 0.3
    return [(s, out[k + 1][0] if k + 1 < len(out) else end, t) for k, (s, t) in enumerate(out)]


def picture_box(crop) -> tuple[int, int]:
    """Size of the picture on screen, over a blurred copy of itself: old 4:3 films nearly fill the frame, wide films
    fill it, and very wide ones lose a little at the sides instead of getting thick bars."""
    shape = (crop[2] - crop[0]) / (crop[3] - crop[1])
    if shape < 1.5:
        return 1560, H
    return W, min(H, round(W / min(shape, 2.0) / 2) * 2)


def shot_frames(film: str, shot, pictures: int, look: dict = LOOK) -> list[Image.Image]:
    start, limit = (shot if isinstance(shot, (list, tuple)) else (shot, None))
    src_w, src_h = look["size"]
    step = look["speed"] / PICTURES
    if limit and pictures * step > limit:
        step = limit / pictures
    raw = run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", film, "-t", f"{pictures * step + 0.5:.3f}",
               "-vf", f"fps={1 / step:.5f}:round=down,scale={src_w}:{src_h}", "-frames:v", str(pictures),
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]).stdout
    size = src_w * src_h * 3
    frames = [Image.frombytes("RGB", (src_w, src_h), raw[k:k + size]) for k in range(0, len(raw) - size + 1, size)]
    if not frames:
        raise RuntimeError(f"no film frames at {start}")
    frames = lift(frames, look.get("lift", 0))
    return frames + [frames[-1]] * (pictures - len(frames))


def lift(frames: list[Image.Image], target: float) -> list[Image.Image]:
    """Brighten a night shot until its picture reaches the target brightness (0 to 255), so it reads on a phone. One
    curve for the whole shot, so nothing flickers; blacks stay black, and shots that are bright enough are untouched."""
    means = [np.asarray(f.convert("L").resize((64, 36)))[6:30].mean() for f in frames]
    mean = float(np.median(means))
    if not target or mean >= target:
        return frames
    gamma = max(0.55, math.log(target / 255) / math.log(max(mean, 1) / 255))
    curve = [round(255 * (v / 255) ** gamma) for v in range(256)] * 3
    return [f.point(curve) for f in frames]


def watermark(text: str, index: int) -> Image.Image:
    """A full-size see-through layer with the channel name at this shot's place."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    font = ImageFont.truetype(FONT_FILE, 40)
    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=font)
    fx, fy = SPOTS[index % len(SPOTS)]
    x, y = int((W - (x1 - x0)) * fx), int((H - (y1 - y0)) * fy)
    d.text((x + 2, y + 2), text, font=font, fill=(0, 0, 0, WATERMARK_ALPHA))
    d.text((x, y), text, font=font, fill=(255, 255, 255, WATERMARK_ALPHA))
    return layer


def compose(frame: Image.Image, zoom: float, mark: Image.Image, look: dict = LOOK) -> Image.Image:
    pic = frame.crop(look["crop"])
    pic_w, pic_h = picture_box(look["crop"])
    back = ImageOps.fit(pic, (W // 8, H // 8), Image.BILINEAR).filter(ImageFilter.GaussianBlur(6))
    canvas = ImageEnhance.Brightness(back.resize((W, H), Image.BICUBIC)).enhance(0.35)
    # Fill the picture box, keeping a bit more of the top (heads), and zoom slowly.
    w, h = pic.size
    scale = min(w / pic_w, h / pic_h) / zoom
    cw, ch = pic_w * scale, pic_h * scale
    x, y = (w - cw) / 2, (h - ch) * 0.35
    big = pic.resize((pic_w, pic_h), Image.LANCZOS, box=(x, y, x + cw, y + ch))
    big = ImageEnhance.Contrast(big.filter(ImageFilter.UnsharpMask(3, 70, 2))).enhance(1.08)
    canvas.paste(big, ((W - pic_w) // 2, (H - pic_h) // 2))
    canvas.paste(mark, (0, 0), mark)
    return canvas


def render_line(job: dict) -> str:
    out = Path(job["out"])
    n = job["pictures"]
    shots = job["shots"]
    counts = [n // len(shots) + (k < n % len(shots)) for k in range(len(shots))]
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(PICTURES),
         "-i", "-", "-vf", f"fps={FPS},ass={job['ass']},format=yuv420p", "-frames:v", str(n * FPS // PICTURES),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-threads", "1", out.name],
        cwd=out.parent, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for k, (shot, count) in enumerate(zip(shots, counts)):
        mark = watermark(job["mark"], job["first_shot"] + k)
        for j, frame in enumerate(shot_frames(job["film"], shot, count, job["look"])):
            p = j / max(1, count - 1)
            zoom = 1 + 0.07 * (p if (job["first_shot"] + k) % 2 == 0 else 1 - p)
            enc.stdin.write(compose(frame, zoom, mark, job["look"]).tobytes())
    enc.stdin.close()
    err = enc.stderr.read().decode()
    if enc.wait():
        raise RuntimeError(err[-1000:])
    return out.name


def plan(recap: dict, voice: Path) -> list[dict]:
    """Where every line starts and how many pictures it gets."""
    rows, t, shot_no = [], 0.0, 0
    for i, line in enumerate(recap["lines"]):
        words = json.loads((voice / f"line_{i:03d}.json").read_text(encoding="utf-8"))
        slow = recap.get("tempo", {}).get(line["who"], 1.0)  # below 1 = slower speech, same pitch
        words = [[a / slow, b / slow, c] for a, b, c in words]
        lead = max(0.0, words[0][0] - 0.05)
        speech = words[-1][0] + words[-1][1] - lead + 0.15
        pictures = math.ceil((speech + line.get("pause", 0.15)) * PICTURES)
        rows.append(dict(i=i, line=line, words=words, lead=lead, speech=speech, pictures=pictures, start=t, slow=slow,
                         first_shot=shot_no))
        t += pictures / PICTURES
        shot_no += len(line["shots"])
    return rows


def write_ass(row: dict, path: Path, film_label: str) -> None:
    line, dur = row["line"], row["pictures"] / PICTURES
    ev = []
    if line["who"] in ("N", "D"):  # the narrator, and the narrator's darker voice
        for s, e, text in captions(line["text"], row["words"], row["lead"], min(dur, row["speech"] + 0.2)):
            ev.append(f"Dialogue: 0,{ts(s)},{ts(e)},Cap,,0,0,0,,{text}")
    else:
        ev.append(f"Dialogue: 0,{ts(0)},{ts(dur)},Say,,0,0,0,,"
                  f"{{\\c&HFFFFFF&\\fs36}}{line['who']}{{\\r}}\\N“{line['text']}”")
    if line.get("overlay"):
        ev.append(f"Dialogue: 1,{ts(max(0.2, dur - 2.6))},{ts(dur)},Pop,,0,0,0,,{{\\fad(150,100)}}{line['overlay']}")
    if line.get("label"):
        ev.append(f"Dialogue: 1,{ts(0.2)},{ts(5)},Film,,0,0,0,,{{\\fad(200,300)}}{film_label}")
    path.write_text(ASS.format(f=FONT) + "\n".join(ev) + "\n", encoding="utf-8")


def make(source: Path, film: Path, voice: Path, out: Path, music: Path | None = None) -> Path:
    from .recap_music import lay_tracks, make_track

    recap = json.loads(source.read_text(encoding="utf-8"))
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    rows = plan(recap, voice)
    total = rows[-1]["start"] + rows[-1]["pictures"] / PICTURES
    jobs, render = [], render_line
    if recap.get("kind") == "story":  # still pictures instead of a film
        from .story_video import cut_times, render_line as render
    for r in rows:
        write_ass(r, work / f"l{r['i']:03d}.ass", recap["film_label"])
        jobs.append(dict(out=str(work / f"l{r['i']:03d}.mp4"), ass=f"l{r['i']:03d}.ass", pictures=r["pictures"],
                         shots=r["line"]["shots"], first_shot=r["first_shot"], film=str(film.resolve()),
                         mark=recap["watermark"], start=r["start"], snow=recap.get("snow", []),
                         look={**LOOK, **recap.get("look", {})}))
        if recap.get("kind") == "story":
            jobs[-1]["cuts"] = cut_times(r)
    with ProcessPoolExecutor() as pool:
        names = list(pool.map(render, jobs))
    (work / "list.txt").write_text("".join(f"file '{n}'\n" for n in names), encoding="utf-8")

    # Voice: every line cut to its words and put exactly where its pictures start. The samples are placed by hand:
    # ffmpeg's padding came out up to 0.1 s short a line, which put the voice seconds ahead by the end.
    track = np.zeros(round(total * RATE), dtype=np.int16)
    for r in rows:
        raw = run(["ffmpeg", "-v", "error", "-i", str(voice / f"line_{r['i']:03d}.mp3"), "-af",
                   f"atempo={r['slow']},atrim=start={r['lead']:.3f}:duration={r['speech']:.3f},asetpts=PTS-STARTPTS,"
                   f"loudnorm=I=-17:TP=-2:LRA=9,aresample={RATE},afade=t=in:d=0.02",
                   "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]).stdout
        at = round(r["start"] * RATE)
        samples = np.frombuffer(raw, dtype=np.int16)[:round(r["pictures"] / PICTURES * RATE)]
        track[at:at + len(samples)] = samples
    with wave.open(str(work / "voice.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(track.tobytes())
    sections = [(r["start"], r["line"]["section"]) for r in rows if r["line"].get("section")]
    if recap.get("music"):
        lay_tracks(work / "music.wav", total, recap["music"], sections, music)
    else:
        make_track(work / "music.wav", total, [s for s, _ in sections])
    final = out / "video.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
         "-i", "voice.wav", "-i", "music.wav", "-filter_complex",
         "[1:a]highpass=f=70,asplit[v][k];[2:a]volume=0.85[m];"
         "[m][k]sidechaincompress=threshold=0.05:ratio=1.8:attack=40:release=400[d];"
         "[v][d]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]",
         "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}",
         "-movflags", "+faststart", str(final.resolve())], cwd=work)
    (out / "timeline.json").write_text(json.dumps(dict(seconds=total, sections=sections, lines=[
        dict(i=r["i"], start=r["start"], seconds=r["pictures"] / PICTURES, who=r["line"]["who"], text=r["line"]["text"],
             shots=r["line"]["shots"]) for r in rows]), indent=1), encoding="utf-8")
    return final


if __name__ == "__main__":
    a = [Path(x) for x in sys.argv[1:6]]
    print(make(*a))
