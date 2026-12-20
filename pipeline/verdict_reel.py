""""Reel Ka Sach": a 30-50 second vertical reel from one verdict file (verdicts/*.json).

A verdict file is written after a viral "earn money" reel has been checked (most with our own backtests). It holds
the beats word for word, the numbers that are allowed, and a chart. Nothing here asks an AI for words, so a reel
can't say anything the verdict file doesn't:
  - every number spoken, captioned or shown must be in the file's "numbers" list (taken from the test report);
  - no buy or sell calls, targets, tips, links, handles or "comment for link" lines (SEBI finfluencer rules,
    and the plan's own rules: education and debunking only, never naming the original creator);
  - the verdict beat comes at the end, and the reel must be 25 to 50 seconds long.
The host and charts are drawn by code, the voice is the free Edge voice the other series use.

    python -m pipeline.verdict_reel verdicts/gold-first-red-candle.json [more.json ...]
    OFFLINE_TEST=true python -m pipeline.verdict_reel verdicts/*.json    # silent audio, no network

Each reel goes to output/verdict/<id>/: reel.mp4, captions.srt, upload_details.txt, run.json.
"""
from __future__ import annotations

import json
import logging
import math
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import config
from .host import draw_host
from .tts import synthesize
from .video import _ass_escape, _run, _ts, chunk_subtitle

log = logging.getLogger("pipeline.verdict_reel")

W, H = 1080, 1920
FPS = 30
SERIES = "REEL KA SACH"
VERDICTS = {"SACH": (34, 160, 74), "AADHA SACH": (234, 179, 8), "JHOOTH": (220, 38, 38)}
KINDS = ("hook", "claim", "check", "verdict", "takeaway")
POSE = {"hook": "talk", "claim": "point", "check": "check", "verdict": "shock", "takeaway": "talk"}
MIN_SECONDS, MAX_SECONDS = 25.0, 50.0
TAIL_PAD = 0.25
EDUCATION_LINE = "Education only. Not investment advice."
BG_TOP, BG_BOTTOM = (16, 24, 48), (8, 12, 26)

# Words a debunking channel must never say (SEBI: no buy/sell calls or tips from unregistered people), plus the
# growth tricks we call out in other people's reels. Whole words, any case, in Roman and Devanagari.
BANNED = [
    r"buy", r"sell", r"kharido", r"khareedo", r"becho", r"target price", r"stop ?loss lagao", r"tip", r"tips",
    r"call", r"calls", r"telegram", r"whatsapp group", r"link in bio", r"link", r"dm", r"comment karo",
    r"comment", r"follow karo", r"referral", r"guaranteed", r"pakka profit", r"खरीदो", r"बेचो", r"टिप्स",
]
_BANNED_RE = re.compile(r"(?<![\w\u0900-\u097F])(" + "|".join(BANNED) + r")(?![\w\u0900-\u097F])", re.I)
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


class VerdictError(ValueError):
    """The verdict file breaks a rule; no reel is made from it."""


# ---------- checks ----------

def numbers_in(text: str) -> set[str]:
    """Numbers as written, with Indian/English thousands commas removed: '1,780' -> '1780', '2.1' stays."""
    text = str(text).translate(_DEV_DIGITS)
    found = set()
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        found.add(m.replace(",", "").rstrip("."))
    return found


def _texts(v: dict) -> list[tuple[str, str]]:
    out = [("title", v.get("title", "")), ("caption", v.get("caption", ""))]
    out += [(f"hashtag {i + 1}", h) for i, h in enumerate(v.get("hashtags", []))]
    for i, b in enumerate(v.get("beats", [])):
        for key in ("say", "subtitle", "card"):
            out.append((f"beat {i + 1} {key}", b.get(key, "")))
    chart = v.get("chart") or {}
    out.append(("chart title", chart.get("title", "")))
    out.append(("chart note", chart.get("note", "")))
    for bar in chart.get("bars", []):
        out.append(("chart label", bar.get("label", "")))
    return out


def validate(v: dict) -> list[str]:
    """All rule breaks in a verdict file (empty list = fine)."""
    problems = []
    for key in ("id", "verdict", "numbers", "beats", "title", "caption"):
        if not v.get(key):
            problems.append(f"missing {key}")
    if problems:
        return problems
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", v["id"]):
        problems.append("id must be lowercase words joined by hyphens")
    if v.get("lang", "hi") != "hi":
        problems.append("only Hinglish (lang 'hi') is supported for now")
    if v["verdict"] not in VERDICTS:
        problems.append(f"verdict must be one of {list(VERDICTS)}")
    allowed = set()
    for n in v["numbers"]:
        allowed |= numbers_in(n)
    beats = v["beats"]
    if not 4 <= len(beats) <= 7:
        problems.append("a reel has 4 to 7 beats")
    kinds = [b.get("kind") for b in beats]
    for i, b in enumerate(beats):
        if b.get("kind") not in KINDS:
            problems.append(f"beat {i + 1}: kind must be one of {KINDS}")
        if not b.get("say") or not b.get("subtitle"):
            problems.append(f"beat {i + 1}: needs both 'say' (for the voice) and 'subtitle'")
        if re.search(r"[\u0900-\u097F]", b.get("subtitle", "")):
            problems.append(f"beat {i + 1}: subtitle must be Roman Hinglish (no Devanagari)")
    if kinds and kinds[0] != "hook":
        problems.append("the first beat must be the hook")
    if kinds.count("verdict") != 1:
        problems.append("exactly one verdict beat")
    elif kinds.index("verdict") < len(kinds) - 2:
        problems.append("the verdict beat must be one of the last two beats")
    if "check" not in kinds:
        problems.append("at least one 'check' beat (what we tested)")
    if any(b.get("show") == "chart" for b in beats) and not (v.get("chart") or {}).get("bars"):
        problems.append("a beat shows the chart but the file has no chart bars")
    nbars = len((v.get("chart") or {}).get("bars", []))
    if nbars and not 2 <= nbars <= 4:
        problems.append(f"the chart has {nbars} bars; use 2 to 4")
    for where, text in _texts(v):
        extra = numbers_in(text) - allowed
        if extra:
            problems.append(f"{where}: numbers not in the verdict file's list: {sorted(extra)}")
        hit = _BANNED_RE.search(str(text))
        if hit:
            problems.append(f"{where}: '{hit.group(0)}' is not allowed (no tips, calls, links or comment hooks)")
        if "@" in str(text):
            problems.append(f"{where}: no @handles; we never name the original reel's creator")
    for bar in (v.get("chart") or {}).get("bars", []):
        if not numbers_in(f"{abs(float(bar.get('value', 0))):g}") <= allowed | {"0"}:
            problems.append(f"chart value {bar.get('value')} is not in the numbers list")
    before = beats[: kinds.index("verdict")] if kinds.count("verdict") == 1 else []
    for i, b in enumerate(before):
        for word in VERDICTS:
            if re.search(rf"(?<![A-Za-z]){word}(?![A-Za-z])", b.get("card", "")):
                problems.append(f"beat {i + 1}: card gives the verdict '{word}' before the verdict beat")
    return problems


def load(path: Path) -> dict:
    v = json.loads(path.read_text(encoding="utf-8"))
    problems = validate(v)
    if problems:
        raise VerdictError(f"{path.name}: " + "; ".join(problems))
    return v


# ---------- drawing ----------

_FONT_DIRS = ["/usr/share/fonts/truetype/noto", "/usr/share/fonts/opentype/noto", "/usr/share/fonts/truetype/dejavu"]
_FONT_FILES = {"black": ["NotoSans-Black.ttf", "NotoSans-ExtraBold.ttf", "NotoSans-Bold.ttf", "DejaVuSans-Bold.ttf"],
               "bold": ["NotoSans-Bold.ttf", "DejaVuSans-Bold.ttf"],
               "regular": ["NotoSans-Regular.ttf", "DejaVuSans.ttf"]}


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    for name in _FONT_FILES[weight]:
        for d in _FONT_DIRS:
            p = Path(d) / name
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


def _wrap(d: ImageDraw.ImageDraw, text: str, f, max_w: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if d.textlength(trial, font=f) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _fit_text(d, text: str, weight: str, max_w: int, max_h: int, start: int = 110, low: int = 44):
    """Largest font size that fits the box; returns (font, lines, line_height)."""
    size = start
    while size >= low:
        f = font(weight, size)
        lines = _wrap(d, text, f, max_w)
        lh = int(size * 1.18)
        if len(lines) * lh <= max_h and all(d.textlength(x, font=f) <= max_w for x in lines):
            return f, lines, lh
        size -= 4
    f = font(weight, low)
    return f, _wrap(d, text, f, max_w), int(low * 1.18)


def _background() -> Image.Image:
    img = Image.new("RGB", (W, H), BG_TOP)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        d.line([(0, y), (W, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
    for x in range(0, W, 90):  # faint grid, like graph paper: "we check the numbers"
        d.line([(x, 0), (x, H)], fill=(28, 38, 66), width=1)
    for y in range(0, H, 90):
        d.line([(0, y), (W, y)], fill=(28, 38, 66), width=1)
    return img


def _header(d: ImageDraw.ImageDraw) -> None:
    f = font("black", 46)
    tw = d.textlength(SERIES, font=f)
    x = (W - tw - 60) / 2
    d.rounded_rectangle([x, 70, x + tw + 60, 140], radius=18, fill=(255, 196, 0))
    d.text((x + 30, 80), SERIES, font=f, fill=(16, 24, 48))


CARD = (60, 190, W - 60, 830)   # the card area (left, top, right, bottom)
HOST_BOX = (0, 850, W, 1390)    # host stands here
# Captions (ASS) sit around y 1430-1600, above the platforms' own buttons and text at the bottom.


def _card(d: ImageDraw.ImageDraw, tag: str, tag_colour, text: str, colour=(255, 255, 255), reserve: int = 0) -> None:
    """`reserve` keeps that many pixels free at the bottom (for the education line)."""
    l, t, r, b = CARD
    d.rounded_rectangle([l, t, r, b], radius=36, fill=(30, 42, 78), outline=(70, 90, 140),
                        width=4)
    if tag:
        ft = font("black", 40)
        tw = d.textlength(tag, font=ft)
        d.rounded_rectangle([l + 40, t + 40, l + 40 + tw + 44, t + 104], radius=14, fill=tag_colour)
        d.text((l + 62, t + 48), tag, font=ft, fill=(255, 255, 255))
    if text:
        top = t + (140 if tag else 60)
        f, lines, lh = _fit_text(d, text, "black", r - l - 100, b - top - 50 - reserve)
        y = top + max(0, (b - top - 40 - reserve - len(lines) * lh) // 2)
        for line in lines:
            lw = d.textlength(line, font=f)
            d.text(((l + r - lw) / 2, y), line, font=f, fill=colour)
            y += lh


def _chart(d: ImageDraw.ImageDraw, chart: dict) -> None:
    """Horizontal bars with a zero line: losses red to the left, gains green to the right."""
    l, t, r, b = CARD
    d.rounded_rectangle([l, t, r, b], radius=36, fill=(30, 42, 78), outline=(70, 90, 140), width=4)
    ft = font("bold", 44)
    title_lines = _wrap(d, chart.get("title", ""), ft, r - l - 80)
    y = t + 34
    for line in title_lines[:2]:
        d.text((l + 40, y), line, font=ft, fill=(255, 255, 255))
        y += 54
    bars = chart["bars"][:4]
    unit = chart.get("unit", "")
    vals = [float(x["value"]) for x in bars]
    span = max(max(abs(v) for v in vals), 1e-9)
    has_neg, has_pos = min(vals) < 0, max(vals) > 0
    fl, fv = font("bold", 38), font("black", 46)
    signed = has_neg  # a "+" only makes sense next to losses; a hit rate of 49% is not "+49%"
    labels = [f"{'+' if signed and x > 0 else ''}{x:g}{unit}" for x in vals]
    room = max(d.textlength(x, font=fv) for x in labels) + 24  # value labels sit outside the bars
    plot_l, plot_r = l + 60 + (room if has_neg else 0), r - 60 - (room if has_pos else 0)
    if has_neg and has_pos:
        zero = plot_l + (plot_r - plot_l) * (abs(min(vals)) / (abs(min(vals)) + max(vals)))
        scale = (plot_r - plot_l) / (abs(min(vals)) + max(vals))
    elif has_neg:
        zero, scale = plot_r, (plot_r - plot_l) / span
    else:
        zero, scale = plot_l, (plot_r - plot_l) / span
    top = y + 20
    note_h = 70 if chart.get("note") else 20
    row_h = min(150, (b - top - note_h) // len(bars))
    for i, bar in enumerate(bars):
        v = float(bar["value"])
        yy = top + i * row_h
        d.text((l + 60, yy), str(bar["label"]), font=fl, fill=(210, 220, 240))
        by0, by1 = yy + 48, yy + 48 + max(34, row_h - 70)
        x0, x1 = sorted([zero, zero + v * scale])
        x1 = max(x1, x0 + 6)
        colour = (220, 38, 38) if v < 0 else (34, 160, 74)
        if bar.get("highlight"):
            colour = (255, 196, 0) if v >= 0 else (220, 38, 38)
        d.rounded_rectangle([x0, by0, x1, by1], radius=10, fill=colour)
        d.line([(zero, by0 - 2), (zero, by1 + 4)], fill=(200, 210, 230), width=4)  # zero mark per row, clear of labels
        label = labels[i]
        lw = d.textlength(label, font=fv)
        lx = x0 - lw - 14 if v < 0 else x1 + 14
        d.text((lx, by0 - 4), label, font=fv, fill=(255, 255, 255))
    if chart.get("note"):
        fn = font("regular", 30)
        d.text((l + 40, b - 62), chart["note"], font=fn, fill=(170, 180, 205))


def _stamp(img: Image.Image, verdict: str) -> None:
    """Big rotated verdict stamp in the card area."""
    colour = VERDICTS[verdict]
    tmp = Image.new("RGBA", (W, 420), (0, 0, 0, 0))
    td = ImageDraw.Draw(tmp)
    size = 150
    while True:  # rotated 8 degrees, so leave extra margin inside the card
        f = font("black", size)
        tw = td.textlength(verdict, font=f)
        if tw + 100 <= (CARD[2] - CARD[0]) - 140 or size <= 70:
            break
        size -= 6
    x0 = (W - tw) / 2 - 50
    bx = td.textbbox((0, 0), verdict, font=f)
    th, mid = bx[3] - bx[1], 205
    td.rounded_rectangle([x0, mid - th / 2 - 55, x0 + tw + 100, mid + th / 2 + 55], radius=30,
                         outline=colour + (255,), width=18)
    td.text(((W - tw) / 2, mid - th / 2 - bx[1]), verdict, font=f, fill=colour + (255,))
    tmp = tmp.rotate(-8, resample=Image.BICUBIC, expand=False)
    l, t, r, b = CARD
    img.paste(tmp, (0, (t + b) // 2 - 280), tmp)


def draw_frame(v: dict, beat: dict, mouth_open: bool) -> Image.Image:
    img = _background()
    d = ImageDraw.Draw(img)
    _header(d)
    kind = beat["kind"]
    if kind == "verdict":
        l, t, r, b = CARD
        d.rounded_rectangle([l, t, r, b], radius=36, fill=(30, 42, 78), outline=(70, 90, 140), width=4)
        _stamp(img, v["verdict"])
        if beat.get("card"):
            f = font("bold", 46)
            lines = _wrap(d, beat["card"], f, r - l - 100)[:2]
            y = b - 36 - 56 * len(lines)
            for line in lines:
                lw = d.textlength(line, font=f)
                d.text(((l + r - lw) / 2, y), line, font=f, fill=(255, 255, 255))
                y += 56
    elif beat.get("show") == "chart":
        _chart(d, v["chart"])
    else:
        tag = {"hook": "", "claim": "VIRAL CLAIM", "check": "HUMNE CHECK KIYA", "takeaway": "SEEKH"}[kind]
        tag_colour = {"claim": (220, 38, 38), "check": (38, 132, 255), "takeaway": (34, 160, 74)}.get(kind, (0, 0, 0))
        colour = (255, 214, 0) if kind == "hook" else (255, 255, 255)
        _card(d, tag, tag_colour, beat.get("card", ""), colour, reserve=60 if kind == "takeaway" else 0)
    if kind == "takeaway":
        f = font("bold", 32)
        tw = d.textlength(EDUCATION_LINE, font=f)
        d.text(((W - tw) / 2, CARD[3] - 70), EDUCATION_LINE, font=f, fill=(200, 210, 230))
    host = draw_host(POSE[kind], mouth_open, height=HOST_BOX[3] - HOST_BOX[1])
    img.paste(host, ((W - host.width) // 2, HOST_BOX[1]), host)
    return img


# ---------- captions, clips ----------

ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},70,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,6,2,2,70,150,{margin},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
CAPTION_MARGIN_V = 330  # from the bottom: keeps captions above the Shorts/Reels buttons and caption text


def write_ass(subtitle: str, duration: float, path: Path) -> None:
    chunks = chunk_subtitle(subtitle, max_words=4)
    total = sum(len(c) for c in chunks) or 1
    t = 0.0
    lines = [ASS_HEAD.format(font=config.env("SUBTITLE_FONT", "Noto Sans"), margin=CAPTION_MARGIN_V)]
    for c in chunks:
        span = duration * len(c) / total
        lines.append(f"Dialogue: 0,{_ts(t)},{_ts(t + span)},Cap,,0,0,0,,{{\\fad(60,0)}}{_ass_escape(c)}")
        t += span
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def render_beat(v: dict, i: int, beat: dict, audio: Path, audio_dur: float, work: Path) -> tuple[Path, float]:
    """One beat: closed/open-mouth frames flicked while the voice talks, captions burned in."""
    dur = audio_dur + TAIL_PAD
    closed, opened = work / f"b{i}_closed.png", work / f"b{i}_open.png"
    draw_frame(v, beat, False).save(closed)
    draw_frame(v, beat, True).save(opened)
    ass = work / f"b{i}.ass"
    write_ass(beat["subtitle"], audio_dur, ass)
    out = work / f"b{i}.mp4"
    # Mouth open for 0.15 s of every 0.3 s while speaking, closed in the pause at the end.
    vf = (f"[0:v][1:v]overlay=enable='lt(t,{audio_dur:.2f})*lt(mod(t,0.3),0.15)',"
          f"ass={ass.name},format=yuv420p[v];[2:a]aresample=48000,apad[a]")
    _run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", str(FPS), "-i", closed.name,
          "-loop", "1", "-framerate", str(FPS), "-i", opened.name, "-i", str(audio.resolve()),
          "-filter_complex", vf, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS), "-pix_fmt", "yuv420p",
          "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", out.name], cwd=work)
    return out, dur


def write_srt(v: dict, durs: list[float], path: Path) -> None:
    t, n, rows = 0.0, 1, []
    for beat, dur in zip(v["beats"], durs):
        chunks = chunk_subtitle(beat["subtitle"], max_words=7)
        total = sum(len(c) for c in chunks) or 1
        tt = t
        for c in chunks:
            span = (dur - TAIL_PAD) * len(c) / total

            def stamp(x: float) -> str:
                ms = int(round(x * 1000))
                return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
            rows.append(f"{n}\n{stamp(tt)} --> {stamp(tt + span)}\n{c}\n")
            n += 1
            tt += span
        t += dur
    path.write_text("\n".join(rows), encoding="utf-8")


def upload_details(v: dict, seconds: float) -> str:
    tags = " ".join(v.get("hashtags", []))
    caption = f"{v['caption']}\n\nVoice: AI. {EDUCATION_LINE} We test claims; we don't sell courses, tips or calls.\n\n{tags}"
    return (
        f"REEL KA SACH: {v['id']} ({seconds:.0f} s). WATCH IT BEFORE POSTING.\n\n"
        f"TITLE (YouTube Shorts, also the first line on Instagram and Facebook):\n{v['title']}\n\n"
        f"CAPTION (same text on all three):\n{caption}\n\n"
        "SETTINGS:\n"
        "- YouTube: upload reel.mp4 from the YouTube app as a Short. Paste the title and caption. Show more > "
        "Altered or synthetic content: Yes (AI voice). Made for kids: No. Optional: add captions.srt as subtitles "
        "in YouTube Studio.\n"
        "- Instagram + Facebook: one upload in the Meta Business Suite app (Create reel, tick both accounts). Paste "
        "the caption. Turn on the AI label (Advanced settings > AI label) on both.\n"
        "- Don't tag or name the creator of the original reel, and don't add a link.\n"
        f"\nChecked: {v.get('checked_on', '')}. Source: {v.get('source', '')}\n"
    )


def make_reel(path: Path, out_root: Path) -> dict:
    v = load(path)
    out = out_root / v["id"]
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    scenes = [{"narration_tts": b["say"], "subtitle": b["subtitle"]} for b in v["beats"]]
    audios = synthesize(scenes, work / "voice")
    clips, durs = [], []
    for i, (beat, (audio, adur)) in enumerate(zip(v["beats"], audios)):
        clip, dur = render_beat(v, i, beat, audio, adur, work)
        clips.append(clip)
        durs.append(dur)
    seconds = sum(durs)
    (work / "concat.txt").write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    reel = out / "reel.mp4"
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "concat.txt",
          "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(reel.resolve())], cwd=work)
    draw_frame(v, v["beats"][0], False).save(out / "cover.jpg", quality=90)
    write_srt(v, durs, out / "captions.srt")
    (out / "upload_details.txt").write_text(upload_details(v, seconds), encoding="utf-8")
    run = {"id": v["id"], "verdict": v["verdict"], "seconds": round(seconds, 1),
           "beats": [round(x, 2) for x in durs], "offline_test": config.OFFLINE_TEST}
    (out / "run.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    log.info("Made %s: %.1f s, verdict %s", reel, seconds, v["verdict"])
    # The reel is still saved so it can be watched, but a wrong length fails the run.
    if not config.OFFLINE_TEST and not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise VerdictError(f"{v['id']}: reel is {seconds:.1f} s; it must be {MIN_SECONDS:.0f} to "
                           f"{MAX_SECONDS:.0f} s. Shorten or lengthen the beats.")
    return run


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    paths = [Path(a) for a in argv] or sorted((config.ROOT / "verdicts").glob("*.json"))
    if not paths:
        log.error("No verdict files given or found in verdicts/")
        return 1
    out_root = config.OUTPUT_DIR / "verdict"
    failed = []
    for p in paths:
        try:
            make_reel(p, out_root)
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the others
            log.error("No reel from %s: %s", p, exc)
            failed.append(p.name)
    if failed:
        log.error("Failed: %s", ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
