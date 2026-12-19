"""1280x720 thumbnail: a scene image, big outlined text (Roman or Hindi script), an arrow and a verdict badge."""
from __future__ import annotations

import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/noto/NotoSans-Black.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-ExtraBold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
# Hindi script needs a Devanagari font (fonts-noto-core on the runner); Pillow's raqm layout joins the letters.
DEVANAGARI_FONTS = [
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSerifDevanagari-Bold.ttf",
]
DEVANAGARI = re.compile(r"[\u0900-\u097F]")
ARROW_COLOR = (255, 45, 45)
VERDICT_COLORS = {"MYTH": (220, 38, 38), "SACH": (22, 163, 74), "AADHA SACH": (234, 179, 8),
                  # "what if" series: how plausible the imagined timeline is
                  "MUMKIN THA": (22, 163, 74), "SHAYAD": (234, 179, 8), "NAMUMKIN": (220, 38, 38),
                  "POSSIBLE": (22, 163, 74), "UNLIKELY": (234, 179, 8), "IMPOSSIBLE": (220, 38, 38)}


def has_devanagari_font() -> bool:
    return any(Path(p).exists() for p in DEVANAGARI_FONTS)


def _font(size: int, devanagari: bool = False) -> ImageFont.FreeTypeFont:
    for path in (DEVANAGARI_FONTS if devanagari else []) + FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def make_thumbnail(image: Path, text: str, verdict: str, out: Path) -> Path:
    base = ImageOps.fit(Image.open(image).convert("RGB"), (1280, 720), Image.LANCZOS)
    # Darken the left side so the text stays readable on any image.
    shade = Image.new("L", (1280, 720), 0)
    sd = ImageDraw.Draw(shade)
    for x in range(1280):
        sd.line([x, 0, x, 720], fill=int(170 * max(0.0, 1 - x / 900)))
    base = Image.composite(Image.new("RGB", base.size, (0, 0, 0)), base, shade)
    d = ImageDraw.Draw(base)

    text = text.upper().strip()[:60]
    hindi = bool(DEVANAGARI.search(text)) and has_devanagari_font()
    size = 120
    while size > 50:
        font = _font(size, hindi)
        lines = _wrap(d, text, font, 720)
        if len(lines) <= 3:
            break
        size -= 8
    step = size * (1.3 if hindi else 1.1)  # Hindi letters reach above and below the line
    y = 360 - (len(lines) * step) / 2
    last_end, last_mid = 50, 360
    for line in lines:
        d.text((50, y), line, font=font, fill=(255, 230, 0), stroke_width=8, stroke_fill=(0, 0, 0))
        last_end, last_mid = 50 + int(d.textlength(line, font=font)), int(y + size * 0.6)
        y += step
    if text:
        # An arrow from the end of the words across to the picture: the eye follows it to the subject. It runs along
        # the last line, so it never crosses the words above.
        start = (min(last_end + 35, 900), last_mid)
        _arrow(d, start, (min(max(start[0] + 220, 820), 1200), min(680, start[1] + 35)), ARROW_COLOR)

    verdict = (verdict or "").upper().strip()
    if verdict:
        bfont = _font(58)
        w = int(d.textlength(verdict, font=bfont)) + 60
        color = VERDICT_COLORS.get(verdict, (37, 99, 235))
        d.rounded_rectangle([1280 - w - 40, 40, 1240, 140], radius=18, fill=color, outline=(255, 255, 255), width=5)
        d.text((1280 - w - 10, 52), verdict, font=bfont, fill=(255, 255, 255))
    out.parent.mkdir(parents=True, exist_ok=True)
    base.save(out, "JPEG", quality=90)
    return out


def _arrow(d: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int], color, width: int = 26) -> None:
    """A thick arrow with a white outline, from `start` to `end`."""
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    head = 70
    back = (end[0] - head * 0.8 * math.cos(angle), end[1] - head * 0.8 * math.sin(angle))
    tip = [end,
           (end[0] - head * math.cos(angle - 0.5), end[1] - head * math.sin(angle - 0.5)),
           (end[0] - head * math.cos(angle + 0.5), end[1] - head * math.sin(angle + 0.5))]
    for w, fill in ((width + 12, (255, 255, 255)), (width, color)):
        d.line([start, back], fill=fill, width=w)
    d.polygon(tip, fill=color, outline=(255, 255, 255), width=6)
