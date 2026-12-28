"""Offline tests: run with `python -m pytest -q`."""
import json
import re

import pytest
from PIL import Image

from pipeline import aiutil, config, factcheck, images, lint, llm, main, publish, script, video
from pipeline.llm import LLMResult



REAL_WIKI = factcheck._wiki  # the autouse fixture stubs it out
REAL_LINT = lint.lint_script  # stubbed too: the fake scripts in most tests are one word repeated


@pytest.fixture(autouse=True)
def _reset_cloudflare_neurons(monkeypatch):
    monkeypatch.setattr(llm, "_cf_neurons_used", 0.0)
    monkeypatch.setattr(llm, "_slow", set())
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY"):  # optional fast services; tests set them only when they need them
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(factcheck, "_search_cache", {})
    # No real network in tests: each test patches the search backends it needs.
    monkeypatch.setattr(factcheck, "_wiki", lambda q: [])
    monkeypatch.setattr(factcheck, "_news", lambda q: [])
    monkeypatch.setattr(factcheck, "_pubmed", lambda q: [])
    monkeypatch.setattr(factcheck, "lint_script", lambda s: [])
    monkeypatch.setattr(lint, "lint_script", lambda s: [])

def make_script(n=40, words=12):
    sub = " ".join(["shabd"] * words)
    return {
        "title": "Test <title>", "thumbnail_text": "SACH YA MYTH", "verdict": "MYTH",
        "description": "desc", "tags": ["a", "b"], "claims": ["c1"],
        "scenes": [{"narration_tts": "नमस्ते test", "subtitle": sub, "image_prompt": "stick figure"} for _ in range(n)],
    }


def test_extract_json_variants():
    assert aiutil.extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert aiutil.extract_json('Here you go: {"a": [1, 2]} thanks') == {"a": [1, 2]}
    with pytest.raises(aiutil.AIError):
        aiutil.extract_json("no json here")


def test_validate_script():
    s = make_script()
    script.validate_script(s, 400)
    with pytest.raises(ValueError):
        script.validate_script(make_script(n=40, words=2), 400)  # too short
    bad = make_script()
    bad["scenes"][3]["subtitle"] = " "
    with pytest.raises(ValueError):
        script.validate_script(bad, 100)
    with pytest.raises(ValueError):
        script.validate_script([], 100)


def test_pick_topic_queue(tmp_path, monkeypatch):
    f = tmp_path / "topics.txt"
    f.write_text("# comment\nDone topic\nNew topic\n", encoding="utf-8")
    monkeypatch.setattr(config, "TOPICS_FILE", f)
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", None)
    assert script.pick_topic([{"topic": "done topic"}]) == "New topic"
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", "Forced")
    assert script.pick_topic([]) == "Forced"


def test_chunk_and_ass(tmp_path):
    chunks = video.chunk_subtitle("Ek do teen, char paanch chhe saat aath nau das gyarah. Bas")
    assert all(len(c.split()) <= 9 for c in chunks)
    assert " ".join(chunks).split() == "Ek do teen, char paanch chhe saat aath nau das gyarah. Bas".split()
    p = tmp_path / "s.ass"
    video.write_ass("Hello {bad} \\N text", 5.0, p)
    body = p.read_text(encoding="utf-8")
    assert "{bad}" not in body and "Dialogue" in body
    last = [l for l in body.splitlines() if l.startswith("Dialogue")][-1]
    assert last.split(",")[2] == "0:00:05.00"


def test_ts_format():
    assert video._ts(3725.456) == "1:02:05.46"


def test_fit_frame_keeps_square_whole():
    sq = Image.new("RGB", (1024, 1024), (250, 248, 242))
    out = images.fit_frame(sq)
    assert out.size == (1920, 1080)
    wide = images.fit_frame(Image.new("RGB", (1344, 768), "white"))
    assert wide.size == (1920, 1080)
    # A square keeps its middle three quarters (heads stay) and the sides are not flat bars.
    marked = Image.new("RGB", (1024, 1024), (255, 255, 255))
    marked.paste((255, 0, 0), (0, 0, 1024, 100))       # top strip, inside the trimmed eighth
    marked.paste((0, 0, 255), (0, 140, 1024, 200))     # just below the trim line, must survive
    out = images.fit_frame(marked)
    assert out.size == (1920, 1080)
    centre = [out.getpixel((960, y)) for y in range(0, 1080, 4)]
    assert (0, 0, 255) in centre and (255, 0, 0) not in centre


def test_upload_text_cleaning():
    tags = publish._tags(["x" * 50] * 30 + ["a,b"])
    assert sum(len(t) + 1 for t in tags) <= 480
    desc = publish.build_description(make_script(), [{"title": "WHO", "url": "https://who.int"}, {"title": "site", "url": ""}])
    assert "<" not in desc and "https://who.int" in desc and "- site" in desc


EVIDENCE = [{"title": "WHO", "url": "https://who.int/x", "snippet": "s"},
            {"title": "RBI", "url": "https://rbi.org.in/y", "snippet": "s"},
            {"title": "NIH", "url": "https://nih.gov/z", "snippet": "s"}]


@pytest.fixture
def web_evidence(monkeypatch):
    monkeypatch.setattr(factcheck, "_ddg", lambda q: [dict(e) for e in EVIDENCE])
    monkeypatch.setattr(factcheck.time, "sleep", lambda s: None)


def test_factcheck_rewrite_then_pass(monkeypatch, web_evidence):
    replies = iter([
        LLMResult(json.dumps({"pass": False, "problems": [{"claim": "c1", "issue": "wrong", "fix": "x"}]})),
        LLMResult(json.dumps({"pass": True, "problems": [], "sources": ["E1", "E9", {"id": "E2"}]})),
    ])
    monkeypatch.setattr(factcheck, "generate", lambda *a, **k: next(replies))
    monkeypatch.setattr(factcheck, "revise_script", lambda s, p: {**s, "verdict": "AADHA SACH"})
    final, report = factcheck.fact_check_loop(make_script(n=10))
    assert final["verdict"] == "AADHA SACH"
    assert report["sources"] == [{"title": "WHO", "url": "https://who.int/x"}, {"title": "RBI", "url": "https://rbi.org.in/y"}]
    assert [r["passed"] for r in report["rounds"]] == [False, True]


def test_factcheck_blocks_without_evidence(monkeypatch):
    monkeypatch.setattr(config, "FACTCHECK_REQUIRE_GROUNDING", True)
    monkeypatch.setattr(factcheck, "_ddg", lambda q: [])
    monkeypatch.setattr(factcheck, "_wiki", lambda q: [])
    monkeypatch.setattr(factcheck.time, "sleep", lambda s: None)
    monkeypatch.setattr(factcheck, "generate", lambda *a, **k: pytest.fail("should not call the model"))
    with pytest.raises(factcheck.FactCheckFailed) as err:
        factcheck.fact_check_loop(make_script())
    assert not isinstance(err.value, factcheck.ContentRejected)


def test_passed_without_cited_sources_is_not_trusted(monkeypatch, web_evidence):
    monkeypatch.setattr(factcheck, "generate", lambda *a, **k: LLMResult('{"pass": true, "problems": [], "sources": ["E99"]}'))
    with pytest.raises(factcheck.FactCheckFailed):
        factcheck.fact_check_loop(make_script())


def test_factcheck_gives_up(monkeypatch, web_evidence):
    monkeypatch.setattr(factcheck, "generate", lambda *a, **k: LLMResult(
        '{"pass": false, "problems": [{"claim": "c", "issue": "i", "fix": "f"}]}'))
    monkeypatch.setattr(factcheck, "revise_script", lambda s, p: s)
    with pytest.raises(factcheck.ContentRejected):
        factcheck.fact_check_loop(make_script())



def _scripted_checks(monkeypatch, verdicts):
    """Fake checker that returns `verdicts` in order; records the parts each check covered and the rewrites."""
    seen = {"starts": [], "rewrites": 0}
    feed = iter(verdicts)

    def fake_check(sc, starts=None):
        seen["starts"].append(None if starts is None else sorted(starts))
        try:
            v = next(feed)
        except StopIteration:
            pytest.fail("checked more times than the loop allows")
        return v, [{"title": "WHO", "url": "https://who.int/x"}], True

    def fake_revise(sc, problems):
        seen["rewrites"] += 1
        return {**sc, "scenes": [{**x, "subtitle": x["subtitle"] + " r"} for x in sc["scenes"]]}

    monkeypatch.setattr(factcheck, "_check", fake_check)
    monkeypatch.setattr(factcheck, "revise_script", fake_revise)
    monkeypatch.setattr(factcheck, "lint_script", lambda sc: [])
    monkeypatch.setattr(config, "FACTCHECK_MAX_REWRITES", 4)
    return seen


def _bad(scene=1):
    return {"pass": False, "problems": [{"scene": scene, "issue": "contradicts scene 21"}], "failed_parts": [30]}


GOOD = {"pass": True, "problems": []}


def test_factcheck_last_chance_fixes_final_check(monkeypatch):
    """16 Dec replay: partial checks fail 3 times, then pass, then the final whole-script check finds one
    contradiction with no rewrite left. One last rewrite and whole-script check now saves the video."""
    seen = _scripted_checks(monkeypatch, [_bad(5), _bad(32), _bad(32), GOOD, _bad(32), GOOD])
    final, report = factcheck.fact_check_loop(make_script(n=40))
    assert [r["passed"] for r in report["rounds"]] == [False, False, False, True, False, True]
    assert seen["starts"][3] is not None and seen["starts"][4] is None and seen["starts"][5] is None
    assert seen["rewrites"] == 4  # 3 normal rewrites + the last chance
    assert final["scenes"][0]["subtitle"].endswith(" r r r r")


def test_factcheck_last_chance_is_used_once(monkeypatch):
    """Worst case: the 4th rewrite's partial check passes, the final check fails, the last chance fails too."""
    seen = _scripted_checks(monkeypatch, [_bad(), _bad(), _bad(), _bad(), GOOD, _bad(), _bad()])
    with pytest.raises(factcheck.ContentRejected, match="contradicts scene 21"):
        factcheck.fact_check_loop(make_script(n=40))
    assert len(seen["starts"]) == 7 == config.FACTCHECK_MAX_REWRITES + 3
    assert seen["rewrites"] == 5 and seen["starts"][-1] is None and seen["starts"][-2] is None


def test_factcheck_last_chance_after_failed_partial_check(monkeypatch):
    """Rewrites run out on a failed partial check: the last chance is checked on the whole script."""
    seen = _scripted_checks(monkeypatch, [_bad(), _bad(), _bad(), _bad(), _bad(), GOOD])
    final, report = factcheck.fact_check_loop(make_script(n=40))
    assert seen["starts"][4] is not None and seen["starts"][5] is None and seen["rewrites"] == 5
    assert report["rounds"][-1]["parts_checked"] == "all"


def test_factcheck_last_chance_rejects_when_still_failing(monkeypatch):
    """Rewrites run out on a failed partial check and the last chance fails: rejected after 6 checks."""
    seen = _scripted_checks(monkeypatch, [_bad()] * 6)
    with pytest.raises(factcheck.ContentRejected):
        factcheck.fact_check_loop(make_script(n=40))
    assert len(seen["starts"]) == 6 and seen["rewrites"] == 5


def test_factcheck_first_check_pass_needs_no_rewrite(monkeypatch):
    seen = _scripted_checks(monkeypatch, [GOOD])
    final, report = factcheck.fact_check_loop(make_script(n=40))
    assert seen["rewrites"] == 0 and len(report["rounds"]) == 1


def test_factcheck_last_chance_with_no_rewrites_configured(monkeypatch):
    seen = _scripted_checks(monkeypatch, [_bad(), GOOD])
    monkeypatch.setattr(config, "FACTCHECK_MAX_REWRITES", 0)
    final, report = factcheck.fact_check_loop(make_script(n=40))
    assert seen["rewrites"] == 1 and seen["starts"] == [None, None]


def test_factcheck_last_chance_keeps_unfixed_scene_rule(monkeypatch):
    """A last-chance rewrite that leaves the flagged scene unchanged still fails, even if the checker misses it.
    (Scene 1 is in the opening hook, so the cut-scenes last resort can't save it.)"""
    seen = _scripted_checks(monkeypatch, [_bad(1)] * 5 + [GOOD])
    monkeypatch.setattr(factcheck, "revise_script", lambda sc, problems: sc)
    with pytest.raises(factcheck.ContentRejected, match="still not fixed"):
        factcheck.fact_check_loop(make_script(n=40))

def test_full_run_mocked(tmp_path, monkeypatch):
    """Whole pipeline with fake AI replies, drawn images, silent audio."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "data" / "history.json")
    monkeypatch.setattr(config, "FAILED_TOPICS_FILE", tmp_path / "data" / "failed.json")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", "Test topic")
    monkeypatch.setattr(config, "TARGET_MINUTES", 0.5)
    monkeypatch.setattr(config, "MAX_FALLBACK_IMAGE_SHARE", 1.0)
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(config, "IMAGE_PROVIDERS", [])
    s = make_script(n=8, words=12)
    monkeypatch.setattr(script, "write_script", lambda topic: {**s, "topic": topic})
    monkeypatch.setattr(factcheck, "fact_check_loop",
                        lambda sc: (sc, {"grounded": True, "rounds": [], "sources": [{"title": "WHO", "url": "https://who.int"}]}))

    # silent audio instead of Edge TTS
    from pipeline import tts
    monkeypatch.setattr(tts, "_speak", None)
    real_synth = tts.synthesize

    def synth(scenes, out_dir):
        monkeypatch.setattr(config, "OFFLINE_TEST", True)
        try:
            return real_synth(scenes, out_dir)
        finally:
            monkeypatch.setattr(config, "OFFLINE_TEST", False)

    monkeypatch.setattr(main, "synthesize", synth)
    assert main.run() == 0
    out = tmp_path / "out"
    assert (out / "video.mp4").exists() and (out / "thumbnail.jpg").exists()
    details = (out / "upload_details.txt").read_text(encoding="utf-8")
    assert "TITLE:" in details and "https://who.int" in details and "<" not in details
    assert (out / "short.mp4").exists() and "#shorts" in details and "short.mp4" in details
    hist = json.loads((tmp_path / "data" / "history.json").read_text(encoding="utf-8"))
    assert hist[0]["topic"] == "Test topic"
    report = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert report["status"] == "ready to upload" and report["minutes"] > 0.3


def test_full_run_blocks_short_video(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "FAILED_TOPICS_FILE", tmp_path / "failed.json")
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", "T")
    monkeypatch.setattr(config, "TARGET_MINUTES", 30)
    monkeypatch.setattr(config, "MAX_FALLBACK_IMAGE_SHARE", 1.0)
    monkeypatch.setattr(config, "IMAGE_PROVIDERS", [])
    s = make_script(n=8, words=12)
    monkeypatch.setattr(script, "write_script", lambda topic: {**s, "topic": topic})
    monkeypatch.setattr(factcheck, "fact_check_loop", lambda sc: (sc, {"sources": [{"title": "x", "url": ""}]}))
    from pipeline import tts
    monkeypatch.setattr(main, "synthesize", lambda scenes, out_dir: [(p, d) for p, d in _silent_all(tts, scenes, out_dir)])
    assert main.run() == 1
    report = json.loads((tmp_path / "out" / "run.json").read_text(encoding="utf-8"))
    assert "rejected" in report["error"]
    assert not (tmp_path / "out" / "upload_details.txt").exists()
    assert not (tmp_path / "history.json").exists()


def _silent_all(tts, scenes, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, _ in enumerate(scenes):
        p = out_dir / f"s{i}.mp3"
        tts._silent(3.0, p)
        yield p, tts.media_duration(p)


def test_pass_must_be_real_true(monkeypatch, web_evidence):
    monkeypatch.setattr(factcheck, "generate", lambda *a, **k: LLMResult(
        '{"pass": "false", "problems": ["claim X is wrong"]}'))
    monkeypatch.setattr(factcheck, "revise_script", lambda s, p: s)
    with pytest.raises(factcheck.FactCheckFailed):
        factcheck.fact_check_loop(make_script())


def test_factcheck_prompt_includes_spoken_text_and_title(monkeypatch, web_evidence):
    seen = {}

    def fake(prompt, **k):
        seen["p"] = prompt
        return LLMResult('{"pass": true, "problems": [], "sources": ["E1"]}')

    monkeypatch.setattr(factcheck, "generate", fake)
    factcheck.fact_check_loop(make_script(n=10))
    assert "नमस्ते" in seen["p"] and "Test <title>" in seen["p"] and "SACH YA MYTH" in seen["p"]
    assert "https://rbi.org.in/y" in seen["p"]


def test_failed_topic_skipped_after_limit(tmp_path, monkeypatch):
    f = tmp_path / "topics.txt"
    f.write_text("Bad topic\nGood topic\n", encoding="utf-8")
    monkeypatch.setattr(config, "TOPICS_FILE", f)
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", None)
    assert script.pick_topic([], {"bad topic": 1}) == "Bad topic"
    assert script.pick_topic([], {"bad topic": 2}) == "Good topic"


def test_topic_fallback_on_bad_reply(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TOPICS_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", None)
    replies = iter([LLMResult("[1,2]"), LLMResult('{"topic": "Fresh"}')])
    monkeypatch.setattr(script, "generate", lambda *a, **k: next(replies))
    assert script.pick_topic([]) == "Fresh"


def test_image_circuit_breaker(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "IMAGE_PROVIDERS", ["pollinations"])
    monkeypatch.setattr(config, "IMAGE_DELAY_SECONDS", 0)
    def boom(p, s):
        raise images.ImageFailed("down")
    monkeypatch.setitem(images.PROVIDERS, "pollinations", boom)
    with pytest.raises(images.TooManyImageFailures):
        images.generate_images([{"image_prompt": "x"}] * 10, tmp_path, 1, max_fallbacks=2)


def test_description_byte_cap():
    sc = make_script()
    sc["description"] = "क" * 3000
    assert len(publish.build_description(sc, []).encode("utf-8")) <= 4900


def test_dry_run_does_not_mark_topic_done(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(config, "FAILED_TOPICS_FILE", tmp_path / "failed.json")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", "T")
    monkeypatch.setattr(config, "TARGET_MINUTES", 0.3)
    monkeypatch.setattr(config, "MAX_FALLBACK_IMAGE_SHARE", 1.0)
    monkeypatch.setattr(config, "IMAGE_PROVIDERS", [])
    monkeypatch.setattr(config, "DRY_RUN", True)
    s = make_script(n=8, words=12)
    monkeypatch.setattr(script, "write_script", lambda topic: {**s, "topic": topic})
    monkeypatch.setattr(factcheck, "fact_check_loop", lambda sc: (sc, {"sources": [{"title": "x", "url": ""}]}))
    from pipeline import tts
    monkeypatch.setattr(main, "synthesize", lambda scenes, out_dir: list(_silent_all(tts, scenes, out_dir)))
    assert main.run() == 0
    assert (tmp_path / "out" / "video.mp4").exists()
    assert not (tmp_path / "history.json").exists()


def test_factcheck_failure_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(config, "FAILED_TOPICS_FILE", tmp_path / "failed.json")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", None)
    f = tmp_path / "topics.txt"
    f.write_text("Shaky claim\n", encoding="utf-8")
    monkeypatch.setattr(config, "TOPICS_FILE", f)
    monkeypatch.setattr(script, "write_script", lambda topic: {**make_script(), "topic": topic})
    def fail(sc):
        raise factcheck.ContentRejected("nope")
    monkeypatch.setattr(factcheck, "fact_check_loop", fail)
    assert main.run() == 1
    assert json.loads((tmp_path / "failed.json").read_text()) == {"shaky claim": 1}

    def outage(sc):
        raise factcheck.FactCheckFailed("quota")
    monkeypatch.setattr(factcheck, "fact_check_loop", outage)
    assert main.run() == 1
    assert json.loads((tmp_path / "failed.json").read_text()) == {"shaky claim": 1}  # outages do not count


def _fake_llm(monkeypatch, handler):
    """handler(prompt) -> python object returned as JSON text."""
    monkeypatch.setattr(script, "gather_research", lambda topic: [])
    monkeypatch.setattr(script, "generate", lambda prompt, **k: LLMResult(json.dumps(handler(prompt))))


def _scene(word="shabd", n=10):
    return {"narration_tts": "नमस्ते " + word, "subtitle": " ".join([word] * n), "image_prompt": "stick figure"}


def test_write_script_in_parts(monkeypatch):
    monkeypatch.setattr(config, "TARGET_MINUTES", 4)  # 560 words -> 4 sections of 150
    calls = []

    def handler(prompt):
        calls.append(prompt)
        if "Plan a long video" in prompt:
            return {"title": "T", "thumbnail_text": "X", "verdict": "MYTH", "description": "d", "tags": ["a"],
                    "claims": ["c"], "sections": [{"heading": f"h{i}", "points": ["p"]} for i in range(4)]}
        return {"scenes": [_scene(n=30) for _ in range(5)]}

    _fake_llm(monkeypatch, handler)
    s = script.write_script("topic")
    assert len(calls) == 5 and len(s["scenes"]) == 20 and s["topic"] == "topic"
    assert "This is the cold open" in calls[1] and "previous part ended" in calls[2]
    assert "This is the finale" in calls[4] and "curiosity question" in calls[1]
    assert "on its last new fact" in calls[2] and "curiosity question" in calls[3]
    assert "Do NOT state or hint the verdict" in calls[1] and "Do NOT state or hint the verdict" not in calls[4]
    assert "FACTS ALREADY COVERED" in calls[3] and "FACTS ALREADY COVERED" not in calls[1]
    assert "RESEARCH NOTES: none found" in calls[0] and "NUMBERS RULE" in calls[1] and s["research"] == []


def test_few_notes_make_a_shorter_video_not_a_padded_one(monkeypatch):
    monkeypatch.setattr(config, "TARGET_MINUTES", 9)  # 1260 words -> 8 planned parts
    notes = [{"title": f"n{i}", "url": f"https://x.org/{i}", "snippet": "fact"} for i in range(10)]
    sections_asked = []

    def handler(prompt):
        if "Plan a long video" in prompt:
            n = int(re.search(r"exactly (\d+) items", prompt).group(1))
            sections_asked.append(n)
            return {"title": "T", "thumbnail_text": "X", "verdict": "MYTH", "description": "d", "tags": ["a"],
                    "claims": ["c"], "sections": [{"heading": f"h{i}", "points": [f"p{i}"]} for i in range(n)]}
        return {"scenes": [_scene(n=30) for _ in range(5)]}

    _fake_llm(monkeypatch, handler)
    monkeypatch.setattr(script, "gather_research", lambda topic: notes)
    s = script.write_script("topic")
    assert sections_asked == [5] and s["target_words"] == 5 * script.WORDS_PER_SECTION
    assert script.target_words(s) == 750 and script.target_words({}) == 1260


def test_research_drops_junk_and_refuses_thin_topics(monkeypatch):
    junk = {"title": "SHARE Definition & Meaning", "url": "https://www.merriam-webster.com/dictionary/share",
            "snippet": "share apps internet earn"}
    offtopic = {"title": "Cinema of India", "url": "https://en.wikipedia.org/wiki/Cinema_of_India",
                "snippet": "Indian films are made in many languages."}
    good = {"title": "Bandwidth sharing apps", "url": "https://x.org/b",
            "snippet": "Apps that pay users for sharing internet bandwidth pay very little."}
    q = "apps that pay for sharing internet bandwidth"
    assert not factcheck.is_relevant(junk, q) and not factcheck.is_relevant(offtopic, q)
    assert factcheck.is_relevant(good, q)
    monkeypatch.setattr(factcheck, "_ddg", lambda q: [junk, offtopic, good])
    monkeypatch.setattr(factcheck.time, "sleep", lambda s: None)
    replies = iter([LLMResult('{"queries": ["%s"]}' % q), LLMResult('{"keep": [0]}')])
    monkeypatch.setattr(script, "generate", lambda prompt, **k: next(replies))
    with pytest.raises(factcheck.NotEnoughResearch):
        script.gather_research("Internet share karke paise")


def test_news_and_pubmed_parsing(monkeypatch):
    rss = (b'<?xml version="1.0"?><rss><channel><title>x</title><item><title>RBI warns about fake earning apps</title>'
           b'<link>https://news.example/a</link><pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate>'
           b'<source url="https://toi.in">Times of India</source></item></channel></rss>')
    abstracts = (b'<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID><Article><ArticleTitle>Amla and '
                 b'hair</ArticleTitle><Abstract><AbstractText>No trial showed grey hair reversal.</AbstractText>'
                 b'</Abstract></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>')

    class R:
        def __init__(self, content=b"", js=None):
            self.content, self._js = content, js

        def raise_for_status(self):
            pass

        def json(self):
            return self._js

    def get(url, params=None, timeout=None, **k):
        if "news.google" in url:
            return R(rss)
        if "esearch" in url:
            return R(js={"esearchresult": {"idlist": ["123"]}})
        return R(abstracts)

    monkeypatch.undo()  # use the real parsers
    monkeypatch.setattr(factcheck.requests, "get", get)
    monkeypatch.setattr(factcheck.time, "sleep", lambda s: None)
    news = factcheck._news("earning apps")
    assert news[0]["url"] == "https://news.example/a" and "Times of India" in news[0]["snippet"]
    med = factcheck._pubmed("amla hair")
    assert med == [{"title": "PubMed: Amla and hair", "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
                    "snippet": "No trial showed grey hair reversal."}]


def test_short_opens_with_hook(monkeypatch, tmp_path):
    from pipeline import shorts
    rendered = []
    monkeypatch.setattr(shorts, "_render", lambda i, img, aud, dur, sc, work: rendered.append((i, sc["subtitle"]))
                        or tmp_path / f"c{i}.mp4")
    monkeypatch.setattr(shorts, "_run", lambda *a, **k: None)
    scenes = [{"subtitle": f"s{i}"} for i in range(30)]
    audios = [(tmp_path / f"a{i}.mp3", 8.0) for i in range(30)]
    hook = {"audio": tmp_path / "h.mp3", "duration": 4.0, "subtitle": "MYTH! Zyada tar apps ₹50 bhi nahi dete",
            "overlay": "MYTH"}
    shorts.make_short([tmp_path / "i.png"] * 30, audios, scenes, tmp_path, tmp_path / "short.mp4", hook)
    assert rendered[0] == (9999, hook["subtitle"])
    total = 4.0 + shorts.TAIL_PAD + sum(8.0 + shorts.TAIL_PAD for _ in rendered[1:])
    assert total <= shorts.MAX_SECONDS


def test_overlay_drops_hindi_letters():
    assert script.clean_overlay("₹500 Rोज?") == "" and script.clean_overlay("₹500 ROZ?") == "₹500 ROZ?"


def test_verdict_change_rewrites_the_ending(monkeypatch):
    base = make_script(n=12)
    base["target_words"] = 200
    rewritten = []

    def handler(prompt):
        if "VIDEO INFO" in prompt:
            return {k: base[k] for k in ("title", "thumbnail_text", "description", "claims")} | {"verdict": "AADHA SACH"}
        nums = [int(n) for n in re.findall(r'"(\d+)": \{', prompt.split("SCENES TO REWRITE")[1])]
        rewritten.extend(nums)
        assert "every scene must now say AADHA SACH" in prompt
        return {"scenes": {str(i): {"narration_tts": "नया", "subtitle": "naya " * 30, "image_prompt": "x"} for i in nums}}

    _fake_llm(monkeypatch, handler)
    new = script.revise_script(base, [{"scene": 2, "issue": "verdict too strong"}])
    assert new["verdict"] == "AADHA SACH" and {2, 6, 7, 8, 9, 10, 11} <= set(rewritten)


def test_research_notes_reach_outline_and_fact_check(monkeypatch):
    monkeypatch.setattr(factcheck, "_ddg", lambda q: [{"title": f"T {q}", "url": f"https://x.org/{q.replace(' ', '_')}",
                                                       "snippet": f"fact about {q} " + "with enough detail " * 8}])
    monkeypatch.setattr(factcheck.time, "sleep", lambda s: None)
    replies = iter([LLMResult('{"queries": ["earning apps scam", "rbi warning apps", "reward apps payout", '
                              '"cash apps fraud", "apps withdrawal limit"]}'), LLMResult('{"keep": [0, 1, 2, 3, 4]}')])
    monkeypatch.setattr(script, "generate", lambda prompt, **k: next(replies))
    notes = script.gather_research("Paise kamane wale apps")
    assert [n["url"] for n in notes][:2] == ["https://x.org/earning_apps_scam", "https://x.org/rbi_warning_apps"]
    assert len(notes) == 5
    assert "fact about earning apps scam" in script._notes_block(notes)
    calls = []
    monkeypatch.setattr(factcheck, "_ddg", lambda q: calls.append(q) or [])
    monkeypatch.setattr(factcheck, "_wiki", lambda q: [])
    ev = factcheck.gather_evidence({"research": notes, "claims": ["earning apps scam"], "topic": "t"})
    assert ev[0]["id"] == "E1" and ev[0]["url"] == notes[0]["url"] and len(ev) == len(notes)
    assert "earning apps scam" not in calls  # cached from the research step, not searched again


def test_short_section_is_retried(monkeypatch):
    replies = iter([{"scenes": [_scene(n=5)]}, {"scenes": [_scene(n=40) for _ in range(4)]}])
    _fake_llm(monkeypatch, lambda p: next(replies))
    outline = {"title": "T", "verdict": "MYTH", "sections": [{"heading": "h", "points": []}]}
    assert len(script.write_section(outline, 0, "")) == 4


def test_revise_only_flagged_scenes(monkeypatch):
    monkeypatch.setattr(config, "TARGET_MINUTES", 1)
    base = make_script(n=12, words=15)
    seen = {}

    def handler(prompt):
        if "VIDEO INFO" in prompt:
            return {"title": "New title", "thumbnail_text": "X", "verdict": "aadha sach", "description": "desc",
                    "claims": ["c1"]}
        seen["p"] = prompt
        return {"scenes": {"3": _scene("fixed", 15)}}

    _fake_llm(monkeypatch, handler)
    new = script.revise_script(base, [{"scene": 3, "claim": "c", "issue": "i", "fix": "f"}])
    assert new["scenes"][3]["subtitle"].startswith("fixed") and {k: v for k, v in new["scenes"][2].items() if k != "on_screen_text"} == base["scenes"][2]
    assert new["title"] == "New title" and new["verdict"] == "AADHA SACH" and new["description"] == base["description"]
    assert base["scenes"][3]["subtitle"].startswith("shabd")  # original untouched


def test_factcheck_runs_in_parts(monkeypatch, web_evidence):
    prompts = []

    def fake(prompt, **k):
        prompts.append(prompt)
        return LLMResult('{"pass": true, "problems": [], "sources": ["E1"]}')

    monkeypatch.setattr(factcheck, "generate", fake)
    factcheck.fact_check_loop(make_script(n=45))
    assert len(prompts) == 5
    assert "\nTITLE:" in prompts[0] and "\nTITLE:" not in prompts[1] and "[44]" in prompts[4]


def test_factcheck_any_part_failing_fails(monkeypatch, web_evidence):
    import itertools
    replies = itertools.cycle(['{"pass": true, "problems": [], "sources": ["E1"]}',
                               '{"pass": false, "problems": [{"scene": 25, "issue": "x"}]}'])
    monkeypatch.setattr(factcheck, "generate", lambda *a, **k: LLMResult(next(replies)))
    got = {}
    monkeypatch.setattr(factcheck, "revise_script", lambda s, p: got.setdefault("p", p) and s)
    with pytest.raises(factcheck.ContentRejected):
        factcheck.fact_check_loop(make_script(n=30))
    assert got["p"][0]["scene"] == 25


class _Resp:
    def __init__(self, code, payload=None, text="", headers=None):
        self.status_code, self._payload, self.text, self.headers = code, payload, text, headers or {}

    def json(self):
        return self._payload


def test_llm_falls_back_across_providers(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDERS", "openrouter,cerebras,cloudflare")
    monkeypatch.setenv("CEREBRAS_API_KEY", "g")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODELS", "m1")
    monkeypatch.setenv("CEREBRAS_MODELS", "big")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append((url, json["model"]))
        if "openrouter" in url:
            return _Resp(429, text="Rate limit exceeded: free-models-per-day")
        return _Resp(200, {"choices": [{"message": {"content": '{"ok": 1}'}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    res = llm.generate("hi", json_mode=True)
    assert res.provider == "cerebras" and res.text == '{"ok": 1}'
    assert calls[0][1] == "m1" and calls[1][1] == "big"
    # openrouter is now marked dead for the rest of the run
    calls.clear()
    llm.generate("again")
    assert all("cerebras" in c[0] for c in calls)


def test_llm_no_keys(monkeypatch):
    for k in ("CEREBRAS_API_KEY", "OPENROUTER_API_KEY", "CF_API_TOKEN", "CF_ACCOUNT_ID", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(llm.LLMError, match="No AI provider is set up"):
        llm.generate("x")


def test_default_chain_is_free_only(monkeypatch):
    for k in ("CEREBRAS_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("CF_API_TOKEN", "t")
    monkeypatch.setenv("CF_ACCOUNT_ID", "a")
    assert llm.available_providers() == ["cloudflare", "openrouter"]
    assert set(llm.PROVIDERS) == {"openrouter", "cerebras", "cloudflare", "groq", "gemini"}
    assert "gpt-oss-20b" not in llm.PROVIDERS["cloudflare"].default_models


def test_cloudflare_text_stops_at_neuron_budget(monkeypatch):
    for k in ("CEREBRAS_API_KEY", "OPENROUTER_API_KEY", "LLM_PROVIDERS", "CLOUDFLARE_MODELS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CF_API_TOKEN", "t")
    monkeypatch.setenv("CF_ACCOUNT_ID", "a")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    monkeypatch.setattr(llm, "_cf_neurons_used", 0.0)
    monkeypatch.setattr(llm, "CF_TEXT_NEURON_BUDGET", 500.0)
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(url)
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 10000, "completion_tokens": 3000}})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("a").provider == "cloudflare"   # ~523 neurons used
    with pytest.raises(llm.LLMError, match="free quota is used up"):
        llm.generate("b")
    assert len(calls) == 1


def test_llm_drops_json_mode_if_unsupported(monkeypatch):
    for k in ("OPENROUTER_API_KEY", "CEREBRAS_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CEREBRAS_API_KEY", "g")
    monkeypatch.setenv("CEREBRAS_MODELS", "m")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    bodies = []

    def post(url, headers=None, json=None, timeout=None):
        bodies.append(dict(json))
        if "response_format" in json:
            return _Resp(400, text="response_format json_object is not supported")
        return _Resp(200, {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("x", json_mode=True).text == "{}"
    assert "response_format" in bodies[0] and "response_format" not in bodies[1]


def test_bad_json_reply_is_retried(monkeypatch):
    replies = iter(["sorry, here is <think>no json", json.dumps({"scenes": [_scene(n=40) for _ in range(4)]})])
    monkeypatch.setattr(script, "generate", lambda prompt, **k: LLMResult(next(replies)))
    outline = {"title": "T", "verdict": "MYTH", "sections": [{"heading": "h", "points": []}]}
    assert len(script.write_section(outline, 0, "")) == 4


def test_outline_rejects_string_sections_and_wrong_count():
    good = {"title": "T", "thumbnail_text": "X", "verdict": "myth", "description": "d", "claims": ["c"],
            "sections": [{"heading": f"h{i}"} for i in range(8)]}
    check = script._check_outline(7)
    check(good)
    assert len(good["sections"]) == 7 and good["verdict"] == "MYTH"
    for bad in ({**good, "sections": ["a", "b", "c", "d", "e", "f", "g"]},
                {**good, "sections": [{"heading": "h"}] * 4},
                {**good, "verdict": "MAYBE"},
                {**good, "claims": "one long string"}):
        with pytest.raises(ValueError):
            check(json.loads(json.dumps(bad)))


@pytest.mark.parametrize("raw,expected", [(3, 3), (3.0, 3), ("3", 3), ("Scene 3", 3), (" 2 ", 2), ("--1", 1),
                                          ("²", None), (True, None), (None, None), (-1, None), (99, None), (2.5, None)])
def test_scene_index_parsing(raw, expected):
    assert script._scene_index(raw, 10) == expected


def test_revise_all_scenes_when_index_unusable(monkeypatch):
    monkeypatch.setattr(config, "TARGET_MINUTES", 1)
    base = make_script(n=12, words=15)
    batches = []

    def handler(prompt):
        if "VIDEO INFO" in prompt:
            return {k: base[k] for k in ("title", "thumbnail_text", "verdict", "description", "claims")}
        nums = json.loads(prompt.split("SCENES TO REWRITE (by number):\n")[1].split("\n\nReturn JSON")[0])
        batches.append(sorted(int(k) for k in nums))
        return {"scenes": {k: _scene("new", 15) for k in nums}}

    _fake_llm(monkeypatch, handler)
    new = script.revise_script(base, [{"scene": "somewhere", "issue": "x"}])
    assert sum(len(b) for b in batches) == 12 and max(len(b) for b in batches) <= script.REWRITE_BATCH
    assert all(sc["subtitle"].startswith("new") for sc in new["scenes"])


def test_gpt_oss_requests_low_reasoning(monkeypatch):
    for k in ("OPENROUTER_API_KEY", "CEREBRAS_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CEREBRAS_API_KEY", "g")
    monkeypatch.setenv("CEREBRAS_MODELS", "openai/gpt-oss-120b")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    bodies = []

    def post(url, headers=None, json=None, timeout=None):
        bodies.append(dict(json))
        return _Resp(200, {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    llm.generate("x")
    assert bodies[0]["reasoning_effort"] == "low"


def test_openrouter_ranking_skips_tiny_and_prefers_known_good():
    ids = ["liquid/lfm-3-1.7b:free", "google/gemma-4-31b-it:free", "inclusionai/ling-3.2-flash:free",
           "meta-llama/llama-3.3-70b-instruct:free", "openai/gpt-oss-120b:free", "qwen/qwen3-4b:free",
           "deepseek/deepseek-chat-v3.1:free", "someone/mystery-model:free"]
    ranked = llm._rank_openrouter(ids)
    assert ranked[:3] == ["openai/gpt-oss-120b:free", "deepseek/deepseek-chat-v3.1:free",
                          "meta-llama/llama-3.3-70b-instruct:free"]
    assert "liquid/lfm-3-1.7b:free" not in ranked and "qwen/qwen3-4b:free" not in ranked
    assert ranked.index("someone/mystery-model:free") < ranked.index("google/gemma-4-31b-it:free")
    assert llm._size_billions("google/gemma-4-26b-a4b-it") == 26
    assert llm._size_billions("qwen/qwen3-235b-a22b") == 235
    assert llm._size_billions("moonshotai/kimi-k2") is None


def _openrouter_only(monkeypatch, models):
    for k in ("CEREBRAS_API_KEY", "CEREBRAS_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODELS", models)
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)


def test_openrouter_starts_with_room_to_answer(monkeypatch):
    """17 Dec: answers cut off at 8000 were each asked again at 16000 (minutes lost), so OpenRouter starts at 16000."""
    _openrouter_only(monkeypatch, "m1")
    bodies = []

    def post(url, headers=None, json=None, timeout=None):
        bodies.append(dict(json))
        return _Resp(200, {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("x", max_tokens=3500).text == "{}"
    assert [b["max_tokens"] for b in bodies] == [16000]
    assert bodies[0]["reasoning"] == {"effort": "low"}


def test_cut_off_answer_retried_with_more_tokens(monkeypatch):
    for k in ("OPENROUTER_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CEREBRAS_API_KEY", "c")
    monkeypatch.setenv("CEREBRAS_MODELS", "m1")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    bodies = []

    def post(url, headers=None, json=None, timeout=None):
        bodies.append(dict(json))
        if json["max_tokens"] < 5000:
            return _Resp(200, {"choices": [{"message": {"content": "{\"a\""}, "finish_reason": "length"}]})
        return _Resp(200, {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("x", max_tokens=3500).text == "{}"
    assert [b["max_tokens"] for b in bodies] == [3500, 7000]


def test_upstream_rate_limit_moves_on_fast(monkeypatch):
    _openrouter_only(monkeypatch, "busy,good")
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(json["model"])
        if json["model"] == "busy":
            return _Resp(429, text="busy is temporarily rate-limited upstream. Please retry shortly")
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("x").model == "good"
    assert calls == ["busy", "busy", "good"]


def test_openrouter_daily_limit_stops_whole_provider(monkeypatch):
    _openrouter_only(monkeypatch, "a,b,c")
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(json["model"])
        return _Resp(429, text="Rate limit exceeded: free-models-per-day. Add 10 credits to unlock more")

    monkeypatch.setattr(llm.requests, "post", post)
    with pytest.raises(llm.LLMError):
        llm.generate("x")
    assert calls == ["a"]
    calls.clear()
    with pytest.raises(llm.LLMError):
        llm.generate("y")
    assert calls == []


def test_wiki_uses_article_intro_and_retries_429(monkeypatch):
    monkeypatch.setattr(factcheck.time, "sleep", lambda s: None)
    calls = []

    def get(url, timeout=None, headers=None, params=None):
        calls.append(params)
        if len(calls) == 1:
            return _Resp(429, text="too many")
        if params.get("list") == "search":
            return _Resp(200, {"query": {"search": [{"title": "Habit", "snippet": "a <b>habit</b>"}]}})
        return _Resp(200, {"query": {"pages": {"1": {"title": "Habit", "extract": "A habit is a routine."}}}})

    def raise_for_status(self):
        if self.status_code != 200:
            raise factcheck.requests.HTTPError(str(self.status_code))

    monkeypatch.setattr(_Resp, "raise_for_status", raise_for_status, raising=False)
    monkeypatch.setattr(factcheck.requests, "get", get)
    rows = REAL_WIKI("habit 21 days")
    assert rows == [{"title": "Habit", "url": "https://en.wikipedia.org/wiki/Habit", "snippet": "A habit is a routine."}]
    assert len(calls) == 3


def test_factcheck_rechecks_only_rewritten_parts(monkeypatch, web_evidence):
    parts_seen = []

    def fake(prompt, **k):
        part = int(prompt.split("\nSCENES ")[1].split(" to ")[0])
        parts_seen.append(part)
        if len(parts_seen) == 2:  # second part fails in round 0
            return LLMResult(json.dumps({"pass": False, "problems": [{"scene": 12, "issue": "x"}]}))
        return LLMResult('{"pass": true, "problems": [], "sources": ["E1"]}')

    monkeypatch.setattr(factcheck, "generate", fake)
    def revise(s, p):
        s = json.loads(json.dumps(s))
        s["scenes"][12]["subtitle"] = "naya sahi scene"
        return s

    monkeypatch.setattr(factcheck, "revise_script", revise)
    final, report = factcheck.fact_check_loop(make_script(n=25))
    assert parts_seen == [0, 10, 20, 10, 0, 10, 20]  # rewritten part first, then one full confirming check
    assert [r["passed"] for r in report["rounds"]] == [False, True, True]
    assert report["rounds"][1]["parts_checked"] == [10] and report["rounds"][2]["parts_checked"] == "all"
    assert report["sources"]


@pytest.mark.parametrize("problems,failed,expected", [
    ([{"scene": 3}], [0], {0}),
    ([{"scene": None, "issue": "title"}], [10], {0, 10}),
    ([{"scene": "somewhere"}], [0], None),
    ([], [0], None),
])
def test_parts_to_recheck(problems, failed, expected):
    assert factcheck._parts_to_recheck(problems, failed, 25) == expected


def test_pollinations_free_limit_waits_and_retries(monkeypatch):
    """Keyless Pollinations answers 402 FREE_LIMIT when called within 45 s; wait as told instead of giving up."""
    import io as _io
    from PIL import Image as _Image
    buf = _io.BytesIO()
    _Image.effect_noise((600, 400), 64).convert("RGB").save(buf, "PNG")
    png = buf.getvalue()
    monkeypatch.setattr(config, "POLLINATIONS_API_KEY", None)
    monkeypatch.setattr(config, "OFFLINE_TEST", False)
    monkeypatch.setattr(images, "_last_free_call", 0.0)
    sleeps, replies = [], [
        _Resp(402, text='{"error":{"code":"FREE_LIMIT","message":"Free limit reached. Retry after 33s"}}'),
        _Resp(503, text="The Classic API is at its limit right now. Retry after 10s"),
    ]
    clock = [1000.0]
    monkeypatch.setattr(images.time, "sleep", lambda s: (sleeps.append(s), clock.__setitem__(0, clock[0] + s)))
    monkeypatch.setattr(images.time, "monotonic", lambda: clock[0])

    def get(url, params=None, headers=None, timeout=None):
        if replies:
            return replies.pop(0)
        r = _Resp(200)
        r.content = png
        return r

    monkeypatch.setattr(images.requests, "get", get)
    img = images._pollinations("a stick figure", 1)
    assert img.width == 600
    assert 35 in sleeps and 12 in sleeps          # waited as the service asked (+2 s margin)
    # A second call right away must first wait out the 45 s free-tier gap.
    sleeps.clear()
    images._pollinations("another", 2)
    assert sleeps and sleeps[0] >= images.FREE_GAP_SECONDS - 1


def test_llm_drops_model_that_keeps_returning_bad_replies(monkeypatch):
    for k in ("CEREBRAS_API_KEY", "CEREBRAS_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODELS", "flaky,good")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(json["model"])
        if json["model"] == "flaky":
            return _Resp(200, {"id": "x"})  # no 'choices'
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    for _ in range(3):
        assert llm.generate("hi").model == "good"
    assert calls.count("flaky") == 2  # dropped after two strikes


def test_llm_error_inside_200_reply_drops_model(monkeypatch):
    for k in ("CEREBRAS_API_KEY", "CEREBRAS_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODELS", "broken,good")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(json["model"])
        if json["model"] == "broken":
            return _Resp(200, {"error": {"code": 502, "message": "Provider returned error"}})
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    llm.generate("a")
    llm.generate("b")
    assert calls.count("broken") == 1


@pytest.fixture(autouse=True)
def _no_trends(monkeypatch):
    monkeypatch.setattr(script, "trending_searches", lambda limit=20: [])


@pytest.mark.parametrize("raw,expected", [("66 din", "66 DIN"), ('"Myth!"', "MYTH!"), ("", ""), (None, ""),
                                          ("this is far too long to read on screen", "")])
def test_clean_overlay(raw, expected):
    assert script.clean_overlay(raw) == expected


def test_overlay_line_colours_verdicts_not_questions():
    assert "\\c&H002626DC&" in video.overlay_line("MYTH!", 3)
    assert "\\c&" not in video.overlay_line("SACH YA MYTH?", 3)
    assert "\\c&H004AA316&" in video.overlay_line("SACH", 3)
    assert "\\c&" not in video.overlay_line("SACH NAHI", 3) and "\\c&" not in video.overlay_line("NOT A MYTH", 3)
    assert "\\c&H0008B3EA&" in video.overlay_line("AADHA SACH", 3)
    assert video.overlay_line("", 3) == "" and video.overlay_line("X", 0.2) == ""


def test_overlay_written_to_ass(tmp_path):
    p = tmp_path / "s.ass"
    video.write_ass("ek do teen char", 2.0, p, overlay="66 DIN", overlay_until=2.35)
    text = p.read_text()
    assert "Style: Pop" in text and ",Pop,,0,0,0,," in text and "66 DIN" in text and "0:00:02.35" in text


def test_host_name_becomes_description(monkeypatch):
    monkeypatch.setenv("IMAGE_STYLE", "stickman")
    out = images._prompt_for("Bunty looks shocked while Bunty's mom laughs")
    assert out.count("Bunty") == 0 and images.HOST_LOOK in out and out.count(images.HOST_LOOK) == 1


def test_trending_parse(monkeypatch):
    rss = ("<rss><channel><title>Daily Search Trends</title><item><title>ghee benefits</title></item>"
           "<item><title><![CDATA[a &amp; b]]></title></item><item><title>ghee benefits</title></item></channel></rss>")

    class R:
        text = rss

        def raise_for_status(self):
            return None

    monkeypatch.undo()  # drop the autouse stub for this test
    monkeypatch.setattr(script.requests, "get", lambda *a, **k: R())
    assert script.trending_searches() == ["ghee benefits", "a & b"]


def test_factcheck_sees_on_screen_text():
    sc = make_script(n=3)
    sc["scenes"][1]["on_screen_text"] = "99 DIN"
    p = factcheck._prompt(sc, [], 0, 3)
    assert "ON-SCREEN TEXT: 99 DIN" in p


def test_revise_keeps_on_screen_text(monkeypatch):
    monkeypatch.setattr(config, "TARGET_MINUTES", 1)
    base = make_script(n=12, words=15)

    def handler(prompt):
        if "VIDEO INFO" in prompt:
            return {k: base[k] for k in ("title", "thumbnail_text", "verdict", "description", "claims")}
        nums = json.loads(prompt.split("SCENES TO REWRITE (by number):\n")[1].split("\n\nReturn JSON")[0])
        return {"scenes": {k: {**_scene("new", 15), "on_screen_text": "66 din"} for k in nums}}

    _fake_llm(monkeypatch, handler)
    new = script.revise_script(base, [{"scene": 2, "issue": "x"}])
    assert new["scenes"][2]["on_screen_text"] == "66 DIN"
    assert new["scenes"][3].get("on_screen_text", "") == ""


def test_image_prompt_puts_scene_first_and_stays_short(monkeypatch):
    monkeypatch.setenv("IMAGE_STYLE", "stickman")
    scene = "Bunty slams a ringing alarm clock " + "word " * 100
    out = images.compose(images._prompt_for(scene))
    assert out.startswith(images.STYLE_LEAD + ": the host (") and out.endswith(images.STYLE)
    assert len(out.split()) <= images.SCENE_WORDS + len(images.STYLE.split()) + len(images.STYLE_LEAD.split())


def test_cloudflare_llm_uses_account_url_and_needs_both_secrets(monkeypatch):
    for k in ("CEREBRAS_API_KEY", "OPENROUTER_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CF_API_TOKEN", "t")
    monkeypatch.delenv("CF_ACCOUNT_ID", raising=False)
    assert llm.available_providers() == []
    monkeypatch.setenv("CF_ACCOUNT_ID", "acc123")
    monkeypatch.setenv("CLOUDFLARE_MODELS", "m1,m2")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    urls = []

    def post(url, headers=None, json=None, timeout=None):
        urls.append((url, json["model"]))
        if json["model"] == "m1":
            return _Resp(429, text="you have used up your daily free allocation of 10,000 neurons")
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("hi").model == "m2"
    assert urls[0][0] == "https://api.cloudflare.com/client/v4/accounts/acc123/ai/v1/chat/completions"
    llm.generate("again")
    assert [m for _, m in urls].count("m1") == 1


def test_short_picks_hook_and_verdict():
    from pipeline import shorts
    picks = shorts.pick_scenes([8.0] * 30, max_seconds=58)
    assert picks[0] == 0 and picks[-1] == 29          # starts on the hook, ends on the verdict
    assert picks == sorted(picks) and len(set(picks)) == len(picks)
    assert sum(8.0 + shorts.TAIL_PAD for _ in picks) <= 58
    assert shorts.pick_scenes([3.0, 3.0]) == [0, 1]    # tiny video: everything, once
    assert shorts.pick_scenes([]) == []
    assert shorts.pick_scenes([70.0]) == []             # one scene longer than a Short: nothing


def test_short_captions_are_vertical(tmp_path):
    from pipeline import shorts
    ass = tmp_path / "s.ass"
    shorts.vertical_ass("Ek do teen char paanch chhe saat aath", 4.0, ass, "MYTH", 4.3)
    text = ass.read_text(encoding="utf-8")
    assert "PlayResX: 1080" in text and "PlayResY: 1920" in text
    default = next(l for l in text.splitlines() if l.startswith("Style: Default,"))
    assert default.split(",")[-2] == str(shorts.CAPTION_MARGIN_V)
    pop = next(l for l in text.splitlines() if l.startswith("Style: Pop,"))
    assert int(pop.split(",")[2]) <= 96 and "MYTH" in text


def test_cloudflare_image_request_has_no_seed(monkeypatch):
    import base64 as b64
    import io as _io
    from PIL import Image as _Image
    buf = _io.BytesIO()
    _Image.effect_noise((640, 360), 64).convert("RGB").save(buf, "PNG")
    sent = {}

    class R:
        status_code = 200

        def json(self):
            return {"result": {"image": b64.b64encode(buf.getvalue()).decode()}}

    def post(url, headers=None, json=None, timeout=None):
        sent.update(json)
        return R()

    monkeypatch.setattr(config, "CF_ACCOUNT_ID", "acc")
    monkeypatch.setattr(config, "CF_API_TOKEN", "tok")
    monkeypatch.setattr(images.requests, "post", post)
    images._cloudflare("Bunty runs", 5)
    assert set(sent) == {"prompt", "steps"} and sent["steps"] <= 8


def test_whatif_format_uses_its_own_prompts_and_verdicts(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif")
    good = {"title": "Kya Hota Agar?", "thumbnail_text": "AGAR?", "verdict": "SHAYAD", "description": "d",
            "claims": ["Plassey was fought in 1757"]}
    script._check_info(good)
    with pytest.raises(ValueError):
        script._check_info({**good, "verdict": "MYTH"})
    assert "Imagination must always sound like imagination" in script.writer_system()
    assert "imagination" in factcheck.checker_system()
    seen = {}
    monkeypatch.setattr(script, "_ask_json", lambda prompt, *a, **k: seen.setdefault("p", prompt))
    script.write_outline("What if Plassey was lost?", 5)
    assert "MUMKIN THA" in seen["p"] and "Kya Hota Agar" in seen["p"]
    monkeypatch.setattr(config, "FORMAT", "myth")
    assert script.verdicts() == script.VERDICTS and "myth-busting" in factcheck.checker_system()


def test_whatif_topic_queue_file_exists_and_parses():
    lines = [l for l in (config.ROOT / "topics_whatif.txt").read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")]
    assert len(lines) >= 10 and all(l.startswith("What if") for l in lines)


def test_revise_survives_incomplete_scene_in_batch(monkeypatch):
    """Regression: one incomplete scene in a rewrite batch used to fail the whole run."""
    monkeypatch.setattr(config, "TARGET_MINUTES", 1)
    base = make_script(n=12, words=15)
    calls = []

    def handler(prompt):
        if "VIDEO INFO" in prompt:
            return {"title": "T", "thumbnail_text": "X", "verdict": "MYTH", "description": "d", "claims": ["c"]}
        calls.append(prompt)
        # Scene 5 never comes back complete; scene 4 is fixed in the batch.
        return {"scenes": {"4": _scene("fixed", 15), "5": {"subtitle": "half"}}}

    _fake_llm(monkeypatch, handler)
    new = script.revise_script(base, [{"scene": 4, "issue": "i"}, {"scene": 5, "issue": "i"}])
    assert new["scenes"][4]["subtitle"].startswith("fixed")
    assert new["scenes"][5]["subtitle"] == base["scenes"][5]["subtitle"]  # kept for the next fact check
    assert len(calls) >= 2  # retried scene 5 on its own


def test_upload_details_long_and_short(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")
    sc = make_script()
    sc["title"] = "Air Purifier Real or Fake?"
    sc["description"] = ("Air purifier sach mein kaam karta hai. Comment mein likho ka viral claim next check "
                         "karna chahte ho.\n\nVerdict aadha sach hai. Subscribe karna mat bhoolna!")
    sc["tags"] = ["air purifier", "#pollution", "Air Purifier", "x" * 40, "delhi smog"]
    path = publish.write_upload_package(sc, [{"title": "WHO", "url": "https://who.int"}], tmp_path, has_short=True)
    text = path.read_text(encoding="utf-8")
    long_part, short_part = text.split("SHORT (short.mp4)")
    assert "LONG VIDEO (video.mp4)" in long_part
    for part in (long_part, short_part):
        assert "TITLE:" in part and "DESCRIPTION:" in part and "TAGS (" in part
        assert "kaunsa viral claim" in part and "Kya Sach Me? (@KyaSachMeBunty)" in part
        assert "likho ka viral" not in part and "mat bhoolna" not in part
        tags = part.split("paste in the Tags box as one line):\n")[1].split("\n")[0].split(", ")
        assert 10 <= len(tags) <= 15 and len({t.lower() for t in tags}) == len(tags)
        assert all("#" not in t and len(t) <= 60 for t in tags) and len(", ".join(tags)) <= 500
    desc = long_part.split("DESCRIPTION:\n")[1].split("\n\nTAGS")[0]
    assert desc.splitlines()[-1] == "#MythVsFact #KyaSachMe #AirPurifier"
    assert "Air purifier sach mein kaam karta hai." in desc and "Verdict aadha sach hai." in desc
    sdesc = short_part.split("DESCRIPTION:\n")[1].split("\n\nTAGS")[0]
    assert sdesc.splitlines()[-1] == "#shorts #KyaSachMe #AirPurifier" and len(sdesc.encode()) <= 1000
    assert "Air Purifier Real or Fake? #shorts" in short_part and "shorts" in short_part.split("Tags box")[1]


def test_tags_topped_up_when_ai_gives_none(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif")
    tags = publish.search_tags({"tags": []})
    assert len(tags) == 10 and tags[0] == "kya hota agar"
    assert publish.hashtags({"tags": []}) == ["#KyaHotaAgar", "#KyaSachMe", "#Hinglish"]


def test_polish_description_falls_back(monkeypatch):
    orig = "Mask aur saath mein bhi savdhani. Purifier madad karta hai."
    monkeypatch.setattr(llm, "generate", lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("down")))
    assert publish.polish_description(orig) == orig
    good = "Mask ke saath baaki savdhaniyan bhi rakho. Purifier madad karta hai."
    monkeypatch.setattr(llm, "generate", lambda *a, **k: llm.LLMResult('{"description": "%s"}' % good, "x", "y"))
    assert publish.polish_description(orig) == good
    monkeypatch.setattr(llm, "generate", lambda *a, **k: llm.LLMResult('{"description": "ok"}', "x", "y"))
    assert publish.polish_description(orig) == orig  # too short, rejected


def test_normalize_tts_cleans_symbols_repeats_and_roman_hindi():
    from pipeline.voice import normalize_tts, normalize_subtitle
    out = normalize_tts('Kya sach me air purifier kaam karta hai? — "Research" kehti hai: ४०% tak! 😱 '
                        'Research kehti hai: 40% tak! है है AQI')
    assert out == "क्या सच me air purifier काम करता है? Research कहती है: 40% तक! है AQI।"
    assert normalize_tts("Tell me, 5 - 10 din, +5% ya 2.5 lakh ₹500") == "Tell me, 5 से 10 दिन, plus 5% या 2.5 lakh ₹500।"
    assert normalize_tts("धीरे धीरे Bunty's phone...") == "धीरे धीरे Bunty's phone।"  # real reduplication kept
    assert normalize_subtitle("Wait... ye toh galat hai -- ki ki baat.") == "Wait, ye toh galat hai, ki baat."


def test_dedupe_scenes_drops_near_copies_only():
    from pipeline.voice import dedupe_scenes
    sc = [{"subtitle": f"scene number {i} alag baat"} for i in range(10)]
    sc.insert(5, {"subtitle": "Scene number 3 alag baat!"})
    out = dedupe_scenes(sc, threshold=0.97)
    assert len(out) == 10 and all(s["subtitle"] != "Scene number 3 alag baat!" for s in out)


def test_polish_accepts_safe_rewrites_and_rejects_new_numbers():
    from pipeline.voice import polish_script
    s = make_script(n=12)
    s["scenes"][0] = {"narration_tts": "यह 21 दिन है", "subtitle": "Yeh 21 din hai shabd shabd", "image_prompt": "x"}
    s["scenes"][1] = {"narration_tts": "यह 5 है", "subtitle": "Yeh 5 hai shabd shabd shabd", "image_prompt": "x"}

    def fake(prompt, check, *a):
        data = {"scenes": {"0": {"subtitle": "Yeh poore 21 din hai shabd", "narration_tts": "यह पूरे 21 दिन है"},
                           "1": {"subtitle": "Yeh 50 hai shabd shabd shabd", "narration_tts": "यह 50 है"}}}
        check(data)
        return data
    out = polish_script(s, fake)
    assert out["scenes"][0]["narration_tts"] == "यह पूरे 21 दिन है"
    assert out["scenes"][1]["subtitle"] == "Yeh 5 hai shabd shabd shabd"  # invented number rejected
    assert s["scenes"][0]["subtitle"] == "Yeh 21 din hai shabd shabd"  # input untouched


def test_finalize_survives_model_failure(monkeypatch):
    from pipeline import voice
    monkeypatch.setattr(config, "TARGET_MINUTES", 3)

    def boom(*a, **k):
        raise aiutil.AIError("down")
    out = voice.finalize(make_script(n=40, words=12), boom)  # identical scenes: dedupe would make it too short
    assert len(out["scenes"]) == 40 and out["scenes"][0]["narration_tts"] == "नमस्ते test।"


def test_trim_removes_lead_and_tail_silence(tmp_path):
    import subprocess
    from pipeline import tts
    raw = tmp_path / "raw.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    "aevalsrc='if(between(t,1,3),0.5*sin(2*PI*440*t),0)':s=24000:d=5", str(raw)], check=True)
    out = tts._trim(raw, tmp_path / "trim.wav")
    assert out.name == "trim.wav" and 1.9 < tts.media_duration(out) < 2.3


def test_myth_checker_skips_story_moments_but_checks_facts():
    from pipeline import factcheck, script
    assert "Story moments are NOT factual claims" in factcheck.CHECKER_SYSTEM
    assert "Bunty" in factcheck.CHECKER_SYSTEM or "HOST_CHARACTER" not in factcheck.CHECKER_SYSTEM
    sc = {"title": "t", "topic": "x", "verdict": "MYTH", "claims": [], "thumbnail_text": "", "description": "",
          "scenes": [{"narration_tts": "a", "subtitle": "a"}]}
    p = factcheck._prompt(sc, [], 0, 1)
    assert "Skip story moments" in p and "stated as fact" in p
    assert "maan lo" in script.WRITER_SYSTEM


def _lint_scenes(lines, overlays=None):
    overlays = overlays or [""] * len(lines)
    return {"verdict": "MYTH", "scenes": [{"subtitle": t, "on_screen_text": o, "narration_tts": t, "image_prompt": "x"}
                                          for t, o in zip(lines, overlays)]}


GOOD_LINES = [
    "Bunty ko WhatsApp par forward mila ki amla tel se safed baal kaale ho jaate hain.",
    "Amla mein vitamin C hota hai, jo baalon ki chamak ke liye accha maana jaata hai.",
    "Safed baal tab aate hain jab follicle mein melanocyte cells pigment banana band karte hain.",
    "Doctors kehte hain umar aur genes greying ki sabse badi wajah hain, tel nahi.",
    "Mehendi baal ko upar se rang deti hai, par jad se naya pigment nahi banati.",
    "Verdict: MYTH. Koi tel safed baal ko wapas kaala nahi karta, sirf rang chadha sakta hai.",
    "Agar greying jaldi ho rahi hai to dermatologist se B12 aur thyroid test karwao.",
    "Comment mein batao agla kaun sa viral claim check karein.",
]


def test_lint_passes_clean_script():
    assert REAL_LINT(_lint_scenes(GOOD_LINES)) == []


def test_lint_catches_the_rejected_videos_problems():
    lines = list(GOOD_LINES)
    lines[1] = "Kya ye sach hai? Ab hum dekhte hain."                       # tease
    lines[2] = "Verdict: MYTH, tel kuch nahi karta, bas mehendi rang deti hai."  # verdict far too early
    lines[3] = "ELLE India ne How To Reverse Grey Hair title se article publish kiya."  # headline reading
    lines[4] = "Netaji ki gair-maजूदgi ne sab badal diya."                    # Devanagari in subtitle
    lines.insert(5, "Tum kya sochte ho? Comment mein batao abhi.")             # mid-video comment ask
    issues = {p["scene"]: p["issue"] for p in REAL_LINT(_lint_scenes(lines))}
    assert "Teaser" in issues[1] and "Verdict is revealed" in issues[2] and "headline" in issues[3]
    assert "Devanagari" in issues[4] and "comments" in issues[5]


def test_lint_catches_repeated_scenes():
    lines = GOOD_LINES[:3] + ["Melanocyte cells follicle mein pigment banana band karte hain, isliye baal safed "
                              "aate hain."] + GOOD_LINES[3:]
    issues = REAL_LINT(_lint_scenes(lines))
    assert [p["scene"] for p in issues] == [3] and "Repeats" in issues[0]["issue"]


def test_lint_requires_verdict_in_finale():
    lines = [line.replace("Verdict: MYTH. ", "") for line in GOOD_LINES]
    issues = REAL_LINT(_lint_scenes(lines))
    assert len(issues) == 1 and "never clearly says the verdict" in issues[0]["issue"]


def test_fix_overlays_drops_typos_and_wrong_years():
    s = _lint_scenes(["Nehru aur Netaji mein phoot pad gayi.", "Sattar ke dashak mein coup ki koshish hui.",
                      "1947 mein Nehru PM bane.", "Amla tel roz lagaya."],
                     ["NEHRU VS NETAIJ", "1960S COUP", "NEHRU PM 1947", "AMLA OIL"])
    assert lint.fix_overlays(s) == [0, 1]
    assert [sc["on_screen_text"] for sc in s["scenes"]] == ["", "", "NEHRU PM 1947", "AMLA OIL"]


def test_factcheck_lint_problem_forces_rewrite(monkeypatch, web_evidence):
    """The AI checker passing is not enough: a rule-based problem still triggers a rewrite."""
    monkeypatch.setattr(factcheck, "lint_script", lambda s: [] if s.get("fixed") else [{"scene": 1, "issue": "tease"}])
    monkeypatch.setattr(factcheck, "generate", lambda *a, **k: LLMResult('{"pass": true, "problems": [], "sources": ["E1"]}'))
    monkeypatch.setattr(factcheck, "revise_script", lambda s, p: {**s, "fixed": True})
    final, report = factcheck.fact_check_loop(make_script(n=10))
    assert final.get("fixed") and [r["passed"] for r in report["rounds"]] == [False, True]


def test_factcheck_unchanged_flagged_scene_stays_failed(monkeypatch, web_evidence):
    """A scene flagged once and never rewritten can't pass just because a later check misses it (grey hair, 7 Dec)."""
    # Scene 1 is in the opening hook, which the cut-scenes last resort never cuts.
    replies = iter([LLMResult(json.dumps({"pass": False, "problems": [{"scene": 1, "issue": "contradicts scene 5"}]}))])
    monkeypatch.setattr(factcheck, "generate",
                        lambda *a, **k: next(replies, LLMResult('{"pass": true, "problems": [], "sources": ["E1"]}')))
    monkeypatch.setattr(factcheck, "revise_script", lambda s, p: s)
    with pytest.raises(factcheck.ContentRejected, match="still not fixed"):
        factcheck.fact_check_loop(make_script(n=10))


def test_full_run_hard_fails_on_lint_after_polish(tmp_path, monkeypatch):
    """If the final polish brings back a structure problem, the run stops before any video is made."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "FAILED_TOPICS_FILE", tmp_path / "failed.json")
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", "T")
    monkeypatch.setattr(script, "write_script", lambda topic: {**make_script(n=8), "topic": topic})
    monkeypatch.setattr(factcheck, "fact_check_loop", lambda sc: (sc, {"grounded": True, "rounds": [], "sources": []}))
    from pipeline import voice
    monkeypatch.setattr(voice, "finalize", lambda sc, ask: sc)
    monkeypatch.setattr(lint, "lint_script", lambda sc: [{"scene": 2, "issue": "[lint] verdict too early"}])
    monkeypatch.setattr(main, "generate_images", lambda *a, **k: pytest.fail("must stop before making images"))
    assert main.run() != 0
    out = tmp_path / "out"
    assert (out / "script_rejected.json").exists() and not (out / "video.mp4").exists()
    assert "structure lint" in json.loads((out / "run.json").read_text(encoding="utf-8"))["error"]


def test_polish_cannot_bring_in_a_mid_video_comment_ask(monkeypatch):
    """10 Dec: the polish turned scene 20 of 28 into a comment ask and the finished video was thrown away.
    Now only that scene keeps its checked text; the rest of the polish is used."""
    from pipeline import voice
    monkeypatch.setattr(lint, "lint_script", REAL_LINT)
    s = _lint_scenes(GOOD_LINES)
    assert REAL_LINT(s) == []

    def fake(prompt, check, *a):
        data = {"scenes": {"1": {"subtitle": "Amla mein vitamin C hota hai, jo baalon ko chamak dene mein madad karta hai.",
                                 "narration_tts": "Amla mein vitamin C hota hai."},
                           "2": {"subtitle": "Tum kya sochte ho, comment mein batao, safed baal kyun aate hain?",
                                 "narration_tts": "Tum kya sochte ho, comment mein batao."}}}
        check(data)
        return data
    out = voice.polish_script(s, fake)
    assert "madad karta hai" in out["scenes"][1]["subtitle"]          # safe polish kept
    assert out["scenes"][2]["subtitle"] == GOOD_LINES[2]               # comment ask undone
    assert REAL_LINT(out) == []


def test_polish_falls_back_when_no_single_scene_explains_the_problem(monkeypatch):
    from pipeline import voice
    monkeypatch.setattr(lint, "lint_script", REAL_LINT)
    checked = _lint_scenes(GOOD_LINES)
    polished = json.loads(json.dumps(checked))
    polished["scenes"][5]["subtitle"] = GOOD_LINES[5].replace("Verdict: MYTH. ", "")  # finale loses the verdict
    out = voice.undo_new_lint(checked, polished)
    assert [sc["subtitle"] for sc in out["scenes"]] == GOOD_LINES


def test_full_run_retries_without_polish_before_rejecting(tmp_path, monkeypatch):
    """A structure problem that only the polish brought in costs the polish, not the video."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "FAILED_TOPICS_FILE", tmp_path / "failed.json")
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", "")
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(script, "pick_topic", lambda *a: "T")
    monkeypatch.setattr(script, "write_script", lambda topic: {**make_script(n=8), "topic": topic})
    monkeypatch.setattr(factcheck, "fact_check_loop", lambda sc: (sc, {"grounded": True, "rounds": [], "sources": []}))
    from pipeline import voice
    monkeypatch.setattr(voice, "finalize", lambda sc, ask: {**sc, "polished": ask is not None})
    monkeypatch.setattr(lint, "lint_script",
                        lambda sc: [{"scene": 2, "issue": "[lint] comment ask"}] if sc.get("polished") else [])

    def stop(*a, **k):
        raise RuntimeError("reached images")
    monkeypatch.setattr(main, "generate_images", stop)
    assert main.run() != 0
    out = tmp_path / "out"
    assert json.loads((out / "run.json").read_text(encoding="utf-8"))["error"] == "reached images"
    assert not (out / "script_rejected.json").exists() and not (tmp_path / "failed.json").exists()


def test_spoken_words_replace_formal_hindi():
    from pipeline import voice
    tts = voice.normalize_tts("विशेषज्ञ कहते हैं कि प्राकृतिक नुस्खे काम नहीं करते, वास्तव में यह समस्या है")
    assert tts == "expert कहते हैं कि natural नुस्खे काम नहीं करते, actually यह problem है।"
    sub = voice.normalize_subtitle("Visheshagya kehte hain prakritik nuskhe kaam nahi karte, vaastav mein.")
    assert sub == "Expert kehte hain natural nuskhe kaam nahi karte, actually."
    assert voice.spoken_words("अविशेषज्ञता", roman=False) == "अविशेषज्ञता"  # whole words only
    assert voice.spoken_words("Shodhkarta ne shodh kiya", roman=True) == "Researchers ne research kiya"


def test_voice_samples_cover_old_and_new_style():
    from pipeline import voice_samples
    assert "डर्मेटोलॉजिस्ट" in voice_samples.OLD and "dermatologist" in voice_samples.NEW
    assert all(len(s.split()) <= 16 for s in re.split(r"[।.?]", voice_samples.NEW))


def test_flow_punctuation_joins_cut_thoughts():
    from pipeline import voice
    assert voice.flow_punctuation("अब सुनो। बाल सफ़ेद होते हैं। लेकिन क्यों होते हैं?") == \
        "अब सुनो, बाल सफ़ेद होते हैं, लेकिन क्यों होते हैं?"
    assert voice.flow_punctuation("सच क्या है? लेकिन पहले ये सुनो।") == "सच क्या है? लेकिन पहले ये सुनो।"
    long = "यह एक बहुत लंबा वाक्य है जिसमें बहुत सारे शब्द हैं और बातें हैं। और यह भी एक लंबा वाक्य है जिसमें शब्द हैं।"
    assert voice.flow_punctuation(long) == long  # too long to join into one breath


def test_lint_catches_11_dec_padding():
    lines = list(GOOD_LINES)
    lines.insert(2, "Ab tum batao, agar tel kaam na kare to kya karoge?")              # mid-video ask
    lines.insert(6, "Human trial abhi bhi nahi mila, ye pehle bhi clear tha.")          # admits repeating
    overlays = [""] * len(lines)
    overlays[1], overlays[5] = "NO HUMAN TRIAL", "NO HUMAN TRIAL"                     # same point twice
    issues = REAL_LINT(_lint_scenes(lines, overlays))
    found = {(p["scene"], p["issue"].split("(")[0][:20]) for p in issues}
    assert any(s == 2 for s, _ in found) and any(s == 6 for s, _ in found) and any(s == 5 for s, _ in found)


def test_foreign_question_mark_becomes_normal():
    from pipeline import voice
    assert voice.normalize_tts("क्या ये सच है؟") == "क्या ये सच है?"


# --- Dec 2026 reach fixes: thumbnails ask instead of answer, Shorts get their own title -------------------------

@pytest.mark.parametrize("raw, expected", [
    ("7 DIN ME? MYTH", "7 DIN ME?"),
    ("AIR PURIFIER? AADHA SACH!", "AIR PURIFIER?"),
    ("SACH YA JHOOTH?", "SACH YA JHOOTH?"),   # a question that only names verdict words stays
    ("MYTH", "MYTH"),                           # nothing left after the cut: keep the original
    ("1947 BADAL JAATA? NAMUMKIN", "1947 BADAL JAATA?"),
    ("DAY 1 VS YEAR 10", "DAY 1 VS YEAR 10"),
])
def test_thumbnail_words_drop_verdict_stamp(raw, expected):
    assert script.thumbnail_words(raw) == expected


def test_clean_short_title():
    base = {"title": "Air Purifier Real or Fake? Kya Sach Me Kaam Karta Hai?", "short_hook": "Sirf 30 minute mein"}
    assert script.clean_short_title("Kya purifier sach mein hawa saaf karta hai?", base) \
        == "Kya purifier sach mein hawa saaf karta hai?"
    assert script.clean_short_title(base["title"], base) == ""          # same as the long title
    assert script.clean_short_title("Purifier ek MYTH hai?", base) == ""  # gives the verdict away
    assert script.clean_short_title("90% log galat hain?", base) == ""   # number not in title or hook
    assert script.clean_short_title("30 minute mein saaf hawa?", base) == "30 minute mein saaf hawa?"
    assert script.clean_short_title("x" * 80, base) == "" and script.clean_short_title(None, base) == ""
    assert script.clean_short_title("#Purifier sach ya jhooth?", base) == "Purifier sach ya jhooth?"  # a question
    assert script.clean_short_title("Purifier toh bas SCAM nikla", base) == ""


def test_short_gets_its_own_title_and_pin_comment(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")
    sc = make_script()
    sc["title"] = "Air Purifier Real or Fake?"
    sc["short_title"] = "Purifier se hawa sach mein saaf hoti hai?"
    text = publish.write_upload_package(sc, [], tmp_path, has_short=True).read_text(encoding="utf-8")
    long_part, short_part = text.split("SHORT (short.mp4)")
    assert "TITLE:\nAir Purifier Real or Fake?\n" in long_part
    assert "TITLE:\nPurifier se hawa sach mein saaf hoti hai? #shorts\n" in short_part
    assert "Poora sach aur sources yahan dekho: [paste the long video link]" in short_part


def test_thumbnail_has_no_verdict_badge_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")
    calls = []
    monkeypatch.setattr(main, "make_thumbnail", lambda img, text, verdict, out: calls.append((text, verdict)))
    # Only the thumbnail call matters here: stop the run right after it.
    monkeypatch.setattr(main, "make_short", lambda *a, **k: (_ for _ in ()).throw(SystemExit))
    s = make_script(n=8, words=12)
    s["thumbnail_text"] = "7 DIN ME? MYTH"
    for flag, expected in ((False, ("7 DIN ME?", "")), (True, ("7 DIN ME? MYTH", "MYTH"))):
        calls.clear()
        monkeypatch.setattr(config, "THUMB_VERDICT", flag)
        _run_until_thumbnail(tmp_path / str(flag), monkeypatch, s)
        assert calls == [expected]


def _run_until_thumbnail(tmp_path, monkeypatch, s):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "data" / "history.json")
    monkeypatch.setattr(config, "FAILED_TOPICS_FILE", tmp_path / "data" / "failed.json")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", "Test topic")
    monkeypatch.setattr(config, "TARGET_MINUTES", 0.5)
    monkeypatch.setattr(config, "MAX_FALLBACK_IMAGE_SHARE", 1.0)
    monkeypatch.setattr(config, "DRY_RUN", True)
    monkeypatch.setattr(config, "IMAGE_PROVIDERS", [])
    monkeypatch.setattr(script, "write_script", lambda topic: {**s, "topic": topic})
    monkeypatch.setattr(factcheck, "fact_check_loop", lambda sc: (sc, {"grounded": True, "rounds": [], "sources": []}))
    monkeypatch.setattr(main, "synthesize", lambda scenes, out_dir: [(out_dir / f"{i}.mp3", 3.0) for i in range(len(scenes))])
    monkeypatch.setattr(main, "assemble", lambda *a: a[-1])
    monkeypatch.setattr(main, "media_duration", lambda p: 60.0)
    try:
        main.run()
    except SystemExit:
        pass


def test_factcheck_cuts_a_stuck_middle_scene(monkeypatch):
    """15 Dec replay: one middle scene never gets fixed. Cutting it and checking the whole script saves the video."""
    seen = _scripted_checks(monkeypatch, [_bad(20)] * 6 + [GOOD])
    final, report = factcheck.fact_check_loop(make_script(n=40))
    assert report["dropped_scenes"] == [20] and len(final["scenes"]) == 39
    assert seen["starts"][-1] is None and report["rounds"][-1]["dropped_scenes"] == [20]


def test_factcheck_cut_scenes_still_need_a_pass(monkeypatch):
    seen = _scripted_checks(monkeypatch, [_bad(20)] * 7)
    with pytest.raises(factcheck.ContentRejected):
        factcheck.fact_check_loop(make_script(n=40))
    assert len(seen["starts"]) == 7


@pytest.mark.parametrize("problems", [
    [{"scene": None, "issue": "title overclaims"}],                      # names no scene
    [{"scene": 38, "issue": "verdict wrong"}],                           # in the verdict at the end
    [{"scene": 2, "issue": "hook wrong"}],                               # in the opening hook
    [{"scene": i, "issue": "x"} for i in (10, 12, 14, 16)],             # more than 3 scenes
])
def test_factcheck_never_cuts_unsafe_scenes(problems):
    assert factcheck._drop_flagged_scenes(make_script(n=40), problems) is None


def test_factcheck_cut_limit_is_ten_percent():
    sc = make_script(n=20)
    assert factcheck._drop_flagged_scenes(sc, [{"scene": 8, "issue": "x"}, {"scene": 9, "issue": "y"}]) is not None
    assert factcheck._drop_flagged_scenes(sc, [{"scene": i, "issue": "x"} for i in (6, 8, 10)]) is None
    new, gone = factcheck._drop_flagged_scenes(sc, [{"scene": 8, "issue": "x"}, {"scene": 8, "issue": "y"}])
    assert gone == [8] and len(new["scenes"]) == 19 and len(sc["scenes"]) == 20  # the original is untouched


def test_factcheck_stops_rewriting_when_time_is_short(monkeypatch):
    """17 Dec: slow free models used the whole 150 minutes. Past the deadline the loop takes its last resort."""
    seen = _scripted_checks(monkeypatch, [_bad(20), GOOD])
    monkeypatch.setattr(config, "minutes_since_start", lambda: 96.0)
    final, report = factcheck.fact_check_loop(make_script(n=40))
    assert seen["rewrites"] == 0 and report["dropped_scenes"] == [20]


def test_factcheck_out_of_time_is_not_a_bad_topic(monkeypatch):
    """Far past the deadline there is no time for the last resort either; the run stops without marking the topic
    as failed (ContentRejected would)."""
    seen = _scripted_checks(monkeypatch, [_bad(20), GOOD])
    monkeypatch.setattr(config, "minutes_since_start", lambda: 200.0)
    with pytest.raises(factcheck.FactCheckFailed) as err:
        factcheck.fact_check_loop(make_script(n=40))
    assert not isinstance(err.value, factcheck.ContentRejected) and seen["rewrites"] == 0


def test_factcheck_stops_before_a_round_would_pass_the_deadline(monkeypatch):
    """Each check takes 20 minutes: at minute 60 a rewrite plus check would end past 95, so it stops there."""
    clock = {"t": 0.0}
    monkeypatch.setattr(config, "minutes_since_start", lambda: clock["t"])
    seen = _scripted_checks(monkeypatch, [_bad(1)] * 10)
    real = factcheck._check

    def slow(*a, **k):
        clock["t"] += 20
        return real(*a, **k)

    monkeypatch.setattr(factcheck, "_check", slow)
    with pytest.raises(factcheck.FactCheckFailed):
        factcheck.fact_check_loop(make_script(n=40))
    assert len(seen["starts"]) == 3 and clock["t"] == 60  # stops after round 3: a 4th round would end past minute 95


def test_llm_slow_model_goes_last(monkeypatch):
    """A model that answers slowly is tried after the others for the rest of the run."""
    for k in ("CEREBRAS_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_PROVIDERS", "openrouter,cloudflare")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODELS", "slowpoke")
    monkeypatch.setenv("CF_API_TOKEN", "t")
    monkeypatch.setenv("CF_ACCOUNT_ID", "a")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    clock = {"t": 0.0}
    monkeypatch.setattr(llm.time, "monotonic", lambda: clock["t"])
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(json["model"])
        if json["model"] == "slowpoke":
            clock["t"] += 400
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 10, "completion_tokens": 10}})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("a").model == "slowpoke"
    assert llm.generate("b").provider == "cloudflare"
    assert calls == ["slowpoke", "@cf/openai/gpt-oss-120b"]


def test_llm_fast_services_come_first(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDERS", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("CF_API_TOKEN", "t")
    monkeypatch.setenv("CF_ACCOUNT_ID", "a")
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    # Slow OpenRouter is last: 24 Dec it took 42 minutes for one check while Cloudflare was never asked.
    assert llm.available_providers() == ["gemini", "groq", "cloudflare", "openrouter"]


def test_llm_answer_that_never_finishes_is_dropped(monkeypatch):
    """Keep-alive bytes can hold a request open far past the timeout of requests itself."""
    import threading

    release = threading.Event()
    monkeypatch.setenv("LLM_PROVIDERS", "groq,cerebras")
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setenv("CEREBRAS_API_KEY", "c")
    monkeypatch.setenv("CEREBRAS_MODELS", "big")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    monkeypatch.setattr(llm, "REQUEST_SECONDS", 0.2)
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(url)
        if "groq" in url:
            release.wait(10)
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    try:
        assert llm.generate("a").provider == "cerebras"
        assert llm.generate("b").provider == "cerebras"
        assert len([u for u in calls if "groq" in u]) == 1  # dropped after the first stall
    finally:
        release.set()


def test_llm_openrouter_starts_big_and_falls_back(monkeypatch):
    for k in ("CEREBRAS_API_KEY", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "o")
    monkeypatch.setenv("OPENROUTER_MODELS", "m1")
    monkeypatch.setattr(llm, "_dead", set())
    monkeypatch.setattr(llm, "_strikes", {})
    sizes = []

    def post(url, headers=None, json=None, timeout=None):
        sizes.append(json["max_tokens"])
        if json["max_tokens"] > 8000:
            return _Resp(400, text="This endpoint's maximum context length is 32768 tokens")
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("x").text == "ok"
    assert sizes == [16000, 8000]


def test_llm_groq_request_stays_under_its_minute_limit(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDERS", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setattr(llm, "_dead", set())
    bodies = []

    def post(url, headers=None, json=None, timeout=None):
        bodies.append((url, dict(json)))
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.generate("x", max_tokens=9000).provider == "groq"
    url, body = bodies[0]
    assert url == "https://api.groq.com/openai/v1/chat/completions"
    assert body["max_tokens"] == 4000 and body["model"] == "openai/gpt-oss-120b" and body["reasoning_effort"] == "low"


def test_llm_groq_cut_off_retry_keeps_its_limit(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDERS", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "q")
    monkeypatch.setattr(llm, "_dead", set())
    sizes = []

    def post(url, headers=None, json=None, timeout=None):
        sizes.append(json["max_tokens"])
        reason = "length" if len(sizes) == 1 else "stop"
        return _Resp(200, {"choices": [{"message": {"content": "ok"}, "finish_reason": reason}]})

    monkeypatch.setattr(llm.requests, "post", post)
    llm.generate("x", max_tokens=3000)
    assert sizes == [3000, 4000]


# ---------------------------------------------------------------- title + thumbnail versions (A/B test)
def _pkg_script():
    s = make_script(n=12)
    s["title"] = "Kya 21 Din Mein Aadat Banti Hai?"
    s["thumbnail_text"] = "21 DIN MEIN AADAT?"
    s["packaging"] = {"picked": {"title": "Kya 21 Din Mein Aadat Banti Hai?", "thumbnail": "21 DIN MEIN AADAT?"},
                      "package": [
                          {"title": "Kya 21 Din Mein Aadat Banti Hai?", "thumbnail": "21 DIN MEIN AADAT?",
                           "score": 90, "rejected": ""},
                          {"title": "21 Din Ka Rule Sach Hai Ya Bas Kahani?", "thumbnail": "21 DIN KA RULE?",
                           "score": 80, "rejected": ""},
                          {"title": "Aadat Ka Sach 66 Din?", "thumbnail": "66 DIN?", "score": 95,
                           "rejected": "number not in research"}]}
    return s


def test_versions_hindi_script_with_roman_control(monkeypatch):
    from pipeline import versions
    monkeypatch.setattr(config, "FORMAT", "myth")
    monkeypatch.setattr(config, "OFFLINE_TEST", False)
    sent = []

    def fake(prompt, **k):
        sent.append(prompt)
        return LLMResult(json.dumps({"lines": ["क्या 21 दिन में आदत बनती है?", "21 दिन का रूल सच है या बस कहानी?",
                                               "21 दिन में आदत?", "21 दिन का रूल?"]}))

    monkeypatch.setattr("pipeline.llm.generate", fake)
    vs = versions.build(_pkg_script(), "21 DIN MEIN AADAT?")
    assert [v["title"] for v in vs] == ["क्या 21 दिन में आदत बनती है?", "21 दिन का रूल सच है या बस कहानी?",
                                        "Kya 21 Din Mein Aadat Banti Hai?"]
    assert [v["thumbnail_text"] for v in vs] == ["21 दिन में आदत?", "21 दिन का रूल?", "21 DIN MEIN AADAT?"]
    assert "66" not in sent[0]  # a rejected option is never used


@pytest.mark.parametrize("bad", [
    ["क्या 7 दिन में आदत बनती है?", "x", "y", "z"],        # number changed
    ["Kya 21 Din Mein Aadat Banti Hai?", "x", "y", "z"],    # not Hindi script
])
def test_versions_reject_bad_hindi(monkeypatch, bad):
    from pipeline import versions
    monkeypatch.setattr(config, "FORMAT", "myth")
    monkeypatch.setattr(config, "OFFLINE_TEST", False)
    monkeypatch.setattr("pipeline.llm.generate", lambda p, **k: LLMResult(json.dumps({"lines": bad})))
    vs = versions.build(_pkg_script(), "21 DIN MEIN AADAT?")
    assert vs[0]["title"] == "Kya 21 Din Mein Aadat Banti Hai?" and vs[0]["thumbnail_text"] == "21 DIN MEIN AADAT?"


def test_versions_skip_options_when_fact_check_rewrote_title(monkeypatch):
    from pipeline import versions
    monkeypatch.setattr(config, "FORMAT", "myth")
    monkeypatch.setattr(config, "OFFLINE_TEST", True)
    s = _pkg_script()
    s["title"] = "Kya Sach Mein 21 Din Lagte Hain?"
    vs = versions.build(s, "21 DIN MEIN AADAT?")
    assert all("Rule" not in v["title"] for v in vs)


def test_versions_ai_failure_keeps_roman(monkeypatch):
    from pipeline import versions
    monkeypatch.setattr(config, "FORMAT", "myth")
    monkeypatch.setattr(config, "OFFLINE_TEST", False)

    def boom(*a, **k):
        raise llm.LLMError("down")

    monkeypatch.setattr("pipeline.llm.generate", boom)
    vs = versions.build(_pkg_script(), "21 DIN MEIN AADAT?")
    assert vs[0]["title"] == "Kya 21 Din Mein Aadat Banti Hai?" and len(vs) == 2


def test_upload_sheet_lists_ab_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")
    s = _pkg_script()
    s["versions"] = [{"title": "क्या 21 दिन में आदत बनती है?", "thumbnail_text": "21 दिन में आदत?", "thumbnail": "thumbnail.jpg"},
                     {"title": "Kya 21 Din Mein Aadat Banti Hai?", "thumbnail_text": "21 DIN MEIN AADAT?",
                      "thumbnail": "thumbnail_2.jpg"}]
    text = publish.write_upload_package(s, [], tmp_path).read_text(encoding="utf-8")
    assert "TITLE:\nक्या 21 दिन में आदत बनती है?\n" in text
    assert "A/B TEST" in text and "thumbnail_2.jpg" in text and "A/B Testing" in text


def test_hindi_thumbnail_renders(tmp_path):
    from pipeline import thumbnail
    img = tmp_path / "a.png"
    Image.new("RGB", (640, 360), (40, 80, 120)).save(img)
    out = thumbnail.make_thumbnail(img, "क्या 21 दिन में आदत बनती है?", "", tmp_path / "t.jpg")
    assert Image.open(out).size == (1280, 720)



# ---------------------------------------------------------------- 18 Dec: opening, sound, pictures, chapters
def test_opening_scenes_get_more_shots(monkeypatch):
    monkeypatch.setattr(config, "SHOTS_PER_SCENE", 1)
    assert video.shots_for(7.0, 0.0) == 3      # opening, long enough for 3 shots
    assert video.shots_for(5.0, 10.0) == 2
    assert video.shots_for(3.0, 0.0) == 1      # too short to cut
    assert video.shots_for(7.0, 40.0) == 1     # after the opening: the normal pace
    monkeypatch.setenv("FAST_OPENING", "0")
    assert video.shots_for(7.0, 0.0) == 1


@pytest.mark.parametrize("shots", [1, 2, 3])
def test_video_filter_joins_every_shot(shots):
    f = video.video_filter(4, 175, "s.ass", shots)
    assert f.count("zoompan=") == shots and f.endswith("[a]")
    if shots > 1:
        assert f"split={shots}" in f and f"concat=n={shots}" in f
        lengths = [int(x) for x in re.findall(r":d=(\d+):", f)]
        assert sum(lengths) == 175  # every frame is used once: the picture stays in sync with the voice


def test_sound_events_mark_opening_cuts_new_parts_and_text():
    scenes = [{"section": 0, "on_screen_text": "66 DIN?"}, {"section": 0}, {"section": 0},
              {"section": 1, "on_screen_text": ""}, {"section": 1, "on_screen_text": "WAIT..."}]
    starts = [0.0, 6.0, 12.0, 35.0, 41.0]
    ev = video.sound_events(scenes, starts)
    whooshes = [t for k, t in ev if k == "whoosh"]
    pops = [t for k, t in ev if k == "pop"]
    assert whooshes == [6.0 - video.WHOOSH_LEAD, 12.0 - video.WHOOSH_LEAD, 35.0 - video.WHOOSH_LEAD]
    assert pops == [0.15, 41.15]


def test_mix_filter_levels_and_inputs():
    ev = [("whoosh", 5.75), ("pop", 0.15), ("pop", 9.15)]
    f = video.mix_filter(ev, True, {"whoosh": 2, "pop": 3}, True)
    assert f"[1:a]volume={video.MUSIC_VOLUME}" in f and "acompressor" in f
    assert "adelay=5750|5750" in f and "adelay=150|150" in f and "adelay=9150|9150" in f
    assert "amix=inputs=5" in f and "normalize=0" in f and f.endswith("alimiter=limit=0.95:level=0[a]")
    plain = video.mix_filter([], False, {}, False)
    assert plain == "[0:a]aresample=48000[v];[v]alimiter=limit=0.95:level=0[a]"


@pytest.mark.parametrize("text,bad", [
    ("Namaste doston, aaj hum baat karenge 21 din ke rule ki", True),
    ("Aaj ki video mein dekhte hain", True),
    ("Channel ko subscribe karo", True),
    ("Tumhare phone pe forward aaya: 21 din mein aadat ban jaati hai", False),
])
def test_lint_flags_greeting_in_opening(text, bad):
    sc = {"verdict": "MYTH", "scenes": [{"subtitle": text}] + [{"subtitle": f"fact {i} here"} for i in range(8)]
          + [{"subtitle": "yeh MYTH hai"}]}
    issues = [p for p in REAL_LINT(sc) if "Greeting" in p["issue"]]
    assert bool(issues) == bad and all(p["scene"] == 0 for p in issues)


def test_lint_allows_greeting_words_after_the_opening():
    sc = {"verdict": "MYTH", "scenes": [{"subtitle": f"fact {i} here"} for i in range(5)]
          + [{"subtitle": "Hello bolke uncle ne forward bheja"}] + [{"subtitle": "yeh MYTH hai"}]}
    assert not [p for p in REAL_LINT(sc) if "Greeting" in p["issue"]]


def test_cinematic_is_the_hindi_default(monkeypatch):
    monkeypatch.delenv("IMAGE_STYLE", raising=False)
    monkeypatch.setattr(config, "FORMAT", "myth")
    assert config.image_style() == "cinematic"
    out = images.compose(images._prompt_for("Bunty stares at a WhatsApp forward"))
    assert out.startswith(images.CINEMATIC_LEAD) and images.CINEMATIC_HOST_LOOK in out and "stick" not in out
    fields = script.scene_fields()
    assert "cinematic shot" in fields and "stick" not in fields and '"subtitle"' in fields
    monkeypatch.setattr(config, "FORMAT", "whatif_en")
    assert config.image_style() == "stickman" and "stick figure" in script.scene_fields()
    monkeypatch.setenv("IMAGE_STYLE", "anime")
    with pytest.raises(ValueError):
        config.image_style()


def test_cinematic_fallback_is_not_a_stick_figure(monkeypatch):
    monkeypatch.setenv("IMAGE_STYLE", "cinematic")
    img = images.draw_fallback(3, 320, 180)
    assert img.size == (320, 180) and img.convert("L").getextrema()[1] < 200  # dark backdrop, no white figure


def _timed(parts, end=None):
    out = [{"start": t, "section": s} for t, s in parts]
    if end is not None:
        out[-1]["end"] = end
    return out


def test_chapters_from_parts():
    s = {"chapters": ["Forward aaya", "Kahan se aaya", "Research kya kehti", "Ek twist", "Yeh MYTH hai"],
         "scenes": _timed([(0, 0), (6, 0), (14, 1), (30, 1), (45, 2), (50, 3), (58, 3), (80, 4), (95, 4)], 101)}
    assert publish.chapters(s) == ["0:00 Forward aaya", "0:14 Kahan se aaya", "0:50 Ek twist", "1:20 Final faisla"]
    desc = publish.build_description({**s, "description": "d", "verdict": "MYTH", "tags": []}, [])
    assert "0:00 Forward aaya\n0:14 Kahan se aaya" in desc


@pytest.mark.parametrize("names,parts,end", [
    (["A", "B", "C"], [(0, 0), (20, 1)], 40),                               # only 2 parts
    (["A", "B", "C", "D"], [(0, 0), (20, 1), (40, 2), (60, 3)], 65),        # last part 5 s: joins C, leaving 3
    (["", "B", "C", "D"], [(0, 0), (20, 1), (40, 2), (60, 3)], 90),         # unnamed opening: B starts at 0:00
    ([], [(0, 0), (20, 1), (40, 2), (60, 3)], 90),                         # an old script without names
])
def test_chapters_follow_youtube_rules(names, parts, end):
    got = publish.chapters({"chapters": names, "scenes": _timed(parts, end)})
    expected = {0: [], 1: ["0:00 A", "0:20 B", "0:40 C"], 2: ["0:00 B", "0:40 C", "1:00 D"], 3: []}
    assert got == expected[[["A", "B", "C"], ["A", "B", "C", "D"], ["", "B", "C", "D"], []].index(names)]


def test_chapters_merge_a_short_opening_and_a_spoiling_name():
    """YouTube needs the first chapter to be 10 s too; a middle name that states the answer is merged away."""
    names = ["Cold open", "Kahan se aaya", "Ye MYTH hai", "Viral scam ka sach", "Final"]
    s = {"chapters": names, "scenes": _timed([(0, 0), (6, 1), (30, 2), (50, 3), (80, 4)], 100)}
    assert publish.chapters(s) == ["0:00 Kahan se aaya", "0:50 Viral scam ka sach", "1:20 Final"]


def test_no_chapters_without_start_times():
    assert publish.chapters({"chapters": ["A", "B", "C"], "scenes": [{"section": i} for i in range(3)]}) == []


def test_upload_sheet_flags_ai_pictures_and_lists_end_screen(tmp_path, monkeypatch):
    s = make_script(n=3)
    monkeypatch.setenv("IMAGE_STYLE", "cinematic")
    text = publish.write_upload_package(s, [], tmp_path).read_text()
    assert "Altered or synthetic content: Yes" in text and "End screen > Add element" in text
    monkeypatch.setenv("IMAGE_STYLE", "stickman")
    assert "Altered or synthetic content: No" in publish.write_upload_package(s, [], tmp_path).read_text()


def test_assemble_records_scene_starts_and_mixes_sound(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(config, "MUSIC_DIR", tmp_path / "no_music")
    img = tmp_path / "i.png"
    Image.new("RGB", (640, 360), (90, 60, 30)).save(img)
    audios, scenes = [], []
    for i, d in enumerate([4.5, 3.0]):
        a = tmp_path / f"a{i}.mp3"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=f=220:d={d}", str(a)], check=True)
        audios.append((a, d))
        scenes.append({"subtitle": "ek do teen", "on_screen_text": "WAIT..." if i else "", "section": i})
    out = video.assemble([img, img], audios, scenes, tmp_path / "w", tmp_path / "v.mp4")
    assert out.exists() and scenes[0]["start"] == 0 and scenes[1]["start"] > 4.5
    assert (tmp_path / "w" / "sfx_whoosh.wav").exists() and (tmp_path / "w" / "sfx_pop.wav").exists()


def test_mix_filter_music_volume_can_be_set():
    f = video.mix_filter([], True, {}, False, music_volume=0.12)
    assert "[1:a]volume=0.12," in f
    assert f"[1:a]volume={video.MUSIC_VOLUME}," in video.mix_filter([], True, {}, False)


def test_flux2_sends_the_whole_scene_and_keeps_the_frame(monkeypatch):
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.effect_noise((1280, 720), 60).convert("RGB").save(buf, "JPEG")
    seen = {}

    class R:
        status_code, headers, content = 200, {"content-type": "image/jpeg"}, buf.getvalue()

    monkeypatch.setattr(config, "CF_ACCOUNT_ID", "a")
    monkeypatch.setattr(config, "CF_API_TOKEN", "t")
    monkeypatch.setenv("IMAGE_STYLE", "cinematic")
    monkeypatch.setattr(images.requests, "post", lambda url, **k: seen.update(url=url, **k) or R())
    scene = " ".join(f"word{i}" for i in range(55))
    img = images._flux2(scene, 7)
    assert img.size == (1280, 720) and "flux-2-klein" in seen["url"]
    assert "word54" in seen["files"]["prompt"][1] and seen["files"]["seed"] == (None, "7")
    assert images.fit_frame(img).size == (config.WIDTH, config.HEIGHT)


def test_daily_limit_is_asked_once_and_stops_a_written_video(tmp_path, monkeypatch):
    from PIL import Image

    calls = []

    class R:
        status_code, headers, text = 429, {}, "you have used up your daily free allocation of 10,000 neurons"

    monkeypatch.setattr(config, "CF_ACCOUNT_ID", "a")
    monkeypatch.setattr(config, "CF_API_TOKEN", "t")
    monkeypatch.setattr(config, "IMAGE_DELAY_SECONDS", 0)
    monkeypatch.setattr(config, "IMAGE_PROVIDERS", ["flux2", "cloudflare", "pollinations"])
    monkeypatch.setattr(images.requests, "post", lambda *a, **k: calls.append(1) or R())
    monkeypatch.setitem(images.PROVIDERS, "pollinations", lambda p, s: Image.new("RGB", (1280, 720), "red"))
    scenes = [{"image_prompt": "x"}] * 3
    with pytest.raises(images.TooManyImageFailures, match="5:30 AM"):
        images.generate_images(scenes, tmp_path / "w", 1, cloudflare_only=True)
    assert len(calls) == 1
    paths, fallbacks = images.generate_images(scenes, tmp_path / "ai", 1)
    assert fallbacks == 0 and len(calls) <= 3  # Cloudflare is not asked again for later scenes
