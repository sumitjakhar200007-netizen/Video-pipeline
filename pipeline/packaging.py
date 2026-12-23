"""Pick the strongest Short hook and the strongest title + thumbnail pair, with free fixed rules (no AI calls).

The outline already asks the model for one short_hook, one title and one thumbnail_text. It now also returns a few
alternatives in the same reply (short_hook_options, title_options, thumbnail_options), so choosing costs no extra AI
request. This module scores every candidate and keeps the best. It runs before the fact check, so whatever it picks
is still checked like before. It never blocks a video: on any error, or when every alternative is worse, the
outline's own first choice stays, exactly as before this step existed.

Ideas adapted from youtube-agent-skill by Jake Schincariol (hookscore.py, hooks.json, title.py), rewritten for a
faceless Hinglish/English channel whose views come mostly from Shorts:

    MIT License. Copyright (c) 2026 Jake Schincariol.
    Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
    documentation files (the "Software"), to deal in the Software without restriction, including without limitation
    the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and
    to permit persons to whom the Software is furnished to do so, subject to the following conditions:
    The above copyright notice and this permission notice shall be included in all copies or substantial portions
    of the Software.
    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO
    THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF
    CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
    IN THE SOFTWARE.

A score is a reason to prefer one candidate over another written for the same video, not a view prediction.
"""
from __future__ import annotations

import difflib
import logging
import re

from . import config

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- hook formulas (shown to the writer)
# A subset of the toolkit's 21 formulas that fit a faceless fact-check channel. Left out: "I tried it", "the
# receipt", "the reveal" and "someone else's result" (the channel never claims to have tested anything or to show
# a screen recording, and must not invent a person's numbers). Examples are shapes with <placeholders>, never facts.
HOOK_FORMULAS = [
    {"id": "statistic", "shape": "a surprising number from the research notes, said flat, then what it means",
     "hi": "<number from the notes>. Itna hi asar hai <claim> ka.",
     "en": "<number from the notes> hours without sleep and your brain starts to <effect>."},
    {"id": "contrarian", "shape": "the advice everyone repeats, then the turn against it",
     "hi": "<claim>? Achha. Phir <contradicting fact> kaise?",
     "en": "Everyone says you'd <expected result>. You wouldn't."},
    {"id": "mistake", "shape": "the mistake the viewer is probably making right now",
     "hi": "Tum bhi <common habit> karte ho? <what the notes say it really does>.",
     "en": "You think <common belief>. That's exactly what kills you first."},
    {"id": "warning", "shape": "a real cost the viewer is about to pay",
     "hi": "<thing> pe paisa laga rahe ho? <real cost or risk>.",
     "en": "Don't <tempting action> until you hear what happens on day <number>."},
    {"id": "question", "shape": "the exact question the viewer would type into YouTube search",
     "hi": "Kya sach mein <claim>? <fact that makes it doubtful>.",
     "en": "What if you <scenario>? Your body has a problem with that."},
    {"id": "impossible", "shape": "a true fact that sounds impossible, said plainly",
     "hi": "<everyday thing> se <surprising true effect>, aur research yahi kehti hai.",
     "en": "You could <surprising true thing> without <what everyone assumes you need>."},
    {"id": "nobody", "shape": "the detail almost nobody knows",
     "hi": "<topic> bechne wale <specific fact> kabhi nahi batate.",
     "en": "Almost nobody knows what <topic> does to your <body part or life>."},
    {"id": "origin", "shape": "where the claim or the moment really came from",
     "hi": "<claim>? Yeh line <surprising source> se uthi hai.",
     "en": "This whole idea started with <surprising real source>."},
    {"id": "time_jump", "shape": "two moments in time, one jump between them",
     "hi": "Pehle din sab theek. <number> din baad <consequence>.",
     "en": "Day 1, you feel fine. Day <number>, <consequence>."},
]


def formulas_prompt() -> str:
    """The HOOK FORMULAS block for the outline prompt."""
    key = "en" if config.lang() == "en" else "hi"
    rows = "\n".join(f'- {f["id"]}: {f["shape"]}. Shape only: "{f[key]}"' for f in HOOK_FORMULAS)
    return ("\nHOOK FORMULAS (for short_hook_options; the <...> parts are placeholders to fill with this topic's "
            "real facts, never text to copy, any number must come from the RESEARCH NOTES, and no hook may state the "
            "opposite of your verdict as true):\n" + rows + "\n"
            "Every short_hook, title and thumbnail option is scored with fixed rules (names the topic, specific, "
            "leaves a question open, 6 to 12 words for a hook, no greeting, no vague hype words, thumbnail words the "
            "title does not already use) and the best one is used, so make every option a real contender.\n")


# ---------------------------------------------------------------- shared word lists
STOP = set(("the a an of for to in on and or is are was were be with your you my i this that it its how what why "
            "when who which if do does did can will would could should not no yes at by from as but so than then "
            "into about after before over ka ki ke ko se mein me main par pe hai hain tha the thi aur ya jo ye yeh "
            "wo woh is us ek ne bhi nahi na to toh hi sirf liye kya kyun kaise agar hota hoti hote karta karti karte "
            "kar karo raha rahi rahe tum tumhe tumhara tumhari aap aapka aapke hum humne sach never again ever "
            "still koi batata batati batate baat baatein cheez wala wali wale hota sakta sakti sakte jaata jaati jata "
            "jati gaya gayi ho ji log sab bahut kuch aisa waisa iska uska yahi wahi kehte bolte pata only nobody know knows "
            "knew would really even get gets got thing things someone something anyone everyone").split())
# Answer words a viewer would read as a verdict, besides the format's own.
ANSWER_WORDS = ("MYTH", "SACH", "JHOOTH", "JHOOT", "JHOOTA", "JHOOTHA", "JHOOTI", "FAKE", "REAL", "TRUE", "FALSE", "FACT", "FACTS",
                "SCAM", "LEGIT", "NAHI")
# Series words that every title of a format shares ("Real or Fake?", "Kya Hota Agar"): they say nothing about the
# subject, so they never count as naming the topic.
SERIES = set("real fake myth jhooth kaam truth explained happen happens".split())
FILLER = set(("basically actually literally just really very guys hey welcome today video subscribe channel dosto "
              "doston namaste hello aaj").split())
VAGUE = set(("amazing incredible insane crazy huge massive ultimate best powerful secret revolutionary unbelievable "
             "mindblowing shocking epic perfect everything kamaal zabardast khatarnak gazab jabardast hairan "
             "chaunka chaunkane hosh").split())
VAGUE_PHRASES = re.compile(r"\b(you won'?t believe|mind[- ]?blowing|game[- ]?changer|truth revealed|ye cheez|"
                           r"yeh cheez|is cheez|kuch aisa|hosh ud|dimaag hil|koi nahi batata|ek baat sun lo)\b", re.I)
GREETING = re.compile(r"\b(namaste|namaskar|hello|hi dosto|dosto|doston|welcome|aaj hum|aaj ki video|is video "
                      r"(mein|me)|in this video|today we|subscribe\w*|(this|our|my|mere|hamare|humare) channel)\b",
                      re.I)
TEASE = re.compile(r"\b(stay tuned|end tak|aakhir tak|ant tak|till the end|until the end|comment)\w*", re.I)
YOU = re.compile(r"\b(you|your|you're|yourself|tum|tumhe|tumhara|tumhari|tumhare|aap|aapka|aapki|aapke|aapko)\b",
                 re.I)
STAKE = re.compile(r"\b(lose|lost|waste|wasting|cost|risk|broke|fail|die|dying|dead|never|stop|danger|paisa|paise|"
                   r"rupay|rupaye|rupees|nuksaan|nuksan|khatra|bimaar|bimari|sehat|health|jaan|dhokha|scam|fraud|"
                   r"barbaad|galti|mistake|kabhi nahi|bachat|loan|karza)\b|₹", re.I)
# Words that leave a question open. Counted once each, so a line can't score by repeating "kya".
CURIOSITY = re.compile(r"\b(why|how|what|which|until|before|but|nobody|almost|except|reason|actually|kyun|kaise|kya|"
                       r"kaun|kahan|lekin|magar|asli|asal|koi nahi|ulta|wait|turns out|secretly|sirf|only)\b", re.I)
CLOSES = re.compile(r"\b(because|so that|which means|kyunki|isliye|matlab yeh ki)\b", re.I)
DEVANAGARI = re.compile(r"[ऀ-ॿ]")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# A single digit is allowed without a source ("Day 1", "2 options") unless it carries a size: "5 lakh", "3x", "₹9".
MAGNITUDE = re.compile(r"(?:[₹$]|\brs\b\.?)\s*\d|\d\s*-?\s*(?:%|x\b|lakh|crore|hazaa?r|thousand|million|billion|"
                       r"guna|rupa\w*|rupe\w*|pratishat|percent|feesdi|kg\b|km\b)", re.I)
# Words that ask a question: a sentence that starts with one and ends with "?" names verdict words without stating
# them ("Kya yeh mumkin tha?").
QUESTION_START = set(("kya is are does do did can could would will was were should how why what which who when kaise "
                      "kyun kyon kaun kab kahan").split())
# Words that make a sentence ending in "?" a question even when they are not first ("...mumkin tha kya?").
QUESTION_ANYWHERE = re.compile(r"\b(kya|kaise|kyun|kyon|how|why)\b", re.I)
# "Kya aapko pata hai ki ... MYTH hai?" and "Did you know ... is impossible?" ask nothing: they state.
RHETORICAL = re.compile(r"^\s*(kya\s+(aap|tum)\w*\s+(bhi\s+)?(pata|maloom|malum)|did you know|do you know|you know)\b",
                        re.I)
# Someone else's belief, set up to be turned ("Sab kehte hain yeh myth hai", "Everyone says it's impossible"): the
# contrarian and mistake formulas start this way, and such a sentence states nothing.
ATTRIBUTED = re.compile(r"^\s*(sab|sabhi|log|loag|zyada(tar)? log|everyone|everybody|people|most people|they|you|tum|"
                        r"aap)\b[^.!?]{0,40}?\b(kehte|kehta|kahte|bolte|bolta|samajhte|samajhta|maante|maanta|sochte|"
                        r"sochta|says?|said|think|thinks|believe|believes|assume|swear)\b", re.I)
# The everyday "sach" ("sach mein", "Bunty ka sach", "sach kya hai") versus "sach" stated as the answer ("Yeh sach
# hai", "Bilkul sach!").
SACH_FULL = re.compile(r"\b(?:bilkul|pura|poora|puraa|ekdum|100\s*%|sau feesdi|totally|completely)\s+(?:sach|true)\b"
                       r"|\btrue\s+(?:hai|h|nikla|nikli)\b|\b(?:is|it's|its)\s+true\b", re.I)
# A verdict word with a negation next to it ("myth nahi hai", "not impossible") says the opposite or nothing clear.
NEGATION_AFTER = r"\s+(?:nahi|nahin|nhi|na)\b"
NEGATION_BEFORE = r"\b(?:not|isn'?t|wasn'?t|aren'?t|never)\s+(?:so\s+|that\s+|even\s+|really\s+)?"
SACH_WORD = re.compile(r"(?<!aadha )(?<!adha )(?<!aadhaa )\bsach\b(?!\s+(?:mein|me|mei|kya|batata|batati|jaano|"
                       r"jaaniye|pata))", re.I)
SACH_AFTER = re.compile(r"^\s*(?:hai|h|hi hai|nikla|nikli|nikle|niklaa|[!.]|$)", re.I)
SACH_BEFORE_OWNER = re.compile(r"\b(?:ka|ki|ke|iska|uska|iski|uski|asli)\s*$", re.I)


QUOTES = "\"\u201c\u201d\u201e"  # straight and curly double quotes


def _quote_pairs(t: str) -> tuple[dict[int, int], set[int]]:
    """Pairs of quote marks in t ({opener: closer}) and the quote marks with no partner. A curly quote's side is
    fixed; a straight one opens after a space (or at the start) and closes otherwise, so 6.5" stays a closer."""
    pairs: dict[int, int] = {}
    stack: list[int] = []
    lone: set[int] = set()
    for i, ch in enumerate(t):
        if ch not in QUOTES:
            continue
        opens = ch in "\u201c\u201e" or (ch == '"' and (i == 0 or t[i - 1] in " ([{"))
        if opens:
            stack.append(i)
        elif stack:
            pairs[stack.pop()] = i
        else:
            lone.add(i)
    return pairs, lone | set(stack)


def tidy(text) -> str:
    """One line, without stray quote marks at the ends (16 Dec: an outline title came back ending in a lone \u201d,
    so it no longer ended with "?") and without a pair of quotes around the whole text. Quoted phrases inside stay:
    'Kya "Bhoot Bangla" Sach Hai?' is unchanged. Running it twice gives the same text."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    while t:
        pairs, lone = _quote_pairs(t)
        last = len(t) - 1
        if 0 in lone or (t[0] in QUOTES and pairs.get(0) == last):
            t = t[1:-1] if pairs.get(0) == last else t[1:]
        elif last in lone:
            t = t[:-1]
        else:
            break
        t = t.strip()
    return t


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", str(text or "").lower())


def content_words(text: str) -> set[str]:
    return {w for w in _words(text) if len(w) > 2 and w not in STOP and w not in FILLER and w not in SERIES}


def _stem(word: str) -> str:
    """Light English stem so slept/sleep/sleeping and purifiers/purifier meet: strip a plural or verb ending."""
    for end in ("ing", "ers", "ed", "es", "s"):
        if len(word) - len(end) >= 4 and word.endswith(end):
            return word[: -len(end)]
    return word


def _same_word(a: str, b: str) -> bool:
    if a == b or (len(a) >= 5 and len(b) >= 5 and a[:5] == b[:5]):
        return True
    sa, sb = _stem(a), _stem(b)
    # slept/sleeping, drank/drink: the stems differ by a letter
    if len(sa) < 4 or len(sb) < 4:
        return False
    # Same first two letters too, so light/night or brain/train never pass as the same word.
    return sa == sb or (sa[:2] == sb[:2] and difflib.SequenceMatcher(None, sa, sb).ratio() >= 0.8)


def numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in NUMBER.findall(str(text or ""))}


# Words that say MYTH in other words, only when stated.
FAKE_WORDS = ("FAKE", "SCAM", "JHOOTH", "JHOOTA", "JHOOTHA", "JHOOTI", "JHOOT", "FALSE")


def _sentences(text) -> list[str]:
    return re.findall(r"[^.!?]+[.!?]*", str(text or "")[:400])


def _is_question(sent: str) -> bool:
    """A real question names verdict words without stating them ("Kya yeh mumkin tha?", "...mumkin tha kya?"). A
    rhetorical one ("Kya aapko pata hai ki ... MYTH hai?") states them. A sentence that reports someone else's
    belief ("Sab kehte hain yeh myth hai") states nothing either."""
    if ATTRIBUTED.search(sent):
        return True
    if not sent.rstrip().endswith("?") or RHETORICAL.search(sent):
        return False
    return (_words(sent) or [""])[0] in QUESTION_START or bool(QUESTION_ANYWHERE.search(sent))


class Context:
    """What the rules need to know about this video."""

    def __init__(self, topic: str, verdict: str, verdicts: tuple, notes: list[dict] | None = None,
                 host: str = "", title_hint: str = ""):
        self.topic = topic or ""
        self.verdict = (verdict or "").strip().upper()
        self.verdicts = tuple(v.upper() for v in verdicts)
        self.host = (host or "").strip()
        notes_text = " ".join(f"{n.get('title', '')} {n.get('snippet', '')}" for n in notes or [])
        # Numbers the video may state: the research notes and the topic itself. Anything else would only fail the
        # fact check (or worse, slip through), so a candidate that brings one is not picked.
        self.allowed_numbers = numbers(notes_text) | numbers(self.topic)
        self.subject = content_words(self.topic) | content_words(title_hint)

    def unsupported_numbers(self, text: str) -> list[str]:
        """Numbers the notes and topic don't have. Single digits are allowed: they are mostly story steps
        ("Day 1", "2 options"), and the fact check still reads every line."""
        sized = {n.replace(",", "") for m in MAGNITUDE.finditer(str(text or "")) for n in NUMBER.findall(m.group(0))}
        return sorted(n for n in numbers(text)
                      if n not in self.allowed_numbers and (not re.fullmatch(r"\d", n) or n in sized))

    def names_subject(self, text: str) -> bool:
        """Says a word of the topic. Words of 5+ letters match on their first 5 (purifier/purifiers, sleep/sleeping)."""
        return any(_same_word(w, s) for w in content_words(text) for s in self.subject)

    def names_host(self, text: str) -> bool:
        """The host's name, also as "Bunty's" or "Bunty ka"."""
        return bool(self.host) and bool(re.search(rf"\b{re.escape(self.host)}\b", str(text or ""), re.I))

    def _statements(self, text: str) -> str:
        """The text without real questions: a sentence that starts with a question word and ends with "?" ("Kya
        yeh mumkin tha?") names verdict words without answering. Either/or pairs ("Myth ya sach?", "Real or
        Fake?") are blanked too; everything else is kept, so "ek ya do din, pura MYTH" still states MYTH."""
        return self._blank_pairs(" ".join(s for s in _sentences(text) if not _is_question(s)))

    def _blank_pairs(self, text: str) -> str:
        """Either/or pairs ("Myth ya sach", "Myth Hai Ya Sach", "Real or Fake") removed."""
        alt = self._verdict_alternation()
        return re.sub(rf"\b(?:{alt})(?:\s+(?:hai|h|he))?\s+(?:ya|or)\s+(?:{alt})\b", " ", text, flags=re.I)

    def _verdict_alternation(self) -> str:
        words = sorted(set(self.verdicts) | set(ANSWER_WORDS), key=len, reverse=True)
        return "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in words)

    def negated_verdict(self, text: str) -> str:
        """A verdict word with a negation next to it, which reads as the opposite answer or no clear one."""
        stated = self._statements(text)
        alt = "|".join(re.escape(w).replace(r"\ ", r"\s+")
                       for w in sorted(set(self.verdicts) | {"MYTH", "SACH", "FAKE", "SCAM", "TRUE", "FALSE"},
                                       key=len, reverse=True))
        m = re.search(rf"\b(?:{alt})\b{NEGATION_AFTER}|{NEGATION_BEFORE}(?:{alt})\b", stated, re.I)
        return m.group(0) if m else ""

    def _no_questions(self, text: str) -> str:
        """Upper-case words of the sentences that don't end in "?", for answer words that are only answers when
        stated (FAKE, SCAM, JHOOTH: "Yeh App Scam Hai?" asks)."""
        kept = " ".join(s for s in _sentences(text) if not s.rstrip().endswith("?"))
        return f" {re.sub(r'[^A-Z ]', ' ', self._blank_pairs(kept).upper())} "

    def _answer_words(self, text: str) -> str:
        """Upper-case words of the statements in the text, padded with spaces."""
        return f" {re.sub(r'[^A-Z ]', ' ', self._statements(text).upper())} "

    def states_sach(self, text: str) -> bool:
        """"sach" stated as the answer ("Yeh sach hai", "Bilkul sach!"), not the everyday "sach mein" or "ka sach".
        A question ("Kya yeh sach hai?") is not an answer."""
        stated = self._statements(text)
        if SACH_FULL.search(stated):
            return True
        for sent in re.findall(r"[^.!?]+[.!?]*", stated):
            if sent.rstrip().endswith("?"):
                continue
            for m in SACH_WORD.finditer(sent):
                if SACH_BEFORE_OWNER.search(sent[: m.start()]):
                    continue
                if SACH_AFTER.match(sent[m.end():]):
                    return True
        return False

    def wrong_verdict(self, text: str) -> str:
        """A verdict word other than this video's own, stated as an answer. SHAYAD is skipped (everyday "maybe");
        SACH counts only when stated as the answer."""
        upper = self._answer_words(text)
        # FAKE, SCAM and JHOOTH are only answers when stated; "Yeh App Scam Hai?" asks.
        for v in sorted(self.verdicts, key=len, reverse=True):
            if v not in ("SACH", "SHAYAD", self.verdict) and f" {v} " in upper:
                return v
        if "MYTH" in self.verdicts and self.verdict != "MYTH":
            plain = self._no_questions(text)
            for v in FAKE_WORDS:
                if f" {v} " in plain:
                    return v
        if "SACH" in self.verdicts and self.verdict != "SACH" and self.states_sach(text):
            return "SACH"
        return ""

    def own_verdict(self, text: str) -> str:
        """This video's own verdict stated as an answer. Titles and thumbnails must not answer the question before
        the click (the Short's hook may: it plays after the click)."""
        if not self.verdict or self.verdict == "SHAYAD":
            return ""
        if self.verdict == "SACH":
            return "SACH" if self.states_sach(text) else ""
        if f" {self.verdict} " in self._answer_words(text):
            return self.verdict
        if self.verdict == "MYTH" and any(f" {v} " in self._no_questions(text) for v in FAKE_WORDS):
            return self.verdict
        return ""


# ---------------------------------------------------------------- hooks
MIN_HOOK_WORDS, MAX_HOOK_WORDS = 3, 16  # same limits write_script used before this step
CORE = ("SPECIFICITY", "ON_TOPIC", "CURIOSITY", "BREVITY")


def _clamp(x: float) -> int:
    return int(max(0, min(100, round(x))))


def score_hook(line: str, ctx: Context) -> dict:
    """{"hook", "score", "properties", "rejected"}. A rejected hook is never picked. The score follows the toolkit:
    60% the mean of the properties, 40% the weakest of the core ones, because a hook with one dead property leaks
    viewers there and an average would hide it. Address and stakes only count in the mean: a myth hook that states
    the verdict and the fact is strong without saying "tum"."""
    text = re.sub(r"\s+", " ", str(line or "")).strip().strip('"').strip()
    out = {"hook": text, "score": 0, "properties": {}, "rejected": ""}
    words = _words(text)
    n = len(text.split())
    if n < MIN_HOOK_WORDS or n > MAX_HOOK_WORDS:
        out["rejected"] = f"{n} words (needs {MIN_HOOK_WORDS} to {MAX_HOOK_WORDS})"
        return out
    if DEVANAGARI.search(text):
        out["rejected"] = "Hindi letters in a Roman-script line"
        return out
    for rule, why in ((GREETING, "greeting or channel intro"), (TEASE, "teaser or comment ask")):
        m = rule.search(text)
        if m:
            out["rejected"] = f"{why} ('{m.group(0)}')"
            return out
    bad = ctx.unsupported_numbers(text)
    if bad:
        out["rejected"] = f"number not in the research notes ({', '.join(bad)})"
        return out
    wrong = ctx.wrong_verdict(text)
    if wrong:
        out["rejected"] = f"says {wrong}, but this video's verdict is {ctx.verdict}"
        return out
    neg = ctx.negated_verdict(text)
    if neg:
        out["rejected"] = f"negated verdict ('{neg.strip()}') reads as the opposite answer"
        return out
    repeated = sorted({w for w in words if len(w) > 2 and words.count(w) >= 3})
    if repeated:
        out["rejected"] = f"says {', '.join(repeated)} three times"
        return out

    vague = sum(1 for w in words if w in VAGUE) + len(VAGUE_PHRASES.findall(text))
    filler = sum(1 for w in words if w in FILLER)
    host = 1 if ctx.names_host(text) else 0  # new viewers don't know the host's name
    # The Short holds its answer back to the last beats, so a hook that says the verdict gives away the reason to stay.
    # It stays allowed and still beats a teaser with no fact, but loses to a line that gives a fact and holds the
    # answer. The English series keeps its own scoring.
    english = "IMPOSSIBLE" in ctx.verdicts
    verdict_said = 1 if (ctx.own_verdict(text) or (ctx.verdict == "SHAYAD" and " SHAYAD " in ctx._answer_words(text))
                         ) else 0
    nums = len(numbers(text))
    verdict_words = {w.lower() for v in ctx.verdicts for w in v.split()}
    # Named things beyond the topic: not a form of a topic word ("sleeping" for "slept") and not a verdict word.
    beyond = {w for w in content_words(text) - verdict_words if not any(_same_word(w, s) for s in ctx.subject)}
    questions = text.count("?")
    props = {
        # Named things beyond the topic ("khidki", "band kamra") and numbers are what make a line concrete; a line
        # with neither is a tease that fits any video.
        "SPECIFICITY": _clamp(30 + 22 * min(nums, 2) + min(30, 10 * len(beyond))
                              + (12 * verdict_said if english else 0) - 16 * (vague + host) - 5 * filler),
        "ON_TOPIC": 100 if ctx.names_subject(text) else 25,
        # Two open words are enough; piling up "kya? kyun? kaise?" is a tease, not more curiosity.
        "CURIOSITY": _clamp(24 + 22 * min(2, len({m.lower() for m in CURIOSITY.findall(text)}))
                            + (18 if text.endswith("?") or (questions and not english) else 0) + (40 if english else 12) * verdict_said
                            - 15 * max(0, questions - 1)  # stacked questions tease instead of telling
                            - (18 if CLOSES.search(text) else 0)),
        # Viewers swipe within about two seconds: 6 to 12 words is what can be said in that time.
        "BREVITY": 100 if 6 <= n <= 12 else _clamp(100 - (6 - n) * 12) if n < 6 else _clamp(100 - (n - 12) * 15),
        "ADDRESS": _clamp(26 + 20 * len(YOU.findall(text)) + (30 if YOU.search(" ".join(text.split()[:6])) else 0)),
        "STAKES": _clamp(22 + 26 * len(STAKE.findall(text)) + (14 if nums else 0)),
    }
    out["properties"] = props
    out["score"] = round(0.6 * sum(props.values()) / len(props) + 0.4 * min(props[k] for k in CORE))
    return out


def hook_candidates(outline: dict) -> list[str]:
    """The outline's short_hook first, then its alternatives (objects {"formula", "line"} or plain strings)."""
    raw = [outline.get("short_hook")]
    opts = outline.get("short_hook_options")
    for o in opts if isinstance(opts, list) else []:
        raw.append(o.get("line") if isinstance(o, dict) else o)
    out: list[str] = []
    for r in raw:
        if not isinstance(r, str):
            continue  # a list or number where a line should be: skip it rather than speak "['...']"
        text = re.sub(r"\s+", " ", str(r or "")).strip().strip('"').strip()
        if text and text.lower() not in {x.lower() for x in out}:
            out.append(text)
    return out[:6]


def pick_hook(candidates: list[str], ctx: Context) -> tuple[str, list[dict]]:
    """Best-scoring hook that no rule rejects. "" if all are rejected (the caller then keeps the old behaviour).
    Ties go to the earlier candidate, so the outline's own choice wins a tie."""
    scored = [score_hook(c, ctx) for c in candidates]
    ok = [s for s in scored if not s["rejected"]]
    best = max(ok, key=lambda s: s["score"]) if ok else None  # max keeps the first of equal scores
    return (best["hook"] if best else ""), scored


# ---------------------------------------------------------------- title + thumbnail
DESKTOP, MOBILE, HARD = 60, 40, 100   # YouTube cuts titles near 60 characters in desktop search, 40 in a phone feed
LONG = 70                             # the writer is asked to stay under this
SERIES_WEIGHT = 2.0
THUMB_WORDS, THUMB_CHARS = 4, 24      # the Short's opening overlay drops anything longer (script.clean_overlay)


def check_title(title: str, ctx: Context) -> dict:
    """{"text", "rejected", "issues": [(name, weight, why)], "good": [...]}."""
    t = tidy(title)
    out = {"text": t, "rejected": "", "issues": [], "good": []}
    if not t:
        out["rejected"] = "empty"
        return out
    if len(t) > HARD:
        out["rejected"] = f"{len(t)} characters (YouTube's limit is {HARD})"
        return out
    if DEVANAGARI.search(t):
        out["rejected"] = "Hindi letters (titles are written in Roman Hinglish)"
        return out
    if ctx.names_host(t) or "|" in t:
        out["rejected"] = "host name or channel tag (new viewers don't know them)"
        return out
    bad = ctx.unsupported_numbers(t)
    if bad:
        out["rejected"] = f"number not in the research notes ({', '.join(bad)})"
        return out
    if ctx.wrong_verdict(t) or ctx.own_verdict(t) or ctx.negated_verdict(t):
        out["rejected"] = "gives the answer away in the title"
        return out
    issues, good = out["issues"], out["good"]
    if len(t) > LONG:
        issues.append(("length", 1.0, f"{len(t)} characters, cut off on most screens"))
    elif len(t) > DESKTOP:
        issues.append(("length", 0.5, f"{len(t)} characters, desktop search cuts near {DESKTOP}"))
    else:
        good.append(f"{len(t)} characters")
    head = t[:MOBILE]
    if ctx.subject and not ctx.names_subject(head):
        issues.append(("mobile", 1.0, f'a phone feed shows about "{head.rsplit(" ", 1)[0]}..." without the subject'))
    caps = [w for w in t.split() if len(w) > 2 and w.isupper() and not w.isdigit()]
    if len(caps) > 2:
        issues.append(("shouting", 1.0, f"{len(caps)} all-caps words"))
    vague = sorted({w for w in _words(t) if w in VAGUE} | {m.lower() for m in VAGUE_PHRASES.findall(t)})
    if vague:
        issues.append(("vague", 1.0, f"vague word(s): {', '.join(vague)}"))
    counts: dict[str, int] = {}
    for w in _words(t):
        if len(w) > 3 and w not in STOP:
            counts[w] = counts.get(w, 0) + 1
    twice = sorted(w for w, c in counts.items() if c > 1)
    if twice:
        issues.append(("repeat", 1.0, f"says {', '.join(twice)} twice"))
    if numbers(t):
        good.append("carries a concrete number")
    if t.endswith("?"):
        good.append("open question")
    # Weighted 2: the series opening is what makes these videos a series, so a title without it only wins when the
    # series title has two problems of its own (16 Dec: a 77-character "Kya Hota Agar" title lost to one without).
    if config.FORMAT == "whatif_en" and not series_title(t):
        issues.append(("series", SERIES_WEIGHT, 'does not start "What If You" and end with "?"'))
    if config.FORMAT == "whatif" and not series_title(t):
        issues.append(("series", SERIES_WEIGHT, 'does not start "Kya Hota Agar" or "What If"'))
    return out


def series_title(t: str) -> bool:
    """Starts the way the current series' titles must start (always True outside the What If series)."""
    if config.FORMAT == "whatif_en":
        return t.lower().startswith("what if you") and t.endswith("?")
    if config.FORMAT == "whatif":
        return bool(re.match(r"(kya hota agar|what if)\b", t, re.I))
    return True


def check_thumbnail(thumb: str, title: str, ctx: Context) -> dict:
    th = tidy(thumb)
    out = {"text": th, "rejected": "", "issues": [], "good": []}
    if not th:
        out["rejected"] = "empty"
        return out
    if len(th) > 60:
        out["rejected"] = f"{len(th)} characters (a thumbnail holds a few words)"
        return out
    if DEVANAGARI.search(th):
        out["rejected"] = "Hindi letters (the thumbnail font garbles them)"
        return out
    bad = ctx.unsupported_numbers(th)
    if bad:
        out["rejected"] = f"number not in the research notes ({', '.join(bad)})"
        return out
    if ctx.wrong_verdict(th) or ctx.own_verdict(th) or ctx.negated_verdict(th):
        out["rejected"] = "states a verdict (the viewer should click to find out)"
        return out
    issues, good = out["issues"], out["good"]
    n = len(th.split())
    if n > THUMB_WORDS or len(th) > THUMB_CHARS:
        issues.append(("thumb-length", 1.0, f"{n} words / {len(th)} characters: too long to read at feed size, "
                                            "and the Short's opening overlay drops it"))
    shared = sorted((set(_words(th)) - STOP) & (set(_words(title)) - STOP))
    if shared:
        issues.append(("duplicate", 1.0, f"repeats the title on {', '.join(shared)}; the thumbnail should say "
                                         "what the title does not"))
    else:
        good.append("different words from the title")
    if {w for w in _words(th) if w in VAGUE} or VAGUE_PHRASES.search(th):
        issues.append(("vague", 1.0, "vague hype word"))
    if not content_words(th) and not numbers(th):
        issues.append(("generic", 1.0, "only series words (fits any video); name this topic's twist or number"))
    return out


def package_score(t: dict, th: dict) -> int:
    """100, minus 14 per issue (7 for a half issue), plus 4 per good sign, as in the toolkit. Not capped at 100, so
    two clean pairs are still told apart by their good signs."""
    issues = t["issues"] + th["issues"]
    good = t["good"] + th["good"]
    return max(0, round(100 - 14 * sum(w for _, w, _ in issues) + 4 * len(good)))


def _unique(values: list) -> list[str]:
    out: list[str] = []
    for v in values:
        text = tidy(v)
        if text and text.lower() not in {x.lower() for x in out}:
            out.append(text)
    return out


def pick_package(titles: list[str], thumbs: list[str], ctx: Context) -> tuple[str, str, list[dict]]:
    """Best title + thumbnail pair. ("", "", report) when no pair passes the hard rules."""
    report: list[dict] = []
    best = None
    for ti, title in enumerate(titles):
        t = check_title(title, ctx)
        for hi, thumb in enumerate(thumbs):
            th = check_thumbnail(thumb, t["text"], ctx)
            row = {"title": t["text"], "thumbnail": th["text"],
                   "rejected": t["rejected"] or th["rejected"],
                   "issues": [f"{k}: {why}" for k, _, why in t["issues"] + th["issues"]]}
            row["score"] = 0 if row["rejected"] else package_score(t, th)
            report.append(row)
            if not row["rejected"] and (best is None or row["score"] > best["score"]):
                best = row  # strict ">" keeps the earlier pair (the outline's own) on a tie
    if best is None:
        return "", "", report
    return best["title"], best["thumbnail"], report


# ---------------------------------------------------------------- entry point used by write_script
def _options(outline: dict, key: str, limit: int = 3) -> list:
    value = outline.get(key)
    return [v for v in value if isinstance(v, str)][:limit] if isinstance(value, list) else []


def first_question(title: str, topic: str) -> str:
    """What If series only: the first question of a long two-sentence title, as one more title option ("Kya Hota Agar
    Plassey Mein British Haar Jaate? Bharat Ka Naqsha Badal Jaata?", 76 characters and cut off in search, ->
    "Kya Hota Agar Plassey Mein British Haar Jaate?"). There the first question is the whole premise. "" when the
    title is short enough already, or the first part is not a full series question that names the topic. Not for
    myth videos: their first question is often the generic part ("Air Purifier Real or Fake?"), and the title rules
    would prefer it just for being short."""
    t = tidy(title)
    if config.FORMAT not in ("whatif", "whatif_en") or len(t) <= DESKTOP:
        return ""
    m = re.match(r"(.+?\?)\s+\S", t)
    if not m:
        return ""
    head = m.group(1).strip()
    if len(head) < 20 or len(head.split()) < 4 or not series_title(head):
        return ""
    topic_words = content_words(topic)
    if topic_words and not any(_same_word(w, s) for w in content_words(head) for s in topic_words):
        return ""
    return head


def improve(outline: dict, topic: str, notes: list[dict] | None, verdicts: tuple, host: str = "") -> dict:
    """Set outline["title"], ["thumbnail_text"] and ["short_hook"] to the best candidates, before the parts are
    written (so they follow the picked title) and before the fact check (so the picks are checked like the outline's
    own). Never raises, and changes nothing unless all three picks were made without an error: on any error the
    outline keeps its first choices. Returns a small report (stored in the script) so a run's log shows what was
    picked and why."""
    report: dict = {}
    try:
        title0 = tidy(outline.get("title"))
        thumb0 = tidy(outline.get("thumbnail_text"))
        hook0 = outline.get("short_hook")
        title, thumb, hook = title0 or outline.get("title"), thumb0 or outline.get("thumbnail_text"), hook0
        ctx = Context(topic, str(outline.get("verdict", "")), verdicts, notes, host, title_hint=title0)
        titles = _unique([title0] + _options(outline, "title_options"))
        titles = _unique(titles + [first_question(t, topic) for t in titles])  # after the writer's own: a tie keeps them
        thumbs = _unique([thumb0] + _options(outline, "thumbnail_options"))
        if title0 and thumb0 and (len(titles) > 1 or len(thumbs) > 1):
            t, th, rows = pick_package(titles, thumbs, ctx)
            if t and th:
                title, thumb = t, th
            else:
                log.warning("Packaging: no title/thumbnail option passed the rules; keeping the outline's own")
            report["package"] = sorted(rows, key=lambda r: -r["score"])[:5]
        hooks = hook_candidates(outline)
        if len(hooks) > 1:
            best, scored = pick_hook(hooks, ctx)
            if best:
                hook = best
            else:
                log.warning("Packaging: every Short hook option broke a rule; keeping the outline's own")
            report["hooks"] = sorted(({"hook": s["hook"], "score": s["score"], "rejected": s["rejected"]}
                                      for s in scored), key=lambda r: -r["score"])
        # All picks made: apply them together.
        if (title, thumb) != (outline.get("title"), outline.get("thumbnail_text")):
            log.info("Packaging: picked title %r + thumbnail %r over %r + %r", title, thumb,
                     outline.get("title"), outline.get("thumbnail_text"))
        if hook != hook0:
            log.info("Packaging: picked Short hook %r over %r", hook, hook0)
        outline["title"], outline["thumbnail_text"] = title, thumb
        if report.get("package"):  # versions.py checks the fact check kept these before it offers the other options
            report["picked"] = {"title": tidy(title), "thumbnail": tidy(thumb)}
        if hook != hook0:
            outline["short_hook"] = hook
    except Exception as exc:  # noqa: BLE001 - packaging is a bonus; it must never cost a video
        log.warning("Packaging check skipped (%s); keeping the outline's title, thumbnail and hook", exc)
        report["error"] = str(exc)[:300]
    return report
