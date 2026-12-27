"""Prepare everything needed to upload the video by hand: title, description, tags, hashtags, thumbnail."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from . import config

log = logging.getLogger(__name__)

MIN_TAGS, MAX_TAGS = 10, 15

# Fixed calls to action, so the description never carries a broken AI-written one.
CTA = {
    "myth": "Aapko kaunsa viral claim next check karwana hai? Comment mein likho!",
    "whatif": "Aapke hisaab se aage kya hota? Comment mein likho!",
    "whatif_en": "What should happen to you next? Tell me in the comments!",
}

# Always-relevant search tags; used first for the brand, then to top up to MIN_TAGS.
DEFAULT_TAGS = {
    "myth": ["kya sach me", "real or fake", "myth vs fact", "fact check hindi", "myth busting hindi",
             "sach ya jhooth", "viral claim check", "hindi facts", "hinglish", "kya sach me bunty"],
    "whatif": ["kya hota agar", "what if", "alternate history", "history in hindi", "indian history",
               "itihas", "what if hindi", "hinglish", "kya sach me", "kya sach me bunty"],
    "whatif_en": ["what if", "what if you", "what would happen if", "what if scenarios", "hypothetical",
                  "science explained", "animated story", "human body", "fun facts", "explained"],
}
SERIES_HASHTAG = {"myth": "#MythVsFact", "whatif": "#KyaHotaAgar", "whatif_en": "#WhatIf"}
# Fixed English text for the English cut; the Hindi videos keep their Hinglish text.
SUBSCRIBE = {"hi": "Aisi aur videos ke liye subscribe karo", "en": "Subscribe for more"}
DISCLAIMER = {
    "hi": "Yeh video sirf jaankari ke liye hai. Health, paisa ya legal faisla lene se pehle expert se salah lein.",
    "en": "This video is for entertainment and information. The scenario is hypothetical; please don't try anything "
          "dangerous from it.",
}
SHORT_TAIL = {"hi": "Poora sach aur sources full video mein.", "en": "The full story and sources are in the full video."}
LANGUAGE = {"hi": "Hindi", "en": "English"}
PIN_COMMENT = {"hi": "Poora sach aur sources yahan dekho:", "en": "Watch the full story here:"}

# Sentences mentioning these are dropped from the AI description: the fixed CTA replaces them.
_CTA_WORDS = re.compile(r"\b(comment|comments|subscribe|like karo|share karo|bell icon)\b", re.I)


def _fmt() -> str:
    return config.FORMAT if config.FORMAT in ("whatif", "whatif_en") else "myth"


def _clean(text: str, limit: int) -> str:
    # YouTube rejects < and > in titles and descriptions.
    text = (text or "").replace("<", "").replace(">", "").strip()
    return text[:limit]


def _cap_bytes(text: str, limit: int) -> str:
    # The description limit is counted in UTF-8 bytes; Devanagari uses 3 bytes per character.
    data = text.encode("utf-8")[:limit]
    return data.decode("utf-8", errors="ignore")


def strip_ai_cta(text: str) -> str:
    """Drop sentences where the AI asks for comments/subscribes; keep paragraph breaks."""
    paras = []
    for para in re.split(r"\n\s*\n", text or ""):
        sentences = re.split(r"(?<=[.!?।])\s+", para.strip())
        kept = " ".join(s for s in sentences if s and not _CTA_WORDS.search(s))
        if kept:
            paras.append(kept)
    return "\n\n".join(paras)


def _tags(tags: list) -> list[str]:
    """Fit tags into YouTube's 500-character tag box (quoted multi-word tags cost 2 more)."""
    out, seen, total = [], set(), 0
    for t in tags or []:
        t = re.sub(r"\s+", " ", _clean(str(t), 60).replace(",", " ").replace("#", "")).strip()
        if not re.search(r"[^\W_]", t) or t.lower() in seen:
            continue
        cost = len(t) + (2 if " " in t else 0) + 1
        if total + cost > 480:
            break
        out.append(t)
        seen.add(t.lower())
        total += cost
    return out


def search_tags(script: dict) -> list[str]:
    """10-15 tags: two brand tags, then the AI's topic tags, topped up with series defaults."""
    defaults = DEFAULT_TAGS[_fmt()]
    ai = script.get("tags") if isinstance(script.get("tags"), list) else []
    ai = [t for t in ai if len(str(t).strip()) <= 30]  # long tags are weak and eat the 500-char budget
    tags = _tags(defaults[:2] + ai)[:MAX_TAGS]
    if len(tags) < MIN_TAGS:
        tags = _tags(tags + defaults)[:max(MIN_TAGS, len(tags))]
    return tags


def _hashtag(text: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", text or "")
    tag = "".join(w[:1].upper() + w[1:] for w in words)[:30]
    return f"#{tag}" if tag and not tag.isdigit() else ""


def hashtags(script: dict, short: bool = False) -> list[str]:
    """Exactly 3 hashtags; YouTube shows these above the title."""
    brand = _hashtag(config.YT_CHANNEL) or "#KyaSachMe"
    first = "#shorts" if short else SERIES_HASHTAG[_fmt()]
    out = [first, brand]
    ai = script.get("tags") if isinstance(script.get("tags"), list) else []
    for t in [t for t in ai if len(str(t).strip()) <= 30] + ["science" if config.lang() == "en" else "hinglish"]:
        h = _hashtag(str(t))
        if h and h.lower() not in (x.lower() for x in out):
            out.append(h)
            break
    return out[:3]


def _footer() -> str:
    return f"{CTA[_fmt()]}\n{SUBSCRIBE[config.lang()]}: {config.YT_CHANNEL} ({config.YT_HANDLE})"


# YouTube turns timestamps in the description into chapters only if the first is 0:00, there are at least 3, and
# each lasts 10 seconds or more (support.google.com/youtube/answer/9884579). Chapters show in search results and
# let viewers skip to a part instead of leaving.
MIN_CHAPTER_SECONDS = 10
# A chapter name that states the answer gives the verdict away before the finale. Only a stated answer counts:
# "Viral scam ka sach" names the topic and is fine, "Yeh MYTH hai" or "Sach nikla" is not.
CHAPTER_SPOILERS = re.compile(
    r"^\W*(myth|sach|aadha sach|fake|scam|jhooth|jhoot|true|false|possible|unlikely|impossible)\W*$|"
    r"\b(myth|sach|fake|scam|jhooth|jhoot|true|false)( hi)? (hai|he|nikla|nikli|nikle|hota hai|tha)\b|"
    r"\bverdict\b|\b(is|it'?s|was) (possible|unlikely|impossible|true|false|a myth)\b", re.I)
FINALE_CHAPTER = {"hi": "Final faisla", "en": "The answer"}


def _stamp(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def chapters(script: dict) -> list[str]:
    """'0:00 Name' lines from the scenes' outline parts and start times, or [] when YouTube would not accept them.
    A part shorter than 10 seconds, or one whose name would give away the verdict, joins the chapter before it;
    the finale's name is replaced instead."""
    names = script.get("chapters") or []
    scenes = script.get("scenes") or []
    if not names or not scenes or any(not isinstance(sc.get("start"), (int, float)) for sc in scenes):
        return []
    last = scenes[-1]
    end = float(last["end"]) if isinstance(last.get("end"), (int, float)) else float(last["start"]) + 5.0
    marks: list[tuple[float, int]] = []  # (start, part) where each part begins
    part = None
    for sc in scenes:
        sec = sc.get("section", part)
        if isinstance(sec, int) and sec != part:
            marks.append((float(sc["start"]), sec))
            part = sec
    if not marks or marks[0][0] > 0.5:
        return []
    last_part = marks[-1][1]

    def name_of(sec: int) -> str:
        name = re.sub(r"\s+", " ", str(names[sec]) if 0 <= sec < len(names) else "").strip(" .:-")
        if sec == last_part and (not name or CHAPTER_SPOILERS.search(name)):
            return FINALE_CHAPTER[config.lang()]
        if not name or len(name) > 50 or "http" in name or CHAPTER_SPOILERS.search(name):
            return ""
        return name

    kept = [(start, name_of(sec)) for start, sec in marks]
    kept = [k for i, k in enumerate(kept) if i == 0 or k[1]]  # a part with no usable name joins the one before
    changed = True
    while changed and len(kept) > 1:
        changed = False
        for i, (start, _) in enumerate(kept):
            span = (kept[i + 1][0] if i + 1 < len(kept) else end) - start
            if span >= MIN_CHAPTER_SECONDS and kept[i][1]:
                continue
            if i == 0:  # a short or unnamed opening: the next part's chapter starts at 0:00 instead
                kept = [(0.0, kept[1][1])] + kept[2:]
            else:       # a short part joins the chapter before it
                kept = kept[:i] + kept[i + 1:]
            changed = True
            break
    if not kept or not kept[0][1] or end - kept[-1][0] < MIN_CHAPTER_SECONDS:
        return []
    if len(kept) < 3:
        log.info("No chapters in the description: only %d usable part(s) of 10 seconds or more", len(kept))
        return []
    return [f"{_stamp(start)} {name}" for start, name in kept]


def build_description(script: dict, sources: list[dict]) -> str:
    marks = chapters(script)
    parts = [strip_ai_cta(script.get("description", "")), ""]
    if marks:
        parts += marks + [""]
    parts += [f"Verdict: {script.get('verdict', '')}", "", _footer(), ""]
    if sources:
        parts.append("Sources checked:")
        for s in sources:
            parts.append(f"- {s['title']}: {s['url']}" if s.get("url") else f"- {s['title']}")
        parts.append("")
    parts.append(
        DISCLAIMER[config.lang()] + "\n"
        "Script and visuals made with AI help" + (" and fact-checked against the sources above." if sources else ".")
    )
    tail = "\n\n" + " ".join(hashtags(script))
    body = _cap_bytes(_clean("\n".join(parts), 5000), 4900 - len(tail.encode("utf-8")))
    return body + tail


def polish_description(text: str, script_text: str = "") -> str:
    """Ask the AI to fix Hinglish grammar and to keep only what the final script says. Any failure keeps the
    original text."""
    text = (text or "").strip()
    if not text:
        return text
    try:
        from .aiutil import extract_json
        from .llm import generate

        res = generate(
            "Fix the grammar and awkward phrasing of this Roman Hinglish YouTube description. Keep the meaning, "
            "facts, language mix, paragraph breaks and roughly the same length. Every sentence must be complete "
            "and natural (e.g. 'Mask aur saath mein bhi savdhani' becomes 'Mask ke saath baaki savdhaniyan bhi "
            "rakho'). Remove any request to comment, like or subscribe. No links, no hashtags.\n"
            + ("Every fact, number and story in the description must appear in the SCRIPT below; remove anything "
               "else (no invented stories such as what the host earned). Use the same verdict as the script.\n"
               f"SCRIPT:\n{script_text[:5000]}\n\n" if script_text else "\n") +
            f"Description:\n{text}\n\nReturn JSON only: {{\"description\": \"...\"}}",
            json_mode=True, temperature=0.2, max_tokens=1500,
        )
        fixed = str(extract_json(res.text).get("description", "")).strip()
    except Exception as exc:  # noqa: BLE001 - polishing is optional
        log.warning("Description polish skipped: %s", str(exc)[:200])
        return text
    if not fixed or "http" in fixed or not 0.4 * len(text) <= len(fixed) <= 1.5 * len(text):
        log.warning("Description polish rejected; keeping the original")
        return text
    return fixed


def _section(name: str, title: str, desc: str, tags: list[str]) -> str:
    bar = "=" * 20
    return (
        f"{bar} {name} {bar}\n"
        f"TITLE:\n{title}\n\nDESCRIPTION:\n{desc}\n\n"
        f"TAGS ({len(tags)}, paste in the Tags box as one line):\n{', '.join(tags)}\n"
    )


def long_fields(script: dict, sources: list[dict]) -> dict:
    """Title, description and tags of the long video."""
    return {"title": _clean(_versions(script)[0]["title"], 100),
            "description": build_description(script, sources), "tags": search_tags(script)}


def short_fields(script: dict) -> dict:
    """Title, description and tags of the vertical Short cut from the same video."""
    # Its own title when the script has one, so the Short and the long video don't share one title.
    title = _clean(script.get("short_title") or script["title"], 100 - len(" #shorts")) + " #shorts"
    first = strip_ai_cta(script.get("description", "")).split("\n")[0].strip()
    tail = "\n\n" + " ".join(hashtags(script, short=True))
    desc = _cap_bytes(_clean(
        f"{first}\n\nVerdict: {script.get('verdict', '')}. {SHORT_TAIL[config.lang()]}\n\n"
        f"{_footer()}", 1000), 1000 - len(tail.encode("utf-8"))) + tail
    return {"title": title, "description": desc, "tags": _tags(search_tags(script)[:MAX_TAGS - 1] + ["shorts"])}


def short_section(script: dict) -> str:
    """Copy-paste fields and steps for the Short."""
    f = short_fields(script)
    return (
        "\n" + _section("SHORT (short.mp4)", f["title"], f["description"], f["tags"])
        + "\nSTEPS:\n1. Upload the long video first, the same evening this package was made (views stop on days "
        "with no new upload).\n"
        "2. Upload short.mp4 from the YouTube app as a Short.\n"
        "3. In the Short's settings, set 'Related video' to the long video so viewers can tap through.\n"
        "4. On the Short, add this comment with the long video's link and pin it:\n"
        f"   {PIN_COMMENT[config.lang()]} [paste the long video link]\n"
    )


def _versions(script: dict) -> list[dict]:
    got = [v for v in (script.get("versions") or []) if isinstance(v, dict) and v.get("title")]
    return got or [{"title": script["title"], "thumbnail_text": script.get("thumbnail_text", ""),
                    "thumbnail": "thumbnail.jpg"}]


def versions_section(script: dict) -> str:
    """Steps for YouTube Studio's A/B test (Test & Compare) with the extra titles and thumbnails, when there are any."""
    versions = _versions(script)
    if len(versions) < 2:
        return "\nTHUMBNAIL: thumbnail.jpg\n"
    rows = "\n".join(f"Version {i + 1}: title: {_clean(v['title'], 100)}\n"
                      f"           thumbnail: {v.get('thumbnail', 'thumbnail.jpg')} ({v.get('thumbnail_text', '')})"
                      for i, v in enumerate(versions))
    return (
        "\nA/B TEST (title + thumbnail versions; YouTube shows each to some viewers and keeps the one watched "
        "longest):\n" + rows + "\n"
        "STEPS (on a computer only; the test is not in the phone app):\n"
        "1. Upload with version 1's title and thumbnail.jpg.\n"
        "2. Open https://studio.youtube.com > Content > this video. Under Thumbnail (or in the Title box) click "
        "'A/B Testing'. It needs advanced features turned on: https://www.youtube.com/verify\n"
        "3. Choose 'Title and thumbnail', add each version above with its thumbnail file, click Done.\n"
        "4. Leave it running (a few days to 2 weeks). Changing the title or thumbnail meanwhile stops the test.\n"
        "Versions 2 and 3 use other options the script writer gave; read them before you add them.\n"
    )


SYNTHETIC = {
    # YouTube asks creators to disclose realistic-looking AI pictures that viewers could take as real.
    "cinematic": "Altered or synthetic content: Yes (the realistic pictures are made with AI)",
    "stickman": "Altered or synthetic content: No (stick figure cartoons are not realistic)",
}
END_SCREEN = ("\nEND SCREEN (after upload, on a computer): YouTube Studio > Content > open the video > Editor > "
              "End screen > Add element > Video > Best for viewer, then Subscribe. Put them on the last 15 seconds "
              "(the closing question), then Save. This sends viewers who finish to the next video.\n")


def write_upload_json(script: dict, sources: list[dict], out_dir: Path, has_short: bool = False) -> Path:
    """Write upload.json: the same fields as upload_details.txt, for pipeline/youtube_upload.py. A run without this
    file (test run, rejected video) can never be uploaded automatically."""
    videos = [{"kind": "long", "file": "video.mp4", "thumbnail": "thumbnail.jpg", **long_fields(script, sources)}]
    if has_short:
        videos.append({"kind": "short", "file": "short.mp4", **short_fields(script)})
    for v in videos:
        v.update(language=config.lang(), synthetic=config.image_style() == "cinematic")
    path = out_dir / "upload.json"
    path.write_text(json.dumps({"source": _fmt(), "videos": videos}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_upload_package(script: dict, sources: list[dict], out_dir: Path, has_short: bool = False) -> Path:
    """Write upload_details.txt with copy-paste-ready fields, long video and Short listed separately, and upload.json
    with the same fields for the automatic upload."""
    write_upload_json(script, sources, out_dir, has_short)
    f = long_fields(script, sources)
    path = out_dir / "upload_details.txt"
    path.write_text(
        _section("LONG VIDEO (video.mp4)", f["title"], f["description"], f["tags"])
        + versions_section(script)
        + END_SCREEN
        + f"\nSETTINGS:\nCategory: Education | Language: {LANGUAGE[config.lang()]} | Made for kids: No | "
        + SYNTHETIC[config.image_style()] + "\n"
        "TAGS TIP: if the upload screen has no Tags box, open the video in YouTube Studio > Details > "
        "Show more > Tags and paste the line there.\n"
        + (short_section(script) if has_short else ""),
        encoding="utf-8",
    )
    return path
