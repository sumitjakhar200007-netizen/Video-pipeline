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
from .music import make_track
from .video import _ass_escape, _run, _ts, chunk_subtitle, mix_audio

log = logging.getLogger("pipeline.verdict_reel")

W, H = 1080, 1920
FPS = 30
SERIES = "REEL KA SACH"  # the Hinglish series name; each language has its own in LANGS
VERDICTS = {"SACH": (34, 160, 74), "AADHA SACH": (234, 179, 8), "JHOOTH": (220, 38, 38)}
KINDS = ("hook", "claim", "check", "verdict", "takeaway")
POSE = {"hook": "talk", "claim": "point", "check": "check", "verdict": "shock", "takeaway": "talk", "ask": "point"}
MIN_SECONDS, MAX_SECONDS = 25.0, 50.0
TAIL_PAD = 0.25
MUSIC_LEVEL = 0.12  # music sits well under the voice (about 18 dB down); see run.json "loudness"
EDUCATION_LINE = "Education only. Not investment advice."

# Everything that changes with the language. The verdict file keeps the Hinglish verdict word (SACH / AADHA SACH /
# JHOOTH) in "verdict"; the stamp shows the language's own word. Every reel ends with the same "ask" beat, which
# invites viewers to send in a money reel they doubt. It promises nothing: we pick which reels to test.
LANGS = {
    "hi": {
        "voice": "hi-IN-MadhurNeural", "rate": "+15%", "fallback": None,
        "series": "REEL KA SACH",
        "tags": {"claim": "VIRAL CLAIM", "check": "HUMNE CHECK KIYA", "takeaway": "SEEKH", "ask": "AAPKI BAARI"},
        "stamp": {"SACH": "SACH", "AADHA SACH": "AADHA SACH", "JHOOTH": "JHOOTH"},
        "ask": {"say": "किसी money reel पे शक है? हमें भेजो।",
                "subtitle": "Kisi money reel pe shak hai? Humein bhejo.",
                "card": "Shak wali reel humein bhejo"},
        "caption_ask": "Kisi money reel pe shak hai? Humein bhejo. Hum har reel test nahi kar sakte, par chuni hui "
                       "reels ka sach agli reel mein dikhayenge.",
    },
    "en": {
        "voice": "en-IN-PrabhatNeural", "rate": "+15%", "fallback": "en-US-AndrewNeural",
        "series": "REEL REALITY CHECK",
        "tags": {"claim": "VIRAL CLAIM", "check": "WE TESTED IT", "takeaway": "LESSON", "ask": "YOUR TURN"},
        "stamp": {"SACH": "TRUE", "AADHA SACH": "HALF TRUE", "JHOOTH": "FALSE"},
        "ask": {"say": "Doubt a money reel? Send it to us.",
                "subtitle": "Doubt a money reel? Send it to us.",
                "card": "Send us the reel you doubt"},
        "caption_ask": "Doubt a money reel? Send it to us. We can't test every one, but we'll show the truth "
                       "about the ones we pick.",
    },
}


def lang_of(v: dict) -> dict:
    return LANGS.get(v.get("lang", "hi"), LANGS["hi"])


def ask_beat(v: dict) -> dict:
    """The closing beat every reel ends with (not written in the verdict files)."""
    return {"kind": "ask", **lang_of(v)["ask"]}


def beats_with_ask(v: dict) -> list[dict]:
    return list(v["beats"]) + [ask_beat(v)]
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
    if v.get("lang", "hi") not in LANGS:
        problems.append(f"lang must be one of {list(LANGS)}")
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
        if v.get("lang") == "en" and re.search(r"[\u0900-\u097F]", b.get("say", "")):
            problems.append(f"beat {i + 1}: an English reel's 'say' must be English (no Devanagari)")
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
        words = set(VERDICTS) | set(lang_of(v)["stamp"].values())
        for word in words:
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


def _header(d: ImageDraw.ImageDraw, series: str = SERIES) -> None:
    f = font("black", 46)
    tw = d.textlength(series, font=f)
    x = (W - tw - 60) / 2
    d.rounded_rectangle([x, 70, x + tw + 60, 140], radius=18, fill=(255, 196, 0))
    d.text((x + 30, 80), series, font=f, fill=(16, 24, 48))


CARD = (60, 190, W - 60, 830)   # the card area (left, top, right, bottom)
HOST_BOX = (0, 850, W, 1390)    # host stands here
# Captions (ASS) sit around y 1430-1600, above the platforms' own buttons and text at the bottom.


BAND = (0, CARD[1] - 40, W, CARD[3] + 40)  # the strip that holds the card; the card layer is this size
BAND_H = BAND[3] - BAND[1]
CARD_BG, CARD_EDGE = (30, 42, 78), (70, 90, 140)


def _layer() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """A transparent card-band layer, with a drawer that takes full-frame coordinates."""
    img = Image.new("RGBA", (W, BAND_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    return img, _Shifted(d, -BAND[1])


class _Shifted:
    """ImageDraw wrapper that moves every y by `dy`, so drawing code can keep frame coordinates."""

    def __init__(self, d: ImageDraw.ImageDraw, dy: int):
        self.d, self.dy = d, dy

    def textlength(self, *a, **k):
        return self.d.textlength(*a, **k)

    def text(self, xy, *a, **k):
        self.d.text((xy[0], xy[1] + self.dy), *a, **k)

    def rounded_rectangle(self, box, *a, **k):
        x0, y0, x1, y1 = box
        self.d.rounded_rectangle([x0, y0 + self.dy, x1, y1 + self.dy], *a, **k)

    def line(self, pts, *a, **k):
        self.d.line([(x, y + self.dy) for x, y in pts], *a, **k)


def _box(d, tag: str = "", tag_colour=(0, 0, 0)) -> None:
    l, t, r, b = CARD
    d.rounded_rectangle([l, t, r, b], radius=36, fill=CARD_BG, outline=CARD_EDGE, width=4)
    if tag:
        ft = font("black", 40)
        tw = d.textlength(tag, font=ft)
        d.rounded_rectangle([l + 40, t + 40, l + 40 + tw + 44, t + 104], radius=14, fill=tag_colour)
        d.text((l + 62, t + 48), tag, font=ft, fill=(255, 255, 255))


def _card_lines(text: str, has_tag: bool, reserve: int = 0):
    """Lines of card text with their font and position: [(line, font, x, y)]."""
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    l, t, r, b = CARD
    top = t + (140 if has_tag else 60)
    f, lines, lh = _fit_text(d, text, "black", r - l - 100, b - top - 50 - reserve)
    y = top + max(0, (b - top - 40 - reserve - len(lines) * lh) // 2)
    out = []
    for line in lines:
        out.append((line, f, (l + r - d.textlength(line, font=f)) / 2, y))
        y += lh
    return out


def _chart_geometry(chart: dict, d) -> dict:
    l, t, r, b = CARD
    ft = font("bold", 44)
    title_lines = _wrap(d, chart.get("title", ""), ft, r - l - 80)[:2]
    bars = chart["bars"][:4]
    unit = chart.get("unit", "")
    vals = [float(x["value"]) for x in bars]
    span = max(max(abs(v) for v in vals), 1e-9)
    has_neg, has_pos = min(vals) < 0, max(vals) > 0
    fv = font("black", 46)
    signed = has_neg  # a "+" only makes sense next to losses; a hit rate of 49% is not "+49%"
    labels = [f"{'+' if signed and x > 0 else ''}{x:g}{unit}" for x in vals]
    room = max(d.textlength(x, font=fv) for x in labels) + 24  # value labels sit outside the bars
    plot_l, plot_r = l + 60 + (room if has_neg else 0), r - 60 - (room if has_pos else 0)
    if has_neg and has_pos:
        scale = (plot_r - plot_l) / (abs(min(vals)) + max(vals))
        zero = plot_l + abs(min(vals)) * scale
    elif has_neg:
        zero, scale = plot_r, (plot_r - plot_l) / span
    else:
        zero, scale = plot_l, (plot_r - plot_l) / span
    top = t + 34 + 54 * len(title_lines) + 20
    note_h = 70 if chart.get("note") else 20
    row_h = min(150, (b - top - note_h) // len(bars))
    return {"title_lines": title_lines, "ft": ft, "bars": bars, "vals": vals, "labels": labels, "fv": fv,
            "zero": zero, "scale": scale, "top": top, "row_h": row_h}


def _chart_base(chart: dict) -> Image.Image:
    """The chart card without its bars: box, title, bar names, note."""
    img, d = _layer()
    _box(d)
    g = _chart_geometry(chart, d)
    l, t, r, b = CARD
    y = t + 34
    for line in g["title_lines"]:
        d.text((l + 40, y), line, font=g["ft"], fill=(255, 255, 255))
        y += 54
    fl = font("bold", 38)
    for i, bar in enumerate(g["bars"]):
        d.text((l + 60, g["top"] + i * g["row_h"]), str(bar["label"]), font=fl, fill=(210, 220, 240))
    if chart.get("note"):
        d.text((l + 40, b - 62), chart["note"], font=font("regular", 30), fill=(170, 180, 205))
    return img


def _chart_bars(img: Image.Image, chart: dict, grow: list[float], show_value: list[float]) -> None:
    """Bars at `grow` (0..1 of full length) and their values faded in by `show_value` (0..1). Values only show
    once a bar is full, so the screen never shows a number that is not in the verdict file."""
    d = _Shifted(ImageDraw.Draw(img, "RGBA"), -BAND[1])
    g = _chart_geometry(chart, d)
    zero, scale = g["zero"], g["scale"]
    for i, bar in enumerate(g["bars"]):
        v = g["vals"][i]
        yy = g["top"] + i * g["row_h"]
        by0, by1 = yy + 48, yy + 48 + max(34, g["row_h"] - 70)
        d.line([(zero, by0 - 2), (zero, by1 + 4)], fill=(200, 210, 230), width=4)  # zero mark, clear of labels
        p = grow[i]
        if p > 0:
            x0, x1 = sorted([zero, zero + v * scale * p])
            x1 = max(x1, x0 + 6)
            colour = (220, 38, 38) if v < 0 else (34, 160, 74)
            if bar.get("highlight"):
                colour = (255, 196, 0) if v >= 0 else (220, 38, 38)
            d.rounded_rectangle([x0, by0, x1, by1], radius=10, fill=colour)
        a = show_value[i]
        if a > 0:
            x0, x1 = sorted([zero, zero + v * scale])
            x1 = max(x1, x0 + 6)
            label = g["labels"][i]
            lw = d.textlength(label, font=g["fv"])
            lx = x0 - lw - 14 if v < 0 else x1 + 14
            d.text((lx, by0 - 4 + (1 - a) * 18), label, font=g["fv"], fill=(255, 255, 255, int(255 * a)))


def _stamp_layer(verdict: str, label: str | None = None) -> Image.Image:
    """The rotated verdict stamp, W x 420, its middle meant for STAMP_CENTRE. `label`: the word shown (the
    language's own), coloured by the verdict."""
    colour = VERDICTS[verdict]
    verdict = label or verdict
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
    return tmp.rotate(-8, resample=Image.BICUBIC, expand=False)


STAMP_CENTRE = (W // 2, (CARD[1] + CARD[3]) // 2 - 280 + 210)  # where the stamp's middle lands in the frame


# ---------- animation ----------

def _clamp(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def _ease_out(x: float) -> float:
    return 1 - (1 - _clamp(x)) ** 3


def _ease_back(x: float) -> float:
    """Ease out with a small overshoot (about 5%), for a pop."""
    x = _clamp(x)
    c = 1.70158
    return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2


def _fade(img: Image.Image, a: float) -> Image.Image:
    if a >= 1:
        return img
    out = img.copy()
    out.putalpha(img.getchannel("A").point(lambda p: int(p * a)))
    return out


def _scaled(img: Image.Image, s: float) -> tuple[Image.Image, int, int]:
    """Image scaled about its centre: (image, dx, dy) to paste it at."""
    if abs(s - 1) < 1e-3:
        return img, 0, 0
    w, h = max(1, int(img.width * s)), max(1, int(img.height * s))
    return img.resize((w, h), Image.BILINEAR), (img.width - w) // 2, (img.height - h) // 2


CARD_IN = 0.35      # card pops in over this long at the start of each beat
LINE_GAP = 0.14     # card lines appear one after another
STAMP_AT, STAMP_IN = 0.2, 0.22   # verdict stamp slams down
BAR_AT, BAR_IN, BAR_GAP = 0.45, 0.6, 0.35  # chart bars grow one after another
HOP = 0.32          # the host hops when a beat starts


class Scene:
    """Everything that is drawn for one beat, prepared once; frame(t) gives the picture at t seconds into it."""

    def __init__(self, v: dict, beat: dict, mouth: list[bool] | None = None):
        self.v, self.beat, self.kind = v, beat, beat["kind"]
        self.mouth = mouth or []
        self.bg = _background_tall()
        self.lang = lang_of(v)
        self.header = _header_layer(self.lang["series"])
        self.chart = v["chart"] if beat.get("show") == "chart" else None
        self.stamp = _stamp_layer(v["verdict"], self.lang["stamp"][v["verdict"]]) if self.kind == "verdict" else None
        self.hosts = {m: draw_host(POSE[self.kind], m, height=HOST_BOX[3] - HOST_BOX[1]) for m in (False, True)}
        self.steps: list[Image.Image] = []   # card with 0, 1, 2 ... lines shown
        self.line_start = 0.18
        if self.chart:
            self.base = _chart_base(self.chart)
            self.steps = [self.base]
        else:
            base, d = _layer()
            if self.kind == "verdict":
                _box(d)
                lines = []
                if beat.get("card"):
                    f = font("bold", 46)
                    wrapped = _wrap(ImageDraw.Draw(base), beat["card"], f, CARD[2] - CARD[0] - 100)[:2]
                    y = CARD[3] - 36 - 56 * len(wrapped)
                    for line in wrapped:
                        lines.append((line, f, (W - ImageDraw.Draw(base).textlength(line, font=f)) / 2, y))
                        y += 56
                colour = (255, 255, 255)
                self.line_start = STAMP_AT + STAMP_IN + 0.45
            else:
                tag = self.lang["tags"].get(self.kind, "")
                tag_colour = {"claim": (220, 38, 38), "check": (38, 132, 255), "takeaway": (34, 160, 74),
                              "ask": (124, 58, 237)}.get(self.kind, (0, 0, 0))
                _box(d, tag, tag_colour)
                if self.kind in ("takeaway", "ask"):  # the last two cards both carry the education line
                    f = font("bold", 32)
                    d.text(((W - d.textlength(EDUCATION_LINE, font=f)) / 2, CARD[3] - 70), EDUCATION_LINE, font=f,
                           fill=(200, 210, 230))
                colour = (255, 214, 0) if self.kind in ("hook", "ask") else (255, 255, 255)
                lines = _card_lines(beat.get("card", ""), bool(tag), 60 if self.kind in ("takeaway", "ask") else 0) \
                    if beat.get("card") else []
            self.steps = [base]
            for line, f, x, y in lines:
                nxt = self.steps[-1].copy()
                _Shifted(ImageDraw.Draw(nxt), -BAND[1]).text((x, y), line, font=f, fill=colour)
                self.steps.append(nxt)
        self._final: Image.Image | None = None

    def card(self, t: float) -> Image.Image:
        """The card layer at t (before the pop-in transform)."""
        if self.chart:
            n = len(self.chart["bars"][:4])
            grow = [_ease_out((t - BAR_AT - i * BAR_GAP) / BAR_IN) for i in range(n)]
            show = [_clamp((t - BAR_AT - i * BAR_GAP - BAR_IN) / 0.15) for i in range(n)]
            if all(x >= 1 for x in grow + show):
                if self._final is None:
                    self._final = self.base.copy()
                    _chart_bars(self._final, self.chart, grow, show)
                return self._final
            img = self.base.copy()
            _chart_bars(img, self.chart, grow, show)
            return img
        k = (t - self.line_start) / LINE_GAP
        shown = len(self.steps) - 1
        if k >= shown:
            img = self.steps[-1]
        else:
            done = max(0, int(k))
            frac = _clamp((k - done) * LINE_GAP / 0.12)
            img = self.steps[done] if frac <= 0 else Image.blend(self.steps[done], self.steps[done + 1], frac)
        return img

    def shake(self, t: float) -> tuple[int, int]:
        """The whole picture shakes for a moment when the verdict stamp lands."""
        hit = STAMP_AT + STAMP_IN
        if self.stamp is None or not hit <= t < hit + 0.45:
            return 0, 0
        amp = 16 * math.exp(-(t - hit) * 9)
        return int(amp * math.sin(t * 95)), int(amp * math.cos(t * 71))

    def frame(self, t: float, reel_t: float = 0.0, reel_total: float = 0.0, mouth_open: bool | None = None) -> Image.Image:
        off = int(reel_t * 14) % 90  # graph paper drifts slowly upwards
        img = self.bg.crop((0, off, W, off + H))
        sx, sy = self.shake(t)
        # Card: pops in (scale with a little overshoot, fade, slide up), then the hook card breathes.
        e = _clamp(t / CARD_IN)
        s = 0.86 + 0.14 * _ease_back(e)
        if self.kind == "hook" and e >= 1:
            s = 1 + 0.015 * math.sin(2 * math.pi * (t - CARD_IN) / 1.2)
        card, dx, dy = _scaled(self.card(t), s)
        card = _fade(card, _clamp(t / 0.18))
        img.paste(card, (dx + sx, BAND[1] + dy + sy + int((1 - _ease_out(e)) * 60)), card)
        if self.stamp is not None and t >= STAMP_AT:  # stamp starts big and slams down onto the card
            p = _clamp((t - STAMP_AT) / STAMP_IN)
            stamp, _, _ = _scaled(self.stamp, 2.0 - 1.0 * p * p)
            stamp = _fade(stamp, min(1.0, p * 2.5))
            img.paste(stamp, (STAMP_CENTRE[0] - stamp.width // 2 + sx, STAMP_CENTRE[1] - stamp.height // 2 + sy), stamp)
        # Host: hops at the start of the beat, then bobs gently; mouth follows the voice.
        if mouth_open is None:
            fi = int(t * FPS)
            mouth_open = self.mouth[fi] if fi < len(self.mouth) else False
        host = self.hosts[bool(mouth_open)]
        hop = -int(38 * math.sin(math.pi * t / HOP)) if t < HOP else 0
        bob = int(7 * math.sin(2 * math.pi * t / 1.5))
        img.paste(host, ((W - host.width) // 2 + sx, HOST_BOX[1] + hop + bob + sy), host)
        img.paste(self.header, (0, 0), self.header)
        if reel_total > 0:  # thin progress line along the top edge
            ImageDraw.Draw(img).rectangle([0, 0, int(W * _clamp(reel_t / reel_total)), 9], fill=(255, 196, 0))
        return img


_BG_CACHE: dict[str, Image.Image] = {}


def _background_tall() -> Image.Image:
    """Background 90 px taller than the frame, so the grid can drift by cropping."""
    if "bg" not in _BG_CACHE:
        img = Image.new("RGB", (W, H + 90), BG_TOP)
        d = ImageDraw.Draw(img)
        for y in range(H + 90):
            t = min(1.0, y / (H - 1))
            d.line([(0, y), (W, y)], fill=tuple(round(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
        for x in range(0, W, 90):  # faint grid, like graph paper: "we check the numbers"
            d.line([(x, 0), (x, H + 90)], fill=(28, 38, 66), width=1)
        for y in range(0, H + 90, 90):
            d.line([(0, y), (W, y)], fill=(28, 38, 66), width=1)
        _BG_CACHE["bg"] = img
    return _BG_CACHE["bg"]


def _header_layer(series: str = SERIES) -> Image.Image:
    key = "header:" + series
    if key not in _BG_CACHE:
        img = Image.new("RGBA", (W, 160), (0, 0, 0, 0))
        _header(ImageDraw.Draw(img), series)
        _BG_CACHE[key] = img
    return _BG_CACHE[key]


def draw_frame(v: dict, beat: dict, mouth_open: bool) -> Image.Image:
    """The beat's picture once everything has appeared (used for the cover and the tests)."""
    return Scene(v, beat).frame(30.0, mouth_open=mouth_open)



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
        lines.append(f"Dialogue: 0,{_ts(t)},{_ts(t + span)},Cap,,0,0,0,,{{\\fad(60,0)\\fscx85\\fscy85\\t(0,120,\\fscx100\\fscy100)}}{_ass_escape(c)}")  # pops in
        t += span
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def mouth_track(audio: Path, audio_dur: float, frames: int) -> list[bool]:
    """Mouth open/closed for each frame, from how loud the voice is in that frame. Silent audio (the offline
    test voice) falls back to a steady talking pattern while the line lasts."""
    import subprocess

    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    per = 16000 // FPS
    levels = []
    for f in range(frames):
        chunk = raw[f * per * 2:(f + 1) * per * 2]
        n = len(chunk) // 2
        if not n:
            levels.append(0.0)
            continue
        vals = memoryview(chunk).cast("h")
        levels.append(math.sqrt(sum(x * x for x in vals) / n))
    peak = max(levels, default=0.0)
    if peak < 50:  # silence
        return [(f / FPS) < audio_dur and (f / FPS) % 0.3 < 0.15 for f in range(frames)]
    opened = [x > 0.3 * peak for x in levels]
    # A mouth that flips every frame looks like flicker; hold each state at least 2 frames.
    for f in range(1, frames - 1):
        if opened[f] != opened[f - 1] and opened[f] != opened[f + 1]:
            opened[f] = opened[f - 1]
    return opened


def beat_events(v: dict, beat: dict, start: float, first: bool) -> list[tuple[str, float]]:
    """Sound effects for one beat, as (kind, seconds into the reel): whoosh on the change, pops as things land."""
    ev: list[tuple[str, float]] = []
    if not first:
        ev.append(("whoosh", max(0.0, start - 0.25)))  # WHOOSH_LEAD: the swish peaks as the card arrives
    ev.append(("pop", start + 0.05))
    if beat["kind"] == "verdict":
        ev.append(("pop", start + STAMP_AT + STAMP_IN))
    elif beat.get("show") == "chart":
        n = len(v["chart"]["bars"][:4])
        ev += [("pop", start + BAR_AT + i * BAR_GAP + BAR_IN) for i in range(n)]
    return ev


def render_beat(v: dict, i: int, beat: dict, audio: Path, audio_dur: float, work: Path,
                reel_start: float = 0.0, reel_total: float = 0.0) -> tuple[Path, float]:
    """One beat, animated frame by frame and piped into ffmpeg, with its voice and captions."""
    import subprocess

    dur = audio_dur + TAIL_PAD
    frames = int(math.ceil(dur * FPS))
    scene = Scene(v, beat, mouth_track(audio, audio_dur, frames))
    ass = work / f"b{i}.ass"
    write_ass(beat["subtitle"], audio_dur, ass)
    out = work / f"b{i}.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-i", str(audio.resolve()),
           "-filter_complex", f"[0:v]ass={ass.name},format=yuv420p[v];[1:a]aresample=48000,apad[a]",
           "-map", "[v]", "-map", "[a]", "-t", f"{frames / FPS:.3f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(FPS), "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", out.name]
    proc = subprocess.Popen(cmd, cwd=work, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(frames):
            t = f / FPS
            proc.stdin.write(scene.frame(t, reel_start + t, reel_total).tobytes())
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode(errors="replace")
    if proc.wait() != 0:
        raise RuntimeError(f"ffmpeg failed on beat {i}: {err.strip()[-500:]}")
    return out, frames / FPS


def write_srt(v: dict, durs: list[float], path: Path) -> None:
    t, n, rows = 0.0, 1, []
    for beat, dur in zip(beats_with_ask(v), durs):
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


def full_caption(v: dict) -> str:
    tags = " ".join(v.get("hashtags", []))
    return (f"{v['caption']}\n\n{lang_of(v)['caption_ask']}\n\nVoice: AI. {EDUCATION_LINE} We test claims; we don't "
            f"sell courses, tips or calls.\n\n{tags}")


def upload_json(v: dict) -> str:
    """The same fields as upload_details.txt, for pipeline/youtube_upload.py."""
    lang = v.get("lang", "hi")
    video = {"kind": "short", "file": "reel.mp4", "title": v["title"], "description": full_caption(v),
             "tags": [t.lstrip("#") for t in v.get("hashtags", [])], "language": lang, "synthetic": True}
    return json.dumps({"source": f"verdict-{lang}", "videos": [video]}, ensure_ascii=False, indent=2)


def upload_details(v: dict, seconds: float) -> str:
    lang = lang_of(v)
    caption = full_caption(v)
    return (
        f"{lang['series']}: {v['id']} ({seconds:.0f} s). WATCH IT BEFORE POSTING.\n\n"
        f"TITLE (YouTube Shorts, also the first line on Instagram and Facebook):\n{v['title']}\n\n"
        f"CAPTION (same text on all three):\n{caption}\n\n"
        "SETTINGS:\n"
        "- YouTube: upload reel.mp4 from the YouTube app as a Short. Paste the title and caption. Show more > "
        "Altered or synthetic content: Yes (AI voice). Made for kids: No. Optional: add captions.srt as subtitles "
        "in YouTube Studio.\n"
        "- Instagram + Facebook: one upload in the Meta Business Suite app (Create reel, tick both accounts). Paste "
        "the caption. Turn on the AI label (Advanced settings > AI label) on both.\n"
        "- Don't tag or name the creator of the original reel, and don't add a link.\n"
        "- The reel ends by asking viewers to send in a money reel they doubt. On Instagram and Facebook they can "
        "share it to the page's messages. YouTube has no messages, so pin a comment there asking which reel to test "
        "next. Testing is free and we choose which reels to test; never offer paid checks or promise a date.\n"
        f"\nChecked: {v.get('checked_on', '')}. Source: {v.get('source', '')}\n"
    )


def loudness(path: Path) -> dict:
    """Mean and peak level of the final mix in dB, so a run shows the music didn't swamp the voice."""
    import subprocess

    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                       capture_output=True, text=True)
    out = {}
    for key in ("mean_volume", "max_volume"):
        m = re.search(key + r": (-?[\d.]+) dB", r.stderr)
        if m:
            out[key.split("_")[0] + "_db"] = float(m.group(1))
    return out


def make_reel(path: Path, out_root: Path) -> dict:
    v = load(path)
    out = out_root / v["id"]
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    lang = lang_of(v)
    beats = beats_with_ask(v)
    scenes = [{"narration_tts": b["say"], "subtitle": b["subtitle"]} for b in beats]
    audios = synthesize(scenes, work / "voice", voice=lang["voice"], rate=lang["rate"], fallback=lang["fallback"],
                        lang=v.get("lang", "hi"))
    planned = [math.ceil((adur + TAIL_PAD) * FPS) / FPS for _, adur in audios]
    total = sum(planned)
    clips, durs, events = [], [], []
    start = 0.0
    for i, (beat, (audio, adur)) in enumerate(zip(beats, audios)):
        clip, dur = render_beat(v, i, beat, audio, adur, work, start, total)
        clips.append(clip)
        durs.append(dur)
        events += beat_events(v, beat, start, i == 0)
        start += dur
    seconds = sum(durs)
    (work / "concat.txt").write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    joined = work / "joined.mp4"
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "concat.txt",
          "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", str(joined.resolve())], cwd=work)
    # Background music: our own track, made by pipeline/music.py, so no licence or copyright claim to worry about.
    track = make_track(work / "music.wav", seconds + 0.5)
    reel = out / "reel.mp4"
    mix_audio(joined, reel, work, events, track=track, music_volume=MUSIC_LEVEL)
    draw_frame(v, v["beats"][0], False).save(out / "cover.jpg", quality=90)
    write_srt(v, durs, out / "captions.srt")
    (out / "upload_details.txt").write_text(upload_details(v, seconds), encoding="utf-8")
    run = {"id": v["id"], "lang": v.get("lang", "hi"), "verdict": v["verdict"], "seconds": round(seconds, 1),
           "beats": [round(x, 2) for x in durs], "offline_test": config.OFFLINE_TEST,
           "music": "own track (pipeline/music.py)", "music_volume": MUSIC_LEVEL,
           "sound_effects": len(events), "loudness": loudness(reel)}
    (out / "run.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    log.info("Made %s: %.1f s, verdict %s", reel, seconds, v["verdict"])
    # The reel is still saved so it can be watched, but a wrong length fails the run.
    if not config.OFFLINE_TEST and not MIN_SECONDS <= seconds <= MAX_SECONDS:
        raise VerdictError(f"{v['id']}: reel is {seconds:.1f} s; it must be {MIN_SECONDS:.0f} to "
                           f"{MAX_SECONDS:.0f} s. Shorten or lengthen the beats.")
    if not config.OFFLINE_TEST:  # last, so a reel that failed a check can never be uploaded automatically
        (out / "upload.json").write_text(upload_json(v), encoding="utf-8")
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
