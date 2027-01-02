"""Pictures of a true-story video: drawn by the free FLUX.2 model, looked at by a free AI that can see, redrawn when wrong.

In the first story 21 of 76 pictures were wrong (extra people, extra arms, standing instead of lying). Nobody looks at the
pictures before they are in the video here, so every one is checked, and the numbered overview lets Sj name the rest.
"""
from __future__ import annotations

import base64
import io
import logging
import re
import time
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import config
from .aiutil import AIError, extract_json
from .recap_art import draw
from .recap_video import FONT_FILE
from .story_text import full_prompt

WORDS_FONT = str(Path(__file__).resolve().parents[1] / "assets/fonts/Anton-Regular.ttf")

log = logging.getLogger(__name__)

MAX_REDRAWS = 12
SEEING = [   # (service, address, key, model): free, tried in this order
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", "gemini-flash-latest"),
    ("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "qwen/qwen3.8-27b"),
    ("cloudflare", "https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1", "CF_API_TOKEN", "@cf/google/gemma-4-26b-a4b-it"),
]


class NoMoreToday(RuntimeError):
    """The free pictures of the day are used up."""


def one(prompt: str, seed: int) -> Image.Image | None:
    """One picture, or None when the service refuses this description."""
    try:
        return Image.open(io.BytesIO(draw(prompt, seed))).convert("RGB")
    except RuntimeError as exc:
        if "4006" in str(exc) or "daily free allocation" in str(exc):
            raise NoMoreToday("The free pictures are used up.") from exc
        log.warning("Picture refused: %s", str(exc)[:200])
    except (requests.RequestException, OSError, KeyError, ValueError) as exc:
        log.warning("Picture failed: %s", str(exc)[:200])
    return None


def described(p: dict, style: str) -> str:
    return p["prompt"] if p.get("whole") else full_prompt(p["prompt"], style)


def draw_all(art: list[dict], folder: Path, style: str) -> list[str]:
    """Draws what is not in the folder yet, so a run can go on the next day. Returns the names that failed."""
    folder.mkdir(parents=True, exist_ok=True)
    failed = []
    for p in art:
        path = folder / f"{p['name']}.jpg"
        if path.exists():
            continue
        im = one(described(p, style), p.get("seed", 7))
        if im is None:
            failed.append(p["name"])
            if len(failed) > max(3, len(art) // 8):
                raise RuntimeError(f"{len(failed)} pictures failed; the picture service has a problem. Try again later.")
            continue
        im.save(path, quality=95)
        print(f"picture {p['name']} ok", flush=True)
    return failed


LOOK = """You check one picture for a true-story video. The picture was drawn by an AI that makes mistakes. It should show: "{prompt}"
Count the people. Look at hands, arms, legs and faces. Answer with JSON only:
{{"bad": true or false, "why": "the worst mistake in under 12 words, or empty", "x": 50, "y": 45}}
bad is true only for a mistake that a viewer notices in 4 seconds: the main subject or action is missing, clearly the wrong number of people, a body with extra or missing arms, legs or heads, a melted face, large nonsense letters or a logo, a body that lies or stands the wrong way. Small differences are not bad.
x and y: where the most important thing is, in percent from the left and from the top."""
_off: set[str] = set()
_strikes: dict[str, int] = {}


def _ask(path: Path, prompt: str) -> dict | None:
    small = Image.open(path).convert("RGB").resize((768, 432))
    raw = io.BytesIO()
    small.save(raw, "JPEG", quality=85)
    image = "data:image/jpeg;base64," + base64.b64encode(raw.getvalue()).decode()
    for name, base, key_name, model in SEEING:
        key = config.env(key_name)
        if name in _off or not key or (name == "cloudflare" and not config.env("CF_ACCOUNT_ID")):
            continue
        body = {"model": model, "temperature": 0, "max_tokens": 1500, "messages": [{"role": "user", "content": [
            {"type": "text", "text": LOOK.format(prompt=prompt.replace('"', "'"))},
            {"type": "image_url", "image_url": {"url": image}}]}]}
        body["reasoning_effort"] = "low" if name != "groq" else "none"
        tries = 1 if name == "gemini" else 4      # Gemini's free service is often too busy: the next one is quicker than waiting
        for attempt in range(tries):
            try:
                r = requests.post(f"{base.format(account=config.env('CF_ACCOUNT_ID'))}/chat/completions", json=body,
                                  headers={"Authorization": f"Bearer {key}"}, timeout=45)
            except requests.RequestException as exc:
                log.warning("%s cannot look: %s", name, str(exc)[:120])
                if attempt + 1 < tries:
                    time.sleep(5)
                continue
            if r.status_code == 200:
                try:
                    data = extract_json(r.json()["choices"][0]["message"]["content"] or "")
                    if isinstance(data, dict) and isinstance(data.get("bad"), bool):
                        return data
                except (AIError, KeyError, IndexError, TypeError, ValueError):
                    pass
                continue
            if r.status_code == 400 and "reasoning_effort" in body:
                body.pop("reasoning_effort")
                continue
            log.warning("%s cannot look: HTTP %s %s", name, r.status_code, r.text[:400].replace("\n", " "))
            wait = (r.headers.get("retry-after") or "").split(".")[0]
            wait = int(wait) + 1 if wait.isdigit() else 15 * (attempt + 1)
            if r.status_code not in (429, 500, 502, 503) or wait > 90 or re.search(r"per day|PerDay|daily", r.text):
                break
            if attempt + 1 < tries:
                time.sleep(wait)
        else:
            _strikes[name] = _strikes.get(name, 0) + 1
            if _strikes[name] < (2 if name == "gemini" else 3):
                continue
        _off.add(name)     # out of quota, or failing again and again: not asked again in this run
    return None


def _point(seen: dict) -> list[int]:
    try:
        return [int(float(seen["x"])), int(float(seen["y"]))]
    except (KeyError, TypeError, ValueError):
        return [50, 45]


def check_all(art: list[dict], folder: Path, style: str, redraws: int = MAX_REDRAWS) -> tuple[dict, list[str]]:
    """Looks at every picture that was not looked at yet and redraws the wrong ones once.
    Returns (where to look in each picture, notes for Sj)."""
    notes = []
    for p in art:
        path = folder / f"{p['name']}.jpg"
        if not path.exists() or p.get("seen"):
            continue
        seen = _ask(path, p["prompt"])
        if seen is None:
            continue
        if seen["bad"] and redraws > 0:
            redraws -= 1
            log.info("Picture %s is wrong (%s), drawing it again", p["name"], str(seen.get("why"))[:80])
            try:
                im = one(described(p, style), p.get("seed", 7) + 1)
            except NoMoreToday:
                im, redraws = None, 0
            if im is not None:
                second = path.with_suffix(".new.jpg")
                im.save(second, quality=95)
                again = _ask(second, p["prompt"])
                if again is not None and not again["bad"]:
                    second.replace(path)
                    p["seed"] = p.get("seed", 7) + 1
                    seen = again
                else:
                    second.unlink()
        p["seen"], p["point"] = True, _point(seen)
        p["bad"] = str(seen.get("why") or "looks wrong")[:100] if seen["bad"] else ""
    notes += [f"Picture {p['name']}: {p['bad']}" for p in art if p.get("bad")]
    unseen = [p["name"] for p in art if not p.get("seen") and (folder / f"{p['name']}.jpg").exists()]
    if unseen:
        notes.append(f"No free AI could look at {'the pictures' if len(unseen) == len(art) else 'picture ' + ', '.join(unseen)} today. "
                     "Look at them in the overview yourself.")
    return {p["name"]: p["point"] for p in art if p.get("point")}, notes


def overview(art: list[dict], folder: Path, out: Path) -> Path:
    """All pictures with their numbers, readable on a phone."""
    cols, w, h = 3, 480, 270
    have = [p for p in art if (folder / f"{p['name']}.jpg").exists()]
    sheet = Image.new("RGB", (cols * w, -(-len(have) // cols) * h))
    d, font = ImageDraw.Draw(sheet), ImageFont.truetype(FONT_FILE, 44)
    for k, p in enumerate(have):
        x, y = k % cols * w, k // cols * h
        sheet.paste(Image.open(folder / f"{p['name']}.jpg").convert("RGB").resize((w, h)), (x, y))
        d.text((x + 10, y + 6), p["name"], font=font, fill=(255, 60, 60) if p.get("bad") else (255, 225, 0),
               stroke_width=5, stroke_fill=(0, 0, 0))
    sheet.save(out, quality=88)
    return out


def with_words(im: Image.Image, words: str, point: list[int] | None = None) -> Image.Image:
    """Thumbnail with one or two rows of big words on the left. point: where the main thing is; it is kept on the right."""
    im = im.convert("RGB").resize((1280, 720))
    rows = [" ".join(r.split()) for r in words.split("|") if r.strip()]
    if len(rows) == 1 and " " in rows[0]:      # the most even split into two rows
        w = rows[0].split()
        k = min(range(1, len(w)), key=lambda i: abs(len(" ".join(w[:i])) - len(" ".join(w[i:]))))
        rows = [" ".join(w[:k]), " ".join(w[k:])]
    rows = rows[:2]
    if not rows:
        return im
    x = (point or [60])[0]
    if x < 45:
        im, x = ImageOps.mirror(im), 100 - x
    shift = int(min(max(0, 70 - x), 22) * 12.8)
    if shift:                                  # moves the picture right; the gap is its own mirrored edge, blurred and dark
        wide = Image.new("RGB", im.size)
        wide.paste(ImageOps.mirror(im.crop((0, 0, shift, 720))).filter(ImageFilter.GaussianBlur(14)), (0, 0))
        wide.paste(im.crop((0, 0, 1280 - shift, 720)), (shift, 0))
        im = wide
    fade = np.clip(np.arange(1280) / 720, 0, 1) ** 1.3 * 0.75 + 0.25
    im = Image.fromarray((np.asarray(im) * fade[None, :, None]).astype(np.uint8))
    fonts, width = [], 590
    for row in rows:                           # both rows get the same width, so they read as one block
        size = int(200 * width / ImageFont.truetype(WORDS_FONT, 200).getlength(row))
        fonts.append(ImageFont.truetype(WORDS_FONT, min(size, 250)))
    boxes = [f.getbbox(r) for f, r in zip(fonts, rows)]
    y = (720 - sum(b[3] - b[1] for b in boxes) - 30 * (len(rows) - 1)) // 2
    draw_on = ImageDraw.Draw(im)
    for k, (row, font, box) in enumerate(zip(rows, fonts, boxes)):
        draw_on.text((45 - box[0], y - box[1]), row, font=font, fill=(255, 214, 0) if k == len(rows) - 1 else (255, 255, 255),
                     stroke_width=9, stroke_fill=(0, 0, 0))
        y += box[3] - box[1] + 30
    return im


def _again(p: dict, words: str | None) -> None:
    if words:
        p["prompt"] = words.strip()
        p.pop("whole", None)
    p["seed"] = p.get("seed", 7) + 10
    for key in ("seen", "point", "bad"):
        p.pop(key, None)


def redo(art: list[dict], folder: Path, wish: str, thumbs: list[dict] | None = None) -> list[str]:
    """'5, 12: a red car on an empty road; 30' -> forgets these pictures, with a new description where one is given."""
    by_name, done = {p["name"]: p for p in art}, []
    for part in re.split(r"(?i)[;\n]|,(?=\s*(?:\d+|thumbnails?(?:\s*\d)?)\s*(?:[,;:]|$))", wish):
        t = re.match(r"\s*thumbnails?\s*(\d)?\s*(?::\s*(.+))?$", part.strip(), re.S | re.I)
        if t and thumbs:
            for p in thumbs:
                if t[1] in (None, p["name"][-1]):
                    (folder.parent / f"{p['name']}.jpg").unlink(missing_ok=True)
                    _again(p, t[2])
                    done.append(p["name"])
            continue
        m = re.match(r"\s*(?:picture\s*)?(\d{1,2})\s*(?::\s*(.+))?$", part.strip(), re.S | re.I)
        if not part.strip():
            continue
        p = by_name.get(f"{int(m[1]):02d}") if m else None
        if p is None:
            raise ValueError(f"\"{part.strip()[:60]}\" is not a picture number of this video. Write for example: 5, 12, thumbnail")
        for suffix in (".jpg", ".depth.png"):
            (folder / f"{p['name']}{suffix}").unlink(missing_ok=True)
        _again(p, m[2])
        done.append(p["name"])
    return done
