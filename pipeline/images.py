"""Scene images (cinematic or stickman) from free AI image APIs, with a drawn fallback so a run never dies."""
from __future__ import annotations

import base64
import io
import logging
import math
import random
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from . import config

log = logging.getLogger(__name__)

# The free image model reads only about the first 77 tokens of a prompt. A long style placed first pushed the scene
# out (every picture looked alike); the scene placed first pushed the style out (pictures turned photo-realistic).
# So: a few style words first, then the scene (capped), then the rest of the style, which may be cut.
STYLE_LEAD = "funny cartoon illustration, stickman characters, vibrant colors"
STYLE = "thick outlines, flat shading, bright colors, expressive faces, simple colorful background, no text"
# Cinematic: a film still. The look of the top Hindi explainer channels, and it reads as a grown-up channel.
CINEMATIC_LEAD = "cinematic film still, realistic, dramatic lighting"
CINEMATIC = ("shallow depth of field, rich contrast, moody color grade, 35mm photo, detailed, no text, no letters, "
             "no watermark")
SCENE_WORDS = 38


def _style() -> tuple[str, str]:
    return (CINEMATIC_LEAD, CINEMATIC) if config.image_style() == "cinematic" else (STYLE_LEAD, STYLE)


def compose(scene_prompt: str) -> str:
    """The full prompt sent to an image model: a short style lead, the scene (cut to SCENE_WORDS words), the style."""
    lead, tail = _style()
    words = scene_prompt.split()
    # The English main character's look is added on top of the scene's own words, so it never costs the scene detail.
    cap = SCENE_WORDS + (len(EN_HERO_LOOK.split()) + 2 if f"({EN_HERO_LOOK})" in scene_prompt else 0)
    scene = " ".join(words[:cap]).rstrip(" .,")
    return f"{lead}: {scene}. {tail}"


# How the recurring host looks, so every image can draw the same character.
HOST_LOOK = config.env(
    "HOST_LOOK",
    "stick figure man with round white head, spiky black hair, orange scarf",
)
CINEMATIC_HOST_LOOK = config.env("CINEMATIC_HOST_LOOK", "young Indian man in his twenties, short black hair, orange scarf")


# The English "What If You..." series: one fixed main character ("you") in every scene and thumbnail, like the
# mascot of the big What If channels. A short, loud outfit keeps him recognisable across scenes; other people are
# drawn as plain grey stick figures (script rule) so only he wears colour. Keep it short: the image model reads
# about 77 tokens and the scene must still fit.
EN_HERO_LOOK = config.env("EN_HERO_LOOK", "stick figure, big round white head, messy black hair, red hoodie, blue jeans")
_YOU = re.compile(r"\b(?:YOU|You|you)\b(?:\s+(?:as\s+)?the\s+(?:main\s+character|stick\s*figure))?")


def host_look() -> str:
    return CINEMATIC_HOST_LOOK if config.image_style() == "cinematic" else HOST_LOOK


def _prompt_for(scene_prompt: str) -> str:
    """Replace the host's name with how he looks; image models don't know who the host is. In the English series the
    host is the viewer, written YOU in the scene prompt: the first YOU gets the fixed look, later ones a short name."""
    if config.lang() == "en" and config.image_style() != "cinematic":
        text = _YOU.sub(f"the main character ({EN_HERO_LOOK})", scene_prompt, count=1)
        return _YOU.sub("the main character", text)
    host = config.env("HOST_CHARACTER", "Bunty")
    text = re.sub(rf"\b{re.escape(host)}\b", f"the host ({host_look()})", scene_prompt, count=1)
    return re.sub(rf"\b{re.escape(host)}\b", "the host", text)


BG = (250, 248, 242)
FALLBACK_BGS = [(255, 224, 130), (167, 223, 215), (255, 183, 168), (204, 190, 245), (180, 222, 160)]


class ImageFailed(RuntimeError):
    pass


class DailyLimit(ImageFailed):
    """Cloudflare's free allowance is gone until 00:00 UTC; asking again only wastes minutes."""


def _validate(data: bytes) -> Image.Image:
    if len(data) < 5_000:
        raise ImageFailed(f"image too small ({len(data)} bytes)")
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:  # noqa: BLE001 - any decode problem means a bad image
        raise ImageFailed(f"not a valid image: {exc}") from exc
    if img.width < 256 or img.height < 256:
        raise ImageFailed("image resolution too low")
    return img.convert("RGB")


# Free (keyless) Pollinations allows 1 image every 45 s per IP and answers 402 FREE_LIMIT when asked sooner.
FREE_GAP_SECONDS = 47
_last_free_call = 0.0


def _retry_after(r: requests.Response) -> float | None:
    """Seconds the service asked us to wait, from the Retry-After header or a 'Retry after 33s' message."""
    header = (r.headers.get("retry-after") or "").strip()
    if header.replace(".", "", 1).isdigit():
        return float(header)
    m = re.search(r"retry after (\d+(?:\.\d+)?)\s*s", r.text or "", re.I)
    return float(m.group(1)) if m else None


def _pollinations(prompt: str, seed: int) -> Image.Image:
    global _last_free_call
    full = compose(prompt)
    params = {"width": 1344, "height": 768, "seed": seed, "nologo": "true", "private": "true",
              "model": config.POLLINATIONS_MODEL}
    attempts = []
    if config.POLLINATIONS_API_KEY:
        attempts.append(("https://gen.pollinations.ai/image/" + quote(full, safe=""),
                         {"Authorization": f"Bearer {config.POLLINATIONS_API_KEY}"}, False))
    attempts.append(("https://image.pollinations.ai/prompt/" + quote(full, safe=""), {}, True))
    errors = []
    for url, headers, free in attempts:
        for attempt in range(4):
            if free and not config.OFFLINE_TEST:
                wait = _last_free_call + FREE_GAP_SECONDS - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
            try:
                r = requests.get(url, params=params, headers=headers, timeout=120)
            except requests.RequestException as exc:
                errors.append(str(exc)[:120])
                time.sleep(10 * (attempt + 1))
                continue
            finally:
                if free:
                    _last_free_call = time.monotonic()
            if r.status_code == 200:
                try:
                    return _validate(r.content)
                except ImageFailed as exc:
                    errors.append(str(exc)[:120])
                    continue
            errors.append(f"HTTP {r.status_code}: {(r.text or '')[:120]}")
            # On the free endpoint 402 means "too soon" (FREE_LIMIT); with a key it means no credit left.
            too_soon = r.status_code in (429, 503) or (free and r.status_code == 402)
            if not too_soon:
                break
            time.sleep(min(90.0, (_retry_after(r) or 10 * (attempt + 1)) + 2))
    raise ImageFailed("pollinations: " + "; ".join(errors[-3:]))


def _cloudflare(prompt: str, seed: int) -> Image.Image:
    if not (config.CF_ACCOUNT_ID and config.CF_API_TOKEN):
        raise ImageFailed("cloudflare: CF_ACCOUNT_ID / CF_API_TOKEN not set")
    url = (f"https://api.cloudflare.com/client/v4/accounts/{config.CF_ACCOUNT_ID}"
           "/ai/run/@cf/black-forest-labs/flux-1-schnell")
    # FLUX schnell takes only prompt and steps (a "seed" field is rejected with HTTP 400). It is tuned for 4 steps,
    # which also halves the share of the free daily Cloudflare allowance each image uses.
    body = {"prompt": compose(prompt), "steps": 4}
    errors = []
    for attempt in range(3):
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {config.CF_API_TOKEN}"}, json=body, timeout=120)
            if r.status_code == 200:
                payload = r.json()
                b64 = (payload.get("result") or {}).get("image")
                if not b64:
                    raise ImageFailed(f"no image in response: {str(payload)[:150]}")
                return _validate(base64.b64decode(b64))
            errors.append(f"HTTP {r.status_code}: {r.text[:150]}")
            if "daily free allocation" in r.text:
                raise DailyLimit("cloudflare: the free daily allowance is used up")
            if r.status_code in (400, 401, 403):
                break
        except DailyLimit:
            raise
        except (requests.RequestException, ImageFailed, ValueError) as exc:
            errors.append(str(exc)[:150])
        time.sleep(8 * (attempt + 1))
    raise ImageFailed("cloudflare: " + "; ".join(errors[-3:]))


# FLUX.2 follows the scene far better than FLUX.1 schnell and draws real 16:9 pictures (schnell only makes squares, so
# the sides had to be blurred). It reads long prompts, so the scene is not cut and comes first.
FLUX2_MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
FLUX2_SIZE = (1280, 720)
FLUX2_CINEMATIC = ("Photorealistic still from a modern film, sharp detail, natural skin, clear bright light on the "
                   "subject so it reads well on a phone, rich colour. No text, no letters, no logo, no watermark.")


def flux2_prompt(scene_prompt: str) -> str:
    if config.image_style() != "cinematic":
        return compose(scene_prompt)
    return f"{scene_prompt.strip().rstrip('.')}. {FLUX2_CINEMATIC}"


def _flux2(prompt: str, seed: int) -> Image.Image:
    url = f"https://api.cloudflare.com/client/v4/accounts/{config.CF_ACCOUNT_ID}/ai/run/{FLUX2_MODEL}"
    form = {"prompt": flux2_prompt(prompt), "width": FLUX2_SIZE[0], "height": FLUX2_SIZE[1], "seed": seed}
    errors = []
    for attempt in range(3):
        try:
            r = requests.post(url, headers={"Authorization": f"Bearer {config.CF_API_TOKEN}"},
                              files={k: (None, str(v)) for k, v in form.items()}, timeout=120)
            if r.status_code == 200:
                if r.headers.get("content-type", "").startswith("image/"):
                    return _validate(r.content)
                b64 = (r.json().get("result") or {}).get("image")
                if not b64:
                    raise ImageFailed("no image in response")
                return _validate(base64.b64decode(b64))
            errors.append(f"HTTP {r.status_code}: {r.text[:150]}")
            if "daily free allocation" in r.text:
                raise DailyLimit("cloudflare: the free daily allowance is used up")
            if r.status_code in (400, 401, 403):
                break
        except DailyLimit:
            raise
        except (requests.RequestException, ImageFailed, ValueError) as exc:
            errors.append(str(exc)[:150])
        time.sleep(8 * (attempt + 1))
    raise ImageFailed("flux2: " + "; ".join(errors[-3:]))


PROVIDERS = {"pollinations": _pollinations, "cloudflare": _cloudflare, "flux2": _flux2}


def fit_frame(img: Image.Image, width: int = config.WIDTH, height: int = config.HEIGHT) -> Image.Image:
    """Fill the 16:9 frame. Close aspect ratios are cropped. Square images (FLUX on Cloudflare only makes squares)
    lose at most an eighth at the top and bottom, so heads are kept, and the sides are filled with a blurred,
    darkened copy of the picture instead of flat bars."""
    target = width / height
    ratio = img.width / img.height
    if abs(ratio - target) / target < 0.12:
        return ImageOps.fit(img, (width, height), Image.LANCZOS)
    if ratio < 4 / 3:
        keep = round(img.width * 3 / 4)
        top = (img.height - keep) // 2
        img = img.crop((0, top, img.width, top + keep))
    backdrop = ImageOps.fit(img, (width, height), Image.LANCZOS).filter(ImageFilter.GaussianBlur(40))
    canvas = ImageEnhance.Brightness(backdrop).enhance(0.7)
    contained = ImageOps.contain(img, (width, height), Image.LANCZOS)
    canvas.paste(contained, ((width - contained.width) // 2, (height - contained.height) // 2))
    return canvas


def draw_fallback(index: int, width: int = config.WIDTH, height: int = config.HEIGHT) -> Image.Image:
    """A plain drawn scene, used only when every AI provider failed: a stick figure, or for the cinematic style a
    dark, softly lit background (a cartoon among realistic pictures would look broken)."""
    rng = random.Random(index)
    if config.image_style() == "cinematic":
        return _dark_backdrop(rng, width, height)
    img = Image.new("RGB", (width, height), FALLBACK_BGS[index % len(FALLBACK_BGS)])
    d = ImageDraw.Draw(img)
    count = rng.choice([1, 2])
    centers = [width // 2] if count == 1 else [width // 2 - 300, width // 2 + 300]
    for cx in centers:
        head_y, r, lw = height // 2 - 220, 70, 12
        d.ellipse([cx - r, head_y - r, cx + r, head_y + r], outline="black", width=lw)
        d.arc([cx - 30, head_y - 5, cx + 30, head_y + 35], 20, 160, fill="black", width=6)
        d.ellipse([cx - 28, head_y - 25, cx - 14, head_y - 11], fill="black")
        d.ellipse([cx + 14, head_y - 25, cx + 28, head_y - 11], fill="black")
        body_top, body_bot = head_y + r, head_y + r + 230
        d.line([cx, body_top, cx, body_bot], fill="black", width=lw)
        a = math.radians(rng.randint(20, 70))
        d.line([cx, body_top + 60, cx - int(150 * math.cos(a)), body_top + 60 - int(150 * math.sin(a))], fill="black", width=lw)
        d.line([cx, body_top + 60, cx + 150, body_top + 110], fill="black", width=lw)
        d.line([cx, body_bot, cx - 90, body_bot + 190], fill="black", width=lw)
        d.line([cx, body_bot, cx + 90, body_bot + 190], fill="black", width=lw)
    d.line([0, height - 140, width, height - 140], fill=(200, 200, 200), width=4)
    return img


def _dark_backdrop(rng: random.Random, width: int, height: int) -> Image.Image:
    """A dark background with a soft coloured glow, like an out-of-focus film frame."""
    base = Image.new("RGB", (width // 8, height // 8), (14, 16, 24))
    d = ImageDraw.Draw(base)
    for _ in range(3):
        colour = rng.choice([(200, 120, 40), (40, 90, 170), (150, 40, 60), (40, 130, 110)])
        x, y, r = rng.randint(0, base.width), rng.randint(0, base.height), rng.randint(20, 60)
        d.ellipse([x - r, y - r, x + r, y + r], fill=colour)
    return base.filter(ImageFilter.GaussianBlur(18)).resize((width, height), Image.BICUBIC)


class TooManyImageFailures(RuntimeError):
    pass


def generate_images(scenes: list[dict], out_dir: Path, seed: int, max_fallbacks: int | None = None,
                    cloudflare_only: bool = False) -> tuple[list[Path], int]:
    """Returns (image paths, number of scenes that used the drawn fallback). `cloudflare_only` is for the hand-written
    videos: Pollinations puts its logo on the picture, so those wait for the next day's free allowance instead.
    Stops early once more scenes failed than the quality gate allows, to save Actions minutes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths, fallbacks = [], 0
    providers = [p for p in config.IMAGE_PROVIDERS if p in PROVIDERS
                 and (p not in ("cloudflare", "flux2") or (config.CF_ACCOUNT_ID and config.CF_API_TOKEN))]
    if cloudflare_only:
        providers = [p for p in providers if p != "pollinations"]
    log.info("Image services: %s", providers or "none (drawn images only)")
    for i, scene in enumerate(scenes):
        path = out_dir / f"scene_{i:03d}.png"
        paths.append(path)
        if path.exists() and path.stat().st_size > 5_000:
            continue
        img = None
        if not config.OFFLINE_TEST:
            for name in list(providers):
                try:
                    img = PROVIDERS[name](_prompt_for(scene["image_prompt"]), seed + i)
                    log.info("Scene %d image from %s", i, name)
                    break
                except DailyLimit as exc:
                    log.warning("Scene %d: %s", i, exc)
                    if cloudflare_only:
                        raise TooManyImageFailures("Cloudflare's free pictures for today are used up. The script "
                                                   "stays waiting; run again after 5:30 AM IST.") from exc
                    providers = [p for p in providers if p not in ("cloudflare", "flux2")]
                except ImageFailed as exc:
                    log.warning("Scene %d: %s", i, exc)
            time.sleep(config.IMAGE_DELAY_SECONDS)
        if img is None:
            fallbacks += 1
            if max_fallbacks is not None and fallbacks > max_fallbacks:
                raise TooManyImageFailures(
                    f"Image services failed for {fallbacks} scenes; stopping. "
                    "Add a POLLINATIONS_API_KEY or Cloudflare secrets as a backup (see SETUP.md).")
            img = draw_fallback(i)
        fit_frame(img).save(path, "PNG")
    return paths, fallbacks
