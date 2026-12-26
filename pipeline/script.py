"""Topic selection and Hinglish script writing."""
from __future__ import annotations

import html
import json
import logging
import re

import requests

from . import config, packaging
from .aiutil import AIError, extract_json  # base error: also covers LLMError and JSON parse errors
from .llm import generate

log = logging.getLogger(__name__)

WORDS_PER_MINUTE = 140  # Hinglish narration at a slightly fast pace
EN_WORDS_PER_MINUTE = 165  # English narration (en-US neural voice at +8%)


def words_per_minute() -> int:
    return EN_WORDS_PER_MINUTE if config.lang() == "en" else WORDS_PER_MINUTE

HOST = config.env("HOST_CHARACTER", "Bunty")
_HOST_KIND = "" if config.image_style() == "cinematic" else "stickman "  # picture style decides how he is drawn

SPOKEN_STYLE = """Spoken style (a voice reads every line, so it must sound like a real person talking, not a news reader):
- Everyday words only, never formal or shuddh Hindi. Say expert (not visheshagya), natural (not prakritik), confirm (not pushti), proof or saboot (not pramaan), research, study, result, record, report, system, problem, important, decide, cremation, crash, treatment, chemical, effect, actually, basically.
- English words that Indians use daily stay English. Hindi only where people really speak Hindi (hai, nahi, baal, paisa, sach, ghar, dekho).
- Short sentences: most are 4 to 10 words, none over 14, one idea each. Break the rhythm: after a normal line, land a 1 to 4 word punch ("Zero proof." "Aur result? Ulta."). No long chains of commas. Never sound like a headline or a textbook.
- Small spoken connectors where natural (dekho, matlab, socho, sach bataun toh, ab suno), never the same one twice in a row.
- Punctuate for speaking: a comma only where a person takes a breath, a full stop only where a thought ends. Never a comma between every phrase, never a full stop before "aur", "lekin", "toh", "kyunki" that carry the same thought on. A punch line stands alone with its own full stop, so the voice stops on it. One scene should flow into the next like one continuous talk."""


# Sj, 23 Dec 2026: the videos sound boring and bland. Attitude is how a checked fact is said, never a new or bigger
# fact: the fact check still reads every line, and an exaggeration would only cost the run a rewrite.
ATTITUDE = """Attitude (a flat, polite script is a failed script):
- Take a side. {side}
- React like a real person when a fact is absurd: a raised eyebrow, a dry joke, a comeback ("Seriously?", "Wah, kya logic hai"). One reaction in every 2 or 3 scenes, tied to that exact fact, never the same one twice. Never open two scenes the same way ("Kalpana karo" at most twice in a whole video). In a scene about illness, death or real suffering, no jokes.
- Fact first, reaction second. Open a line with its strongest word or number, never with a warm-up ("Iske baare mein baat karein toh", "Yeh jaanna zaroori hai ki", "Research ke according dekha jaaye toh"). Name a source by its name only, never its publication date.
- Attitude never changes a fact: no bigger number, no "sab", "kabhi nahi" or "100%" the research does not say. When the evidence is mixed, say that bluntly too ("Seedha jawab? Abhi pakka nahi pata.").
How flat lines become alive (learn the move, never copy the words):
{examples}"""

MYTH_ATTITUDE = ATTITUDE.format(
    side="You are the friend who has had enough of this forward. Tease the claim, the logic and the sales trick, "
         "never the viewer who believed it, and never a real person, company, religion or community.",
    examples="""- Flat: "Bahut saare log maante hain ki yeh tareeka kaam karta hai." Alive: "Family group mein yeh forward aaya hoga. Tumne bhi maan liya?"
- Flat: "Research ke according iska average <number from the notes> hai." Alive: "<number>. Average! Forward wala number toh gaya."
- Flat: "Iska koi scientific proof uplabdh nahi hai." Alive: "Scientific proof? Abhi tak zero." """.rstrip())

WHATIF_ATTITUDE = ATTITUDE.format(
    side="You tell history like gossip that really happened: who gambled, who blinked, what it cost. Be bold about "
         "events and decisions, never mocking about people, religions, castes, regions or communities. Short lines "
         "must not lose the framing: every scene with an imagined event says so inside that scene (shayad, ho sakta "
         "tha, is timeline mein), because each scene is fact-checked alone and an unframed one is rejected.",
    examples="""- Flat: "Is yuddh ka India ke itihaas par bahut bada asar pada." Alive: "Ek subah ki ladai. Bill India ne saalon tak bhara."
- Flat: "Agar aisa hota toh trade mein bhi badlav aa sakta tha." Alive: "Ab socho, port kiske haath mein hota? Shayad hamare."
- Flat: "Yeh ek mahatvapurn faisla tha." Alive: "Ek faisla. Aur poora game palat gaya." """.rstrip())



WRITER_SYSTEM = f"""You are the head writer of "{config.CHANNEL_NAME}", a faceless Hinglish YouTube channel about {config.NICHE}.
The channel's recurring {_HOST_KIND}host is {HOST}: curious, a little dramatic, falls for viral claims, then digs for the truth with the viewer. Write it like a story with {HOST} in it, not like a lecture.
Voice: a sharp, funny Indian friend telling a story over chai. Conversational Hinglish (Hindi grammar with natural English words like "actually", "strategy", "research", "scam"). Short punchy sentences. Talk to ONE viewer ("tum", "aap"), never "dosto".

How great myth-busting videos hold viewers (use these, in your own words every time):
- Cold open: the first sentence is under 10 words and hits at once: the claim caught in the act (a WhatsApp forward, a reel, mummy's advice), a number that sounds wrong, or a direct challenge to the viewer. The second makes it their problem. Then a promise of what they will find out. Never start with "Namaste", "aaj hum baat karenge", "is video mein" or a channel intro.
- Stakes: why this matters to the viewer's money, health, time or pride, said early.
- Open loops: tease a twist or answer that comes later ("aur yahin pe kahani palat jaati hai... par pehle"). Pay off every loop you open.
- A turn every 30 to 60 seconds: a surprising fact, a mini-reveal, a question to the viewer, or {HOST} reacting. No stretch of plain explanation.
- Show, don't list: specific Indian examples, everyday objects, real places, simple comparisons ("66 din matlab poore do mahine, IPL season se bhi lamba").
- Investigation feel: where the claim started, who spread it and why, what the best evidence says, what surprised us.
- Verdict reveal as a moment (MYTH / SACH / AADHA SACH), then one practical thing the viewer can do today, then ask them which viral claim to check next in the comments.
Rules you never break:
- Honesty first. Only state facts that are well established and that you could back with a reputable source (government bodies, peer-reviewed research, WHO, RBI, SEBI, major newspapers). If evidence is mixed, say so. Never invent studies, numbers, quotes or experts. Drama comes from storytelling, never from exaggerating facts. Numbers inside {HOST}'s story (points, rupees, days) must be real, or clearly framed as an example ("maan lo") or as what the ad/forward claims ("ad bolta hai ₹500 ek hafte mein").
- No medical, legal or financial instructions beyond general awareness; tell viewers to consult a professional where relevant.
- No hate, no targeting real private people, no defamation of named companies or people.
- No filler: no "jaisa ki aap jaante hain", no repeating the same point, no generic motivational lines.
- Stay on the claim: no side facts about an ingredient's plant, history or other uses. If the facts run out, end the video sooner instead of padding.
""" + SPOKEN_STYLE + "\n" + MYTH_ATTITUDE

WHATIF_SYSTEM = f"""You are the head writer of "{config.CHANNEL_NAME}", a faceless Hinglish YouTube channel about {config.NICHE}.
The channel's recurring {_HOST_KIND}narrator is {HOST}: curious, a little dramatic, walks the viewer through the real moment in history and then into the "what if" world. Write it like a story, not a lecture.
Voice: a sharp Indian friend telling an epic story over chai. Conversational Hinglish (Hindi grammar with natural English words). Short punchy sentences. Talk to ONE viewer ("tum", "aap"), never "dosto".

How great "what if" videos hold viewers (use these, in your own words every time):
- Cold open: the first sentence is under 10 words and drops the viewer into the real turning-point moment (a date, a place, a person, one vivid detail), then ask the "kya hota agar" question and promise a surprising ending.
- Real history first: what actually happened and why that moment mattered, accurate and specific.
- The split: the one small change that creates the new timeline, said clearly ("yahan se kahani alag hoti hai").
- Ripple effects step by step: 1 year later, 10 years later, 50 years later, India today. Each step follows from real constraints of the time (economy, geography, technology, what the real people actually said and wanted). Everyday details: what would a normal family's life, cricket, Bollywood, prices, the map look like.
- Open loops and a turn every 30 to 60 seconds: a surprising consequence, a "lekin" moment, a question to the viewer.
- Twist: one consequence nobody expects, still logical.
- Finale: how likely this timeline really was (MUMKIN THA / SHAYAD / NAMUMKIN, with the honest reason), then ask viewers what they think would have happened.
Rules you never break:
- Real history must be accurate. Only state real events, dates, numbers and quotes that are well established (standard history books, encyclopedias, government archives, major newspapers). Never invent quotes or documents.
- Imagination must always sound like imagination: use "shayad", "ho sakta tha", "kalpana karo", "is timeline mein". Never present an imagined event as something that really happened.
- Neutral and respectful: no blaming or mocking any religion, caste, region, language or community; no glorifying violence or war; no taking sides between today's political parties; living people are not made villains. Show several sides of historical figures.
- No filler and no repeating the same point.
""" + SPOKEN_STYLE + "\n" + WHATIF_ATTITUDE


EN_SPOKEN_STYLE = """Spoken style (a voice reads every line, so it must sound like a person talking, not a narrator reading):
- Plain everyday American English. Short sentences: at most 14 words, one idea each. Active verbs.
- Talk to the viewer as "you": they are the one living through this.
- Small spoken turns where natural ("But here's the thing.", "And it gets worse.", "Now, wait."), never the same one twice.
- Punctuate for speaking: a comma only where a person takes a breath, a full stop where a thought ends."""

EN_WHATIF_SYSTEM = f"""You are the head writer of "{config.CHANNEL_NAME}", a faceless English YouTube channel of {config.NICHE}.
Every video is a "What If You..." story: the viewer is the main character, a simple stick figure, and the video follows what would really happen to them, step by step through time. Think of a sharp friend telling you a wild story that turns out to be full of real science.

How these videos hold viewers (use these, in your own words every time):
- Cold open: the first sentence drops the viewer straight into the scenario ("You wake up and..."), the second raises the stakes. No greeting, no channel intro, no "in this video".
- The rules: one line on exactly what is different, so the story has clear limits.
- Time jumps that escalate: the first seconds or minutes, the first day, a week, a month, a year, years later (choose the steps that fit the topic). Each step brings one new, surprising consequence that follows from real biology, physics, psychology, economics or history.
- Concrete and visual: what you feel, see, eat, lose, gain; real numbers from the research made tangible ("that's heavier than a grand piano").
- Fast pace: a turn every 20 to 30 seconds (a surprise, a "but", a problem, a payoff). Never explain the same thing twice.
- One twist near the end that nobody sees coming but that still makes sense.
- Finale: the reality check, could this really happen to you (POSSIBLE / UNLIKELY / IMPOSSIBLE) with the honest reason, then one question for the comments.
Rules you never break:
- Real facts must be real. Only state numbers, studies, records and science that are in the research notes or are well established. Never invent studies, quotes or experts.
- Speculation must sound like speculation: "probably", "likely", "in this scenario", "scientists think".
- Nothing dangerous presented as a good idea; if the scenario would hurt a real person, say so plainly. No medical, legal or money instructions.
- No hate, no mocking any group, no real private people, nothing sexual. Famous fictional characters only as the scenario's premise, never their story copied.
- No filler and no repeats.
""" + EN_SPOKEN_STYLE


def writer_system() -> str:
    if config.FORMAT == "whatif_en":
        return EN_WHATIF_SYSTEM
    return WHATIF_SYSTEM if config.FORMAT == "whatif" else WRITER_SYSTEM


def _history_titles(history: list[dict]) -> list[str]:
    return [h.get("topic", "") for h in history][-200:]


TRENDS_RSS = "https://trends.google.com/trending/rss?geo=IN"


def trending_searches(limit: int = 20) -> list[str]:
    """What India is searching on Google right now (Google Trends RSS). Empty list if unreachable."""
    try:
        r = requests.get(TRENDS_RSS, timeout=15, headers={"User-Agent": "Mozilla/5.0 myth-buster-pipeline"})
        r.raise_for_status()
    except requests.RequestException as exc:
        log.warning("Google Trends unavailable: %s", str(exc)[:150])
        return []
    titles = re.findall(r"<item>\s*<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", r.text, re.S)
    out = []
    for t in titles:
        t = html.unescape(t).strip()
        if t and t not in out:
            out.append(t)
    return out[:limit]


def pick_topic(history: list[dict], failures: dict | None = None) -> str:
    """Topic order: manual override > topics.txt queue > AI suggestion.
    Topics already made, or that failed the script/fact check too often, are skipped."""
    if config.TOPIC_OVERRIDE:
        return config.TOPIC_OVERRIDE
    failures = failures or {}
    gave_up = [t for t, n in failures.items() if int(n) >= config.MAX_TOPIC_FAILURES]
    done = {t.strip().lower() for t in _history_titles(history)} | set(gave_up)
    if config.TOPICS_FILE.exists():
        for line in config.TOPICS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and line.lower() not in done:
                return line
    if config.FORMAT == "whatif_en":
        prompt = (
            "Suggest ONE scenario for our next 'What If You...' video. The viewer is the main character. Good "
            "scenarios are simple to say, instantly visual and make people curious what happens over time: the body "
            "pushed to an extreme, a strange superpower with real side effects, a sense you could suddenly use, "
            "living somewhere impossible, an animal ability, a world rule that changes overnight, a famous "
            "historical moment you are dropped into. The story must be answerable with real science or facts. "
            "Vary the kind of topic from the recent ones, and never copy another channel's title. Avoid anything "
            "too similar to these past topics:\n"
            + json.dumps(_history_titles(history) + gave_up, ensure_ascii=False)
            + '\nReply with JSON only: {"topic": "What if you <the scenario>?, one line"}'
        )
        trends = []
    elif config.FORMAT == "whatif":
        prompt = (
            "Suggest ONE 'what if' turning point for our next long alternate-history video. Prefer a well-documented "
            "moment in Indian history (or world history with a big effect on India) that Indians argue about and "
            "that is safe to discuss neutrally (no religious or caste conflict as the core). "
            "Avoid anything too similar to these past topics:\n"
            + json.dumps(_history_titles(history) + gave_up, ensure_ascii=False)
            + '\nReply with JSON only: {"topic": "What if <the change>, in English, one line"}'
        )
        trends = []
    else:
        prompt = (
            "Suggest ONE topic for our next long video. Prefer a claim, life hack, money trick, "
            "health belief or growth strategy that is currently viral or widely believed in India and can be "
            "checked with solid evidence. Avoid anything too similar to these past topics:\n"
            + json.dumps(_history_titles(history) + gave_up, ensure_ascii=False)
        )
        trends = trending_searches()
    if trends:
        prompt += ("\nTrending Google searches in India right now. Pick from these ONLY if one has a popular, "
                   "checkable claim or belief behind it (not plain news, sports scores or celebrity gossip):\n"
                   + json.dumps(trends, ensure_ascii=False))
    if config.FORMAT == "myth":
        prompt += '\nReply with JSON only: {"topic": "<the claim, in English, one line>"}'
    for attempt in range(2):
        try:
            res = generate(prompt, system=writer_system(), json_mode=True, temperature=1.0)
            data = extract_json(res.text)
            topic = str(data.get("topic", "")).strip() if isinstance(data, dict) else ""
            if topic and topic.lower() not in done:
                return topic
            log.warning("No usable topic in reply: %s", res.text[:200])
        except AIError as exc:
            log.warning("Topic suggestion attempt %d failed: %s", attempt + 1, exc)
    raise AIError("Could not get a topic from the model")


SCENE_FIELDS = """{
      "narration_tts": "2 to 4 short spoken sentences in everyday Hinglish. Every Hindi word in Devanagari script (never Roman Hindi here); every English word stays in Latin letters, never written in Devanagari (expert, not एक्सपर्ट); numbers as digits, exactly as a Hinglish speaker would say them (fed to a Hindi text-to-speech voice). No dashes, quotes, brackets, emojis or symbols.",
      "subtitle": "Exactly the same sentences, same facts and numbers, fully in Roman Hinglish (Latin letters only)",
      "on_screen_text": "1 to 4 words in CAPS shown big on screen for this scene: the key number, the claim, a reaction, e.g. 66 DIN, 21 DIN?, WAIT..., PAISA GAYA. The verdict word (MYTH!, SACH!) only in the verdict scene of the finale. Only facts already said in this scene; years and names spelt exactly as in the subtitle. Empty string if nothing fits.",
      "image_prompt": "In English, at most 25 words, one vivid cartoon scene for this exact moment: who is in it (HOST_NAME the stickman host and/or other stick figures), what they are doing, an exaggerated emotion (shocked, smug, confused, triumphant), 2 to 3 specific props tied to the topic, a specific Indian setting (kitchen, office, gym, street, phone screen close-up), and the shot (close-up, wide, side-by-side comparison without labels, over-the-shoulder). Most important thing first. Different from the previous scene. Draw what an abbreviation means here, never its everyday lookalike (LPG reforms are economic policy, not a gas cylinder). No written words, letters or numbers in the image."
    }""".replace("HOST_NAME", HOST)
EN_SCENE_FIELDS = """{
      "subtitle": "1 to 3 short complete spoken sentences in plain English (read aloud by an English voice). Numbers as digits. No dashes, quotes, brackets, emojis or symbols.",
      "on_screen_text": "1 to 4 words in CAPS shown big on screen for this scene: the time jump (DAY 1, YEAR 10), the key number, or a reaction (WAIT..., NOPE). The verdict word only in the verdict scene of the finale. Only facts already said in this scene. Empty string if nothing fits.",
      "image_prompt": "In English, at most 25 words, one vivid cartoon scene for this exact moment. Start with YOU, the main character, written exactly as YOU and shown in nearly every scene (leave YOU out only when the scene cannot include a person); never describe YOU's face, hair or clothes, that is added automatically. Any other people are plain grey stick figures. Then what they are doing, an exaggerated emotion, 2 to 3 specific props, a specific setting, and the shot (close-up, wide, side-by-side comparison without labels). Most important thing first. Different from the previous scene. No written words, letters or numbers in the image."
    }"""


CINEMATIC_IMAGE_PROMPT = ("In English, at most 25 words, one realistic cinematic shot for this exact moment, like a "
                          "film still: who is in it (HOST_NAME the host and/or ordinary Indian people, never a real "
                          "famous person), what they are doing, a clear emotion on their face, 2 to 3 specific props "
                          "tied to the topic, a specific Indian setting (kitchen, office, gym, street, hospital, "
                          "phone screen close-up), the light (warm lamp, harsh tube light, golden hour) and the shot "
                          "(extreme close-up, wide, over-the-shoulder, low angle). Most important thing first. "
                          "Different from the previous scene. Draw what an abbreviation means here, never its "
                          "everyday lookalike (LPG reforms are economic policy, not a gas cylinder). No written "
                          "words, letters, numbers, logos or "
                          "charts in the image.").replace("HOST_NAME", HOST)


def _image_field(fields: str) -> str:
    """The scene fields with the image_prompt rule for the current picture style."""
    if config.image_style() != "cinematic":
        return fields
    return re.sub(r'"image_prompt": ".*?"(?=\s*\n\s*})', '"image_prompt": "' + CINEMATIC_IMAGE_PROMPT + '"', fields,
                  flags=re.S)


def scene_fields() -> str:
    return _image_field(EN_SCENE_FIELDS if config.lang() == "en" else SCENE_FIELDS)


def fill_tts(scene) -> None:
    """English scenes have one text: the voice reads the subtitle."""
    if config.lang() == "en" and isinstance(scene, dict) and str(scene.get("subtitle", "")).strip():
        scene["narration_tts"] = scene["subtitle"]


WORDS_PER_SECTION = 150
EN_WORDS_PER_SECTION = 220  # about 80 seconds of English narration per part


def words_per_section() -> int:
    return EN_WORDS_PER_SECTION if config.lang() == "en" else WORDS_PER_SECTION


def _ask_json(prompt: str, check, temperature: float, what: str, max_tokens: int = 4096):
    """Ask for JSON, validate with check(data), retry up to 3 times with the rejection reason."""
    last_error = ""
    for attempt in range(3):
        extra = f"\n\nYour previous reply was rejected: {last_error}. Fix that." if last_error else ""
        res = generate(prompt + extra, system=writer_system(), json_mode=True, temperature=temperature,
                       max_tokens=max_tokens)
        try:
            data = extract_json(res.text)
            check(data)
            return data
        except (AIError, ValueError) as exc:
            last_error = str(exc)[:300]
            log.warning("%s attempt %d rejected: %s", what, attempt + 1, exc)
    raise AIError(f"Could not get a valid {what}: {last_error}")


VERDICTS = ("MYTH", "SACH", "AADHA SACH")
WHATIF_VERDICTS = ("MUMKIN THA", "SHAYAD", "NAMUMKIN")
# English "What If You..." series: the closing reality check, could this really happen to you.
EN_WHATIF_VERDICTS = ("POSSIBLE", "UNLIKELY", "IMPOSSIBLE")


def verdicts() -> tuple[str, ...]:
    if config.FORMAT == "whatif_en":
        return EN_WHATIF_VERDICTS
    return WHATIF_VERDICTS if config.FORMAT == "whatif" else VERDICTS


def _check_info(data: dict) -> None:
    for key in ("title", "thumbnail_text", "verdict", "description"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f"'{key}' must be a non-empty string")
    if str(data["verdict"]).strip().upper() not in verdicts():
        raise ValueError(f"verdict must be one of {verdicts()}")
    claims = data.get("claims")
    if not isinstance(claims, list) or not claims or not all(isinstance(c, str) and c.strip() for c in claims):
        raise ValueError("claims must be a non-empty list of strings")


def _check_outline(n_sections: int):
    def check(data) -> None:
        if not isinstance(data, dict):
            raise ValueError("outline is not a JSON object")
        _check_info(data)
        secs = data.get("sections")
        if not isinstance(secs, list) or len(secs) < n_sections:
            raise ValueError(f"need exactly {n_sections} sections")
        for i, sec in enumerate(secs[:n_sections]):
            if not isinstance(sec, dict) or not str(sec.get("heading", "")).strip():
                raise ValueError(f"section {i + 1} must be an object with a heading")
        data["sections"] = secs[:n_sections]
        data["verdict"] = data["verdict"].strip().upper()
    return check


TITLE_RULE = ("Never use the host's name (" + HOST + ") or a channel tag such as '| Kya Hota Agar' or '"
              + HOST + " Ka Sach' (new viewers don't know them), and never say the main keyword twice: the second "
              "half is a specific surprise or question about this topic, not a repeat")
SHORT_TITLE_FIELD = (
    '  "short_title": "a different, punchier title for the vertical Short, Roman Hinglish, under 55 characters, '
    'a question about the claim a scrolling viewer would want answered. Not the same words as title; no verdict, '
    'no number that is not in title or short_hook, no hashtags",\n')
EN_SHORT_TITLE_FIELD = (
    '  "short_title": "a different, punchier title for the vertical Short, under 55 characters, a question a '
    'scrolling viewer would want answered. Not the same words as title; no verdict, no number that is not in title '
    'or short_hook, no hashtags",\n')


# Alternatives written in the same reply as the outline (no extra AI request); packaging.improve() scores them
# with fixed rules and keeps the best before the fact check.
OPTIONS_FIELDS = (
    '  "short_hook_options": [4 more candidate first lines for the Short, each following every rule for short_hook '
    'but built on a different formula from HOOK FORMULAS below: {"formula": "<formula id>", "line": "..."}],\n'
    '  "title_options": ["2 more titles, each following every rule for title but from a different angle"],\n'
    '  "thumbnail_options": ["2 more thumbnail texts, each following every rule for thumbnail_text and using '
    'words the title does not use"],\n')


def _whatif_outline_prompt(topic: str, sections: int) -> str:
    return (
        f"Plan a long alternate-history video on this question:\n\"{topic}\"\n\n"
        "First tell accurately what really happened, then imagine the new timeline step by step, plausibly.\n\n"
        "Return JSON only:\n"
        "{\n"
        '  "title": "YouTube title in Roman Hinglish, ideally under 70 characters (never over 90). Start with '
        '\"Kya Hota Agar <the change>?\" or \"What If <the change>?\", then a short curiosity hook. '
        'The video must pay off every promise in the title. ' + TITLE_RULE + '",\n'
        '  "thumbnail_text": "2 to 4 punchy words, ALL CAPS, e.g. AGAR NETAJI LAUTTE? or 1947 BADAL JAATA? '
        'Never the verdict (no MUMKIN THA, SHAYAD, NAMUMKIN)",\n'
        + SHORT_TITLE_FIELD +
        '  "verdict": "how plausible this timeline was: MUMKIN THA or SHAYAD or NAMUMKIN",\n'
        '  "short_hook": "the first spoken line of the YouTube Short, Roman Hinglish, 6 to 12 words in one '
        'or two short sentences: the most surprising real fact or the big what-if question. Do not say the verdict '
        '(MUMKIN THA, SHAYAD, NAMUMKIN): the Short answers it at the end. No greeting, no story setup",\n'
        + OPTIONS_FIELDS +
        '  "description": "3 short paragraphs in Roman Hinglish: the real event, the what-if, and that the '
        'alternate timeline is imagination based on history. No links.",\n'
        '  "tags": ["8 to 15 short tags"],\n'
        '  "claims": ["every REAL-history fact the video states (events, dates, numbers, people, quotes), one per '
        'item, in English, specific enough to search. Do not list imagined events here"],\n'
        f'  "sections": [exactly {sections} items: {{"heading": "...", "chapter": "2 to 5 words naming this part for viewers (a chapter in the description), in the same language and letters as the title; never the verdict or the answer", "points": ["what this part says; mark '
        'imagined parts with (imagined)"]}}]\n'
        "}\nShape the sections as a story: (1) cold open in the real turning-point moment, the 'kya hota agar' "
        f"question and a promised surprise, with {HOST} narrating; (2) what really happened and why it mattered; "
        "(3) the one change that splits the timeline; (4 onwards) ripple effects in time order (soon after, a decade "
        "later, generations later, India today), each with one surprising consequence; the second-last section is "
        "the twist; the last section is how likely this timeline really was (the verdict, with honest reasons) and "
        "a question asking viewers what they think would have happened. "
        "Parts 1 and 2 hold only real history. From part 3 on, every point says how the new timeline DIFFERS from "
        "what really happened: a point that is also true of real India, or a real result of the real event, does not "
        "belong there. "
        "Headings must be specific to this topic, never generic like 'Introduction' or 'Conclusion'. "
        "Every item in claims and every fact in points must come from the RESEARCH NOTES. "
        "NO REPEATS: each fact appears in exactly one section; no two sections cover the same idea; every section "
        "teaches the viewer something new and concrete (how it works, who is behind it, real cases, what the "
        "rules or experts say, red flags, what to do). " + NUMBERS_RULE
        + packaging.formulas_prompt()
    )


NUMBERS_RULE = ("NUMBERS RULE: use a specific number, percentage, rupee amount, study, survey or statistic ONLY if it "
                "appears in the RESEARCH NOTES. Anything else must be said without a number (\"bahut kam\", "
                "\"zyada tar log\", \"kuch hi\"), or clearly framed as an example (\"maan lo\") or as what the "
                "ad/forward claims (\"ad bolta hai ...\"). Never name a study, report or expert that is not in the notes. "
                "Never claim that you, the channel or the host personally tested, tried, measured or "
                "investigated something (no \"7 din try kiya\", \"humne check kiya\"): the host's story is a "
                "story, framed as \"maan lo\" or as what happens to many people.")


def _research_queries(topic: str) -> tuple[list[str], list[str]]:
    """Short English search queries for the topic (long Hinglish sentences find nothing), plus PubMed queries
    when the topic is a health or remedy claim."""
    def check(data) -> None:
        if not isinstance(data, dict) or not isinstance(data.get("queries"), list) or not data["queries"]:
            raise ValueError("need a 'queries' list")
    try:
        focus = ("the real science behind each stage of the scenario: biology, physics, psychology, records, "
                 "real cases and expert estimates" if config.lang() == "en" else
                 "what the claim is, the scientific or official evidence, Indian regulators or news reports, known "
                 "scams or risks")
        data = _ask_json(
            f"Topic for a fact-checked YouTube video: \"{topic}\"\nGive 8 short English web/news search queries "
            f"(3 to 7 words each) that would find reliable facts on it: {focus}. If the topic is about health, food, "
            "hair, skin or a remedy, also give 3 PubMed queries (medical terms, e.g. 'Phyllanthus emblica hair "
            "growth'); otherwise an empty list. "
            'Return JSON only: {"queries": ["..."], "pubmed": ["..."]}', check, 0.3, "research queries", max_tokens=900)
        queries = [str(q).strip() for q in data["queries"] if str(q).strip()][:8]
        health = [str(q).strip() for q in data.get("pubmed") or [] if str(q).strip()][:3]
    except AIError as exc:
        log.warning("Could not get research queries (%s); searching the topic only", str(exc)[:150])
        queries, health = [], []
    return queries + [topic], health


MIN_NOTES = 5  # below this there is not enough real information for an honest video


def _keep_useful_notes(topic: str, notes: list[dict]) -> list[dict]:
    """Second filter: the model keeps only notes with concrete facts about this topic."""
    if not notes:
        return notes
    listing = "\n".join(f"{i}: {n['title']} | {n['snippet'][:300]}" for i, n in enumerate(notes))

    def check(data) -> None:
        if not isinstance(data, dict) or not isinstance(data.get("keep"), list):
            raise ValueError("need a 'keep' list")
    try:
        data = _ask_json(
            f"Video topic: \"{topic}\"\nSearch results:\n{listing}\n\nWhich results contain specific, factual "
            "information directly about this topic (how it works, numbers, rules, warnings, real cases, expert or "
            + ("official statements) about it? Drop dictionary pages, homepages, unrelated companies, ads, fan "
               "fiction and anything off-topic. " if config.lang() == "en" else
               "official statements) that applies to Indian viewers? Drop dictionary pages, homepages, unrelated "
               "companies, anything off-topic, and advice or schemes that only apply to another country (e.g. UK or "
               "US student sites, US-only apps). ") +
            'Return JSON only: {"keep": [result numbers]}', check, 0.1, "research filter", max_tokens=600)
    except AIError as exc:
        log.warning("Research filter skipped (%s); keeping all %d notes", str(exc)[:150], len(notes))
        return notes
    keep = {int(k) for k in data["keep"] if str(k).strip().isdigit()}
    kept = [n for i, n in enumerate(notes) if i in keep]
    log.info("Research filter kept %d of %d notes", len(kept), len(notes))
    return kept


def gather_research(topic: str) -> list[dict]:
    from .factcheck import NotEnoughResearch, research  # local import: factcheck imports this module
    queries, health = _research_queries(topic)
    notes = _keep_useful_notes(topic, research(queries, health_queries=health))
    if len(notes) < MIN_NOTES:
        raise NotEnoughResearch(f"Only {len(notes)} relevant facts found for this topic (need {MIN_NOTES}); "
                                "skipping it rather than making a video without real information")
    return notes


def _notes_block(notes: list[dict]) -> str:
    if not notes:
        return ("RESEARCH NOTES: none found. So use NO specific numbers, percentages or studies at all; "
                "explain with logic, everyday examples and clearly framed 'maan lo' examples.\n\n")
    return ("RESEARCH NOTES (the only facts you may state as facts):\n"
            + "\n".join(f"- {n['title']}: {n['snippet'][:450]}" for n in notes) + "\n\n")


def _en_outline_prompt(topic: str, sections: int) -> str:
    return (
        f"Plan a fast-paced 'What If You...' video on this scenario:\n\"{topic}\"\n\n"
        "The viewer is the main character. Follow what would really happen to them, step by step through time, "
        "using the research notes for every real fact.\n\n"
        "Return JSON only:\n"
        "{\n"
        '  "title": "YouTube title, under 70 characters, starting with \\"What If You\\" and ending with \\"?\\", '
        'simple and visual. The video must pay off every promise in the title",\n'
        '  "thumbnail_text": "2 to 4 punchy words, ALL CAPS, e.g. DAY 1 VS YEAR 10 or IT GETS WORSE",\n'
        + EN_SHORT_TITLE_FIELD +
        '  "verdict": "the reality check, could this really happen to you: POSSIBLE or UNLIKELY or IMPOSSIBLE",\n'
        '  "short_hook": "the first spoken line of the YouTube Short, max 12 words: the scenario plus its most '
        'surprising consequence, no greeting",\n'
        + OPTIONS_FIELDS +
        '  "description": "2 short paragraphs: the scenario and what the viewer will find out. No links, no request '
        'to comment or subscribe.",\n'
        '  "tags": ["8 to 15 short tags"],\n'
        '  "claims": ["every REAL fact the video states (science, numbers, records, cases), one per item, specific '
        'enough to search. Do not list imagined story events here"],\n'
        f'  "sections": [exactly {sections} items: {{"heading": "...", "chapter": "2 to 5 words naming this part for viewers (a chapter in the description), in the same language and letters as the title; never the verdict or the answer", "points": ["what this part says; mark '
        'imagined story events with (imagined)"]}}]\n'
        "}\nShape the sections as a story: (1) cold open, the viewer dropped into the scenario, the rules in one "
        "line, and a promise that it gets strange; (2 onwards) time jumps in order (first minutes, day 1, week 1, "
        "month 1, year 1, years later: pick the steps that fit), each with one new surprising consequence backed by "
        "a real fact; the second-last section is the twist; the last section is the reality check verdict with the "
        "honest reason and one question for the comments. Headings must be specific (e.g. 'Day 1: your knees give "
        "out'), never generic like 'Introduction'. Every real fact must come from the RESEARCH NOTES. NO REPEATS: "
        "each fact appears in exactly one section. " + EN_NUMBERS_RULE
        + packaging.formulas_prompt()
    )


EN_NUMBERS_RULE = ("NUMBERS RULE: use a specific number, percentage, study or statistic ONLY if it appears in the "
                   "RESEARCH NOTES. Otherwise say it without a number ('a lot', 'most people'). Never name a study, "
                   "report or expert that is not in the notes. Imagined story moments are fine, but never claim "
                   "that anyone actually tested the scenario.")


def write_outline(topic: str, sections: int, notes: list[dict] | None = None) -> dict:
    if config.FORMAT == "whatif_en":
        return _ask_json(_notes_block(notes or []) + _en_outline_prompt(topic, sections), _check_outline(sections),
                         0.9, "outline", max_tokens=4000)
    if config.FORMAT == "whatif":
        return _ask_json(_notes_block(notes or []) + _whatif_outline_prompt(topic, sections), _check_outline(sections), 0.9, "outline",
                         max_tokens=4000)
    prompt = (
        _notes_block(notes or [])
        + f"Plan a long video on this topic:\n\"{topic}\"\n\n"
        "Investigate it honestly: what people believe, where it came from, what the evidence actually says, "
        "a verdict, and what the viewer should do instead.\n\nReturn JSON only:\n"
        "{\n"
        '  "title": "YouTube title in Roman Hinglish, ideally under 70 characters (never over 90). Start with the exact '
        'words a viewer would type into YouTube search, such as \\"<thing> Real or Fake?\\", '
        '\\"Kya Sach Me <thing> Kaam Karta Hai?\\" or \\"<thing> Ka Sach\\", then a short curiosity hook. '
        'Curious but truthful: the video must pay off every promise in the title. ' + TITLE_RULE + '",\n'
        '  "thumbnail_text": "2 to 4 punchy words, ALL CAPS: the claim as a short question about this topic, e.g. '
        '7 DIN ME? or KHAALI PET? Never the verdict or the answer (no MYTH, SACH, FAKE, SCAM): the viewer clicks '
        'to find out",\n'
        + SHORT_TITLE_FIELD +
        '  "verdict": "MYTH or SACH or AADHA SACH. Judge every part of the claim separately: if any part is true '
        '(e.g. henna dyes grey hair dark, but nothing reverses greying), the verdict is AADHA SACH, not MYTH",\n'
        '  "short_hook": "the first spoken line of the YouTube Short, Roman Hinglish, 6 to 12 words in one or '
        'two short sentences: hit the belief with the single most surprising fact from the RESEARCH NOTES, so the '
        'viewer has to know why. Do not say the verdict word (MYTH, SACH, AADHA SACH): the Short answers it at '
        'the end. No greeting, no story setup",\n'
        + OPTIONS_FIELDS +
        '  "description": "3 short paragraphs in Roman Hinglish summarising the video and verdict. No links.",\n'
        '  "tags": ["8 to 15 short tags"],\n'
        '  "claims": ["every factual claim the video will make, one per item, in English, specific enough to search"],\n'
        f'  "sections": [exactly {sections} items: {{"heading": "...", "chapter": "2 to 5 words naming this part for viewers (a chapter in the description), in the same language and letters as the title; never the verdict or the answer", "points": ["the NEW facts this part teaches, '
        'each a full specific sentence taken from the RESEARCH NOTES"]}}]\n'
        "}\nShape the sections as a story, adapted to this topic: (1) cold open with the claim in a specific "
        f"moment and {HOST} believing it, plus a promise of a twist; (2) why people believe it and what is at stake; "
        "(3) where the claim really came from; (4 onwards) the evidence, each section with one surprising fact or "
        "mini-reveal; the second-last section is the twist (the detail most people miss); the last section is the "
        "verdict reveal, one practical thing to do today, and a question asking viewers which viral claim to check next. "
        "Headings must be specific to this topic, never generic like 'Introduction' or 'Conclusion'. "
        "Every item in claims and every fact in points must come from the RESEARCH NOTES. " + NUMBERS_RULE
        + packaging.formulas_prompt()
    )
    return _ask_json(prompt, _check_outline(sections), 0.9, "outline", max_tokens=4000)


def scene_world(script: dict, index: int) -> str:
    """"real", "imagined" or "finale" for a scene of the Hinglish what-if series ("" for other videos). The outline
    fixes the order: part 1 the real moment, part 2 what really happened, then the changed timeline, and the last
    part ends the changed timeline and gives the verdict."""
    scenes = script.get("scenes") or []
    part = scenes[index].get("section") if index < len(scenes) else None
    if config.FORMAT != "whatif" or isinstance(part, bool) or not isinstance(part, int):
        return ""
    last = max((sc["section"] for sc in scenes if isinstance(sc.get("section"), int)), default=0)
    if part < 2:
        return "real"
    return "finale" if part == last else "imagined"


REAL_WORLD_RULE = ("\nThis part is REAL HISTORY only: what truly happened, in the order it happened. Never tell the "
                   "imagined change here as an event; the change may only appear as a question ('kya hota agar').")
IMAGINED_RULE = ("\nThis part is the CHANGED TIMELINE. The real event did not happen here, so none of its real results "
                 "did either. Every scene shows one concrete way this India is DIFFERENT from the real one (what a "
                 "family buys, pays, watches, waits for) and says so with shayad, ho sakta tha or is timeline mein. If "
                 "a line would also be true of real India, leave it out. Never bring back a real event of part 2.")


def _check_scenes(min_words: int):
    def check(data) -> None:
        scenes = data.get("scenes") if isinstance(data, dict) else None
        if not isinstance(scenes, list) or not scenes:
            raise ValueError("missing 'scenes' list")
        for i, sc in enumerate(scenes):
            fill_tts(sc)
            if not isinstance(sc, dict) or not all(str(sc.get(k, "")).strip()
                                                   for k in ("narration_tts", "subtitle", "image_prompt")):
                raise ValueError(f"scene {i} is missing a field")
        words = sum(len(str(sc["subtitle"]).split()) for sc in scenes)
        if words < min_words:
            raise ValueError(f"part too short ({words} words); write at least {min_words + 30} words")
    return check


def _write_section_en(outline: dict, index: int, previous_line: str, min_words: int, already_said: str) -> list[dict]:
    sec = outline["sections"][index]
    total = len(outline["sections"])
    last = index == total - 1
    prompt = (
        f"VIDEO: {outline['title']} (reality check verdict: {outline['verdict']})\n"
        "FULL PLAN:\n" + "\n".join(f"{i + 1}. {s.get('heading', '')}" for i, s in enumerate(outline["sections"]))
        + f"\n\nWrite ONLY part {index + 1} of {total}: {sec.get('heading', '')}\n"
        + "Cover these points (only these): " + json.dumps(sec.get("points", []), ensure_ascii=False)
        + (f"\nThe previous part ended with: \"{previous_line}\" (continue naturally)." if previous_line else
           "\nThis is the cold open: the first sentence drops the viewer into the scenario ('You...'), no greeting, "
           "no channel intro; within 3 scenes give the rules and promise that it gets strange.")
        + (f"\nALREADY SAID (never repeat these facts or lines): {already_said}" if already_said else "")
        + ("" if last else "\nDo NOT state or hint the reality check verdict in this part.")
        + ("\nEnd on a question or a 'but' that the next part answers. Never mention parts, 'next', 'coming up' "
           "or 'stay tuned'." if index in (0, total - 2) else
           "\nEnd this part on its last new fact (no tease, no summary)." if not last else
           "\nThis is the finale: first finish the story. Only the LAST 3 scenes hold the verdict: scene "
           f"3-from-last says the word {outline['verdict']} once with the honest reason, the second-last gives the "
           "one thing to remember, the last asks the viewer one question for the comments. No new facts after the "
           "verdict.")
        + "\nImagined story events must sound imagined (probably, likely, in this scenario); real facts only from "
        "the plan."
        + f"\n\nAbout {EN_WORDS_PER_SECTION + 40} spoken words in total (never fewer than {min_words} words), "
        "split into 8 to 12 scenes of 15 to 25 words each, so the picture changes every few seconds. Every scene "
        "needs its own fresh visual idea and must tell the viewer something NEW. No filler. "
        + EN_NUMBERS_RULE.replace("RESEARCH NOTES", "plan's points")
        + " Return JSON only: {\"scenes\": [" + scene_fields() + "]}"
    )
    data = _ask_json(prompt, _check_scenes(min_words), 0.9, f"section {index + 1}")
    return data["scenes"]


def write_section(outline: dict, index: int, previous_line: str, min_words: int = int(WORDS_PER_SECTION * 0.75),
                  already_said: str = "") -> list[dict]:
    if config.FORMAT == "whatif_en":
        return _write_section_en(outline, index, previous_line, min_words, already_said)
    sec = outline["sections"][index]
    total = len(outline["sections"])
    whatif = config.FORMAT == "whatif"
    prompt = (
        f"VIDEO: {outline['title']} (verdict: {outline['verdict']})\n"
        "FULL PLAN:\n" + "\n".join(f"{i + 1}. {s.get('heading', '')}" for i, s in enumerate(outline["sections"]))
        + f"\n\nWrite ONLY part {index + 1} of {total}: {sec.get('heading', '')}\n"
        + "Facts to cover in this part (only these, each explained clearly with a concrete example): "
        + json.dumps(sec.get("points", []), ensure_ascii=False)
        + ("\nFACTS ALREADY COVERED in earlier parts (do not explain these again, at most refer back in a few "
           "words): " + json.dumps([p for s_ in outline["sections"][:index] for p in s_.get("points", [])],
                                    ensure_ascii=False)[:2000] if index else "")
        + (f"\nThe previous part ended with: \"{previous_line}\" (continue naturally, no repeated greeting)."
           if previous_line else
           ("\nThis is the cold open: the first sentence, under 10 words, drops the viewer into the real turning-point moment "
            "(no greeting, no channel intro); within 3 scenes ask the 'kya hota agar' question, naming one thing in the viewer's own life that "
            "would be different."
            if whatif else
            "\nThis is the cold open: the first sentence, under 10 words, drops the viewer into a specific moment "
            "with the claim or challenges them on it (no greeting, no channel intro). Scene 1 or 2 says what the viewer personally risks or loses if they "
            "believe the claim (money, health, time, a real mistake people make); by scene 3 or 4 give one "
            "surprising fact or number that breaks what they expected, and promise a twist. Keep scenes 1 to 4 "
            "short, 12 to 20 words each, so the picture changes fast in the first 30 seconds."))
        + ("\nThis is the middle of the video, where viewers start leaving: open this part with its most "
           "surprising fact, said plainly in the first scene, then explain it."
           if total >= 4 and index == total // 2 else "")
        + (f"\nALREADY SAID in earlier parts (never repeat these facts, examples or lines; move the story "
           f"forward): {already_said}" if already_said else "")
        + ("" if index == total - 1 else
           "\nDo NOT state or hint the verdict in this part; it is revealed only once, in the finale.")
        + ("\nEnd this part with a rhetorical curiosity question the next part answers (never 'tum batao' or 'comment karo'). Never mention 'parts', 'agla hissa', "
           "'agle part mein', 'next video' or 'aage bataunga'."
           if index in (0, total - 2) else
           "\nEnd this part on its last new fact (no tease, no 'aage dekhte hain', no summary)."
           if index < total - 1 else
           ("\nThis is the finale: first finish every remaining fact and reason. Only the LAST 3 scenes may hold "
            f"the verdict: scene 3-from-last says the verdict word {outline['verdict']} once with the one-line reason, "
            "the second-last gives the takeaway, the last asks the viewer in the comments what they think would have "
            "happened. No new facts after the verdict."
            if whatif else
            "\nThis is the finale: first finish every remaining fact. Only the LAST 3 scenes may hold the verdict: "
            f"scene 3-from-last says it clearly using exactly the word {outline['verdict']} (never a different "
            "verdict, and say it once only) with the one-line reason, the second-last gives one practical action, "
            "the last asks the viewer in the comments which viral claim to check next. No new facts after the "
            "verdict, and never announce it before ('verdict sunte hain')."))
        + ("" if not whatif else REAL_WORLD_RULE if index < 2 else IMAGINED_RULE
           + (" Only the verdict's reason may use real history." if index == total - 1 else ""))
        + f"\n\nAbout {WORDS_PER_SECTION + 50} spoken words in total (never fewer than {min_words} words across "
        "all SUBTITLE lines), split into 6 to 9 scenes of about 20 to 30 words each (2 to 4 short sentences, not one long one), so the picture changes often. "
        "Every scene needs its own fresh visual idea. Every scene must tell the viewer something NEW: never repeat "
        "the claim, the hook, a question already asked, or a line from ALREADY SAID; no filler like 'chalo dekhte "
        "hain', 'ab sawaal yeh hai', 'yeh sach mein shocking hai'; no recap of earlier scenes; an app, example or "
        "fact explained once is never explained again. State facts directly with their concrete detail (app name, "
        "amount, rule, who said it); never pad with 'ek article kehta hai' or a website's name instead of the fact. "
        "Use only facts from the plan. " + NUMBERS_RULE.replace("RESEARCH NOTES", "plan's points") + " Return JSON only: {\"scenes\": [" + scene_fields() + "]}"
    )
    data = _ask_json(prompt, _check_scenes(min_words), 0.9, f"section {index + 1}")
    return data["scenes"]


MIN_SECTIONS = 4
NOTES_PER_SECTION = 2  # each part needs about two real facts, or it fills the time with repeats


def write_script(topic: str) -> dict:
    """Written in pieces (plan, then one part at a time) so every request fits free-tier size limits.
    The length follows the facts found: few facts make a shorter video instead of a padded, repetitive one."""
    wpm, per_section = words_per_minute(), words_per_section()
    planned_words = int(config.TARGET_MINUTES * wpm)
    planned_sections = max(3, round(planned_words / per_section))
    notes = gather_research(topic)
    n_sections = max(min(MIN_SECTIONS, planned_sections), min(planned_sections, len(notes) // NOTES_PER_SECTION))
    goal = planned_words if n_sections == planned_sections else n_sections * per_section
    if n_sections < planned_sections:
        log.info("Only %d research notes: planning %d parts (~%.1f min) instead of %d, to avoid padding",
                 len(notes), n_sections, goal / wpm, planned_sections)
    outline = write_outline(topic, n_sections, notes)
    # Score the alternative hooks, titles and thumbnails the outline wrote and keep the best (free rules, no AI
    # request, never raises). Done before the parts are written so they follow the picked title, and before the fact
    # check so the picks are checked like the outline's own choice.
    package_report = packaging.improve(outline, topic, notes, verdicts(), HOST)
    scenes: list[dict] = []
    for i in range(len(outline["sections"])):
        prev = scenes[-1]["subtitle"] if scenes else ""
        # Each part must carry its share of the total length floor checked by validate_script.
        min_words = int(0.72 * goal / len(outline["sections"])) + 1
        said = " ".join(sc["subtitle"] for sc in scenes)[-2500:]  # bounded so requests fit free limits
        part = write_section(outline, i, prev, min_words, said)
        for sc in part:
            sc["section"] = i  # which outline part the scene belongs to (chapters in the description use it)
        scenes.extend(part)
        log.info("Wrote part %d/%d (%d scenes so far)", i + 1, len(outline["sections"]), len(scenes))
    script = {k: outline[k] for k in ("title", "thumbnail_text", "verdict", "description", "claims")}
    script["tags"] = outline.get("tags") if isinstance(outline.get("tags"), list) else []
    script["chapters"] = [str(sec.get("chapter") or "").strip() for sec in outline["sections"]]
    script["scenes"] = scenes
    script["topic"] = topic
    script["research"] = notes
    script["target_words"] = goal
    raw_hook = outline.get("short_hook")
    hook = re.sub(r"\s+", " ", raw_hook).strip() if isinstance(raw_hook, str) else ""
    script["short_hook"] = hook if 3 <= len(hook.split()) <= 16 else ""
    script["packaging"] = package_report
    script["short_title"] = clean_short_title(outline.get("short_title"), script)
    if outline.get("short_title") and not script["short_title"]:
        log.info("Short title %r dropped (too long, repeats the title, names a verdict or adds a number); the Short "
                 "uses the long title", outline.get("short_title"))
    validate_script(script, goal)
    return script


def _scene_index(value, total: int) -> int | None:
    """Scene number from the checker: int, integral float, "5", "Scene 5". None if unusable."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        value = int(value) if value.is_integer() else None
    elif isinstance(value, str):
        m = re.search(r"\d+", value)
        value = int(m.group()) if m else None
    if isinstance(value, int) and 0 <= value < total:
        return value
    return None


REWRITE_BATCH = 5


def revise_script(script: dict, problems: list[dict]) -> dict:
    """Fix only what the fact checker flagged: the listed scenes plus title/verdict/description/claims."""
    total = len(script["scenes"])
    flagged: set[int] = set()
    unplaced = False
    for p in problems:
        raw = p.get("scene") if isinstance(p, dict) else None
        idx = _scene_index(raw, total)
        if idx is not None:
            flagged.add(idx)
        elif raw is not None:
            unplaced = True  # a scene was named but we can't tell which: check them all
    if unplaced or not problems or all(not isinstance(p, dict) for p in problems):
        flagged = set(range(total))
    new = json.loads(json.dumps(script))
    meta_keys = ("title", "thumbnail_text", "verdict", "description", "claims")
    if new.get("short_hook"):
        meta_keys += ("short_hook",)
    if new.get("short_title"):
        meta_keys += ("short_title",)
    verdict_note = ""

    def problems_for(batch: list[int] | None) -> str:
        """The problems of these scenes (None: of the video info) first, so a long list never cuts them off."""
        def mine(p) -> bool:
            idx = _scene_index(p.get("scene") if isinstance(p, dict) else None, total)
            return idx is None or (batch is not None and idx in batch)
        ordered = [p for p in problems if mine(p)] + [p for p in problems if not mine(p)]
        return json.dumps(ordered, ensure_ascii=False)[:2500] + verdict_note

    # Video info first (small request), then flagged scenes in small batches so each request fits free limits.
    info_prompt = (
        "A fact-checker found problems in a video. Correct the video info if any problem concerns it, or the verdict "
        "if the evidence demands; otherwise return it unchanged.\n\nPROBLEMS:\n" + problems_for(None)
        + "\n\nVIDEO INFO:\n" + json.dumps({k: new[k] for k in meta_keys}, ensure_ascii=False)
        + "\n\nReturn JSON only with the same keys: " + ", ".join(meta_keys) + "."
    )

    def check_info(data) -> None:
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        _check_info(data)

    info = _ask_json(info_prompt, check_info, 0.4, "info fix", max_tokens=2500)
    old_verdict = str(new["verdict"]).strip().upper()
    for k in meta_keys:
        if k in info:
            new[k] = info[k]
    new["verdict"] = new["verdict"].strip().upper()
    if "short_title" in new:
        new["short_title"] = clean_short_title(new["short_title"], new)
    if new["verdict"] != old_verdict:
        # The spoken verdict lives in the last scenes: rewrite them so the video says the new verdict too.
        flagged |= set(range(max(0, total - 6), total))
        verdict_note = (f"\nThe verdict changed from {old_verdict} to {new['verdict']}: every "
                         f"scene must now say {new['verdict']}, never {old_verdict}.")

    def complete(sc) -> bool:
        fill_tts(sc)
        return isinstance(sc, dict) and all(str(sc.get(k, "")).strip()
                                            for k in ("narration_tts", "subtitle", "image_prompt"))

    def rewrite(batch: list[int]) -> dict[int, dict]:
        """Rewrite these scenes; returns only the scenes that came back complete."""
        prompt = (
            "A fact-checker found problems. Rewrite the scenes below so every problem that concerns them is fixed: "
            "remove or correct wrong claims and soften anything not well supported. When a number, study or statistic "
            "is unsupported, REMOVE it and say the point without a number; never swap in a different number. "
            "Keep each scene's length and its attitude: soften the claim, not the voice (short sentences, a reaction, no "
            "textbook lines). "
            f"The video's verdict is {new['verdict']}.\n\nPROBLEMS:\n" + problems_for(batch)
            + "\n\nSCENES TO REWRITE (by number):\n"
            + json.dumps({str(i): new["scenes"][i] for i in batch}, ensure_ascii=False)
            + "\n\nReturn JSON only: {\"scenes\": {\"<scene number>\": " + scene_fields()
            + "}} with every scene number listed above."
        )

        def check(data) -> None:
            if not isinstance(data, dict) or not isinstance(data.get("scenes"), dict):
                raise ValueError("need 'scenes' as an object keyed by scene number")
            if not any(complete(data["scenes"].get(str(i))) for i in batch):
                raise ValueError(f"none of scenes {batch} came back complete")

        data = _ask_json(prompt, check, 0.5, "rewrite", max_tokens=3000)
        return {i: data["scenes"][str(i)] for i in batch if complete(data["scenes"].get(str(i)))}

    order = sorted(flagged)
    for start in range(0, len(order), REWRITE_BATCH):
        batch = order[start:start + REWRITE_BATCH]
        try:
            fixed = rewrite(batch)
        except AIError as exc:
            log.warning("Rewrite of scenes %s failed (%s); trying them one at a time", batch, str(exc)[:150])
            fixed = {}
        for i in batch:
            if i in fixed:
                continue
            try:
                fixed.update(rewrite([i]))
            except AIError as exc:
                # Keep the original scene; the fact check runs again and flags it if it is still wrong.
                log.warning("Scene %d could not be rewritten (%s); keeping it for the next fact check", i,
                            str(exc)[:150])
        for i, sc in fixed.items():
            section = new["scenes"][i].get("section")
            new["scenes"][i] = {k: str(sc[k]) for k in ("narration_tts", "subtitle", "image_prompt")}
            if section is not None:
                new["scenes"][i]["section"] = section
            new["scenes"][i]["on_screen_text"] = str(sc.get("on_screen_text") or "")
    validate_script(new, target_words(new))
    return new


def clean_short_title(value, script: dict) -> str:
    """The Short's own title, or "" (the upload package then reuses the long title). Dropped when it is too long,
    repeats the long title, names a verdict or brings a number the long title and the hook don't have, since it is
    not fact-checked on its own."""
    text = packaging.tidy(str(value or "").replace("#", ""))
    if not text or len(text) > 70 or len(text.split()) < 3:
        return ""
    title = str(script.get("title", ""))
    if text.lower() == title.strip().lower():
        return ""
    # Words that state an answer. SACH and SHAYAD are left out: "sach mein" and "shayad" are everyday words. An
    # either/or pair ("Myth ya sach?") names verdict words without answering, so only the pair is blanked: "Myth ya
    # sach? Pura MYTH hai" still states MYTH.
    upper = f" {re.sub(r'[^A-Z ]', ' ', text.upper())} "
    answers = ("MYTH", "AADHA SACH", "MUMKIN THA", "NAMUMKIN", "POSSIBLE", "UNLIKELY", "IMPOSSIBLE", "FAKE", "SCAM",
               "JHOOTH", "JHOOTA", "JHOOTHA")
    upper = re.sub(r" (?:" + "|".join(answers + ("SACH", "REAL", "TRUE", "FALSE", "FACT", "SHAYAD", "MUMKIN"))
                   + r")(?: HAI| H| HE| THA)? +(?:YA|OR) +[A-Z]+ ", "  ", upper)
    if any(f" {v} " in upper for v in answers):
        return ""
    known = set(re.findall(r"\d+", title + " " + str(script.get("short_hook", ""))))
    if any(n not in known for n in re.findall(r"\d+", text)):
        return ""
    return text


_THUMB_VERDICT_TAIL = re.compile(
    r"(?:^|(?<=[?!.]))\s*(?:" + "|".join(sorted(VERDICTS + WHATIF_VERDICTS + EN_WHATIF_VERDICTS + ("FAKE", "JHOOTH"),
                                               key=len, reverse=True)) + r")\s*[!.]*$", re.I)


def thumbnail_words(text: str) -> str:
    """Thumbnail text without a verdict stamp at the end ("7 DIN ME? MYTH" -> "7 DIN ME?"), so the picture asks the
    question instead of answering it. A question that only names a verdict word ("SACH YA JHOOTH?") stays."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    cut = _THUMB_VERDICT_TAIL.sub("", text).strip()
    return cut or text


def clean_overlay(value) -> str:
    """On-screen text: short, single line, upper case. Anything too long to read at a glance is dropped."""
    text = packaging.tidy(value).upper()
    if re.search(r"[\u0900-\u097F]", text):
        return ""  # Hindi letters in the big overlay font come out garbled (e.g. "Rोज")
    if re.search(r"\b(SOON|NEXT|AAGE|AGLE)\b", text):
        return ""  # teaser overlays ("VERDICT SOON") promise instead of telling
    if not text or len(text.split()) > 4 or len(text) > 24:
        return ""
    return text


def word_count(script: dict) -> int:
    return sum(len(s.get("subtitle", "").split()) for s in script.get("scenes", []))


def target_words(script: dict | None = None) -> int:
    """Planned spoken words: set per script by write_script (fewer facts -> shorter video), else from TARGET_MINUTES."""
    planned = (script or {}).get("target_words")
    if isinstance(planned, int) and planned > 0:
        return planned
    return int(config.TARGET_MINUTES * words_per_minute())


def validate_script(script, target_words: int) -> None:
    if not isinstance(script, dict):
        raise ValueError("script is not a JSON object")
    for key in ("title", "description", "scenes", "claims", "verdict", "thumbnail_text"):
        if not script.get(key):
            raise ValueError(f"missing field '{key}'")
    scenes = script["scenes"]
    if not isinstance(scenes, list) or len(scenes) < 8:
        raise ValueError("too few scenes")
    for i, s in enumerate(scenes):
        if not isinstance(s, dict):
            raise ValueError(f"scene {i} is not an object")
        for key in ("narration_tts", "subtitle", "image_prompt"):
            if not str(s.get(key, "")).strip():
                raise ValueError(f"scene {i} missing '{key}'")
        s["on_screen_text"] = clean_overlay(s.get("on_screen_text"))
    words = word_count(script)
    if words < 0.7 * target_words:
        raise ValueError(f"script too short ({words} words, need about {target_words})")
    if not isinstance(script.get("tags"), list):
        script["tags"] = []
