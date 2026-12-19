"""Offline tests for the English "What If You..." series (VIDEO_FORMAT=whatif_en). The Hindi formats must not change."""
import json

import pytest

from pipeline import config, factcheck, lint, llm, main, publish, script, video, voice
from pipeline.llm import LLMResult


@pytest.fixture
def english(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif_en")
    monkeypatch.setattr(llm, "_cf_neurons_used", 0.0)


def en_script(n=12, verdict="UNLIKELY"):
    lines = [f"Day {i + 1} brings " + " ".join(f"change{i}x{j}" for j in range(10)) + "." for i in range(n)]
    scenes = [{"subtitle": t, "narration_tts": t, "image_prompt": "stick figure", "on_screen_text": ""} for t in lines]
    scenes[-3]["subtitle"] = scenes[-3]["narration_tts"] = f"So could this happen to you? It's {verdict.lower()}."
    return {"title": "What If You Wore a Heavy Vest?", "thumbnail_text": "10 YEARS LATER", "verdict": verdict,
            "description": "d", "tags": ["what if"], "claims": ["c"], "scenes": scenes}


def test_format_switches(english, monkeypatch):
    assert config.lang() == "en"
    assert script.verdicts() == ("POSSIBLE", "UNLIKELY", "IMPOSSIBLE")
    assert script.words_per_minute() == 165 and script.words_per_section() == 220
    assert "What If You" in script.writer_system()
    assert factcheck.checker_system() is factcheck.EN_WHATIF_CHECKER_SYSTEM
    for fmt, lang, wpm in (("myth", "hi", 140), ("whatif", "hi", 140)):
        monkeypatch.setattr(config, "FORMAT", fmt)
        assert config.lang() == lang and script.words_per_minute() == wpm
        assert "Hinglish" in script.writer_system()
    monkeypatch.setattr(config, "FORMAT", "whatif")
    assert script.verdicts() == ("MUMKIN THA", "SHAYAD", "NAMUMKIN")


def test_english_normalize_keeps_english(english):
    assert voice.normalize_tts("Between 5 - 10 years, your bones change | a lot...") == \
        "Between 5 to 10 years, your bones change. a lot."
    assert voice.normalize_subtitle("You sleep. You sleep.") == "You sleep."
    out = voice.normalize_tts("The heart is a pump and it is tired")
    assert out == "The heart is a pump and it is tired." and not voice.DEVANAGARI.search(out)


def test_hindi_normalize_unchanged(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif")
    assert voice.normalize_tts("India ne 43 runs se jeet liya, 5 - 10 overs") == \
        "India ne 43 runs से jeet liya, 5 से 10 overs।"


def test_lint_english_rules(english):
    s = en_script()
    assert lint.lint_script(s) == []
    s["scenes"][2]["subtitle"] = "Stay tuned, because it gets worse."
    s["scenes"][4]["subtitle"] = "Let me know in the comments what you would do."
    issues = " ".join(p["issue"] for p in lint.lint_script(s))
    assert "Teaser" in issues and "comments" in issues


def test_lint_english_verdict_is_a_whole_word(english):
    s = en_script(verdict="POSSIBLE")
    s["scenes"][-3]["subtitle"] = "So could this happen to you? It's impossible."
    assert any("never clearly says the verdict" in p["issue"] for p in lint.lint_script(s))


def test_lint_hindi_rules_still_apply(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif")
    s = en_script(verdict="SHAYAD")
    s["scenes"][-3]["subtitle"] = "Toh yeh timeline shayad mumkin thi."
    s["scenes"][2]["subtitle"] = "Twist aapka intezaar kar raha hai."
    assert any("Teaser" in p["issue"] for p in lint.lint_script(s))


def test_video_filter_one_shot_unchanged():
    vf = video.video_filter(3, 100, "scene_003.ass", 1)
    assert vf == (f"[0:v]scale=3840:2160:flags=lanczos,zoompan={video._motion(3, 100)}:d=100:"
                  f"s={config.WIDTH}x{config.HEIGHT}:fps={config.FPS},ass=scene_003.ass,format=yuv420p[v];"
                  "[1:a]aresample=48000,apad[a]")


def test_video_filter_two_shots():
    vf = video.video_filter(0, 100, "s.ass", 2)
    assert "split=2" in vf and "concat=n=2" in vf and "crop=iw/1.35" in vf
    assert ":d=55:" in vf and ":d=45:" in vf  # the two shots add up to the scene's frames


def test_publish_english(english, monkeypatch):
    s = en_script()
    desc = publish.build_description(s, [{"title": "NASA", "url": "https://nasa.gov"}])
    assert "Tell me in the comments" in desc and "Subscribe for more" in desc and "Yeh video" not in desc
    assert publish.hashtags(s)[0] == "#WhatIf"
    assert "what if you" in publish.search_tags(s)
    monkeypatch.setattr(config, "FORMAT", "whatif")
    assert "Aisi aur videos ke liye subscribe karo" in publish.build_description(s, [])


def test_english_writer_with_fake_model(english, monkeypatch):
    """Outline then parts, all in English; narration_tts comes from the subtitle."""
    monkeypatch.setattr(config, "TARGET_MINUTES", 4)
    notes = [{"title": f"n{i}", "snippet": "fact", "url": ""} for i in range(12)]
    monkeypatch.setattr(script, "gather_research", lambda topic: notes)
    prompts = []

    def fake(prompt, system=None, **kw):
        prompts.append((prompt, system))
        if "Plan a fast-paced" in prompt:
            n = int(prompt.split("exactly ")[1].split(" items")[0])
            return LLMResult(json.dumps({
                "title": "What If You Never Slept?", "thumbnail_text": "DAY 11", "verdict": "impossible",
                "description": "d", "tags": ["sleep"], "claims": ["c"], "short_hook": "You never sleep again. Here's day 11.",
                "sections": [{"heading": f"Day {i}", "points": ["p"]} for i in range(n)]}), "fake", "fake")
        words = " ".join(["awake"] * 22)
        return LLMResult(json.dumps({"scenes": [{"subtitle": f"You stay {words}.", "on_screen_text": "DAY 1",
                                                 "image_prompt": "you, tired"} for _ in range(10)]}), "fake", "fake")

    monkeypatch.setattr(script, "generate", fake)
    s = script.write_script("What if you never slept again?")
    assert s["verdict"] == "IMPOSSIBLE"
    assert all(sc["narration_tts"] == sc["subtitle"] for sc in s["scenes"])
    assert all(system == script.EN_WHATIF_SYSTEM for _, system in prompts)
    assert all("Hinglish" not in p and "Devanagari" not in p for p, _ in prompts)
    assert s["target_words"] == 4 * 165


def test_full_english_run_mocked(english, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "data" / "history_whatif_en.json")
    monkeypatch.setattr(config, "FAILED_TOPICS_FILE", tmp_path / "data" / "failed.json")
    monkeypatch.setattr(config, "TOPIC_OVERRIDE", "What if you wore a heavy vest for 10 years?")
    monkeypatch.setattr(config, "TARGET_MINUTES", 0.5)
    monkeypatch.setattr(config, "MAX_FALLBACK_IMAGE_SHARE", 1.0)
    monkeypatch.setattr(config, "DRY_RUN", False)
    monkeypatch.setattr(config, "IMAGE_PROVIDERS", [])
    s = en_script()
    monkeypatch.setattr(script, "write_script", lambda topic: {**s, "topic": topic})
    monkeypatch.setattr(factcheck, "fact_check_loop",
                        lambda sc: (sc, {"grounded": True, "rounds": [], "sources": [{"title": "NIH", "url": "https://nih.gov"}]}))
    monkeypatch.setattr(script, "generate", lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("offline")))
    from pipeline import tts
    real_synth = tts.synthesize

    def synth(scenes, out_dir):
        monkeypatch.setattr(config, "OFFLINE_TEST", True)
        try:
            return real_synth(scenes, out_dir)
        finally:
            monkeypatch.setattr(config, "OFFLINE_TEST", False)

    monkeypatch.setattr(main, "synthesize", synth)
    monkeypatch.setattr(main, "polish_description", lambda *a: pytest.fail("Hinglish polish must not run for English"))
    assert main.run() == 0
    out = tmp_path / "out"
    details = (out / "upload_details.txt").read_text(encoding="utf-8")
    assert "Language: English" in details and "#WhatIf" in details and "https://nih.gov" in details
    hist = json.loads(config.HISTORY_FILE.read_text(encoding="utf-8"))
    assert hist[0]["verdict"] == "UNLIKELY"


def test_main_character_in_every_english_picture(english, monkeypatch):
    from pipeline import images
    out = images._prompt_for("YOU stare at a melting clock, then you run")
    assert out.startswith(f"the main character ({images.EN_HERO_LOOK}) stare") and out.endswith("then the main character run")
    out = images._prompt_for("You the stick figure eats 40 bananas")
    assert out == f"the main character ({images.EN_HERO_LOOK}) eats 40 bananas"
    assert images._prompt_for("your house floats away") == "your house floats away"  # "your" is not the character
    assert "YOU, the main character" in script.scene_fields() and "plain grey stick figures" in script.scene_fields()
    # the look stays inside the words the image model reads
    full = images.compose(images._prompt_for("YOU sit on the moon looking at Earth, lonely, side view"))
    scene = "YOU " + " ".join(f"w{i}" for i in range(40))
    full = images.compose(images._prompt_for(scene))
    assert "w36" in full and "w37" not in full  # the scene keeps its usual 38 words; the look comes on top
    monkeypatch.setenv("IMAGE_STYLE", "cinematic")  # a cinematic English run keeps the old host rule
    assert images._prompt_for("YOU run") == "YOU run"


def test_english_thumbnail_shows_main_character(english):
    sc = [{"image_prompt": "asteroid"}, {"image_prompt": "crowd panics"}, {"image_prompt": "YOU run"}, {"image_prompt": "sky"}]
    assert main._with_hero(sc, 1) == 2 and main._with_hero(sc, 3) == 2
    assert main._with_hero([{"image_prompt": "a"}] * 3, 1) == 1  # nobody: keep the usual picture


def test_hindi_pictures_keep_the_host(monkeypatch):
    from pipeline import images
    monkeypatch.setattr(config, "FORMAT", "whatif")
    assert images._prompt_for("you see Bunty") == f"you see the host ({images.host_look()})"
