"""The channel's watermark: logo and handle, see-through, in a new spot each time the picture changes.

It is part of the picture itself, so a copy of the video carries it. It sits inside the picture rather than in a
corner and keeps moving, so one crop or one blurred patch can't remove it. The spots keep clear of the captions and
the big on-screen text. WATERMARK=0 turns it off; WATERMARK_OPACITY (0 to 1) sets how visible it is.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from . import config
from .thumbnail import _font

LOGO = config.ROOT / "assets" / "watermark_logo.png"
HEIGHT, VERTICAL_HEIGHT = 64, 52  # logo height in pixels in 1920x1080 and in 1080x1920 (Shorts and reels)

# Where the middle of the mark goes, as shares of the frame. Neighbours in a list are far apart. Each list needs at
# least 4 spots: scene_spots() steps by up to 3 from one picture to the next and must never land on the same one.
# The generated pictures are often narrower than the frame, with blurred sides, so the spots stay near the middle.
LONG_SPOTS = [(0.26, 0.32), (0.72, 0.66), (0.50, 0.69), (0.73, 0.33), (0.27, 0.65)]
# Shorts: the picture is the strip from 28% to 59% of the height; outside it is only a blur that is easy to crop.
SHORT_SPOTS = [(0.31, 0.32), (0.69, 0.55), (0.31, 0.55), (0.69, 0.32), (0.50, 0.435)]
# "Reel Ka Sach": beside the drawn host, clear of the card above and the captions below.
REEL_SPOTS = [(0.20, 0.50), (0.80, 0.68), (0.20, 0.68), (0.80, 0.61)]


def make(work: Path, height: int = HEIGHT) -> Path | None:
    """Draw the watermark into the work folder. None when it is switched off."""
    if not config.env_bool("WATERMARK", True):
        return None
    opacity = min(1.0, max(0.0, float(config.env("WATERMARK_OPACITY", "0.4"))))
    out = work / "watermark.png"
    text = config.YT_HANDLE
    font = _font(round(height * 0.56))
    logo = Image.open(LOGO).convert("RGBA").resize((height, height), Image.LANCZOS)
    left = height + 12
    width = left + int(ImageDraw.Draw(logo).textlength(text, font=font)) + 8
    img = Image.new("RGBA", (width + width % 2, height), (0, 0, 0, 0))
    img.paste(logo, (0, 0))
    # White with a dark edge, so it reads on bright and dark pictures.
    ImageDraw.Draw(img).text((left, height // 2), text, font=font, fill=(255, 255, 255, 255), anchor="lm",
                             stroke_width=3, stroke_fill=(0, 0, 0, 255))
    img.putalpha(img.getchannel("A").point(lambda a: round(a * opacity)))
    work.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def scene_spots(scene: int, shots: int) -> list[tuple[float, float]]:
    """The long video's spots for each shot of a scene. Up to 3 shots a scene, so stepping 3 per scene gives a new
    spot at every cut, inside a scene and between scenes."""
    return [LONG_SPOTS[(scene * 3 + k) % len(LONG_SPOTS)] for k in range(shots)]


def overlay(spots: list[tuple[float, float]], lengths: list[int] | None = None, source: int = 2) -> str:
    """ffmpeg text that goes between the picture's filters and the next one (in place of the comma) and lays input
    number `source`, the watermark, over the picture. lengths: how many frames each spot lasts.
    Uses the time, not the frame number: ffmpeg versions differ on whether the first frame is 0 or 1."""
    def pick(values: list[str]) -> str:
        expr, end = values[-1], sum(lengths or [])
        for value, n in zip(reversed(values[:-1]), reversed((lengths or [])[1:])):
            end -= n
            expr = f"if(lt(t,{(end - 0.5) / config.FPS:.3f}),{value},{expr})"  # half a frame before the cut
        return expr

    x = pick([f"W*{x}-w/2" for x, _ in spots])
    y = pick([f"H*{y}-h/2" for _, y in spots])
    return f"[pic];[pic][{source}:v]overlay=x='{x}':y='{y}',"
