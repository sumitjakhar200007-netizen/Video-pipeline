"""Automatic fact check. Evidence comes from free web search (Tavily with a free key, else keyless engines), Wikipedia, news and PubMed; the AI judges
the script against it in small parts. Rejects the video when claims cannot be backed."""
from __future__ import annotations

import html
import json
import logging
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote, urlparse

import requests

from . import config
from .aiutil import AIError, extract_json  # base error: also covers LLMError and JSON parse errors
from .lint import VERDICT_ZONE, fix_overlays, lint_script
from .llm import generate
from .numcheck import check_numbers
from .script import _scene_index, revise_script

log = logging.getLogger(__name__)

CHECKER_SYSTEM = """You are a strict, independent fact-checker for an Indian myth-busting YouTube channel.
Judge every claim against the EVIDENCE provided and well-established knowledge (government and regulator sites, WHO, peer-reviewed research, established news outlets).
You fail a claim if it is false, exaggerated, missing important context, cites a study or number that the evidence does not support, or could cause harm if a viewer acted on it.
You also fail the script if its overall verdict does not match the evidence.
The video is told as a short story with a recurring character (""" + config.env("HOST_CHARACTER", "Bunty") + """). Story moments are NOT factual claims: what the character sees, feels, plans, says or does, rhetorical questions, and the claim or ad being tested (as long as the video tests it rather than endorses it). Never fail those for accuracy.
Quality rules you DO fail: a scene that contradicts another scene of the video (including dates, years, decades and the order of events); a scene that repeats a fact or example already explained elsewhere in the video; a scene that states as fact something an earlier problem said was wrong; a study result the evidence does not state; teaser or filler lines ("ab hum dekhte hain", "aage dekhenge", "verdict soon", "agle part mein"); a scene that only reads out a headline or says "X published an article titled ..." instead of a fact; a verdict that is too strong (e.g. MYTH when part of the claim is true). Also fail a scene that drifts away from the claim being tested (e.g. general facts about an ingredient, its plant, or its other health uses when the claim is about grey hair) and a scene that says again a point already made, even in other words.
Only fail real-world facts the video states as true: numbers, prices, payouts, studies, laws, statistics, named organisations, health or money effects. A made-up example number is fine only if it is clearly framed as an example or as what the ad/rumour claims."""

WHATIF_CHECKER_SYSTEM = """You are a strict, independent history fact-checker for an Indian alternate-history ("what if") YouTube channel.
The video first tells what really happened, then imagines a different timeline. Imagined events are allowed ONLY when clearly framed as imagination ("shayad", "ho sakta tha", "is timeline mein", "kalpana karo").
Judge every REAL-history statement (events, dates, numbers, people, quotes) against the EVIDENCE provided and well-established history (standard references, encyclopedias, archives, established news outlets).
Fail: any wrong or unsupported real-history fact or invented quote; any imagined event stated as if it really happened; content that blames or mocks a religion, caste, region or community, glorifies violence, or takes sides between today's political parties.
Also fail the script if its plausibility verdict (MUMKIN THA / SHAYAD / NAMUMKIN) is clearly unreasonable given the real history.
Quality rules you also fail: a scene that contradicts another scene (dates, years, decades, ages, the order of events, someone dead in one scene and acting in a later one); a scene that repeats something already said; teaser or filler lines ("twist aapka intezaar kar raha hai", "ant tak rahen", "aage dekhenge"); a line that makes no sense; the verdict said anywhere except the last few scenes, or new facts after it."""


EN_WHATIF_CHECKER_SYSTEM = """You are a strict, independent fact-checker for an English "What If You..." YouTube channel.
The viewer is the main character of a hypothetical scenario; the video follows what would happen over time. Imagined story events are allowed ONLY when they follow from the real facts and are framed as the scenario ("you would probably", "in this scenario", "likely").
Judge every REAL fact the video states (science, numbers, records, studies, real cases, history) against the EVIDENCE provided and well-established knowledge (peer-reviewed research, NASA, WHO, encyclopedias, established news outlets).
Fail: any wrong or unsupported real fact, number or study; an imagined outcome stated as proven fact; a consequence that contradicts the science given; anything that presents a dangerous act as safe or a good idea; mocking any group of people.
Also fail the script if its reality-check verdict (POSSIBLE / UNLIKELY / IMPOSSIBLE) is clearly wrong.
Quality rules you also fail: a scene that contradicts another scene (times, ages, numbers, the order of events); a scene that repeats something already said; teaser or filler lines ("stay tuned", "coming up", "wait until the end"); a line that makes no sense; the verdict said anywhere except the last few scenes, or new facts after it."""


def checker_system() -> str:
    if config.FORMAT == "whatif_en":
        return EN_WHATIF_CHECKER_SYSTEM
    return WHATIF_CHECKER_SYSTEM if config.FORMAT == "whatif" else CHECKER_SYSTEM
MIN_EVIDENCE = 3


class FactCheckFailed(RuntimeError):
    """The check could not be done (no evidence, AI unavailable). Not the topic's fault."""


class ContentRejected(FactCheckFailed):
    """The script itself kept failing the check."""


class NotEnoughResearch(ContentRejected):
    """Web search found too few relevant facts to make an honest video on this topic."""


def _ddg(query: str) -> list[dict]:
    """One keyless web search (the ddgs package asks several search engines). Empty when every engine refused."""
    try:
        from ddgs import DDGS

        rows = DDGS(timeout=20).text(query, region="in-en", max_results=4)
    except Exception as exc:  # noqa: BLE001 - search backends fail in many ways
        log.warning("Web search failed for %r: %s", query[:60], str(exc)[:150])
        return []
    # Brave sometimes hides the real address behind its own "/go/v1/..." link. Such a page can't be opened or named as
    # a source, so it does not count as a result (the search is then asked again).
    found = [{"title": r.get("title", ""), "url": r["href"], "snippet": r.get("body", "")}
             for r in rows or [] if str(r.get("href") or "").startswith(("http://", "https://"))]
    if rows and not found:
        log.warning("Web search for %r gave %d results without a real link", query[:60], len(rows))
    return found


TAVILY_API = "https://api.tavily.com/search"
_tavily_off = False  # set for the rest of the run once the key is refused or its free credits are used up


def _tavily(query: str) -> list[dict]:
    """Web search through Tavily's free plan (1,000 searches a month, no card). Skipped without TAVILY_API_KEY."""
    global _tavily_off
    key = config.env("TAVILY_API_KEY")
    if not key or _tavily_off:
        return []
    try:
        r = requests.post(TAVILY_API, timeout=30, headers={"Authorization": f"Bearer {key}"},
                          json={"query": query[:380], "max_results": 4, "search_depth": "basic"})
        if r.status_code in (401, 403, 432, 433):  # bad key, or the plan's limit is reached
            _tavily_off = True
        r.raise_for_status()
        rows = r.json().get("results") or []
        return [{"title": str(x.get("title") or ""), "url": x["url"], "snippet": str(x.get("content") or "")}
                for x in rows if x.get("url")]
    except (requests.RequestException, ValueError, AttributeError, TypeError) as exc:
        log.warning("Tavily search failed for %r: %s", query[:60], str(exc)[:150])
        return []


# On GitHub's shared machines only one keyless engine (Brave) answers, and it refuses many requests (HTTP 429). On
# 25 Dec 2026 it refused 11 of 18 searches and the run had nothing to write from, so an empty search is asked again.
SEARCH_RETRY_WAITS = (15, 30)
SEARCH_WAIT_BUDGET = 600  # seconds of waiting for a whole run, so a dead search cannot use up the job's time
_search_waited = 0


def _web(query: str) -> list[dict]:
    """Tavily when its key is set, else the keyless search with a few spaced retries."""
    global _search_waited
    rows = _tavily(query) or _ddg(query)
    for wait in SEARCH_RETRY_WAITS:
        if rows or _search_waited + wait > SEARCH_WAIT_BUDGET:
            break
        _search_waited += wait
        time.sleep(wait)
        rows = _ddg(query)
    return rows


WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKI_HEADERS = {"User-Agent": "myth-buster-factcheck/1.1 (open-source video pipeline)"}


def _wiki_get(params: dict) -> dict:
    """Wikipedia API call with a short back-off, because shared CI machines often get HTTP 429."""
    for attempt in range(3):
        r = requests.get(WIKI_API, timeout=20, headers=WIKI_HEADERS, params={**params, "format": "json"})
        if r.status_code == 429 and attempt < 2:
            time.sleep(4 * (attempt + 1))
            continue
        r.raise_for_status()
        return r.json()
    return {}


def _wiki(query: str) -> list[dict]:
    try:
        hits = _wiki_get({"action": "query", "list": "search", "srsearch": query[:250], "srlimit": 2}
                         ).get("query", {}).get("search", [])
    except (requests.RequestException, ValueError) as exc:
        log.warning("Wikipedia search failed: %s", exc)
        return []
    rows = [{"title": h["title"], "url": "https://en.wikipedia.org/wiki/" + quote(h["title"].replace(" ", "_")),
             "snippet": html.unescape(re.sub(r"<[^>]+>", "", h.get("snippet", "")))} for h in hits]
    if rows:
        # Search snippets are a few words; the article introduction gives the checker real facts to compare.
        try:
            pages = _wiki_get({"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1,
                               "exchars": 700, "titles": "|".join(r["title"] for r in rows)}
                              ).get("query", {}).get("pages", {})
            intro = {p.get("title"): p.get("extract", "") for p in pages.values()}
            for row in rows:
                if intro.get(row["title"]):
                    row["snippet"] = intro[row["title"]]
        except (requests.RequestException, ValueError, AttributeError) as exc:
            log.warning("Wikipedia extracts failed: %s", exc)
    return rows


_search_cache: dict[str, list[dict]] = {}


NEWS_RSS = "https://news.google.com/rss/search"
PUBMED = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _news(query: str, limit: int = 4) -> list[dict]:
    """Google News headlines (keyless RSS): real Indian news on scams, warnings and regulator action."""
    try:
        r = requests.get(NEWS_RSS, params={"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"}, timeout=20)
        r.raise_for_status()
        items = ET.fromstring(r.content).findall("./channel/item")[:limit]
    except (requests.RequestException, ET.ParseError) as exc:
        log.warning("News search failed for %r: %s", query[:60], str(exc)[:150])
        return []
    rows = []
    for it in items:
        title = (it.findtext("title") or "").strip()
        source = (it.findtext("source") or "").strip()
        date = (it.findtext("pubDate") or "")[:16]
        if title and it.findtext("link"):
            rows.append({"title": title, "url": it.findtext("link").strip(),
                         "snippet": f"News headline ({source}, {date}): {title}", "headline": True})
    return rows


def _pubmed(query: str, limit: int = 3) -> list[dict]:
    """PubMed abstracts (keyless) for health and remedy claims."""
    try:
        ids = requests.get(f"{PUBMED}/esearch.fcgi", timeout=20, params={
            "db": "pubmed", "term": query, "retmax": limit, "sort": "relevance", "retmode": "json"}
        ).json().get("esearchresult", {}).get("idlist", [])
        if not ids:
            return []
        time.sleep(0.4)  # 3 requests a second without a key
        root = ET.fromstring(requests.get(f"{PUBMED}/efetch.fcgi", timeout=30, params={
            "db": "pubmed", "id": ",".join(ids), "retmode": "xml"}).content)
    except (requests.RequestException, ValueError, ET.ParseError) as exc:
        log.warning("PubMed search failed for %r: %s", query[:60], str(exc)[:150])
        return []
    rows = []
    for art in root.findall(".//PubmedArticle"):
        pmid = art.findtext(".//PMID") or ""
        title = "".join(art.find(".//ArticleTitle").itertext()) if art.find(".//ArticleTitle") is not None else ""
        abstract = " ".join("".join(a.itertext()) for a in art.findall(".//AbstractText"))
        if pmid and abstract:
            rows.append({"title": f"PubMed: {title.strip()}", "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                         "snippet": abstract.strip()[:900]})
    return rows


def _search(query: str) -> list[dict]:
    """Web search + Wikipedia + news headlines, all combined. Cached for the run, so later fact-check rounds see the
    same evidence (and do not spend another minute re-searching)."""
    key = query.strip().lower()
    if key not in _search_cache:
        _search_cache[key] = _web(query) + _wiki(query) + _news(query)
        time.sleep(2.0)
    return [dict(r) for r in _search_cache[key]]


def _health_search(query: str) -> list[dict]:
    key = "pubmed:" + query.strip().lower()
    if key not in _search_cache:
        _search_cache[key] = _pubmed(query)
    return [dict(r) for r in _search_cache[key]]


# Pages that match a search word but never hold facts (dictionaries, game portals, app store front pages).
JUNK_DOMAINS = ("merriam-webster.com", "dictionary.cambridge.org", "collinsdictionary.com", "thesaurus.com",
                "dictionary.com", "vocabulary.com", "wiktionary.org", "poki.com", "crazygames.com", "playhop.com",
                "play.google.com", "apps.apple.com", "youtube.com", "facebook.com", "instagram.com", "pinterest.")
STOPWORDS = {"the", "and", "for", "you", "are", "can", "how", "why", "not", "its", "has", "was", "what", "when", "where", "which", "with", "that", "this", "from", "into", "your", "their", "about",
             "does", "really", "actually", "real", "fake", "true", "india", "indian", "best", "list", "guide"}


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3 and w not in STOPWORDS}


def is_relevant(row: dict, query: str) -> bool:
    """Cheap first filter: not a junk site, and the page shares a real word with the query.
    (The model-based filter in script.py then keeps only notes with concrete facts.)"""
    host = urlparse(row.get("url", "")).netloc.lower()
    if any(d in host for d in JUNK_DOMAINS):
        return False
    want = _content_words(query)
    have = _content_words(f"{row.get('title', '')} {row.get('snippet', '')}")
    return bool(want & have)


def research(queries: list[str], max_items: int = 20, health_queries: list[str] | None = None) -> list[dict]:
    """Evidence gathered BEFORE writing, so the writer only uses facts it can back up.
    health_queries also search PubMed (study abstracts) for health and remedy claims."""
    notes: list[dict] = []
    seen: set[str] = set()
    dropped = {"off-topic": 0, "headline": 0, "too short": 0}
    jobs = [(q, _health_search) for q in (health_queries or [])] + [(q, _search) for q in queries]
    for q, find in jobs:
        if not str(q).strip():
            continue
        for row in find(str(q)):
            if row["url"] in seen or urlparse(row["url"]).scheme not in ("http", "https") or not row["snippet"].strip():
                continue
            seen.add(row["url"])
            if not is_relevant(row, str(q)):
                dropped["off-topic"] += 1
                continue
            if row.get("headline") or len(row["snippet"].split()) < 25:
                # a headline or a one-liner is not a fact the writer can explain
                dropped["headline" if row.get("headline") else "too short"] += 1
                continue
            notes.append({"title": row["title"], "url": row["url"], "snippet": row["snippet"][:600]})
        if len(notes) >= max_items:
            break
    log.info("Research before writing: %d notes from %d queries (dropped: %s): %s",
             len(notes), len(jobs), ", ".join(f"{n} {why}" for why, n in dropped.items()), " | ".join(n["title"][:50] for n in notes))
    return notes[:max_items]


def gather_evidence(script: dict, max_items: int = 20) -> list[dict]:
    """The writer's research notes first, then search results for the script's own claims."""
    evidence: list[dict] = []
    seen: set[str] = set()

    def add(row: dict) -> None:
        if row.get("url") in seen or urlparse(str(row.get("url", ""))).scheme not in ("http", "https"):
            return
        seen.add(row["url"])
        evidence.append({"title": row.get("title", ""), "url": row["url"], "snippet": row.get("snippet", ""),
                         "id": f"E{len(evidence) + 1}"})

    for row in script.get("research") or []:
        if isinstance(row, dict):
            add(row)
    queries = [str(c) for c in script.get("claims", [])[:12]] + [str(script.get("topic", ""))]
    for q in queries:
        if len(evidence) >= max_items:
            break
        if q.strip():
            for row in _search(q):
                add(row)
    log.info("Collected %d evidence snippets", len(evidence))
    return evidence[:max_items]


SCENES_PER_CHECK = 10
MAX_DROPPED_SCENES = 3   # the last resort cuts at most this many scenes (and at most 10% of them)
KEEP_OPENING_SCENES = 3  # the hook is never cut


# The what-if checker sees which world each scene is in. On 26 Dec a video passed that told the imagined change as fact
# in its opening, and real results of the reforms inside the timeline where the reforms never happened.
WORLDS = {"real": " (REAL HISTORY)", "imagined": " (CHANGED TIMELINE)", "finale": " (CHANGED TIMELINE, THEN VERDICT)"}
WORLD_RULE = ("\nThe label after each scene number says which world it is in. Fail a REAL HISTORY scene that tells the "
              "imagined change as something that happened. Fail a CHANGED TIMELINE scene that tells a real event or a "
              "real result of the event that did not happen in this timeline, that describes India just as it really "
              "is, or that has no framing words (shayad, ho sakta tha, is timeline mein). In the last part the verdict "
              "may give real history as its reason.")


def _prompt(script: dict, evidence: list[dict], start: int, end: int) -> str:
    from .script import scene_world

    rows = []
    for i in range(start, end):
        sc = script["scenes"][i]
        world = WORLDS.get(scene_world(script, i), "")
        row = f"[{i}]{world} SPOKEN: {sc['narration_tts']}\n    SUBTITLE: {sc['subtitle']}"
        if sc.get("on_screen_text"):
            row += f"\n    ON-SCREEN TEXT: {sc['on_screen_text']}"
        rows.append(row)
    ev = "\n".join(f"{e['id']}: {e['title']} | {e['url']}\n   {e['snippet'][:350]}" for e in evidence)
    others = [f"[{i}] {sc['subtitle'][:140]}" for i, sc in enumerate(script["scenes"]) if not start <= i < end]
    rest = ""
    for row in others:  # bounded so the request fits free limits
        if len(rest) + len(row) > 4500:
            break
        rest += row + "\n"
    first = start == 0
    info = (f"TITLE: {script.get('title')}\nTHUMBNAIL TEXT: {script.get('thumbnail_text')}\n"
            + (f"SHORT HOOK (first line of the Short): {script['short_hook']}\n" if script.get("short_hook") else "")
            + f"DESCRIPTION: {script.get('description')}\n") if first else ""
    return (
        f"TOPIC: {script.get('topic', '')}\nVERDICT GIVEN: {script.get('verdict')}\n{info}\n"
        "CLAIMS OF THE WHOLE VIDEO:\n" + json.dumps(script["claims"], ensure_ascii=False)
        + f"\n\nSCENES {start} to {end - 1} (the video has {len(script['scenes'])} scenes):\n" + "\n".join(rows)
        + ("\n\nREST OF THE VIDEO (only to spot contradictions and repeats; do not report problems in these "
           "scenes):\n" + rest if rest else "")
        + "\n\nEVIDENCE (search results):\n" + ev
        + (WORLD_RULE if any(scene_world(script, i) for i in range(start, end)) else "")
        + "\n\nCheck everything factual in these scenes"
        + (", the title, the thumbnail text and the description" if first else "")
        + ". Skip story moments and the claim being tested; check only real-world facts stated as true. "
        "Fail any specific number, study or statistic stated as fact that the evidence does not support, any scene whose "
        "SPOKEN, SUBTITLE and ON-SCREEN TEXT lines say different facts or numbers"
        + (", and a misleading title or thumbnail" if first else "")
        + ". Reply with JSON only:\n"
        '{"pass": true or false, "problems": [{"scene": <scene number or null for title/description>, '
        '"claim": "...", "issue": "...", "fix": "..."}], '
        '"sources": ["ids of the EVIDENCE items that support the checked facts, e.g. E1"]}\n'
        "pass is true only if there are zero problems."
    )


JSON_RETRIES = 3  # a model sometimes replies with broken JSON (e.g. an unescaped quote); ask again


def _ask_checker(prompt: str, system: str | None = None):
    """One fact-check request. Retries when the reply is not valid JSON instead of failing the whole run."""
    last = ""
    for attempt in range(JSON_RETRIES):
        ask = prompt if attempt == 0 else (
            prompt + "\n\nYour previous reply was not valid JSON. Reply again with ONE valid JSON object only: "
            "escape any double quotes inside strings, no text outside the JSON.")
        try:
            res = generate(ask, system=system or checker_system(), json_mode=True,
                           temperature=0.1 + 0.2 * attempt, max_tokens=2000)
        except AIError as exc:
            raise FactCheckFailed(f"Fact check unavailable: {exc}") from exc
        try:
            return extract_json(res.text)
        except AIError as exc:
            last = str(exc)[:300]
            log.warning("Fact checker reply was not valid JSON (try %d/%d, %s/%s): %s",
                        attempt + 1, JSON_RETRIES, res.provider, res.model, res.text[-200:])
    raise FactCheckFailed(f"Fact checker kept replying with invalid JSON: {last}")


def _check(script: dict, starts: set[int] | None = None) -> tuple[dict, list[dict], bool]:
    """Checks the script in parts (all parts, or only the parts starting at `starts`).
    Returns (combined verdict, sources [{title,url}], grounded)."""
    evidence = gather_evidence(script)
    grounded = len(evidence) >= MIN_EVIDENCE
    if config.FACTCHECK_REQUIRE_GROUNDING and not grounded:
        raise FactCheckFailed(f"Web search returned too little evidence ({len(evidence)} results)")
    by_id = {e["id"]: e for e in evidence}
    combined = {"pass": True, "problems": []}
    sources: list[dict] = []
    total = len(script["scenes"])
    for start in range(0, total, SCENES_PER_CHECK):
        end = min(total, start + SCENES_PER_CHECK)
        if starts is not None and start not in starts:
            continue  # this part passed before and was not rewritten
        verdict = _ask_checker(_prompt(script, evidence, start, end))
        if not isinstance(verdict, dict):
            raise FactCheckFailed("Fact checker returned an unexpected format")
        if verdict.get("pass") is not True:
            combined["pass"] = False
            combined.setdefault("failed_parts", []).append(start)
        raw = verdict.get("problems") or []
        combined["problems"].extend(raw if isinstance(raw, list) else [raw])
        cited = verdict.get("sources") or []
        for item in cited if isinstance(cited, list) else []:
            key = item if isinstance(item, str) else (item.get("id") if isinstance(item, dict) else None)
            e = by_id.get(str(key).strip()) if key else None
            if e and all(s["url"] != e["url"] for s in sources):
                sources.append({"title": e["title"] or urlparse(e["url"]).netloc, "url": e["url"]})
    return combined, sources[:8], grounded


def _number_problems(script: dict, judged: dict) -> list[dict]:
    """Numbers the source pages don't back up. The searches are cached, so this sees the checker's evidence."""
    if not config.FACTCHECK_OPEN_SOURCES:
        return []
    return check_numbers(script, lambda: gather_evidence(script), _ask_checker, judged)


def _parts_to_recheck(problems: list[dict], failed_parts: list[int], total: int) -> set[int] | None:
    """Which parts to check again after a rewrite. None means all of them."""
    if not problems:
        return None  # revise_script rewrites every scene in this case
    parts = {p - p % SCENES_PER_CHECK for p in failed_parts}
    for prob in problems:
        raw = prob.get("scene")
        if raw is None:
            parts.add(0)  # title, thumbnail or description: checked with the first part
            continue
        idx = _scene_index(raw, total)
        if idx is None:
            return None
        parts.add(idx - idx % SCENES_PER_CHECK)
    return parts


def fact_check_loop(script: dict) -> tuple[dict, dict]:
    """Returns (final_script, report). Raises ContentRejected if the script never passes,
    or FactCheckFailed if the check itself could not run.
    After a rewrite only the parts that had problems are checked again, to save free AI requests. When the rewrites
    run out, the script gets one last rewrite and one check of the whole script before it is rejected."""
    history = []
    all_sources: list[dict] = []
    grounded_any = False
    starts: set[int] | None = None
    judged_numbers: dict = {}  # results of the number check, so each line is only asked about once
    unfixed: dict[tuple[int, str], str] = {}  # (scene, subtitle) -> issue, for every scene a check ever flagged
    last_chance_used = False
    out_of_time = False
    round_minutes = 0.0  # the longest rewrite-and-check round so far, to stop before one would pass the deadline
    # Rounds: FACTCHECK_MAX_REWRITES rewrites, one final full check after a partial pass, and one last-chance
    # rewrite plus its full check (see below).
    for round_no in range(config.FACTCHECK_MAX_REWRITES + 3):
        round_start = config.minutes_since_start()
        total = len(script["scenes"])
        fix_overlays(script)
        verdict, sources, grounded = _check(script, starts)
        grounded_any = grounded_any or grounded
        for src in sources:
            if all(src["url"] != s["url"] for s in all_sources):
                all_sources.append(src)
        raw_problems = verdict.get("problems") or []
        if not isinstance(raw_problems, list):
            raw_problems = [raw_problems]
        problems = [p if isinstance(p, dict) else {"issue": str(p)} for p in raw_problems]
        # A scene whose text is unchanged since the AI checker flagged it is still a problem, even if a later
        # (partial or final) check misses it.
        for p in problems:
            idx = _scene_index(p.get("scene"), total)
            if idx is not None:
                unfixed.setdefault((idx, script["scenes"][idx]["subtitle"].strip()), str(p.get("issue", ""))[:300])
        flagged_now = {_scene_index(p.get("scene"), total) for p in problems}
        for i, sc in enumerate(script["scenes"]):
            issue = unfixed.get((i, sc["subtitle"].strip()))
            if issue and i not in flagged_now:
                problems.append({"scene": i, "issue": "[still not fixed] " + issue})
        # Rule-based checks run on the whole script every round and can't be talked out of a failure.
        problems += lint_script(script)
        problems += _number_problems(script, judged_numbers)
        passed = verdict.get("pass") is True and not problems
        history.append({"round": round_no, "passed": passed, "problems": problems,
                        "parts_checked": "all" if starts is None else sorted(starts)})
        log.info("Fact check round %d: %s (%d problems)", round_no, "PASS" if passed else "FAIL", len(problems))
        if passed and starts is not None:
            # Only the rewritten parts were checked: confirm with one full check, so nothing flagged earlier
            # (or broken by a rewrite elsewhere) slips through.
            log.info("Partial check passed; running a final check of the whole script")
            starts = None
            continue
        if passed:
            if not all_sources:
                raise FactCheckFailed("Fact check passed but cited no usable sources")
            return script, {"grounded": grounded_any, "rounds": history, "sources": all_sources[:8]}
        now = config.minutes_since_start()
        round_minutes = max(round_minutes, now - round_start)
        # A rewrite takes about as long as a check, so the next round needs about twice the longest check so far.
        if now + 2 * round_minutes > config.FACTCHECK_DEADLINE_MINUTES:
            log.warning("%.0f minutes used; no more rewrites, so the video can still finish in time", now)
            out_of_time = True
            break
        if round_no >= config.FACTCHECK_MAX_REWRITES:
            if last_chance_used:
                break
            # The rewrites ran out: give the script one last rewrite and one more whole-script check instead of
            # throwing away the topic (and the day's video). 16 Dec: the rewrites fixed every part, then the final
            # whole-script check found one contradiction between scenes and nothing was left to fix it.
            last_chance_used = True
            log.info("Rewrites used up; one last rewrite and a check of the whole script")
            script = revise_script(script, problems)
            starts = None
            continue
        script = revise_script(script, problems)
        starts = _parts_to_recheck(problems, verdict.get("failed_parts", []), total)
        if starts is not None and (len(script["scenes"]) != total
                                   or starts >= set(range(0, total, SCENES_PER_CHECK))):
            starts = None  # every part changed anyway: a full check
    # Last resort: when the only problems left sit in a few middle scenes, cut those scenes and check the whole
    # script once more, instead of losing the topic and the day's video (15 Dec: 4 problems in 2 scenes).
    dropped = _drop_flagged_scenes(script, history[-1]["problems"])
    # It needs one whole-script check; allow it a little past the deadline (it can save the day's video), not more.
    if dropped is not None and config.minutes_since_start() + round_minutes > config.FACTCHECK_DEADLINE_MINUTES + 10:
        log.warning("No time left to cut scenes and check the script again")
        dropped = None
    if dropped is not None:
        script, gone = dropped
        log.info("Cutting scene(s) %s, which still had problems, and checking the whole script again", gone)
        fix_overlays(script)
        verdict, sources, grounded = _check(script, None)
        grounded_any = grounded_any or grounded
        for src in sources:
            if all(src["url"] != s["url"] for s in all_sources):
                all_sources.append(src)
        raw = verdict.get("problems") or []
        problems = [p if isinstance(p, dict) else {"issue": str(p)} for p in (raw if isinstance(raw, list) else [raw])]
        problems += lint_script(script)
        problems += _number_problems(script, judged_numbers)
        passed = verdict.get("pass") is True and not problems
        history.append({"round": len(history), "passed": passed, "problems": problems, "parts_checked": "all",
                        "dropped_scenes": gone})
        log.info("Check after cutting scenes: %s (%d problems)", "PASS" if passed else "FAIL", len(problems))
        if passed and not all_sources:
            raise FactCheckFailed("Fact check passed but cited no usable sources")
        if passed:
            return script, {"grounded": grounded_any, "rounds": history, "sources": all_sources[:8],
                            "dropped_scenes": gone}
    if out_of_time:
        # A time problem, not a bad topic: FactCheckFailed doesn't mark the topic as failed.
        raise FactCheckFailed("Ran out of time to fix the script: "
                              + json.dumps(history[-1]["problems"], ensure_ascii=False)[:1500])
    raise ContentRejected(
        "Script still has problems after rewrites: " + json.dumps(history[-1]["problems"], ensure_ascii=False)[:1500]
    )


def _drop_flagged_scenes(script: dict, problems: list[dict]) -> tuple[dict, list[int]] | None:
    """A copy of the script without the scenes the problems point at, or None when cutting is not safe: a problem
    that names no scene (title, description, verdict), more than 3 scenes (or 10% of them), or a scene in the
    opening hook or the verdict at the end."""
    total = len(script["scenes"])
    flagged = set()
    for p in problems:
        idx = _scene_index(p.get("scene"), total)
        if idx is None:
            return None
        flagged.add(idx)
    limit = min(MAX_DROPPED_SCENES, max(1, total // 10))
    if not flagged or len(flagged) > limit:
        return None
    if any(i < KEEP_OPENING_SCENES or i >= total - VERDICT_ZONE for i in flagged):
        return None
    new = json.loads(json.dumps(script))
    new["scenes"] = [sc for i, sc in enumerate(new["scenes"]) if i not in flagged]
    return new, sorted(flagged)
