"""Scripts written by hand (scripts/*.json) instead of by the free AI.

Why: after three rounds of prompt fixes the free models still wrote flat lines and invented stories (27 Dec 2026). A
script in scripts/ is researched, written and fact-checked before it is committed, so the run skips the AI writer, the
AI fact check and the AI polish. Voice, pictures, editing, the Short and the upload package work as before, and the
free rules (lint, style, the Short's rules) still have to pass: tests/test_written.py checks every file.

scripts/README.md says what a file holds.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

SCRIPTS_DIR = config.ROOT / "scripts"
FIELDS = ("id", "format", "checked_on", "topic", "title", "thumbnail_text", "verdict", "description", "tags", "claims",
          "short_hook", "short_hook_tts", "short_title", "chapters", "sources", "title_versions", "short", "scenes")


def load(path: Path) -> dict:
    """One file as a pipeline script. Raises ValueError when a field is missing or the name and id differ."""
    script = json.loads(path.read_text(encoding="utf-8"))
    missing = [k for k in FIELDS if not script.get(k)]
    if missing:
        raise ValueError(f"{path.name}: missing {', '.join(missing)}")
    if not re.fullmatch(r"[a-z0-9-]+", script["id"]) or not path.stem.endswith(script["id"]):
        raise ValueError(f"{path.name}: the file name must end with its id '{script['id']}'")
    if not all(isinstance(s, dict) and s.get("title") and str(s.get("url", "")).startswith("https://")
               for s in script["sources"]):
        raise ValueError(f"{path.name}: every source needs a title and an https url")
    script["written"] = True
    script["target_words"] = sum(len(str(sc.get("subtitle", "")).split()) for sc in script["scenes"])
    return script


def pick(history: list[dict], wanted: str | None = None) -> dict | None:
    """The first script (by file name) of this run's format that has not been made yet, or None. `wanted` (the topic
    typed in Run workflow) asks for one script by its id or topic, also when it was made before."""
    if not SCRIPTS_DIR.exists():
        return None
    done = {str(h.get("topic", "")).strip().lower() for h in history}
    for path in sorted(SCRIPTS_DIR.glob("*.json")):
        script = load(path)
        if script["format"] != config.FORMAT:
            continue
        topic = script["topic"].strip().lower()
        if wanted:
            if wanted.strip().lower() in (script["id"], topic):
                return script
        elif topic not in done:
            return script
    return None


def prepare(script: dict) -> dict:
    """The same clean-up and structure rules the AI's scripts go through, without any AI."""
    from .factcheck import ContentRejected
    from .lint import fix_overlays, lint_script
    from .voice import finalize

    ready = finalize(script, None)
    fix_overlays(ready)
    problems = lint_script(ready)
    if problems:
        raise ContentRejected("Written script failed the structure lint: "
                              + json.dumps(problems, ensure_ascii=False)[:1500])
    return ready


def short_beats(script: dict, max_seconds: float) -> list[dict]:
    """The Short's beats, hook line first, checked with the same free rules as the AI's Short."""
    from .script import clean_overlay
    from .short_script import MAX_BEATS, check_beats, hook_picture, hook_voice, word_budget

    hook = script["short_hook"]
    beats = check_beats(script["short"], script, word_budget(max_seconds, MAX_BEATS + 1) - len(hook.split()))
    return [{"subtitle": hook, "narration_tts": hook_voice(script["short_hook_tts"], hook),
             "on_screen_text": clean_overlay(script["thumbnail_text"]), "scene": hook_picture(script)}] + beats
