"""The "Reel Ka Sach" host: a stick figure fact checker drawn by code (no AI image service, no quota).

Drawn the same way every time, so the host looks identical in every reel. Four poses, each with the mouth open and
closed, so the reel can flick between them while the voice talks:
  talk  - both arms down, relaxed
  point - one arm up, pointing at the card above
  check - holds a magnifying glass up to the card
  shock - both hands up (used on the verdict)
Drawn at 2x and scaled down so the lines are smooth.
"""
from __future__ import annotations

import math

from PIL import Image, ImageDraw

POSES = ("talk", "point", "check", "shock")
INK = (20, 20, 28)
FACE = (255, 255, 255)
CAP = (255, 196, 0)       # yellow cap: the host's mark, different from the orange scarf and the red hoodie hosts
CAP_DARK = (214, 150, 0)
GLASS = (120, 200, 255)
SHIRT = (38, 132, 255)
LIMB = (236, 240, 250)    # light limbs so the figure shows on the dark background


def _line(d: ImageDraw.ImageDraw, a, b, w):
    d.line([a, b], fill=LIMB, width=w)
    r = w // 2
    for x, y in (a, b):  # round ends so joints look clean
        d.ellipse([x - r, y - r, x + r, y + r], fill=LIMB)


def _magnifier(d: ImageDraw.ImageDraw, hand, angle_deg: float, s: float):
    """Handle from the hand, lens at the far end."""
    a = math.radians(angle_deg)
    length = 120 * s
    cx, cy = hand[0] + math.cos(a) * length, hand[1] - math.sin(a) * length
    _line(d, hand, (hand[0] + math.cos(a) * length * 0.45, hand[1] - math.sin(a) * length * 0.45), int(22 * s))
    r = 62 * s
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=GLASS + (150,), outline=INK, width=int(16 * s))
    d.arc([cx - r * 0.6, cy - r * 0.6, cx + r * 0.2, cy + r * 0.2], 200, 260, fill=FACE, width=int(8 * s))


def draw_host(pose: str = "talk", mouth_open: bool = False, height: int = 560) -> Image.Image:
    """Transparent RGBA image of the host, `height` pixels tall."""
    if pose not in POSES:
        raise ValueError(f"pose must be one of {POSES}, not {pose!r}")
    s = 2.0  # draw at 2x, scale down at the end
    W, H = int(520 * s), int(560 * s)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    w = int(16 * s)
    cx = W // 2
    head_c, head_r = (cx, int(130 * s)), int(82 * s)
    neck = (cx, head_c[1] + head_r)
    hip = (cx, int(390 * s))
    shoulder = (cx, int(250 * s))

    # Body: a short blue shirt block behind the stick spine, so the figure reads at phone size.
    d.rounded_rectangle([cx - 46 * s, shoulder[1] - 22 * s, cx + 46 * s, hip[1] + 6 * s], radius=int(30 * s),
                        fill=SHIRT, outline=INK, width=int(10 * s))
    _line(d, neck, shoulder, w)
    # Legs
    _line(d, hip, (cx - 70 * s, H - 30 * s), w)
    _line(d, hip, (cx + 70 * s, H - 30 * s), w)
    # Arms by pose
    left_sh, right_sh = (cx - 40 * s, shoulder[1]), (cx + 40 * s, shoulder[1])
    if pose == "talk":
        _line(d, left_sh, (cx - 110 * s, 330 * s), w)
        _line(d, (cx - 110 * s, 330 * s), (cx - 70 * s, 390 * s), w)
        _line(d, right_sh, (cx + 110 * s, 330 * s), w)
        _line(d, (cx + 110 * s, 330 * s), (cx + 150 * s, 270 * s), w)  # open hand, explaining
    elif pose == "point":
        _line(d, left_sh, (cx - 100 * s, 340 * s), w)
        _line(d, (cx - 100 * s, 340 * s), (cx - 80 * s, 400 * s), w)
        _line(d, right_sh, (cx + 120 * s, 180 * s), w)
        _line(d, (cx + 120 * s, 180 * s), (cx + 170 * s, 40 * s), w)  # pointing up at the card
    elif pose == "check":
        _line(d, left_sh, (cx - 100 * s, 340 * s), w)
        _line(d, (cx - 100 * s, 340 * s), (cx - 80 * s, 400 * s), w)
        hand = (cx + 150 * s, 200 * s)
        _line(d, right_sh, (cx + 120 * s, 280 * s), w)
        _line(d, (cx + 120 * s, 280 * s), hand, w)
        _magnifier(d, hand, 60, s)
    else:  # shock
        _line(d, left_sh, (cx - 120 * s, 200 * s), w)
        _line(d, (cx - 120 * s, 200 * s), (cx - 150 * s, 90 * s), w)
        _line(d, right_sh, (cx + 120 * s, 200 * s), w)
        _line(d, (cx + 120 * s, 200 * s), (cx + 150 * s, 90 * s), w)

    # Head
    hx, hy = head_c
    d.ellipse([hx - head_r, hy - head_r, hx + head_r, hy + head_r], fill=FACE, outline=INK, width=int(12 * s))
    # Yellow cap with a peak to the right
    d.chord([hx - head_r + 4 * s, hy - head_r - 6 * s, hx + head_r - 4 * s, hy + head_r * 0.35], 180, 360,
            fill=CAP, outline=INK, width=int(10 * s))
    d.rounded_rectangle([hx + 10 * s, hy - 40 * s, hx + head_r + 60 * s, hy - 16 * s], radius=int(8 * s),
                        fill=CAP_DARK, outline=INK, width=int(8 * s))
    # Eyes
    ey = hy + 24 * s
    for ex in (hx - 28 * s, hx + 28 * s):
        r = (16 if pose == "shock" else 11) * s
        d.ellipse([ex - r, ey - r, ex + r, ey + r], fill=INK)
    # Eyebrows: raised when shocked or checking
    lift = 18 * s if pose in ("shock", "check") else 8 * s
    for ex in (hx - 28 * s, hx + 28 * s):
        d.line([(ex - 16 * s, ey - 16 * s - lift), (ex + 16 * s, ey - 20 * s - lift)], fill=INK, width=int(7 * s))
    # Mouth
    my = hy + 54 * s
    if mouth_open:
        mw, mh = (26 if pose == "shock" else 20) * s, (24 if pose == "shock" else 14) * s
        d.ellipse([hx - mw, my - mh, hx + mw, my + mh], fill=INK)
    else:
        d.arc([hx - 22 * s, my - 18 * s, hx + 22 * s, my + 8 * s], 20, 160, fill=INK, width=int(8 * s))

    out_w = round(W * height / H)
    return img.resize((out_w, height), Image.LANCZOS)
