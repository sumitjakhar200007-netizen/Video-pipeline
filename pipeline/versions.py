"""Three title + thumbnail versions for YouTube Studio's Test & Compare, with Hindi-script (Devanagari) text for the
Hindi channel.

Why: on 17 Dec the long videos had 0.9% to 2.6% click-through (half of all channels sit between 2% and 10%,
support.google.com/youtube/answer/7628154). Many big Hindi channels write titles and thumbnail words in Hindi script, and
YouTube Studio's A/B test, also called Test & Compare (up to 3 titles and/or thumbnails, desktop Studio only,
support.google.com/youtube/answer/16391400), lets YouTube pick the version people watch
longest. The Roman title the fact check read stays in script["title"]; these versions only change how it is written.

Version 1: the picked title and thumbnail words in Hindi script. Version 2: the next-best title and thumbnail words
(from the packaging scores) in Hindi script. Version 3: the picked title and words as they were, in Roman letters, so
the test also shows whether Hindi script helps. English videos get three Roman versions. Any AI failure keeps the
Roman text: a version is never worse than today's.
"""
from __future__ import annotations

import logging
import re

from . import config, packaging
from .aiutil import extract_json

log = logging.getLogger(__name__)

DEVANAGARI = re.compile(r"[\u0900-\u097F]")
LATIN = re.compile(r"[A-Za-z]")
DIGITS = re.compile(r"\d+")
TITLE_LIMIT = 100           # YouTube's title limit
THUMB_MAX_WORDS, THUMB_MAX_CHARS = 5, 32


def _alternatives(script: dict, key: str, first: str) -> list[str]:
    """`first`, then the other options the packaging step scored for `key` ("title" or "thumbnail"), best first.
    Only options that passed its hard rules (no stated verdict, no number the research doesn't have) are used."""
    out = [first]
    report = script.get("packaging") or {}
    picked = (report.get("picked") or {}).get(key)
    field = "title" if key == "title" else "thumbnail_text"
    if not picked or picked != packaging.tidy(script.get(field)):
        return out  # the fact check rewrote it: the other options were written before that and may be wrong now
    rows = report.get("package") or []
    for row in sorted(rows, key=lambda r: -(r.get("score") or 0)):
        text = packaging.tidy(row.get(key))
        if text and not row.get("rejected") and text.lower() not in {o.lower() for o in out}:
            out.append(text)
    return out


def _good_devanagari(roman: str, dev: str, thumb: bool) -> bool:
    dev = dev.strip()
    letters = DEVANAGARI.findall(dev) + LATIN.findall(dev)
    if not dev or not letters or len(DEVANAGARI.findall(dev)) < 0.7 * len(letters):
        return False
    if sorted(DIGITS.findall(roman)) != sorted(DIGITS.findall(dev)):
        return False  # a number changed or went missing: the fact check read the Roman one
    if roman.strip().endswith("?") != dev.endswith("?"):
        return False
    if thumb:
        return len(dev.split()) <= THUMB_MAX_WORDS and len(dev) <= THUMB_MAX_CHARS
    return len(dev) <= TITLE_LIMIT


def to_devanagari(lines: list[str], thumb_flags: list[bool]) -> list[str | None]:
    """Each Roman Hinglish line written in Hindi script, or None where the AI's version fails the checks."""
    if not lines:
        return []
    from .llm import generate

    prompt = (
        "Write each line below in Hindi script (Devanagari), the way a popular Hindi YouTube channel would write its "
        "title or thumbnail. Rules: keep the meaning exactly, add nothing and drop nothing; keep every number as the "
        "same digits; keep a question mark where the line has one; English words that Hindi viewers say in English "
        "(brand names, AI, WiFi) are written in Devanagari too, e.g. 'Air Purifier' -> 'एयर प्यूरीफायर'; "
        "keep the same number of lines in the same order.\n\nLINES:\n"
        + "\n".join(f"{i + 1}. {line}" for i, line in enumerate(lines))
        + '\n\nReturn JSON only: {"lines": ["...", "..."]}'
    )
    try:
        res = generate(prompt, json_mode=True, temperature=0.2, max_tokens=1500)
        got = extract_json(res.text).get("lines")
    except Exception as exc:  # noqa: BLE001 - Hindi script is a bonus; the Roman text always works
        log.warning("Hindi-script titles skipped: %s", str(exc)[:200])
        return [None] * len(lines)
    if not isinstance(got, list) or len(got) != len(lines):
        log.warning("Hindi-script titles skipped: got %r lines for %d", type(got).__name__, len(lines))
        return [None] * len(lines)
    out = []
    for roman, dev, thumb in zip(lines, got, thumb_flags):
        dev = re.sub(r"^\s*\d+[.)]\s*", "", str(dev or "")).strip()
        if _good_devanagari(roman, dev, thumb):
            out.append(dev)
        else:
            log.warning("Hindi-script version of %r rejected: %r", roman, dev)
            out.append(None)
    return out


def build(script: dict, thumb_text: str) -> list[dict]:
    """Up to three {"title", "thumbnail_text"} versions, the one to upload first at the top. `thumb_text` is the
    thumbnail words the video would use today (verdict tail already removed)."""
    from .script import thumbnail_words

    if script.get("written"):  # written by hand, in Hindi script and Roman letters
        return [{"title": v["title"], "thumbnail_text": v["thumbnail_text"]} for v in script["title_versions"]]
    titles = _alternatives(script, "title", packaging.tidy(script["title"]) or script["title"])
    thumbs = [thumbnail_words(t) for t in _alternatives(script, "thumbnail", thumb_text)]
    thumbs = [t for i, t in enumerate(thumbs) if t and t.lower() not in {x.lower() for x in thumbs[:i]}] or [thumb_text]
    second_title = titles[1] if len(titles) > 1 else titles[0]
    second_thumb = thumbs[1] if len(thumbs) > 1 else thumbs[0]
    if config.lang() == "en":
        third_title = titles[2] if len(titles) > 2 else titles[0]
        third_thumb = thumbs[2] if len(thumbs) > 2 else thumbs[0]
        versions = [(titles[0], thumbs[0]), (second_title, second_thumb), (third_title, third_thumb)]
    else:
        roman = [titles[0], second_title, thumbs[0], second_thumb]
        dev = [None] * 4 if config.OFFLINE_TEST else to_devanagari(roman, [False, False, True, True])
        pick = [d or r for d, r in zip(dev, roman)]
        versions = [(pick[0], pick[2]), (pick[1], pick[3]), (titles[0], thumbs[0])]
    out: list[dict] = []
    for title, thumb in versions:
        if not any(v["title"] == title and v["thumbnail_text"] == thumb for v in out):
            out.append({"title": title, "thumbnail_text": thumb})
    return out
