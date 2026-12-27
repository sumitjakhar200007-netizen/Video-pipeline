"""Make the narration sound right before it reaches the Hindi TTS voice.

Three layers, cheapest last so something always runs:
1. polish_script: one LLM pass over the finished, fact-checked script that fixes grammar and flow, drops
   repeated lines, and rewrites narration_tts with Hindi words in Devanagari. Every scene is checked
   (no new numbers, sane length) and any scene that fails keeps its old text.
2. dedupe_scenes: drops scenes that repeat an earlier scene almost word for word.
3. normalize_tts: deterministic clean-up right before speaking (symbols, repeated words and sentences,
   common Roman-Hindi words to Devanagari, sentence-final punctuation).
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import unicodedata

log = logging.getLogger(__name__)

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_SENT_SPLIT = re.compile(r"(?<=[.!?।])\s+")

# Roman Hindi that the hi-IN voice reads with English phonetics ("hai" -> "high"). Only words that are not
# also common English words, so English inside the Hinglish is never touched.
ROMAN_HINDI = {
    "hai": "है", "hain": "हैं", "tha": "था", "thi": "थी", "the": None, "kya": "क्या", "kyu": "क्यों",
    "kyun": "क्यों", "kyon": "क्यों", "kaise": "कैसे", "kaisa": "कैसा", "kaun": "कौन", "kab": "कब",
    "kahan": "कहाँ", "kitna": "कितना", "kitne": "कितने", "ki": "की", "ka": "का", "ke": "के", "ko": "को",
    "se": "से", "mein": "में", "mai": "मैं", "aur": "और", "ya": "या", "nahi": "नहीं", "nahin": "नहीं",
    "bhi": "भी", "toh": "तो", "ye": "ये", "yeh": "यह", "woh": "वो", "wo": "वो", "jo": "जो", "ek": "एक",
    "do": None, "sach": "सच", "jhooth": "झूठ", "jhoot": "झूठ", "sirf": "सिर्फ", "bahut": "बहुत",
    "lekin": "लेकिन", "par": None, "magar": "मगर", "kyunki": "क्योंकि", "isliye": "इसलिए", "agar": "अगर",
    "matlab": "मतलब", "yaani": "यानी", "abhi": "अभी", "aaj": "आज", "kal": "कल", "din": "दिन",
    "raat": "रात", "saal": "साल", "log": None, "logon": "लोगों", "aap": "आप", "aapka": "आपका",
    "aapki": "आपकी", "aapke": "आपके", "tum": "तुम", "tumhara": "तुम्हारा", "tumhari": "तुम्हारी",
    "hum": "हम", "humne": "हमने", "hamara": "हमारा", "unka": "उनका", "uska": "उसका", "iska": "इसका",
    "isme": "इसमें", "ismein": "इसमें", "usme": "उसमें", "wala": "वाला", "wali": "वाली", "wale": "वाले",
    "karna": "करना", "karta": "करता", "karti": "करती", "karte": "करते", "kiya": "किया", "kar": "कर",
    "karo": "करो", "hota": "होता", "hoti": "होती", "hote": "होते", "hua": "हुआ", "hui": "हुई",
    "ho": None, "gaya": "गया", "gayi": "गई", "raha": "रहा", "rahi": "रही", "rahe": "रहे", "sakta": "सकता",
    "sakti": "सकती", "sakte": "सकते", "chahiye": "चाहिए", "dekho": "देखो", "socho": "सोचो",
    "suno": "सुनो", "pata": "पता", "baat": "बात", "kuch": "कुछ", "sab": "सब", "sabse": "सबसे",
    "zyada": "ज़्यादा", "jyada": "ज़्यादा", "kam": "कम", "accha": "अच्छा", "achha": "अच्छा",
    "bura": "बुरा", "asli": "असली", "nakli": "नकली", "sahi": "सही", "galat": "गलत", "paisa": "पैसा",
    "paise": "पैसे", "ghar": "घर", "hawa": "हवा", "paani": "पानी", "khana": "खाना", "sehat": "सेहत",
    "dost": "दोस्त", "waqt": "वक्त", "samay": "समय", "pehle": "पहले", "baad": "बाद", "phir": "फिर",
    "wahi": "वही", "yahi": "यही", "yahan": "यहाँ", "wahan": "वहाँ", "andar": "अंदर",
    "bahar": "बाहर", "upar": "ऊपर", "neeche": "नीचे", "saath": "साथ", "liye": "लिए", "tak": "तक",
    "tab": None, "kabhi": "कभी", "hamesha": "हमेशा", "bilkul": "बिल्कुल", "shayad": "शायद",
    "zaroor": "ज़रूर", "asal": "असल", "kehte": "कहते", "kehti": "कहती", "bola": "बोला", "bataya": "बताया",
    "kaam": "काम", "koi": "कोई", "kisi": "किसी", "apna": "अपना", "apni": "अपनी", "apne": "अपने",
    "bas": "बस", "naya": "नया", "nayi": "नई", "bada": "बड़ा", "badi": "बड़ी", "chhota": "छोटा", "jaise": "जैसे",
    "aise": "ऐसे", "waise": "वैसे", "kitni": "कितनी", "kaafi": "काफ़ी", "thoda": "थोड़ा", "thodi": "थोड़ी",
    "ne": "ने", "pe": "पे", "na": "ना", "gaye": "गए", "karne": "करने", "jaata": "जाता", "jaati": "जाती",
    "jaate": "जाते", "deta": "देता", "deti": "देती", "dete": "देते", "leta": "लेता", "leti": "लेती", "lete": "लेते",
    "banta": "बनता", "banti": "बनती", "bante": "बनते", "unhone": "उन्होंने", "usne": "उसने", "isne": "इसने",
    "hoga": "होगा", "hogi": "होगी", "honge": "होंगे", "diya": "दिया", "liya": "लिया", "mila": "मिला",
    "nikla": "निकला", "nikli": "निकली", "aata": "आता", "aati": "आती", "aate": "आते", "chalta": "चलता",
    "kehta": "कहता", "bolta": "बोलता", "bolti": "बोलती", "bolte": "बोलते", "tumhe": "तुम्हें", "tumne": "तुमने",
    "mujhe": "मुझे", "iske": "इसके", "uske": "उसके", "unke": "उनके", "tumhare": "तुम्हारे", "hamare": "हमारे",
    "ulta": "उल्टा", "seedha": "सीधा", "jawab": "जवाब", "sawaal": "सवाल", "mahine": "महीने", "hafte": "हफ़्ते",
    "dikhta": "दिखता", "lagta": "लगता", "lagti": "लगती", "milta": "मिलता", "milti": "मिलती",
}
ROMAN_HINDI = {k: v for k, v in ROMAN_HINDI.items() if v}

# Formal / shuddh Hindi that makes the voice sound like a news reader -> what people actually say.
# Applied to narration (Devanagari) and subtitles (Roman) so both stay the same. Whole words only.
FORMAL_DEV = {
    "विशेषज्ञ": "expert", "विशेषज्ञों": "experts", "प्राकृतिक": "natural", "दाह संस्कार": "cremation", "अंत्येष्टि": "cremation", "निर्णायक": "deciding", "केंद्रीकृत": "centralised",
    "निर्वासन": "exile", "प्रक्रिया": "process", "संभावना": "chance", "नेतृत्व": "leadership",
    "उत्सुकता": "curiosity", "आंतरिक": "internal", "शून्य": "zero", "वर्चस्व": "control",
    "अनुसंधान": "research", "शोध": "research", "शोधकर्ता": "researchers", "शोधकर्ताओं": "researchers",
    "अध्ययन": "study", "परिणाम": "result", "परिणामों": "results", "प्रभाव": "असर", "उपचार": "इलाज",
    "चिकित्सक": "doctor", "चिकित्सकों": "doctors", "वैज्ञानिकों": "scientists",
    "प्रमाण": "proof", "तथ्य": "fact", "तथ्यों": "facts", "आवश्यक": "ज़रूरी", "महत्वपूर्ण": "important",
    "समस्या": "problem", "समाधान": "solution", "निष्कर्ष": "conclusion", "अतः": "इसलिए", "किंतु": "लेकिन",
    "परंतु": "लेकिन", "तथा": "और", "एवं": "और", "अत्यधिक": "बहुत ज़्यादा", "प्रतिशत": "percent",
    "रोगी": "patient", "रोगियों": "patients", "स्वास्थ्य": "health", "त्वचा": "skin", "उत्पाद": "product",
    "उत्पादों": "products", "विज्ञापन": "ad", "सत्यापित": "verify", "वास्तव में": "actually",
    "वास्तविक": "असली", "संदेश": "message", "समाचार": "news", "प्रयोगशाला": "lab", "पत्रिका": "magazine", "दशक": "decade", "दशकों": "decades", "सैन्य": "military", "संविधान": "constitution",
    "लोकतंत्र": "democracy", "उग्रवाद": "insurgency", "कार्रवाई": "action",
}
FORMAL_ROMAN = {
    "visheshagya": "expert", "visheshagyon": "experts", "prakritik": "natural",
    "dah sanskar": "cremation", "antyeshti": "cremation", "nirnayak": "deciding", "kendrikrit": "centralised",
    "nirvasan": "exile", "prakriya": "process", "sambhavna": "chance", "netritva": "leadership",
    "utsukta": "curiosity", "aantarik": "internal", "shunya": "zero", "varchasva": "control",
    "anusandhan": "research", "shodh": "research", "shodhkarta": "researchers", "adhyayan": "study",
    "parinaam": "result", "parinam": "result", "prabhav": "asar", "upchaar": "ilaaj", "upchar": "ilaaj",
    "chikitsak": "doctor", "vaigyanikon": "scientists", "pramaan": "proof",
    "tathya": "fact", "aavashyak": "zaroori", "avashyak": "zaroori",
    "mahatvapurn": "important", "mahatvapoorn": "important", "samasya": "problem", "samadhan": "solution",
    "nishkarsh": "conclusion", "atah": "isliye", "kintu": "lekin", "parantu": "lekin", "atyadhik": "bahut zyada",
    "pratishat": "percent", "swasthya": "health", "tvacha": "skin", "utpaad": "product", "vigyapan": "ad",
    "vaastav mein": "actually", "vastav mein": "actually", "vaastavik": "asli", "sandesh": "message",
    "samachar": "news", "prayogshala": "lab", "sainya": "military", "samvidhan": "constitution",
    "loktantra": "democracy", "ugravaad": "insurgency", "karyavahi": "action",
}
_DEV_EDGE = r"(?<![\u0900-\u097F]){}(?![\u0900-\u097F])"


def spoken_words(text: str, roman: bool = False) -> str:
    """Swap formal Hindi for the everyday word (often English) so the voice sounds like a person talking."""
    if roman:
        for formal, plain in FORMAL_ROMAN.items():
            text = re.sub(r"(?<![A-Za-z])" + re.escape(formal) + r"(?![A-Za-z])",
                          lambda m, p=plain: p.capitalize() if m.group(0)[0].isupper() else p, text, flags=re.I)
        return text
    for formal, plain in FORMAL_DEV.items():
        text = re.sub(_DEV_EDGE.format(re.escape(formal)), plain, text)
    return text


# Doubled function words are LLM stutter ("है है"); doubled content words can be real Hindi ("धीरे धीरे").
STUTTER = {"है", "हैं", "की", "का", "के", "को", "से", "में", "और", "तो", "भी", "ही", "था", "थी", "ने", "पर",
           "a", "an", "the", "to", "of", "and", "is", "in", "hai", "ki", "ka", "ke", "ko", "se", "aur", "bhi"}


_FOREIGN_PUNCT = str.maketrans({"؟": "?", "،": ",", "؛": ",", "。": ".", "，": ",", "？": "?", "！": "!", "：": ",", "；": ","})


def _strip_symbols(text: str, english: bool = False) -> str:
    text = text.translate(_DEV_DIGITS).translate(_FOREIGN_PUNCT)
    text = re.sub(r"(?<=\d)\s*[—–―]\s*(?=\d)|(?<=\d)\s+-\s+(?=\d)", " to " if english else " se ",
                  text)  # ranges: 5 - 10 -> 5 se 10 (English: 5 to 10)
    text = re.sub(r"\s*[—–―]+\s*|\s+-\s+|\s*-{2,}\s*", ", ", text)
    text = re.sub(r"\+(?=\s*\d)", " plus ", text)        # dashes read as pauses or "dash"
    text = re.sub(r"\.{2,}|…", ", ", text)
    text = re.sub(r"[\"“”«»„]|(?<!\w)['‘’]|['‘’](?!\w)", "", text)     # quotes, keep apostrophes in words
    text = re.sub(r"[()\[\]{}]", ", ", text)
    text = text.replace("&", " and ").replace("|", ". " if english else "। ")
    text = re.sub(r"[*_#~`^<>=+@]", " ", text)
    # emojis and pictographs
    text = "".join(ch for ch in text if ch == "°" or not (unicodedata.category(ch) in ("So", "Cs", "Co") or ord(ch) > 0xFFFF))
    text = re.sub(r"\s+([,.!?।:;])", r"\1", text)
    text = re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", text)
    text = re.sub(r"([.!?।])\s*[,;:]+", r"\1", text)                   # "?, " left by a dash after a question                  # ", ," from stacked replacements
    text = re.sub(r"\s+", " ", text).strip()
    return text.strip(", ")


def drop_speaker(text: str) -> str:
    """No "Bunty: ..." at the start of a sentence: the voice reads the label out (26 Dec)."""
    from .script import HOST

    names = "|".join(re.escape(x) for x in {HOST, "Bunty", "बंटी", "Narrator", "Host"} if x)
    return re.sub(rf"(^|(?<=[.!?।])\s+)(?:{names})\s*:\s*", r"\1", text, flags=re.I)


def _collapse_stutter(text: str) -> str:
    words = text.split(" ")
    out: list[str] = []
    for w in words:
        core = w.lower().strip(",.!?।;:")
        if out and core in STUTTER and core == out[-1].lower().strip(",.!?।;:") and out[-1].lower() == core:
            out[-1] = w  # earlier copy had no punctuation: keep the later one with its punctuation
            continue
        out.append(w)
    return " ".join(out)


def _key(sentence: str) -> str:
    return re.sub(r"[^\wऀ-ॿ]+", " ", sentence.lower()).strip()


def dedupe_sentences(text: str) -> str:
    seen: set[str] = set()
    kept = []
    for s in _SENT_SPLIT.split(text.strip()):
        k = _key(s)
        if k and k in seen:
            continue
        seen.add(k)
        kept.append(s)
    return " ".join(kept)


def romanized_to_devanagari(text: str) -> str:
    """Swap common Roman-Hindi words for Devanagari; English words are left as they are."""
    def swap(m: re.Match) -> str:
        word = m.group(0)
        if word.isupper() and len(word) > 1:  # acronyms (AQI, WHO) stay English
            return word
        return ROMAN_HINDI.get(word.lower(), word)
    return re.sub(r"(?<![\w'])[A-Za-z]+(?![\w'])", swap, text)


# Words that continue the previous thought: a full stop before them makes the voice stop and restart cold.
# "Suno।", "Ab dekho।": a lead-in that only makes sense with the line after it. Any other very short sentence is a
# punch line ("66 दिन।", "ज़ीरो proof।") and keeps its full stop, so the voice lands on it.
_LEAD_INS = {"सुनो", "देखो", "सोचो", "मतलब", "यानी", "अच्छा", "हाँ", "नहीं", "suno", "dekho", "socho"}
JOINED_WORDS = 16  # longest sentence made by joining two (was 22: joined lines came out long and flat)
_CONTINUERS = ("और", "लेकिन", "पर", "तो", "क्योंकि", "मतलब", "यानी", "जो", "जिससे", "इसलिए", "बल्कि")


def flow_punctuation(text: str) -> str:
    """Punctuate for speech so the voice runs on like a person talking: no full stop right before a word that
    continues the thought, short lead-ins joined to the next line, no stacked commas. Punch lines keep their stop."""
    sentences = [s for s in _SENT_SPLIT.split(text.strip()) if s]
    out: list[str] = []
    for s in sentences:
        if out:
            prev = out[-1]
            first = s.split(" ", 1)[0].strip(",")
            words = re.sub(r"[.!?।,]", "", prev).lower().split()
            short = 0 < len(words) <= 3 and words[-1] in _LEAD_INS
            if (first in _CONTINUERS or short) and prev[-1] in ".।" and len(prev.split()) + len(s.split()) <= JOINED_WORDS:
                out[-1] = prev[:-1].rstrip() + ", " + s
                continue
        out.append(s)
    text = " ".join(out)
    return re.sub(r",\s*,+", ",", text)


def normalize_tts_en(text: str) -> str:
    """English narration: symbols out, stutters and repeated sentences out, nothing turned into Hindi."""
    text = re.sub(r",\s*([.!?])", r"\1", _strip_symbols(str(text or ""), english=True))
    text = dedupe_sentences(_collapse_stutter(text))
    if text and text[-1] not in ".!?":
        text += "."
    return text


def normalize_tts(text: str) -> str:
    from . import config

    if config.lang() == "en":
        return normalize_tts_en(text)
    text = _strip_symbols(drop_speaker(str(text or "")))
    text = spoken_words(text)
    text = flow_punctuation(text)
    text = romanized_to_devanagari(text)
    text = _collapse_stutter(text)
    text = dedupe_sentences(text)
    if text and text[-1] not in ".!?।":
        text += "।"
    return text


def normalize_subtitle(text: str) -> str:
    from . import config

    if config.lang() == "en":
        text = re.sub(r",\s*([.!?])", r"\1", _strip_symbols(str(text or ""), english=True))
        return dedupe_sentences(_collapse_stutter(text))
    return dedupe_sentences(_collapse_stutter(spoken_words(_strip_symbols(drop_speaker(str(text or ""))), roman=True)))


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)?", str(text).translate(_DEV_DIGITS)))


def dedupe_scenes(scenes: list[dict], min_keep: int = 8, threshold: float = 0.85) -> list[dict]:
    """Drop scenes whose subtitle nearly repeats an earlier scene (a part rewritten twice, a merge glitch)."""
    kept: list[dict] = []
    keys: list[str] = []
    dropped = 0
    for sc in scenes:
        k = _key(sc.get("subtitle", ""))
        if k and any(difflib.SequenceMatcher(None, k, prev).ratio() >= threshold for prev in keys) \
                and len(scenes) - dropped > min_keep:
            dropped += 1
            continue
        kept.append(sc)
        keys.append(k)
    if dropped:
        log.info("Dropped %d repeated scene(s)", dropped)
    return kept


POLISH_BATCH = 10
MIN_POLISHED_SHARE = 0.6


def _english() -> bool:
    from . import config

    return config.lang() == "en"


def _en_polish_prompt(context: list[str], scenes: list[dict], batch: list[int]) -> str:
    return (
        "You are the final editor of a fast-paced English YouTube voiceover. The facts are already checked: do NOT "
        "add, change or remove any fact, number, name or claim.\nFor each scene below:\n"
        "- Fix grammar so it sounds like a sharp storyteller talking: plain words, active verbs, at most 14 words "
        "per sentence. Cut filler words.\n"
        "- Smooth the flow from the previous scene. Every scene must be complete sentences.\n"
        "- If a sentence repeats something already said (in ALREADY SAID or earlier in these scenes), rephrase it "
        "to move the story forward or cut it, but keep at least one sentence per scene. The verdict is said only "
        "once.\n"
        "- Cut any line about 'parts' or what comes next ('in the next part', 'stay tuned', 'coming up').\n"
        "- Imagined story events must still sound imagined (probably, likely, in this scenario).\n"
        "- subtitle: English only, numbers as digits. No dashes, quotes, brackets, emojis or symbols.\n\n"
        "ALREADY SAID (do not repeat):\n" + json.dumps(context, ensure_ascii=False)
        + "\n\nSCENES:\n" + json.dumps({str(i): {"subtitle": scenes[i]["subtitle"]} for i in batch},
                                        ensure_ascii=False)
        + '\n\nReturn JSON only: {"scenes": {"<scene number>": {"subtitle": "..."}}} with every scene number '
        "listed above."
    )


def _scene_ok(old: dict, new: dict) -> str:
    """Empty string if the polished scene is safe to use, else the reason it is not."""
    from . import config

    if config.lang() == "en":
        new["narration_tts"] = str(new.get("subtitle", "")).strip()
    sub, tts = str(new.get("subtitle", "")).strip(), str(new.get("narration_tts", "")).strip()
    if not sub or not tts:
        return "empty field"
    if DEVANAGARI.search(sub):
        return "subtitle not in Roman letters"
    if DEVANAGARI.search(old["narration_tts"]) and not DEVANAGARI.search(tts):
        return "narration lost its Devanagari"
    allowed = _numbers(old["subtitle"]) | _numbers(old["narration_tts"])
    if not _numbers(sub) <= allowed or not _numbers(tts) <= allowed:
        return "new numbers appeared"
    if _numbers(sub) != _numbers(tts):
        return "subtitle and narration numbers differ"
    old_w, new_w = len(old["subtitle"].split()), len(sub.split())
    if new_w < 0.5 * old_w or new_w > 1.35 * old_w + 3:
        return f"length changed too much ({old_w} -> {new_w} words)"
    return ""


def polish_script(script: dict, ask_json) -> dict:
    """LLM grammar/flow/repeat pass. ask_json(prompt, check, temperature, what, max_tokens) -> data.

    Never raises for model trouble: on any failure the scene (or the whole script) stays as it was.
    """
    from . import style

    new = json.loads(json.dumps(script))
    scenes = new["scenes"]
    flat = style.script_notes(scenes)
    changed = 0
    for start in range(0, len(scenes), POLISH_BATCH):
        batch = list(range(start, min(start + POLISH_BATCH, len(scenes))))
        context = [scenes[i]["subtitle"] for i in range(start)]
        while len(json.dumps(context, ensure_ascii=False)) > 4000:
            context.pop(0)  # keep the request small; the most recent scenes matter most
        prompt = _en_polish_prompt(context, scenes, batch) if _english() else (
            "You are the final editor of a Hinglish YouTube voiceover. The facts are already checked: do NOT add, "
            "change or remove any fact, number, name or claim.\nFor each scene below:\n"
            "- Fix grammar so it sounds like natural spoken Hinglish (Hindi grammar, everyday English words).\n"
            "- Smooth the flow from the previous scene. Every scene must make sense on its own when heard.\n"
            "- If a sentence repeats something already said (in ALREADY SAID or earlier in these scenes), "
            "rephrase it to move the story forward or cut it, but keep at least one sentence per scene. An app, "
            "example or fact already explained must not be explained again, and the verdict is said only once.\n"
            "- Cut any line about 'parts' or what comes next ('agle part mein', 'aage bataunga', 'next video').\n"
            "- subtitle: Roman Hinglish, Latin letters only.\n"
            "- Make it sound like a friend talking, not a news reader: swap formal/shuddh Hindi for the everyday "
            "word people actually say, often English (visheshagya -> expert, prakritik -> natural, pushti -> "
            "confirm, nirnayak -> deciding, dah sanskar -> cremation).\n"
            "- Keep the attitude: jokes, reactions, comebacks and 1 to 4 word punch lines stay, never smoothed into "
            "polite full sentences. Most sentences 4 to 10 words, none over 14: split long ones.\n"
            "- A scene with a FIX note: do what the note says, with the same facts and nothing added.\n"
            "- narration_tts: the SAME sentences as subtitle, every Hindi word in Devanagari script, every English "
            "word in Latin letters (never English written in Devanagari: expert, not एक्सपर्ट), numbers as digits. "
            "No dashes, quotes, brackets, emojis or symbols.\n\n"
            "ALREADY SAID (do not repeat):\n" + json.dumps(context, ensure_ascii=False)
            + "\n\nSCENES:\n" + json.dumps({str(i): {"subtitle": scenes[i]["subtitle"],
                                                    "narration_tts": scenes[i]["narration_tts"],
                                                    **({"FIX": "; ".join(fix)} if (fix := flat.get(i)) else {})}
                                           for i in batch}, ensure_ascii=False)
            + '\n\nReturn JSON only: {"scenes": {"<scene number>": {"subtitle": "...", "narration_tts": "..."}}} '
            "with every scene number listed above."
        )

        def check(data) -> None:
            if not isinstance(data, dict) or not isinstance(data.get("scenes"), dict):
                raise ValueError("need 'scenes' as an object keyed by scene number")
            if not any(isinstance(data["scenes"].get(str(i)), dict) for i in batch):
                raise ValueError(f"none of scenes {batch} came back")

        try:
            data = ask_json(prompt, check, 0.3, "voice polish", 3000)
        except Exception as exc:  # noqa: BLE001 - polishing is optional
            log.warning("Voice polish of scenes %s skipped: %s", batch, str(exc)[:150])
            continue
        for i in batch:
            sc = data["scenes"].get(str(i))
            if not isinstance(sc, dict):
                continue
            why = _scene_ok(scenes[i], sc)
            if why:
                log.info("Polish of scene %d not used: %s", i, why)
                continue
            scenes[i]["subtitle"] = str(sc["subtitle"]).strip()
            scenes[i]["narration_tts"] = str(sc["narration_tts"]).strip()
            changed += 1
    log.info("Voice polish changed %d/%d scenes", changed, len(scenes))
    return undo_new_lint(script, new)


def undo_new_lint(checked: dict, polished: dict, rounds: int = 3) -> dict:
    """Put back the checked text of any scene where the polish brought in a structure problem the checked
    script did not have (a comment ask mid-video, a tease, an early verdict...). On 10 Dec the polish turned
    scene 20 of 28 into a comment ask and the whole video was thrown away at the last step.
    If a problem still remains after that (one that no single scene explains), the checked script is used."""
    from .lint import lint_script

    def keyed(s: dict) -> set[tuple]:
        return {(p.get("scene"), p.get("issue")) for p in lint_script(s)}

    if len(checked.get("scenes") or []) != len(polished.get("scenes") or []):
        return polished  # the polish never changes the scene count; nothing to compare scene by scene
    before = keyed(checked)
    reverted: set[int] = set()
    for _ in range(rounds):
        new = keyed(polished) - before
        if not new:
            break
        for idx, _issue in new:
            if isinstance(idx, int) and 0 <= idx < len(polished["scenes"]) and idx not in reverted:
                for field in ("subtitle", "narration_tts"):
                    polished["scenes"][idx][field] = checked["scenes"][idx][field]
                reverted.add(idx)
    if reverted:
        log.info("Polish of scene(s) %s undone: it brought in a structure problem", sorted(reverted))
    if keyed(polished) - before:
        log.warning("Polish left a structure problem no single scene explains; using the checked script")
        return json.loads(json.dumps(checked))
    return polished


def finalize(script: dict, ask_json=None, polish: bool = True) -> dict:
    """Polish (optional), dedupe and normalize. Falls back to the unpolished script if anything breaks it."""
    from .script import target_words, validate_script, word_count  # local import: script imports llm at load

    target = target_words(script)
    base = json.loads(json.dumps(script))
    candidate = base
    if polish and ask_json is not None:
        try:
            candidate = polish_script(base, ask_json)
        except Exception as exc:  # noqa: BLE001
            log.warning("Voice polish failed, using the checked script as is: %s", exc)
            candidate = base
    # Cutting filler makes a script shorter, and that is the point. On 21 Dec the polish tightened all 25 scenes to
    # 399 words, the length floor (420) threw all of it away and the stiff first draft was published. So a polished
    # script is measured against the checked one: it may lose up to 40% of the words.
    # A script that was too short before the polish gets no such allowance.
    long_enough = word_count(base) >= 0.7 * target
    tight = min(target, int(word_count(base) * MIN_POLISHED_SHARE / 0.7)) if long_enough else target
    for attempt, dedupe in ((candidate, True), (candidate, False), (base, False)):
        out = json.loads(json.dumps(attempt))
        if dedupe:
            out["scenes"] = dedupe_scenes(out["scenes"])
        for sc in out["scenes"]:
            sc["subtitle"] = normalize_subtitle(sc["subtitle"]) or sc["subtitle"]
            sc["narration_tts"] = normalize_tts(sc["narration_tts"]) or sc["narration_tts"]
        try:
            validate_script(out, target if attempt is base else tight)
            if long_enough and word_count(out) < 0.7 * target:
                out["target_words"] = word_count(out)  # main.py checks the finished video's length against this
            return out
        except ValueError as exc:
            log.warning("Finalized script rejected (%s); trying a safer version", exc)
    return script
