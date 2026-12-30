"""Run the whole pipeline: topic > script > fact check > images > voice > video > thumbnail > upload package."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import random
import sys

from . import config, written
from .images import generate_images
from .thumbnail import make_thumbnail
from .tts import media_duration, synthesize
from .publish import polish_description, write_upload_package
from .video import assemble
from .shorts import make_short

log = logging.getLogger("pipeline")


def load_history() -> list[dict]:
    if config.HISTORY_FILE.exists():
        return json.loads(config.HISTORY_FILE.read_text(encoding="utf-8") or "[]")
    return []


def save_history(history: list[dict]) -> None:
    config.HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_failures() -> dict:
    if config.FAILED_TOPICS_FILE.exists():
        data = json.loads(config.FAILED_TOPICS_FILE.read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    return {}


def record_failure(topic: str) -> None:
    """Count script/fact-check failures so one bad topic cannot block the queue forever."""
    failures = load_failures()
    key = topic.strip().lower()
    failures[key] = int(failures.get(key, 0)) + 1
    config.FAILED_TOPICS_FILE.parent.mkdir(parents=True, exist_ok=True)
    config.FAILED_TOPICS_FILE.write_text(json.dumps(failures, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")




def offline_script() -> dict:
    """Fixed sample used to test rendering without any network or keys."""
    if config.lang() == "en":
        lines = ["You strap on a vest that weighs as much as a grand piano. And you can never take it off.",
                 "Minute one: your knees lock, your heart races, and standing up feels impossible.",
                 "Day one: your muscles are screaming, but your body is already starting to adapt.",
                 "Year one: your bones get denser. But here's the catch nobody talks about."]
        return {
            "topic": "What if you wore a very heavy weighted vest for 10 years?",
            "title": "What If You Wore a Heavy Vest for 10 Years? (TEST)",
            "thumbnail_text": "10 YEARS LATER",
            "verdict": "UNLIKELY",
            "description": "Offline test render.",
            "tags": ["what if", "science", "human body"],
            "claims": ["test"],
            "short_hook": "You wear a vest as heavy as a piano for 10 years. Here's what happens.",
            "scenes": [{"narration_tts": t, "subtitle": t, "image_prompt": "stick figure"} for t in lines * 3],
        }
    lines = [
        ("क्या सच में 21 दिन में habit बन जाती है? चलो आज check करते हैं।",
         "Kya sach mein 21 din mein habit ban jaati hai? Chalo aaj check karte hain."),
        ("यह idea एक 1960 की book से आया, लेकिन research कुछ और कहती है।",
         "Yeh idea ek 1960 ki book se aaya, lekin research kuch aur kehti hai."),
        ("2009 की एक study में average 66 दिन लगे, और range 18 से 254 दिन थी।",
         "2009 ki ek study mein average 66 din lage, aur range 18 se 254 din thi."),
        ("तो verdict: यह आधा सच है। Consistency ज़्यादा matter करती है।",
         "Toh verdict: yeh aadha sach hai. Consistency zyada matter karti hai."),
    ]
    return {
        "topic": "Habits form in 21 days",
        "title": "21 Din Mein Habit? Sach Ya Myth (TEST)",
        "thumbnail_text": "21 DIN KA SACH",
        "verdict": "AADHA SACH",
        "description": "Offline test render.",
        "tags": ["habits", "myth", "hinglish"],
        "claims": ["test"],
        "scenes": [{"narration_tts": a, "subtitle": b, "image_prompt": "stick figure"} for a, b in lines * 3],
    }


def _with_hero(scenes: list[dict], k: int) -> int:
    """The scene nearest to k (k first, then k+1, k-1, ...) whose picture shows the main character; k if none does."""
    from .images import _YOU

    n = len(scenes)
    for d in range(n):
        for j in (k + d, k - d):
            if 0 <= j < n and _YOU.search(str(scenes[j].get("image_prompt", ""))):
                return j
    return k


def make_own_short(script: dict, images: list, out, report: dict | None = None) -> object:
    """The Short from its own script (short_script.py), or None to cut it from the long video as before. Never
    raises: a failed own Short must not cost the cut Short or the video. When the voice service failed here,
    report["short_voice_failed"] is set so the caller does not spend another retry budget on the hook line."""
    from .shorts import MAX_SECONDS
    from .short_script import save, write_short_script
    from .tts import TTSFailed
    from .video import TAIL_PAD

    (out / "short_script.json").unlink(missing_ok=True)  # never leave an older run's beats beside a cut Short
    try:
        beats = (written.short_beats if script.get("written") else write_short_script)(script, MAX_SECONDS)
        if not beats:
            return None
        voiced = synthesize(beats, out / "audio_short")
        seconds = sum(d + TAIL_PAD for _, d in voiced)
        if seconds > MAX_SECONDS * SHORT_OVERRUN:
            log.warning("Own Short script runs %.0fs (limit %.0fs); cutting the Short from the video instead",
                        seconds, MAX_SECONDS * SHORT_OVERRUN)
            return None
        for b, (audio, dur) in zip(beats, voiced):
            b.update(audio=audio, duration=dur)
        short = make_short(images, [], script["scenes"], out / "work", out / "short.mp4", beats=beats)
        save([{k: b[k] for k in ("subtitle", "narration_tts", "on_screen_text", "scene", "duration")} for b in beats],
             out / "short_script.json")
        return short
    except TTSFailed as exc:
        if not str(exc).startswith("Voiceover failed"):  # a too-short clip is the script's fault, not an outage
            log.warning("Own Short failed (%s); cutting the Short from the video instead", str(exc)[:300])
            return None
        log.warning("Own Short voice failed (%s); cutting the Short from the video, without the hook line",
                    str(exc)[:300])
        if report is not None:
            report["short_voice_failed"] = True
        return None
    except Exception as exc:  # noqa: BLE001
        log.warning("Own Short failed (%s); cutting the Short from the video instead", str(exc)[:300])
        return None


# An own Short may run a little past SHORT_MAX_SECONDS (the voice speed varies); past this share it is cut instead.
SHORT_OVERRUN = 1.25


def write_summary(report: dict) -> None:
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    (config.OUTPUT_DIR / "run.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(f"## {report.get('status', '').upper()}: {report.get('title', report.get('topic', ''))}\n\n")
            for key in ("topic", "writer", "verdict", "minutes", "short_seconds", "short_script", "fallback_images", "error"):
                if report.get(key) not in (None, ""):
                    fh.write(f"- **{key}**: {report[key]}\n")


def mark_nothing_made() -> None:
    """Tell the workflow there is no video, so it does not offer an empty download."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("made=false\n")


def run() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    out = config.OUTPUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"status": "started", "started_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    try:
        history = load_history()
        if config.OFFLINE_TEST:
            script = offline_script()
            fact = {"grounded": False, "rounds": [], "sources": [{"title": "offline test", "url": ""}]}
        elif written_script := written.pick(history, config.TOPIC_OVERRIDE):
            report.update(topic=written_script["topic"], writer="written script")
            log.info("Written script: %s", written_script["id"])
            script = written.prepare(written_script)
            fact = {"grounded": True, "rounds": [], "checked_on": script["checked_on"], "sources": script["sources"]}
        elif config.WRITTEN_ONLY and not config.TOPIC_OVERRIDE:
            report["status"] = "nothing to make"
            report["error"] = "No new script is waiting in scripts/, so no video was made."
            write_summary(report)
            mark_nothing_made()
            log.info(report["error"])
            return 0
        else:
            report["writer"] = "free AI"
            from .factcheck import ContentRejected, NotEnoughResearch, fact_check_loop
            from .script import pick_topic, write_script

            topic = pick_topic(history, load_failures())
            report["topic"] = topic
            log.info("Topic: %s", topic)
            try:
                try:
                    script = write_script(topic)
                except NotEnoughResearch as exc:
                    if config.TOPIC_OVERRIDE:
                        raise
                    log.warning("%s. Trying another topic.", exc)
                    if not config.DRY_RUN:
                        record_failure(topic)
                    topic = pick_topic(history + [{"topic": topic, "title": topic}], load_failures())
                    report["topic"] = topic
                    log.info("Topic: %s", topic)
                    script = write_script(topic)
                (out / "script_draft.json").write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
                script, fact = fact_check_loop(script)
                from .script import _ask_json
                from .voice import finalize

                checked = script
                script = finalize(checked, _ask_json)  # grammar, repeats, Devanagari narration for the voice
                from .lint import fix_overlays, lint_script

                fix_overlays(script)
                lint_problems = lint_script(script)  # the polish step must not bring back what the checks removed
                if lint_problems:
                    # The checked script passed these rules, so try it again without the AI polish before
                    # throwing away an hour of work (10 Dec: one polished line asked for comments mid-video).
                    log.warning("Polished script failed the structure lint (%s); trying without the polish",
                                json.dumps(lint_problems, ensure_ascii=False)[:500])
                    script = finalize(checked, None)
                    fix_overlays(script)
                    lint_problems = lint_script(script)
                if lint_problems:
                    (out / "script_rejected.json").write_text(json.dumps(script, ensure_ascii=False, indent=2),
                                                              encoding="utf-8")
                    raise ContentRejected("Final script failed the structure lint: "
                                          + json.dumps(lint_problems, ensure_ascii=False)[:1500])
            except ContentRejected:
                # Only count real content failures, not outages, quota limits or test runs.
                if not config.TOPIC_OVERRIDE and not config.DRY_RUN:
                    record_failure(topic)
                raise
        report.update(topic=script["topic"], title=script["title"], verdict=script["verdict"], factcheck=fact)
        from . import style

        report["style"] = style.measure(script)  # to compare runs: sentence length and flat lines left
        log.info("Script style: %s", report["style"])
        (out / "script.json").write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")

        scenes = script["scenes"]
        seed = script.get("picture_seed") or random.randint(1, 1_000_000)
        log.info("Picture seed: %s", seed)
        report["picture_seed"] = seed
        max_fallbacks = None if config.OFFLINE_TEST else int(config.MAX_FALLBACK_IMAGE_SHARE * len(scenes))
        images, fallbacks = generate_images(scenes, out / "images", seed, max_fallbacks,
                                            cloudflare_only=bool(script.get("written")))
        report["fallback_images"] = f"{fallbacks}/{len(scenes)}"
        audios = synthesize(scenes, out / "audio")
        video = assemble(images, audios, scenes, out / "work", out / "video.mp4")
        minutes = media_duration(video) / 60
        report["minutes"] = round(minutes, 2)
        # No verdict badge unless THUMB_VERDICT is on (never for English): it answers the title's question.
        from .script import thumbnail_words

        badge = config.THUMB_VERDICT and config.lang() != "en"
        thumb_text = script["thumbnail_text"] if badge else thumbnail_words(script["thumbnail_text"])
        versions = [{"title": script["title"], "thumbnail_text": thumb_text}]
        if not badge:
            try:
                from .versions import build as build_versions

                versions = build_versions(script, thumb_text) or versions
            except Exception as exc:  # noqa: BLE001 - the extra versions are a bonus; one thumbnail always works
                log.warning("Title/thumbnail versions skipped: %s", str(exc)[:200])
        # Version 3 (Roman letters) shares version 1's picture, so a Test & Compare result shows whether Hindi
        # script helps; version 2 tries another picture.
        n = len(images)
        pictures = [min(1, n - 1), min(max(n // 3, 2), n - 1), min(1, n - 1)]
        if script.get("thumbnail_scenes"):  # a written script names the scenes itself (scene 1 is 1)
            pictures = [min(max(int(k), 1), n) - 1 for k in script["thumbnail_scenes"]]
        if config.lang() == "en":  # the English series' thumbnails always show the main character
            pictures = [_with_hero(scenes, k) for k in pictures]
        for k, v in enumerate(versions):
            v["thumbnail"] = "thumbnail.jpg" if k == 0 else f"thumbnail_{k + 1}.jpg"
            make_thumbnail(images[pictures[k]], v["thumbnail_text"], script["verdict"] if badge else "",
                           out / v["thumbnail"])
        script["versions"] = versions
        try:
            from .script import clean_overlay

            short = make_own_short(script, images, out, report) if not config.OFFLINE_TEST else None
            hook = None
            if short is None and script.get("short_hook") and not report.pop("short_voice_failed", False):
                try:
                    (h_audio, h_dur), = synthesize([{"subtitle": script["short_hook"],
                                                     "narration_tts": script["short_hook"]}], out / "audio_hook")
                    hook = {"audio": h_audio, "duration": h_dur, "subtitle": script["short_hook"],
                            "overlay": clean_overlay(script.get("thumbnail_text", ""))}
                except Exception as exc:  # noqa: BLE001 - the Short still works without the hook line
                    log.warning("Short hook voice failed, Short starts with the story: %s", exc)
            if short is None:
                short = make_short(images, audios, scenes, out / "work", out / "short.mp4", hook)
                report["short_script"] = "cut from the video"
            else:
                report["short_script"] = "own"
            report["short_seconds"] = round(media_duration(short), 1)
        except Exception as exc:  # noqa: BLE001 - a failed Short must not cost the long video
            log.warning("Short not made: %s", exc)
            report["short_seconds"] = f"failed: {str(exc)[:300]}"

        if not config.OFFLINE_TEST:
            if fallbacks / len(scenes) > config.MAX_FALLBACK_IMAGE_SHARE:
                raise RuntimeError(f"Too many scenes without an AI image ({fallbacks}/{len(scenes)}); video rejected")
            from .script import target_words, words_per_minute
            if minutes < 0.6 * target_words(script) / words_per_minute():
                raise RuntimeError(f"Video is only {minutes:.1f} min; video rejected")

        if config.DRY_RUN or config.OFFLINE_TEST:
            report["status"] = "rendered (test run)"
        else:
            # The polish prompt is for Hinglish; the English description is written fresh, a written one is final.
            if config.lang() != "en" and not script.get("written"):
                script["description"] = polish_description(script.get("description", ""),
                                                           " ".join(sc["subtitle"] for sc in script["scenes"]))
            write_upload_package(script, fact["sources"], out, has_short=(out / "short.mp4").exists())
            report["status"] = "ready to upload"
            history.append({"date": dt.date.today().isoformat(), "topic": script["topic"],
                            "title": script["title"], "verdict": script["verdict"]})
            save_history(history)
        write_summary(report)
        log.info("Done: %s", report["status"])
        return 0
    except Exception as exc:  # noqa: BLE001 - report every failure in the run summary
        log.exception("Pipeline failed")
        report["status"] = "failed"
        report["error"] = str(exc)[:2000]
        write_summary(report)
        return 1


if __name__ == "__main__":
    sys.exit(run())
