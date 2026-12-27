"""Free rules that spot flat writing: long sentences and textbook lines (Hinglish scripts only).

They never reject a video. The notes go into the voice polish and the Short's rewrite, requests the run makes anyway,
so a dull line costs no extra AI request and no failed run. measure() puts the result in run.json to compare runs.
"""
from __future__ import annotations

import re

from . import config

MAX_SENTENCE_WORDS = 14   # the writer aims for 4 to 10; past this a line is hard to say in one breath
MAX_OPENING_WORDS = 10    # the video's first sentence, said before the viewer decides to leave

# Warm-ups and textbook phrases: they delay the fact and sound like a school essay.
FLAT = re.compile(
    r"\b(ke baare mein baat kar\w*|(yeh |ye )?jaan(na|ne) zaroori hai|dekha jaa?ye toh?|jaisa ki (hum|aap|tum)|"
    r"(yeh|ye) (samajhna|dhyan rakhna) zaroori hai|bahut (saare|se) log(on)? (ka |ko )?(maan\w*|soch\w*|lagta)|"
    r"mahatvapurn|important baat (yeh|ye) hai|kaha jaata hai|maana jaata hai|(iska|is ka) matlab (yeh|ye) hai ki|"
    r"ant mein|antatah|nishkarsh|conclusion (yeh|ye)|uplabdh|aam taur par|ke (mutabik|anusaar)|baadhit|santulit|"
    r"anya|phailav)\b", re.I)
# "Healthline, Oct 27, 2026, kehta hai": nobody says a web page's publication date out loud.
SPOKEN_DATE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2},? 20\d\d\b", re.I)
MAX_SAME_OPENING = 2      # scenes that may start with the same two words (22 Dec: "Kalpana karo" opened 10 of 34)


def sentences(text) -> list[str]:
    """Spoken sentences. A full stop inside a number (2.5) does not end one."""
    return [s.strip() for s in re.split(r"(?<=[.!?।])\s+", str(text or "").strip()) if s.strip()]


def notes(scene: dict, index: int | None = None) -> list[str]:
    """What to fix in this scene, as short instructions for the writer. Empty when it is fine or not Hinglish."""
    if config.lang() == "en":
        return []
    text = str(scene.get("subtitle", ""))
    parts = sentences(text)
    out = [f"sentence of {len(s.split())} words, split it: '{' '.join(s.split()[:6])}...'"
           for s in parts if len(s.split()) > MAX_SENTENCE_WORDS]
    if index == 0 and parts and MAX_OPENING_WORDS < len(parts[0].split()) <= MAX_SENTENCE_WORDS:
        out.append(f"the video's first sentence has {len(parts[0].split())} words, say it in under {MAX_OPENING_WORDS}")
    m = FLAT.search(text)
    if m:
        out.append(f"textbook phrase '{m.group(0)}', say the fact in everyday words")
    m = SPOKEN_DATE.search(text)
    if m:
        out.append(f"drop the source's date '{m.group(0)}', its name is enough")
    return out


def script_notes(scenes: list[dict]) -> dict[int, list[str]]:
    """notes() for every scene that needs one, plus scenes that open like too many earlier ones."""
    found = {i: notes(sc, i) for i, sc in enumerate(scenes)}
    if config.lang() != "en":
        seen: dict[str, int] = {}
        for i, sc in enumerate(scenes):
            start = " ".join(re.findall(r"[a-z0-9]+", str(sc.get("subtitle", "")).lower())[:2])
            seen[start] = seen.get(start, 0) + 1
            if start and seen[start] > MAX_SAME_OPENING:
                found[i].append(f"too many scenes open with '{start}', open this one another way (an imagined event "
                                "must still sound imagined)")
    return {i: n for i, n in found.items() if n}


def measure(script: dict) -> dict:
    """Sentence length and flat lines of the finished script."""
    texts = [str(sc.get("subtitle", "")) for sc in script.get("scenes") or []]
    lengths = [len(s.split()) for t in texts for s in sentences(t)]
    if not lengths:
        return {}
    return {"sentences": len(lengths), "average_words": round(sum(lengths) / len(lengths), 1),
            "longest": max(lengths), "over_limit": sum(n > MAX_SENTENCE_WORDS for n in lengths),
            "textbook_lines": sum(bool(FLAT.search(t)) for t in texts),
            "scenes_to_fix": len(script_notes(script["scenes"]))}
