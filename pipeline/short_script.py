"""Write the YouTube Short its own script (about 40 seconds) from the finished, fact-checked video.

Until Dec 2026 the Short was the hook line plus scenes cut out of the long video. Those scenes were written to sit in
the middle of a 6 minute story, so seconds 3 to 20 of the Short were a fragment, and the stats showed it: in the 1983
Short more than half the viewers were gone by second 10, and YouTube rated that opening far below similar Shorts
while its ending held up better than most.

Now the Short gets its own beats, on a timeline adapted from a "hook script builder" prompt (cut from 60 to 40
seconds):

    beat 1  (0-3 s)    the picked short_hook, word for word (it is already fact-checked)
    beat 2  (by ~8 s)  the most specific number or detail from the video, which raises the stakes
    beat 3  (~8-15 s)  the exact question the video answers, said as the thing they will know in a few seconds
    beat 4  (~15-25 s) a second open question or a contradiction that makes stopping feel uncomfortable
    last    (~25-40 s) the answer: the verdict and the one reason, said once

Nothing new is claimed: the writer may only use facts the checked video already says. Free rules then check every
beat (every number must already be in the video, the verdict only at the end and only the video's verdict, no teaser
lines, no Devanagari in subtitles, length), and one AI read-through checks that no beat says more than the video.
Any failure returns None and the Short is cut from the long video as before, so this step never costs a video.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import unicodedata

from . import config, style
from .aiutil import AIError, extract_json
from .llm import generate

log = logging.getLogger(__name__)

MIN_BEATS, MAX_BEATS = 3, 5          # written beats after the hook line, so the Short has 4 to 6 in all
WRITE_TRIES = 4                      # 21 and 22 Dec: 3 tries failed on 3 different small rules each time
RESPELT_SHARE = 0.4                  # share of Hindi words a beat respelt from Roman letters must reach
MAX_BEAT_WORDS = 30                  # one beat is one or two short spoken sentences
MIN_BEAT_WORDS = 3                   # shorter clips can come out under the voice's 0.5 s floor
VIDEO_TEXT_LIMIT = 7000              # characters of the video shown to the writer (keeps requests within free limits)
PAD_PER_BEAT = 0.2                   # the small pause after each clip (video.TAIL_PAD)

_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
DEVANAGARI = re.compile(r"[ऀ-ॿ]")


_UNITS = {"hazaar": 1_000, "hazar": 1_000, "हज़ार": 1_000, "हजार": 1_000, "lakh": 100_000, "लाख": 100_000,
          "crore": 10_000_000, "करोड़": 10_000_000}
_SIZED = re.compile(r"(\d+(?:,\d+)*(?:\.\d+)?)\s*(" + "|".join(_UNITS) + r")(?![\w\u0900-\u097F])", re.I)


def _numbers(text: str) -> set[str]:
    """Numbers as digit strings, commas inside numbers dropped (1,000 == 1000) and Indian units written out, so
    "1.5 lakh" is the video's 150,000 (22 Dec: a correct Short was rejected for that)."""
    text = unicodedata.normalize("NFC", str(text or "").translate(_DEV_DIGITS))
    text = _SIZED.sub(lambda m: f"{float(m.group(1).replace(',', '')) * _UNITS[m.group(2).lower()]:.0f}", text)
    return {n.replace(",", "") for n in re.findall(r"\d+(?:[.,]\d+)*", text)}


_NUMBER_WORDS = {
    1: "ek एक", 2: "do दो", 3: "teen tiin तीन", 4: "char chaar चार", 5: "paanch panch पांच पाँच", 6: "chhe chhah छह छः छे",
    7: "saat सात", 8: "aath आठ", 9: "nau नौ", 10: "das दस", 11: "gyarah ग्यारह", 12: "barah बारह", 15: "pandrah पंद्रह",
    18: "atharah अठारह", 20: "bees बीस", 25: "pachees पच्चीस", 30: "tees तीस", 40: "chalis चालीस", 50: "pachas पचास",
    60: "saath साठ", 70: "sattar सत्तर", 80: "assi अस्सी", 90: "nabbe नब्बे", 100: "sau सौ"}
_WORD_VALUE = {unicodedata.normalize("NFC", w): n for n, ws in _NUMBER_WORDS.items() for w in ws.split()}


def _numbers_said(text: str) -> set[str]:
    """_numbers() plus numbers written as words ("तीन हफ़्ते"), only to compare a line with its own spelling."""
    text = unicodedata.normalize("NFC", str(text or ""))
    return _numbers(text) | _numbers(re.sub(r"[A-Za-z\u0900-\u0963\u0970-\u097F]+",
                                            lambda m: str(_WORD_VALUE.get(m.group(0).lower(), m.group(0))), text))


def same_numbers(a: str, b: str) -> bool:
    """Both lines say the same numbers, whether as digits or as words ("3 hafte" and "तीन हफ़्ते")."""
    return _numbers(a) <= _numbers_said(b) and _numbers(b) <= _numbers_said(a)


def _free_scene(wanted: int, taken: set[int], total: int) -> int:
    """The unused scene nearest to the wanted one (later first), or the wanted one when all are used."""
    return next((s for d in range(total) for s in (wanted + d, wanted - d) if 0 <= s < total and s not in taken), wanted)


def word_budget(max_seconds: float, beats: int) -> int:
    """Spoken words that fit in max_seconds with the pause after each beat."""
    from .script import words_per_minute

    return int((max_seconds - beats * PAD_PER_BEAT) * words_per_minute() / 60)


def _verdict_words() -> tuple[str, ...]:
    from .script import verdicts

    return verdicts()


def hook_picture(script: dict) -> int:
    """The hook line shows the thumbnail's picture (main.py makes the thumbnail from scene 1), so the click and
    the first frame match."""
    return min(1, len(script["scenes"]) - 1)


def _video_text(script: dict) -> str:
    """The checked video as numbered lines (the scene number is how a beat names the picture it reuses). A long
    video loses scenes from the middle, never the end: the closing scenes hold the verdict and its reason."""
    lines = [f"{i}: {str(sc.get('subtitle', '')).strip()[:240]}" for i, sc in enumerate(script["scenes"])]
    if sum(len(x) + 1 for x in lines) <= VIDEO_TEXT_LIMIT:
        return "\n".join(lines)
    tail, used = [], 0
    while lines and used + len(lines[-1]) + 1 <= VIDEO_TEXT_LIMIT * 0.45:
        used += len(lines[-1]) + 1
        tail.insert(0, lines.pop())
    head = []
    for line in lines:
        if used + len(line) + 1 > VIDEO_TEXT_LIMIT:
            break
        head.append(line)
        used += len(line) + 1
    return "\n".join(head + ["(middle of the video left out for length)"] + tail)


def _all_checked_text(script: dict) -> str:
    parts = [str(script.get(k, "")) for k in ("title", "thumbnail_text", "short_hook", "verdict")]
    for sc in script["scenes"]:
        parts += [str(sc.get("subtitle", "")), str(sc.get("narration_tts", "")), str(sc.get("on_screen_text", ""))]
    return "\n".join(parts)


def _beat_fields() -> str:
    if config.lang() == "en":
        return ('{"subtitle": "1 or 2 short spoken sentences in plain English, numbers as digits", '
                '"on_screen_text": "0 to 3 words in CAPS from this beat (a number, a reaction), or empty", '
                '"scene": <number of the video scene whose picture fits this beat>}')
    return ('{"narration_tts": "the same sentences for the Hindi voice: every Hindi word in Devanagari, English words '
            'in Latin letters, numbers as digits", '
            '"subtitle": "1 or 2 short spoken sentences in Roman Hinglish (Latin letters only), numbers as digits", '
            '"on_screen_text": "0 to 3 words in CAPS from this beat (a number, a reaction), or empty", '
            '"scene": <number of the video scene whose picture fits this beat>}')


def _hook_field() -> str:
    """The hook line is stored in Roman letters only, and the Hindi voice reads Roman Hindi with English sounds. So
    the Short's writer also spells it for the voice, in the same reply (no extra request)."""
    if config.lang() == "en":
        return ""
    return ('"hook_tts": "the HOOK line above, word for word, for the Hindi voice: every Hindi word in Devanagari, '
            'English words in Latin letters, numbers as digits", ')


def hook_voice(value, hook: str) -> str:
    """The hook spelt for the Hindi voice, or the Roman hook when the spelling is missing or is not the same line
    (other numbers, no Devanagari, an English word dropped, words added or lost)."""
    text = re.sub(r"\s+", " ", value).strip() if isinstance(value, str) else ""
    if config.lang() == "en" or not DEVANAGARI.search(text) or _numbers(text) != _numbers(hook):
        return hook
    if abs(len(text.split()) - len(hook.split())) > 2:
        return hook
    said = {w.lower() for w in re.findall(r"[A-Za-z]+", hook)}
    if any(w.lower() not in said for w in re.findall(r"[A-Za-z]+", text)):
        return hook
    return text


def _prompt(script: dict, budget: int, feedback: str = "") -> str:
    verdict = str(script["verdict"]).strip().upper()
    lang_rule = ("Plain everyday English." if config.lang() == "en"
                 else "Everyday Roman Hinglish, talking to one viewer (tum), with the attitude of a friend who has "
                      "had enough of this claim: blunt, a little sarcastic about the claim, never about the viewer. "
                      "At least one beat reacts to its fact instead of only stating it.")
    return (
        "Write the script of a 40 second YouTube Short for this finished, fact-checked video. Viewers decide in the "
        "first seconds whether to swipe away, so every line must make leaving feel like a loss.\n\n"
        f"The Short opens with this exact line, already written (do not repeat it):\nHOOK: {script['short_hook']}\n\n"
        f"Write the {MIN_BEATS} to {MAX_BEATS} beats that follow it, in this order:\n"
        "1. Raise the stakes at once with the single most specific number, date or detail from the video, said plainly "
        "(this is what keeps people past second 5).\n"
        "2. Say exactly what they will know in a few seconds: the precise question the video answers. Specific, "
        "never a vague promise, never 'watch till the end' or 'stay tuned'.\n"
        "3. A second hook: a contradiction or an open question from the video that makes stopping uncomfortable.\n"
        f"4. The answer, in the last beat (or the last two): say the verdict {verdict} once, with the one reason "
        "from the video. Nothing after the answer except at most one short question for the comments.\n"
        f"Rules: {lang_rule} Only facts the VIDEO below already says, with the same meaning and the same certainty: no "
        "new facts, no new numbers, nothing made stronger or more certain than the video says it. Every number must "
        "appear in the video. The verdict word only in the last two beats. No greeting, no channel name, no 'part', "
        f"no 'next video'. Sentences of 3 to 10 words, never over 14; a 1 to 4 word punch line is welcome. "
        f"At most {MAX_BEAT_WORDS} words per beat and about {budget} words for all beats together. "
        "Each beat uses the picture of a different video scene that fits what it says (give its number).\n\n"
        f"VIDEO TITLE: {script['title']}\nVERDICT: {verdict}\nVIDEO (scene number: what is said):\n"
        + _video_text(script)
        + "\n\nReturn JSON only: {" + _hook_field() + "\"beats\": [" + _beat_fields() + ", ...]}"
        + (f"\n\nYour previous Short was rejected: {feedback}. Fix that." if feedback else "")
    )


def check_beats(beats, script: dict, budget: int) -> list[dict]:
    """Free rules. Returns the cleaned beats or raises ValueError with the reason (fed back to the writer)."""
    from .lint import _rules
    from .script import clean_overlay, fill_tts
    from .voice import normalize_subtitle, romanized_to_devanagari

    if not isinstance(beats, list) or not (MIN_BEATS <= len(beats) <= MAX_BEATS):
        raise ValueError(f"need {MIN_BEATS} to {MAX_BEATS} beats")
    n_scenes = len(script["scenes"])
    verdict = str(script["verdict"]).strip().upper()
    known = _numbers(_all_checked_text(script))
    teases, admits_repeat, headline, comment_ask, _ = _rules()
    hook = str(script.get("short_hook", ""))
    hook_pic = hook_picture(script)
    out, pictures, total_words = [], {hook_pic}, 0
    for i, raw in enumerate(beats):
        if not isinstance(raw, dict):
            raise ValueError(f"beat {i + 1} is not an object")
        beat = {k: str(raw.get(k) or "").strip() for k in ("subtitle", "narration_tts", "on_screen_text")}
        fill_tts(beat)
        if config.lang() != "en" and not DEVANAGARI.search(beat["narration_tts"]):
            # The free models often answer in Roman letters only. The voice step would swap the common Hindi words
            # anyway, so do it here instead of losing the whole Short over it.
            # Only when enough of the line turns into Devanagari to sound right.
            spelt = romanized_to_devanagari(beat["narration_tts"])
            words = re.findall(r"[A-Za-z\u0900-\u097F]+", spelt)
            if sum(bool(DEVANAGARI.search(w)) for w in words) >= RESPELT_SHARE * len(words):
                beat["narration_tts"] = spelt
        beat["subtitle"] = normalize_subtitle(beat["subtitle"]) or beat["subtitle"]
        sub, tts = beat["subtitle"], beat["narration_tts"]
        if not sub or not tts:
            raise ValueError(f"beat {i + 1} is missing subtitle or narration_tts")
        if DEVANAGARI.search(sub):
            raise ValueError(f"beat {i + 1} subtitle has Devanagari letters; write it in Roman letters")
        if config.lang() != "en" and not DEVANAGARI.search(tts):
            raise ValueError(f"beat {i + 1} narration_tts must have its Hindi words in Devanagari")
        words = len(sub.split())
        if words < MIN_BEAT_WORDS:
            raise ValueError(f"beat {i + 1} has {words} words; at least {MIN_BEAT_WORDS}")
        if words > MAX_BEAT_WORDS:
            raise ValueError(f"beat {i + 1} has {words} words; at most {MAX_BEAT_WORDS}")
        total_words += words
        new = (_numbers(sub) | _numbers(tts)) - known
        if new:
            raise ValueError(f"beat {i + 1} has numbers the video never says: {sorted(new)}")
        if not same_numbers(sub, tts):
            raise ValueError(f"beat {i + 1} subtitle and narration_tts have different numbers: "
                             f"{sorted(_numbers(sub))} and {sorted(_numbers(tts))}")
        for rule, what in ((teases, "a teaser line"), (admits_repeat, "a repeat line"), (headline, "a headline")):
            m = rule.search(sub)
            if m:
                raise ValueError(f"beat {i + 1} has {what} ('{m.group(0)}'); say a real fact instead")
        if comment_ask.search(sub) and i < len(beats) - 1:
            raise ValueError(f"beat {i + 1} asks for comments; only the last beat may")
        if difflib.SequenceMatcher(None, sub.lower(), hook.lower()).ratio() > 0.75:
            raise ValueError(f"beat {i + 1} repeats the hook line")
        scene = raw.get("scene")
        if isinstance(scene, str) and scene.strip().isdigit():
            scene = int(scene.strip())
        if isinstance(scene, bool) or not isinstance(scene, int) or not 0 <= scene < n_scenes:
            raise ValueError(f"beat {i + 1} needs 'scene', a video scene number from 0 to {n_scenes - 1}")
        # A picture shown twice is not worth losing the Short over: take the nearest scene not used yet.
        scene = _free_scene(scene, pictures, n_scenes)
        pictures.add(scene)
        overlay = clean_overlay(beat["on_screen_text"])
        if _numbers(overlay) - _numbers(sub):
            overlay = ""  # on-screen numbers must be the ones this beat says
        beat["on_screen_text"] = overlay
        beat["scene"] = scene
        out.append(beat)
    if total_words > budget * 1.15:
        raise ValueError(f"{total_words} words is too long for 40 seconds; about {budget} at most")
    if total_words < budget * 0.4:
        raise ValueError(f"{total_words} words is too thin; about {budget}")
    _check_verdict(out, verdict)
    return out


def _says(text: str, word: str) -> bool:
    return re.search(rf"(?<![a-z]){re.escape(word.lower())}(?![a-z])", text.lower()) is not None


def _own(text: str, verdict: str) -> str:
    """text without the longer verdicts that contain this one ('aadha sach' is not SACH)."""
    for v in _verdict_words():
        if v != verdict and verdict in v:
            text = re.sub(rf"(?<![a-z]){re.escape(v.lower())}(?![a-z])", " ", text.lower())
    return text


def _statements(text: str) -> list[str]:
    """The sentences of text that are not questions."""
    return [s for s in re.findall(r"[^.!?।]+[.!?।]*", text) if s.strip() and not s.strip().endswith("?")]


def _check_verdict(beats: list[dict], verdict: str) -> None:
    """The video's verdict is said in the last two beats and nowhere before (asking it as a question is fine);
    no other verdict shows on screen, and AADHA SACH is never said when it is not the verdict. Verdict words that
    are also everyday words (sach, shayad, possible) are left to the AI read-through."""
    others = [v for v in _verdict_words() if v != verdict and v not in verdict]
    end = beats[-2:]
    if not any(_says(_own(b["subtitle"], verdict), verdict) or b["on_screen_text"].strip("!. ") == verdict
               for b in end):
        raise ValueError(f"the last beat (or the one before it) must say the verdict {verdict}")
    for i, b in enumerate(beats[:-2]):
        early = [s for s in _statements(b["subtitle"]) if _says(_own(s, verdict), verdict)]
        if (early or re.search(r"\bverdict\b", b["subtitle"], re.I)
                or b["on_screen_text"].strip("!. ") == verdict):
            raise ValueError(f"beat {i + 1} gives the verdict away early; only the last two beats may say it "
                             "(asking it as a question is fine)")
    for i, b in enumerate(beats):
        if any(b["on_screen_text"].strip("!.? ") == v for v in others):
            raise ValueError(f"beat {i + 1} shows another verdict on screen; the verdict is {verdict}")
        if "AADHA SACH" in others and _says(b["subtitle"], "aadha sach"):
            raise ValueError(f"beat {i + 1} says AADHA SACH; the verdict is {verdict}")


def _faithful(script: dict, beats: list[dict]) -> list[str]:
    """One AI read-through: does any beat say more than (or other than) the checked video? Problems as text."""
    from .factcheck import checker_system

    prompt = (
        "Compare a YouTube Short with the fact-checked video it was cut from. The Short may shorten and reorder, but "
        "it must not add a fact, change a number or a name, make a claim stronger or more certain than the video, "
        "or give a different verdict. Imagined events must still sound imagined. The verdict may only be given in "
        "the last two lines of the Short. Where a line has a VOICE part, the voice must say the same thing as the "
        "line's text.\n\n"
        f"VIDEO VERDICT: {script['verdict']}\nVIDEO:\n{_video_text(script)}\n\nSHORT:\n"
        + "\n".join(f"{i + 1}: {b['subtitle']}"
                    + (f" | VOICE: {b['narration_tts']}" if b["narration_tts"] != b["subtitle"] else "")
                    for i, b in enumerate(beats))
        + '\n\nReturn JSON only: {"ok": true or false, "problems": ["short line number: what is wrong", ...]}'
    )
    last = ""
    for _ in range(3):
        try:
            data = extract_json(generate(prompt, system=checker_system(), json_mode=True, temperature=0.1,
                                         max_tokens=800).text)
            if isinstance(data, dict) and isinstance(data.get("ok"), bool):
                problems = data.get("problems") if isinstance(data.get("problems"), list) else []
                problems = [str(p)[:200] for p in problems if str(p).strip()]
                if data["ok"] and not problems:
                    return []
                return problems or ["the checker said no without saying why"]
            last = "no ok field"
        except (AIError, ValueError) as exc:
            last = str(exc)[:200]
    raise AIError(f"Short read-through failed: {last}")


def write_short_script(script: dict, max_seconds: float) -> list[dict] | None:
    """The Short's beats, hook line first: [{"subtitle", "narration_tts", "on_screen_text", "scene"}], or None when
    anything fails (the caller then cuts the Short from the long video as before). Never raises."""
    from .script import clean_overlay

    hook = str(script.get("short_hook") or "").strip()
    if not hook or not script.get("scenes"):
        return None
    budget = word_budget(max_seconds, MAX_BEATS + 1) - len(hook.split())
    if budget < 25:
        return None
    review = ""  # what the read-through found; kept in every retry of the second write
    try:
        for attempt in range(2):  # a second write only when the read-through found a problem
            beats, feedback, flat, reasons = None, review, None, []
            for turn in range(WRITE_TRIES):
                try:
                    data = extract_json(generate(_prompt(script, budget, feedback), system=_writer_system(),
                                                 json_mode=True, temperature=0.8, max_tokens=1500).text)
                    beats = check_beats(data.get("beats") if isinstance(data, dict) else None, script, budget)
                    voice = hook_voice(data.get("hook_tts"), hook)
                    dull = [f"beat {i + 1}: {n}" for i, b in enumerate(beats) for n in style.notes(b)]
                    if not dull or turn or attempt:
                        break
                    # Correct but flat: one more try, and these beats are kept in case it comes back worse.
                    flat, beats = (beats, voice), None
                    reasons.append("; ".join(dull)[:400])
                    feedback = "; ".join(x for x in (review, *reasons) if x)
                    log.info("Short script is correct but flat, one more try: %s", reasons[-1])
                except (AIError, ValueError) as exc:
                    log.warning("Short script rejected: %s", str(exc)[:300])
                    # Every reason so far, not just the last: the writer fixed one rule and broke the previous one.
                    if (reason := str(exc)[:200]) not in reasons:
                        reasons.append(reason)
                    feedback = "; ".join(x for x in (review, *reasons) if x)
            if beats is None and flat:
                beats, voice = flat
            if beats is None:
                return None
            problems = _faithful(script, beats)
            if not problems:
                first = {"subtitle": hook, "narration_tts": voice, "on_screen_text":
                         clean_overlay(script.get("thumbnail_text", "")), "scene": hook_picture(script)}
                log.info("Short has its own script: %d beats", len(beats) + 1)
                return [first] + beats
            review = "it says more than the video: " + "; ".join(problems)[:600]
            log.warning("Short script read-through found problems (attempt %d): %s", attempt + 1, review)
    except Exception as exc:  # noqa: BLE001 - the Short falls back to the cut version, the video goes on
        log.warning("Short script not written (%s); the Short is cut from the video instead", str(exc)[:300])
    return None


def _writer_system() -> str:
    from .script import writer_system

    return writer_system()


def save(beats: list[dict], path) -> None:
    path.write_text(json.dumps(beats, ensure_ascii=False, indent=2), encoding="utf-8")
