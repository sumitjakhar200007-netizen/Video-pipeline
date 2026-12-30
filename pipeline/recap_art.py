"""Original artwork for a recap's thumbnail (recaps/art/<id>.json), drawn by the free Cloudflare FLUX.2 model.

    python -m pipeline.recap_art recaps/art/last-man-on-earth-1964.json out/
    python -m pipeline.recap_art words face.jpg thumbnail.jpg "LAST MAN" "|ALIVE"      # after "|" the words are yellow
    python -m pipeline.recap_art words wife.jpg thumbnail.jpg "DEAD WIFE |RETURNS"

The first command needs CF_ACCOUNT_ID and CF_API_TOKEN, so it runs in the "Make recap art" workflow. One picture uses about 104 of the
10,000 free daily neurons, which the daily videos share: MAX_PICTURES keeps a run small. The words are added later,
because image models misspell them, by the second command, which needs no key.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
SIZE = (1280, 720)
MAX_PICTURES = 8
FREE_GAP_SECONDS = 50  # keyless Pollinations allows one picture every 45 s
WORD_FONT = "/usr/share/fonts/opentype/inter/Inter-Black.otf"
WHITE, YELLOW = (255, 255, 255), (255, 225, 0)


def picture(response: requests.Response) -> bytes:
    if response.headers.get("content-type", "").startswith("image/"):
        return response.content
    return base64.b64decode(response.json()["result"]["image"])


class LimitReached(RuntimeError):
    """The free daily Cloudflare allowance is used up; it comes back at 00:00 UTC."""


def draw_elsewhere(prompt: str, seed: int) -> bytes:
    """The same fallback the daily videos use: free, slower, a weaker model."""
    url = "https://image.pollinations.ai/prompt/" + quote(prompt, safe="")
    params = {"width": 1344, "height": 768, "seed": seed, "nologo": "true", "private": "true", "model": "flux"}
    said = ""
    for _ in range(3):
        time.sleep(FREE_GAP_SECONDS)
        r = requests.get(url, params=params, timeout=120)
        if r.status_code == 200:
            out = BytesIO()
            Image.open(BytesIO(r.content)).convert("RGB").resize(SIZE).save(out, "JPEG", quality=94)
            return out.getvalue()
        said = f"HTTP {r.status_code}: {r.text[:200]}"
    raise RuntimeError(said)


def draw(prompt: str, seed: int) -> bytes:
    url = f"https://api.cloudflare.com/client/v4/accounts/{os.environ['CF_ACCOUNT_ID']}/ai/run/{MODEL}"
    form = {"prompt": prompt, "width": SIZE[0], "height": SIZE[1], "seed": seed}
    for wait in (5, 15, None):
        r = requests.post(url, headers={"Authorization": f"Bearer {os.environ['CF_API_TOKEN']}"},
                          files={k: (None, str(v)) for k, v in form.items()}, timeout=120)
        if r.status_code == 200:
            return picture(r)
        if "daily free allocation" in r.text:
            raise LimitReached(r.text[:200])
        if wait is None or r.status_code in (400, 401, 403):
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
        time.sleep(wait)


def words(im: Image.Image, rows: list[str]) -> Image.Image:
    """Huge words at the bottom left. The bottom right corner stays free, because YouTube puts the length there."""
    im = im.convert("RGB").resize(SIZE)
    d, x, bottom, placed = ImageDraw.Draw(im), 36, SIZE[1] - 36, []
    width = 1040 if len(rows) == 1 else 620
    for row in reversed(rows):
        white, _, yellow = row.partition("|")
        size = next(n for n in range(190, 10, -2) if d.textlength(white + yellow, ImageFont.truetype(WORD_FONT, n)) <= width)
        font = ImageFont.truetype(WORD_FONT, size)
        placed.append((x, bottom, white, WHITE, font))
        placed.append((x + d.textlength(white, font), bottom, yellow, YELLOW, font))
        bottom -= round(size * 0.73) + 34
    shadow = Image.new("L", SIZE)
    for left, base, text, _, font in placed:
        ImageDraw.Draw(shadow).text((left, base), text, font=font, fill=230, stroke_width=26, anchor="ls")
    im.paste((0, 0, 0), (0, 0), shadow.filter(ImageFilter.GaussianBlur(14)))
    for left, base, text, colour, font in placed:
        d.text((left, base), text, font=font, fill=colour, stroke_width=9, stroke_fill=(0, 0, 0), anchor="ls")
    return im


def main(source: Path, out: Path) -> None:
    art = json.loads(source.read_text(encoding="utf-8"))
    if len(art["pictures"]) > MAX_PICTURES:
        raise ValueError(f"at most {MAX_PICTURES} pictures a run")
    out.mkdir(parents=True, exist_ok=True)
    source_of = draw
    for p in art["pictures"]:
        prompt = f"{p['prompt']} {art['style']}"
        try:
            data = source_of(prompt, p["seed"])
        except LimitReached:
            source_of = draw_elsewhere
            data = source_of(prompt, p["seed"])
        (out / f"{p['name']}.jpg").write_bytes(data)
        print(p["name"], source_of.__name__, flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "words":
        words(Image.open(sys.argv[2]), sys.argv[4:]).save(sys.argv[3], quality=94)
    else:
        main(Path(sys.argv[1]), Path(sys.argv[2]))
