"""The words side of a true-story video: reads a pasted script, turns it into a recap file, writes the upload details.

A script is plain text with labels in capitals. GitHub's text box removes line breaks, so only the labels count:

    TITLE: ...  TITLE 2: ...  THUMBNAIL: what the thumbnail shows  THUMBNAIL WORDS: FROZEN | 40 YEARS  STYLE: place and time of the pictures
    PICTURE: what the next picture shows   SAY: the narrator   DARK: the narrator's darker voice, for reveals
    SCREEN: big words on the screen        CHAPTER: name of the next part
    DESCRIPTION: ...  TAGS: a, b, c        SOURCES: links

The lines before the first CHAPTER are the hook.
"""
from __future__ import annotations

import re

LABELS = ("TITLE 2", "TITLE", "THUMBNAIL WORDS", "THUMBNAIL", "STYLE", "PICTURE", "SAY", "DARK", "SCREEN", "CHAPTER", "DESCRIPTION", "TAGS",
          "SOURCES", "SOURCE", "END")
_LABEL = re.compile(r"(?<![A-Za-z])[*_#`\s]*(" + "|".join(LABELS) + r")\s*\d*[*_`]*\s*:[*_`]*", re.S)
WORDS_PER_SECOND = 2.9        # narration speed, pauses included (measured on the frozen woman video: 2.7)
MAX_PICTURES = 70             # one picture costs about 104 of the 10,000 free daily units; the rest is for redraws
MAX_SHOT_SECONDS = 5.5
MAX_LINE_WORDS = 45
VOICES = {"N": ["en-US-ChristopherNeural", "+6%", "-2Hz"], "D": ["en-US-ChristopherNeural", "-7%", "-7Hz"]}
TEMPO = {"N": 1.07, "D": 1.03}
FILM_LOOK = ("Photorealistic still from a modern big-budget thriller film, natural skin and fabric texture, fine film "
             "grain, high contrast, main subject clearly lit. No text, no letters, no logo.")


class BadScript(ValueError):
    """The text cannot be read as a script; the message says what to change."""


def clean(text: str) -> str:
    """Plain spoken text: no markdown, no characters that mean something to the caption format."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = re.sub(r"\s*[\u2013\u2014]\s*", ", ", text).replace("\u2026", "...").replace("\u00a0", " ")
    text = re.sub(r"\[(?:\d+|citation needed)\]|\u3010[^\u3011]*\u3011", "", text)   # a chat's source marks
    text = re.sub(r"[*_`#{}\\\u200b\ufeff]", "", text)
    text = re.sub(r"\s+", " ", text).strip().lstrip(", ")
    return re.sub(r"^-\s+|^-(?=[^\d\s])|\s*-$", "", text)     # a list dash goes, the minus of "-22\u00b0F" stays


def _tags(text: str) -> list[str]:
    return [t for t in (clean(x).strip(" .") for x in re.split(r"[,\n;]", text)) if t]


def labels(raw: str) -> dict:
    """Every labelled part of the text."""
    found = list(_LABEL.finditer(raw))
    story = dict(title="", title2="", thumbnail="", thumb_words="", style="", description="", tags=[], sources=[], lines=[])
    section, pictures, overlay = "Intro", [], ""
    for m, after in zip(found, [*found[1:], None]):
        label, body = m[1], raw[m.end(): after.start() if after else len(raw)]
        text = clean(body)
        if label in ("SOURCES", "SOURCE"):
            story["sources"] += [u.rstrip(".,;)>]*\"'") for u in re.findall(r"https?://[^\s<>\"']+", body)]
            if "\n" in body.strip():      # "name: link" rows are kept for the description
                story["source_lines"] = [x.strip(" -*") for x in body.strip().split("\n") if "http" in x]
        elif label == "TAGS":
            story["tags"] += _tags(body)
        elif not text:
            continue
        elif label == "THUMBNAIL WORDS":
            story["thumb_words"] = re.sub(r"[\"“”]", "", text).upper()
        elif label == "TITLE 2":
            story["title2"] = text.strip('"')
        elif label == "DESCRIPTION":       # the only text whose line breaks matter
            story["description"] = re.sub(r"\n{3,}", "\n\n", "\n".join(
                clean(re.sub(r"^#+\s", "", x).replace("#", "\x01")).replace("\x01", "#") for x in body.strip().split("\n")))
        elif label in ("TITLE", "THUMBNAIL", "STYLE"):
            story[label.lower()] = text.strip('"')
        elif label == "CHAPTER":
            section = text.rstrip(".")
        elif label == "PICTURE":
            pictures.append(text)
        elif label == "SCREEN":
            if text.lower().strip(".") not in ("none", "no", "nothing", "n/a"):
                overlay = text[:40].upper()
        elif label in ("SAY", "DARK"):
            for part in _split(text):
                story["lines"].append(dict(who="N" if label == "SAY" else "D", text=part, pictures=pictures,
                                           overlay=overlay, section=section))
                section, pictures, overlay = "", [], ""
    story["sources"] = list(dict.fromkeys(story["sources"]))
    return story


def parse(raw: str) -> dict:
    """A pasted script as a story: title, lines (who, text, pictures, overlay, section), sources and so on."""
    return labels(raw) if any(m[1] in ("SAY", "DARK") for m in _LABEL.finditer(raw)) else _plain(raw)


def _split(text: str) -> list[str]:
    """Long speech in lines of a few sentences, so captions, pictures and pauses have something to hold on to."""
    out: list[str] = []
    for s in re.split(r"(?<=[.!?])[\"']?\s+(?=[\"']?[A-Z0-9])", text):
        if out and len(out[-1].split()) + len(s.split()) <= (MAX_LINE_WORDS if len(text.split()) <= MAX_LINE_WORDS else 24):
            out[-1] += " " + s
        else:
            out.append(s)
    return [s for s in out if re.search(r"[A-Za-z]", s)]


def _plain(raw: str) -> dict:
    """Just a narration without labels: every sentence counts, everything else is filled in later."""
    sources = re.findall(r"https?://[^\s<>\"']+", raw)
    text = clean(re.sub(r"https?://\S+", "", raw))
    if len(text.split()) < 60:
        raise BadScript("This is not a script: it has no SAY: labels and fewer than 60 words.")
    lines = [dict(who="N", text=t, pictures=[], overlay="", section="") for t in _split(text)]
    lines[0]["section"] = "Intro"
    return dict(title="", title2="", thumbnail="", thumb_words="", style="", description="", tags=[], sources=sources, lines=lines)


def words(story: dict) -> int:
    return sum(len(x["text"].split()) for x in story["lines"])


def cut_preview(story: dict, pictures: int) -> dict:
    """The start of the story, until it has used this many pictures."""
    lines, used = [], 0
    for line in story["lines"]:
        used += len(line["pictures"])
        if used > pictures or len(lines) >= 2 * pictures:
            break
        lines.append(line)
    return {**story, "lines": lines}


# ---------- numbers ----------

_ONES = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                     "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_SCALES = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}
_NUMBER_WORD = "|".join([*_ONES, *_TENS, *_SCALES])
_NUMBER_RUN = re.compile(rf"\b(?:an?[ ](?=(?:hundred|thousand|million|billion)\b))?(?:{_NUMBER_WORD})"
                         rf"(?:(?:[ -]|[ ]and[ ])(?:{_NUMBER_WORD}))*\b", re.I)


def _value(run: list[str]) -> str:
    """['forty', 'six', 'thousand'] -> '46000'. Words that do not form one number ('nineteen eighty', 'two three')
    become several."""
    done, total, part, last = [], 0, 0, None
    for w in run:
        n = _ONES.get(w, _TENS.get(w))
        if n is not None:
            fits = last is None or last in _SCALES or (last in _TENS and w in _ONES and 0 < n < 10)
            if not fits:
                done.append(total + part)
                total = part = 0
            part += n
        elif w == "hundred":
            part = max(1, part) * 100
        else:
            total += max(1, part) * _SCALES[w]
            part = 0
        last = w
    done.append(total + part)
    if len(done) == 2 and 13 <= done[0] <= 20 and 10 <= done[1] <= 99:   # a spoken year: nineteen eighty
        return str(done[0] * 100 + done[1])
    return " ".join(map(str, done))


def to_digits(text: str) -> str:
    """'forty-six thousand years' -> '46000 years', so numbers can be compared with the sources."""
    return _NUMBER_RUN.sub(lambda m: _value([w for w in re.split(r"[ -]+", m[0].lower()) if w not in ("and", "a", "an")]),
                           text)


# ---------- the recap file ----------

def number_pictures(story: dict) -> list[dict]:
    """Gives every picture a number (its name in the folder), and keeps the total inside the free daily limit."""
    wanted = sum(len(x["pictures"]) for x in story["lines"])
    art, seen = [], 0
    for line in story["lines"]:
        names = []
        for prompt in line["pictures"]:
            seen += 1
            # Too many: leave pictures out evenly over the whole video, never the first one.
            if wanted <= MAX_PICTURES or seen == 1 or (seen * MAX_PICTURES) // wanted > ((seen - 1) * MAX_PICTURES) // wanted:
                if len(art) < MAX_PICTURES:
                    art.append({"name": f"{len(art) + 1:02d}", "prompt": prompt})
                    names.append(art[-1]["name"])
        line["names"] = names
    if not art or not story["lines"][0]["names"]:
        raise BadScript("The first line has no picture.")
    return art


def full_prompt(prompt: str, style: str) -> str:
    return f"{prompt.rstrip('. ')}. {style.rstrip('. ') + '. ' if style else ''}{FILM_LOOK}"


def build(story: dict, points: dict[str, list[int]] | None = None) -> dict:
    """The recap file for recap_video.py. Every picture starts wide; when it stays, the camera goes closer or moves."""
    points, lines, current, used = points or {}, [], None, {}
    moves = ("in", "left", "out", "right")

    def shot(name: str) -> list:
        k = used[name] = used.get(name, 0) + 1
        if k % 2 == 0:
            x, y = points.get(name, [50, 45])
            return [name, "close", str(min(75, max(25, x))), str(min(70, max(30, y)))]
        return [name, moves[(int(name) + k // 2) % 4]]

    for i, line in enumerate(story["lines"]):
        names = list(line["names"]) or [current]
        current = names[-1]
        seconds = len(line["text"].split()) / WORDS_PER_SECOND
        want = max(len(names), min(3, round(seconds / MAX_SHOT_SECONDS + 0.2)))
        while len(names) < want:
            names.insert(names.index(names[len(names) % len(set(names))]) + 1, names[len(names) % len(set(names))])
        pause = 0.6 if line["who"] == "D" else 0.35
        if i + 1 == len(story["lines"]):
            pause = 1.6
        elif story["lines"][i + 1]["section"]:
            pause = 0.9
        row = dict(who=line["who"], text=line["text"], shots=[shot(n) for n in names], overlay=line["overlay"],
                   pause=pause, section=line["section"])
        if i in (1, 3):
            row["label"] = True      # the small "AI illustrations" note at the start
        lines.append(row)
    return dict(id="story", kind="story", film_label="TRUE STORY. The pictures are AI illustrations.",
                watermark="AI.recapclips", tempo=TEMPO, voices=VOICES, music=[], snow=story.get("snow", []), lines=lines)


# ---------- upload details ----------

def stamp(t: float) -> str:
    return f"{int(t) // 60}:{int(t) % 60:02d}"


def chapters(sections: list, total: float) -> list[tuple[int, str]]:
    """YouTube wants the first chapter at 0:00 and every chapter at least 10 seconds long."""
    out: list[tuple[int, str]] = []
    for start, name in sections:
        if out and start - out[-1][0] < 10:
            out[-1] = (out[-1][0], name if out[-1][1] == "Intro" else out[-1][1])
        elif total - start >= 10:
            out.append((int(start), name))
    if out:
        out[0] = (0, "The story begins" if out[0][1] == "Intro" else out[0][1])
    return out if len(out) >= 3 else []


def details(story: dict, timeline: dict, music: list[str], notes: list[str]) -> str:
    parts = chapters(timeline["sections"], timeline["seconds"])
    rows = [f"AI.recapclips - {story['title']}", f"Video length: {stamp(timeline['seconds'])}", "",
            "===== TITLE =====", story["title"], ""]
    if story["title2"]:
        rows += ["===== BACKUP TITLE (for Test & Compare) =====", story["title2"], ""]
    rows += ["===== DESCRIPTION: copy from here =====", story["description"], ""]
    if parts and not re.search(r"^0:00\b", story["description"], re.M):
        rows += ["CHAPTERS", *(f"{stamp(t)} {name}" for t, name in parts), ""]
    if "ABOUT THIS VIDEO" not in story["description"]:
        rows += ["ABOUT THIS VIDEO", "The story is true. The pictures are illustrations made with AI, not photos of the real "
             "people or places. The narration is a computer voice.", ""]
    sources = story.get("source_lines") or story["sources"]
    if sources:
        rows += ["SOURCES", *sources, ""]
    if music and "Kevin MacLeod" not in story["description"]:
        rows += ["MUSIC", *(f'"{t}" Kevin MacLeod (incompetech.com)' for t in music),
                 "Licensed under Creative Commons: By Attribution 4.0 License",
                 "http://creativecommons.org/licenses/by/4.0/",
                 "The tracks were shortened and mixed under the narration.", ""]
    if not re.search(r"(?m)^#\w+", story["description"]):
        rows += ["#TrueStory #Documentary"]
    rows += ["===== DESCRIPTION: stop copying here =====", "",
             "TAGS are in TAGS.txt. They go in the separate Tags box, never in the description.", "", "SETTINGS",
             "Category: Education.", "Made for kids: No.",
             "AI use (altered or synthetic content): YES. The pictures look real and show real events, so YouTube "
             "requires it. https://support.google.com/youtube/answer/14328491"]
    if notes:
        rows += ["", "LOOK AT THESE BEFORE YOU UPLOAD", *(f"- {n}" for n in notes)]
    return "\n".join(rows) + "\n"


def tag_line(tags: list[str]) -> str:
    """YouTube's Tags box takes 500 characters."""
    out: list[str] = []
    for t in dict.fromkeys(t.replace(",", "").replace("#", "").strip() for t in tags):
        if t and len(", ".join([*out, t])) <= 480:
            out.append(t)
    return ", ".join(out)
