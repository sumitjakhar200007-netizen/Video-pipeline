"""Before/after style samples: the opening of a new-style script, its images next to the old style, and a short
clip with voice, subtitles and on-screen text. Run on GitHub Actions (needs the AI and image services).

    python -m pipeline.samples        (SAMPLE_TOPIC and SAMPLE_SCENES are optional)
"""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from . import config, images, script, tts, video
from .aiutil import AIError

log = logging.getLogger("pipeline.samples")

OLD_STYLE = (
    "minimalist 2D stick figure cartoon, thick clean black line art, stick figures with round heads and simple "
    "expressive faces, a few flat pastel color accents on props, plain off-white background, whiteboard explainer "
    "animation style, same character design in every frame, wide 16:9 composition, no text, no letters, no numbers, "
    "no watermark"
)


EXAMPLE_SCENES = [
    {"narration_tts": "रात के 11 बजे Bunty के phone पर एक reel आती है: सिर्फ 21 दिन, और कोई भी habit हमेशा के लिए आपकी।",
     "subtitle": "Raat ke 11 baje Bunty ke phone par ek reel aati hai: sirf 21 din, aur koi bhi habit hamesha ke liye aapki.",
     "on_screen_text": "21 DIN?",
     "image_prompt": "Close-up of Bunty lying in bed at night in a small Indian bedroom, face lit by his glowing phone, "
                     "eyes wide with excitement, a ceiling fan and a half-eaten packet of chips beside him"},
    {"narration_tts": "Bunty ने उसी रात decide किया: कल सुबह 5 बजे उठेगा, gym जाएगा, और 21 दिन बाद नया इंसान।",
     "subtitle": "Bunty ne usi raat decide kiya: kal subah 5 baje uthega, gym jayega, aur 21 din baad naya insaan.",
     "on_screen_text": "5 BAJE",
     "image_prompt": "Bunty standing on his bed in a heroic superhero pose holding a dumbbell and an alarm clock, "
                     "a wall calendar behind him, a sleepy cat staring at him, dramatic action lines"},
    {"narration_tts": "Day 9. Alarm बजा, और Bunty ने snooze दबा दिया। तीसरी बार।",
     "subtitle": "Day 9. Alarm baja, aur Bunty ne snooze daba diya. Teesri baar.",
     "on_screen_text": "DAY 9",
     "image_prompt": "Wide shot of Bunty buried under a thick blanket in a dark room, one arm slamming a ringing alarm "
                     "clock, a pile of unused gym clothes on a chair, morning light through the window"},
    {"narration_tts": "पर अगर 21 दिन वाली बात ही गलत हो तो? इसकी कहानी एक plastic surgeon से शुरू होती है।",
     "subtitle": "Par agar 21 din wali baat hi galat ho to? Iski kahani ek plastic surgeon se shuru hoti hai.",
     "on_screen_text": "WAIT...",
     "image_prompt": "Bunty as a detective with a magnifying glass and a trench coat examining an old dusty 1960s book "
                     "on a desk under a lamp, shocked expression, an old-fashioned doctor portrait on the wall"},
]


def _old_style_image(subtitle: str, seed: int):
    """What the previous version produced: a plain prompt in the old whiteboard style."""
    saved = images.compose
    images.compose = lambda prompt: f"{OLD_STYLE}. Scene: {prompt}"
    try:
        return images._pollinations(f"One simple scene with stick figure characters illustrating: {subtitle}", seed)
    finally:
        images.compose = saved


# A second candidate style, drawn next to the main one so both can be compared in one run.
ALT_LEAD = "simple stickman doodle comic, thick black lines, bright color fills"


def _alt_image(scene_prompt: str, seed: int):
    saved = images.compose
    images.compose = lambda prompt: f"{ALT_LEAD}: {' '.join(prompt.split()[:images.SCENE_WORDS])}. thick outlines, flat shading, no text"
    try:
        return images._pollinations(scene_prompt, seed)
    finally:
        images.compose = saved


def _new_style_image(prompt: str, seed: int):
    """Same provider order as the real videos (Cloudflare FLUX first when its secrets are set)."""
    errors = []
    for name in config.IMAGE_PROVIDERS:
        if name in images.PROVIDERS:
            try:
                return images.PROVIDERS[name](prompt, seed)
            except images.ImageFailed as exc:
                log.warning("New-style image via %s failed: %s", name, str(exc)[:200])
                errors.append(str(exc)[:150])
    raise images.ImageFailed("; ".join(errors) or "no image provider")


def _frame(clip: Path, at: float, out: Path) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.2f}", "-i", str(clip), "-frames:v", "1", str(out)],
                   check=True)


def run() -> Path:
    topic = config.env("SAMPLE_TOPIC") or config.TOPIC_OVERRIDE or "Habits form in exactly 21 days"
    n = int(config.env("SAMPLE_SCENES", "4"))
    out = Path(config.env("SAMPLES_DIR", "samples"))
    out.mkdir(parents=True, exist_ok=True)

    target_words = int(config.TARGET_MINUTES * script.WORDS_PER_MINUTE)
    sections = max(3, round(target_words / script.WORDS_PER_SECTION))
    try:
        outline = script.write_outline(topic, sections)
        scenes = script.write_section(outline, 0, "", min_words=60)
    except AIError as exc:
        # No AI quota left today: still show the new visual style with hand-written example scenes.
        log.warning("AI writer unavailable (%s); using the built-in example scenes", str(exc)[:200])
        outline = {"title": "(example scenes, not written by the AI)", "thumbnail_text": "21 DIN? MYTH",
                   "sections": []}
        scenes = [dict(s) for s in EXAMPLE_SCENES]
    for sc in scenes:
        sc["on_screen_text"] = script.clean_overlay(sc.get("on_screen_text"))
    (out / "script_opening.json").write_text(
        json.dumps({"title": outline["title"], "thumbnail_text": outline["thumbnail_text"],
                    "sections": [s.get("heading") for s in outline["sections"]], "scenes": scenes},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    log.info("Title: %s", outline["title"])

    picked = scenes[:n]
    new_paths = []
    for i, sc in enumerate(picked):
        seed = 777 + i
        try:
            images.fit_frame(_old_style_image(sc["subtitle"], seed)).save(out / f"before_{i + 1}.png")
        except images.ImageFailed as exc:
            log.warning("Old-style image %d failed: %s", i + 1, exc)
        path = out / f"after_{i + 1}_raw.png"
        try:
            images.fit_frame(_new_style_image(images._prompt_for(sc["image_prompt"]), seed)).save(path)
        except images.ImageFailed as exc:
            log.warning("New-style image %d failed, using drawn fallback: %s", i + 1, exc)
            images.fit_frame(images.draw_fallback(i)).save(path)
        new_paths.append(path)
        if config.env("SAMPLE_ALT", "1") == "1":
            try:
                images.fit_frame(_alt_image(images._prompt_for(sc["image_prompt"]), seed)).save(out / f"alt_{i + 1}.png")
            except images.ImageFailed as exc:
                log.warning("Alternative-style image %d failed: %s", i + 1, exc)

    audios = tts.synthesize(picked, out / "audio")
    work = out / "work"
    clip = video.assemble(new_paths, audios, picked, work, out / "sample_clip.mp4")
    # A still of each new scene with its subtitle and on-screen text, taken one second in.
    t = 0.0
    for i, (_, dur) in enumerate(audios):
        _frame(clip, t + min(1.2, dur / 2), out / f"after_{i + 1}.png")
        t += dur + video.TAIL_PAD
    for p in list(out.glob("after_*_raw.png")) + [out / "audio", work]:
        subprocess.run(["rm", "-rf", str(p)], check=True)
    log.info("Samples written to %s", out)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    run()
