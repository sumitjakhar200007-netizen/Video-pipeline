"""Free, rule-based script lint. No AI calls, so it costs nothing and never "approves too easily".

lint_script() returns problems in the fact checker's format ({"scene": i, "issue": ...}, scene numbers from 0),
so the same rewrite step can fix them. fix_overlays() repairs on-screen text that would show something wrong.
"""
from __future__ import annotations

import difflib
import re

from . import config

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
TEASES = re.compile(
    r"\b(agle? (part|hisse|video)|agla (part|hissa)|aage (dekh|bata)\w*|ab (hum )?dekhte hain|"
    r"verdict (soon|baad|aakhir|ant)\w*|intezaar|stay tuned|(end|ant|aakhir) tak (dekh|ruk|rah|bane)\w*|"
    r"twist (aa raha|aapka|tumhara|aane)\w*|next video|(surprise|twist) dekh\w*|"
    r"chalo (pata lag\w*|dekh\w*|jaan\w*))\b", re.I)
# Words that mark an imagined event in the what-if series. "milta" alone is "would get"; "milta tha" is
# ordinary past ("used to get"), which describes the real India.
FRAMED = re.compile(
    r"\b(shayad|kalpana|socho|sochiye|agar|imagine|maan lo|sakt[aei]|(timeline|duniya) (mein|me)|"
    r"(jaat|hot|milt|padt|reht|bant|aat|kart|dekht|lagt)[aei](?! (tha|thi|the|hai|hain)\b))\b", re.I)
ADMITS_REPEAT = re.compile(
    r"\b(pehle bhi (clear|bata|bol|keh|dekh)\w*|jaise (ki )?pehle bata\w*|jaisa (ki )?(maine |humne )?pehle "
    r"(bata|kaha|dekha)\w*|ek aur claim check|phir se (yaad|bata)\w*)\b", re.I)
HEADLINE = re.compile(
    r"\b(headlines?|article titled|title (se|ke saath|wala)|naam se article|article publish|"
    r"list release)\b", re.I)
COMMENT_ASK = re.compile(r"\bcomments? ?(mein|me|box|section|kar\w*|likh\w*)\b|\b(ab )?(tum|aap) (hi )?batao\b", re.I)
# English What If cut: the same rules, in English.
EN_TEASES = re.compile(
    r"\b(in the next (part|video)|coming up( next)?|stay tuned|stick around|wait (until|till) the end|"
    r"(watch|stay) (until|till|to) the end|verdict (soon|later|at the end)|more on that later|"
    r"we'?ll (get|come) (to|back to) (that|this) (later|soon))\b", re.I)
EN_ADMITS_REPEAT = re.compile(
    r"\b(as (i|we) (said|mentioned) (before|earlier)|like (i|we) said|once again|to repeat|let me remind you)\b",
    re.I)
EN_HEADLINE = re.compile(r"\b(headlines? (read|said)|an article (titled|called)|article published)\b", re.I)
EN_COMMENT_ASK = re.compile(r"\b(comments?( below| section)?|let me know|tell me (below|what you think))\b", re.I)
EN_STOPWORDS = set("the and for with that this was were are is it its they them their then than from into what "
                   "when where which who would could should have has had not but you your our there here been "
                   "will just also about".split())
# A greeting or channel intro in the opening loses viewers before the topic starts (the first 30 seconds decide
# whether they stay). The prompts already forbid it; this catches it when the AI writes one anyway.
# A greeting word followed straight away by a comma or "!" (optionally with doston/guys): "Hey bhagwan" and
# "Hi-tech fraud" are not greetings.
GREETING_START = re.compile(
    r"^\W*((namaste|namaskar|hello|hi|hey)( (doston|dosto|friends|guys|everyone|sabko|ji))?\s*[,!.]|"
    r"welcome (back )?(to|doston|dosto)\b)", re.I)
INTRO = re.compile(
    r"\b(swagat|welcome back|(mere|hamare|humare|apne) channel|aaj (ki|ke|is) video|"
    r"is video (mein|me) (hum|aap|tum)|aaj hum (baat|dekhenge|jaanenge|samjhenge)|subscribe)\b", re.I)
EN_INTRO = re.compile(
    r"\b(welcome (back )?to|(my|our|this) channel|in (this|today'?s) video(?! ?game)|today we('re| are| will) (going to )?(talk|look|find|learn|see|explore|discuss)\w*|subscribe)\b",
    re.I)
OPENING_ZONE = 2      # scenes checked for a greeting or channel intro
YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)S?\b")
WORD = re.compile(r"[a-z0-9]+")
VERDICT_ZONE = 4      # verdict only in the last 4 scenes: verdict, one tip, the comment question
COMMENT_ZONE = 3      # a comment ask only in the last 3 scenes (and the 2 cold-open curiosity questions don't count)
MIN_REPEAT_WORDS = 6  # content words a scene needs before it is compared
REPEAT_SHARE = 0.7    # share of a scene's content words already said in two neighbouring earlier scenes
STOPWORDS = set("ka ki ke ko se mein me par hai hain tha the thi aur ya jo ye yeh wo woh is us ek ne bhi nahi to "
                "toh hi sirf liye kiya kiye gaya gayi hota hoti hote the and for with".split())


def _rules():
    """(teases, admits_repeat, headline, comment_ask, stopwords) for the video's language, read at call time."""
    if config.lang() == "en":
        return EN_TEASES, EN_ADMITS_REPEAT, EN_HEADLINE, EN_COMMENT_ASK, EN_STOPWORDS
    return TEASES, ADMITS_REPEAT, HEADLINE, COMMENT_ASK, STOPWORDS


def _tokens(text: str) -> list[str]:
    return WORD.findall(text.lower())


def _content_words(text: str) -> set[str]:
    stop = _rules()[4]
    return {w for w in re.findall(r"[a-z0-9/]+", text.lower()) if len(w) > 2 and w not in stop}


def _verdict_label(text: str) -> str:
    return re.sub(r"[^A-Z ]", "", text.upper()).strip()


def says_verdict(scene: dict, verdict: str) -> bool:
    """The scene announces a verdict: says the word 'verdict' or shows the verdict as a statement on screen."""
    sub = str(scene.get("subtitle", ""))
    overlay = str(scene.get("on_screen_text", ""))
    if re.search(r"\bverdict\b", sub, re.I):
        return True
    return bool(verdict) and "?" not in overlay and _verdict_label(overlay) == verdict.upper()


def lint_script(script: dict) -> list[dict]:
    scenes = script.get("scenes") or []
    n = len(scenes)
    verdict = str(script.get("verdict", "")).strip().upper()
    problems: list[dict] = []
    teases, admits_repeat, headline, comment_ask, _ = _rules()

    def add(i, issue):
        problems.append({"scene": i, "issue": "[lint] " + issue})

    for i, sc in enumerate(scenes):
        sub = str(sc.get("subtitle", ""))
        if DEVANAGARI.search(sub) or DEVANAGARI.search(str(sc.get("on_screen_text", ""))):
            add(i, "Subtitle or on-screen text has Hindi (Devanagari) letters mixed in; write it fully in Roman "
                   "letters.")
        m = teases.search(sub)
        if m:
            add(i, f"Teaser/filler line ('{m.group(0)}'). Replace it with a real fact or remove the promise.")
        m = headline.search(sub)
        if m:
            add(i, f"Reads out a headline/article title ('{m.group(0)}') instead of stating the fact itself.")
        intro = EN_INTRO if config.lang() == "en" else INTRO
        m = GREETING_START.search(sub) or intro.search(sub) if i < OPENING_ZONE else None
        if m:
            add(i, f"Greeting or channel intro in the opening ('{m.group(0).strip()}'). Start straight with the "
                   "claim and what the viewer risks; no greeting, channel name or 'in this video'.")
        if comment_ask.search(sub) and i < n - COMMENT_ZONE:
            add(i, "Asks for comments in the middle of the video; only the last scene may ask for comments.")

    first = next((i for i, sc in enumerate(scenes) if says_verdict(sc, verdict)), None)
    if config.lang() == "en":  # whole word: "possible" inside "impossible" is not the verdict POSSIBLE
        def spoken(sub: str) -> bool:
            return bool(verdict) and re.search(rf"\b{re.escape(verdict)}\b", sub, re.I) is not None
    else:
        def spoken(sub: str) -> bool:
            return bool(verdict) and verdict.lower() in sub.lower()
    said_at_end = any(says_verdict(sc, verdict) or spoken(str(sc.get("subtitle", ""))) for sc in scenes[-VERDICT_ZONE:])
    if n and not said_at_end:
        add(max(0, n - 2), f"The finale never clearly says the verdict ({verdict}); say it once, in one of the last "
                           f"{VERDICT_ZONE} scenes.")
    if first is not None and first < n - VERDICT_ZONE:
        add(first, f"Verdict is revealed at scene {first} of {n}; it must come only in the last "
                   f"{VERDICT_ZONE} scenes, with no new facts after it (just one practical tip and the comment "
                   "question). Move or remove it, and move any later new facts before it.")
    if verdict:
        spoken = [i for i, sc in enumerate(scenes) if re.search(r"\bverdict\b", str(sc.get("subtitle", "")), re.I)]
        if len(spoken) > 1:
            add(spoken[1], "The verdict is announced more than once; say it once, in the finale.")

    if config.FORMAT == "whatif":
        from .script import scene_world

        bare = [scene_world(script, i) in ("imagined", "finale") and i < n - VERDICT_ZONE
                and not FRAMED.search(str(sc.get("subtitle", ""))) for i, sc in enumerate(scenes)]
        for i in range(1, n):
            if bare[i] and bare[i - 1]:  # one bare scene after a framed one still sounds imagined, two do not
                add(i, "Imagined event told as if it really happened (two scenes in a row without framing). Say how "
                       "this changed timeline differs from real history, with shayad, ho sakta tha or is timeline mein.")

    for i, sc in enumerate(scenes):
        m = admits_repeat.search(str(sc.get("subtitle", "")))
        if m:
            add(i, f"Says it is repeating or padding ('{m.group(0)}'). Replace it with a new fact or remove it.")
    # The same on-screen label twice means the same point twice (11 Dec: NO HUMAN TRIAL, MARKETING TRICK).
    labels: dict[str, int] = {}
    for i, sc in enumerate(scenes):
        label = _verdict_label(str(sc.get("on_screen_text", "")))
        if not label or len(label) < 4 or i >= n - COMMENT_ZONE + 1 and label != verdict:
            continue
        if label == verdict and verdict in labels and i - labels[verdict] <= 1:
            add(i, f"Shows the verdict {verdict} on screen again right after scene {labels[verdict]}; say and show "
                   "the verdict once.")
            continue
        if label in labels and i - labels[label] > 1:
            add(i, f"Repeats the point of scene {labels[label]} (same on-screen text '{label}'). Replace it with a "
                   "new fact or remove it.")
        labels.setdefault(label, i)

    words = [_content_words(str(sc.get("subtitle", ""))) for sc in scenes]
    for i, mine in enumerate(words):
        if len(mine) < MIN_REPEAT_WORDS:
            continue
        for j in range(i - 1):  # scenes j and j+1 together, both before scene i
            before = words[j] | words[j + 1]
            if len(mine & before) / len(mine) >= REPEAT_SHARE:
                add(i, f"Repeats what scenes {j}-{j + 1} already said. Replace it with a new fact or remove it.")
                break
    return problems


def _near_miss(word: str, words: set[str]) -> bool:
    """Same length, almost the same letters: a typo like NETAIJ for netaji (plurals/English forms don't count)."""
    if word in words or len(word) < 4 or not word.isalpha():
        return False
    return any(difflib.SequenceMatcher(None, word, w).ratio() >= 0.8 for w in words if len(w) == len(word))


def fix_overlays(script: dict) -> list[int]:
    """Blank on-screen text that is misspelt (NETAIJ) or shows a year the scene doesn't say (1960S vs 'sattar').
    Returns the scenes changed. Blank on-screen text is fine: the scene just shows its picture and subtitle."""
    changed = []
    for i, sc in enumerate(script.get("scenes") or []):
        overlay = str(sc.get("on_screen_text") or "")
        if not overlay:
            continue
        sub = str(sc.get("subtitle", ""))
        sub_words = set(_tokens(sub))
        bad = bool(DEVANAGARI.search(overlay))
        for y in YEAR.findall(overlay.upper()):
            if y not in sub:
                bad = True
        if any(_near_miss(w, sub_words) for w in _tokens(overlay)):
            bad = True
        if bad:
            sc["on_screen_text"] = ""
            changed.append(i)
    return changed
