"""Offline tests for the Short's own script (pipeline/short_script.py) and how the pipeline uses it."""
import json

import pytest

from pipeline import config, llm, main, short_script, shorts
from pipeline.aiutil import AIError
from pipeline.llm import LLMResult


@pytest.fixture(autouse=True)
def _hinglish(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")
    monkeypatch.setattr(llm, "_cf_neurons_used", 0.0)


def video(verdict="MYTH"):
    subs = ["Bunty ne WhatsApp pe padha ki 21 din mein habit ban jaati hai.",
            "Yeh idea 1960 ki ek book se aaya tha.",
            "London ki ek study mein 96 log the.",
            "Average 66 din lage, range 18 se 254 din thi.",
            "Toh kya 21 din galat hai? Study ka jawab alag hai.",
            "Missed din se kuch nahi bigadta, consistency matter karti hai.",
            f"Toh verdict: {verdict}. 21 din wala number pakka nahi hai.",
            "Tum kaunsa claim check karwana chahoge? Comments mein batao."]
    scenes = [{"subtitle": s, "narration_tts": "यह " + s, "image_prompt": "x", "on_screen_text": ""} for s in subs]
    return {"title": "21 Din Mein Habit? Sach Ya Myth", "thumbnail_text": "21 DIN?", "verdict": verdict,
            "short_hook": "Sab kehte hain 21 din mein habit banti hai. Research ulta bolti hai.",
            "description": "d", "claims": ["c"], "scenes": scenes}


def beat(sub, scene, overlay=""):
    return {"subtitle": sub, "narration_tts": "यह " + sub, "on_screen_text": overlay, "scene": scene}


def say(b, sub):
    """Change a beat's words, keeping its narration in step (same numbers, Devanagari)."""
    b.update(subtitle=sub, narration_tts="यह " + sub)


def good_beats(verdict="MYTH"):
    return [beat("London ki study mein average 66 din lage, 21 nahi.", 3, "66 DIN"),
            beat("Toh 21 din wala number aaya kahan se? Ek 1960 ki book se.", 2),
            beat("Aur ek din miss kiya toh? Wahan kahani palat jaati hai.", 5),
            beat(f"Verdict: {verdict}. Range 18 se 254 din thi, consistency matter karti hai.", 6, verdict)]


BUDGET = 80


def test_good_beats_pass():
    out = short_script.check_beats(good_beats(), video(), BUDGET)
    assert [b["scene"] for b in out] == [3, 2, 5, 6]
    assert out[0]["on_screen_text"] == "66 DIN"


@pytest.mark.parametrize("change, reason", [
    (lambda b: b[0].update(subtitle="Average 70 din lage.", narration_tts="यह 70 din"), "never says"),
    (lambda b: b[1].update(scene=3), "reuses the picture"),
    (lambda b: b[1].update(scene=1), "hook line shows it"),
    (lambda b: b[1].update(scene=99), "needs 'scene'"),
    (lambda b: say(b[0], "Verdict pehle hi: MYTH."), "gives the verdict away"),
    (lambda b: (say(b[3], "Range 18 se 254 din thi."), b[3].update(on_screen_text="")), "must say the verdict"),
    (lambda b: say(b[2], "Aage dekhte hain kya hota hai, ant tak dekho."), "teaser"),
    (lambda b: b[0].update(subtitle="यह hindi letters"), "Devanagari"),
    (lambda b: b[0].update(narration_tts="London study 66 din 21"), "Devanagari"),
    (lambda b: b[0].update(narration_tts="यह 66 din"), "different numbers"),
    (lambda b: say(b[1], "Comments mein batao, 1960 ki book?"), "comments"),
    (lambda b: say(b[1], " ".join(["shabd"] * 31)), "at most"),
    (lambda b: say(b[0], "Sab kehte hain 21 din mein habit banti hai. Research ulta bolti hai!"),
     "repeats the hook"),
    (lambda b: b.pop(), None),
])
def test_bad_beats_are_rejected(change, reason):
    beats = good_beats()
    change(beats)
    if reason is None:  # 3 beats is still allowed, but the verdict beat is gone now
        reason = "must say the verdict"
    with pytest.raises(ValueError, match=reason):
        short_script.check_beats(beats, video(), BUDGET)


def test_beat_count_and_length_limits():
    with pytest.raises(ValueError, match="beats"):
        short_script.check_beats(good_beats()[:2], video(), BUDGET)
    with pytest.raises(ValueError, match="beats"):
        short_script.check_beats(good_beats() * 2, video(), BUDGET)
    with pytest.raises(ValueError, match="too long"):
        short_script.check_beats(good_beats(), video(), 20)
    with pytest.raises(ValueError, match="too thin"):
        short_script.check_beats(good_beats(), video(), 400)


def test_other_verdict_on_screen_is_rejected():
    beats = good_beats("AADHA SACH")
    beats[2]["on_screen_text"] = "MYTH!"
    with pytest.raises(ValueError, match="another verdict"):
        short_script.check_beats(beats, video("AADHA SACH"), BUDGET)
    assert short_script.check_beats(good_beats("AADHA SACH"), video("AADHA SACH"), BUDGET)


def test_overlay_number_not_in_beat_is_dropped():
    beats = good_beats()
    beats[1]["on_screen_text"] = "254 DIN"
    assert short_script.check_beats(beats, video(), BUDGET)[1]["on_screen_text"] == ""


def test_numbers_with_commas_match():
    v = video()
    v["scenes"][2]["subtitle"] = "Ek study mein 1,000 log the."
    beats = good_beats()
    beats[1] = beat("Ek study mein 1000 log the, aur 1960 ki book bhi.", 2)
    assert short_script.check_beats(beats, v, BUDGET)


def fake_llm(monkeypatch, writer_replies, checker_replies):
    calls = {"writer": 0, "checker": 0}
    writer, checker = iter(writer_replies), iter(checker_replies)

    def gen(prompt, system=None, **k):
        if prompt.startswith("Compare a YouTube Short"):
            calls["checker"] += 1
            reply = next(checker)
        else:
            calls["writer"] += 1
            reply = next(writer)
        if isinstance(reply, Exception):
            raise reply
        return LLMResult(json.dumps(reply), "fake", "fake")

    monkeypatch.setattr(short_script, "generate", gen)
    return calls


def test_write_short_script_puts_hook_first(monkeypatch):
    calls = fake_llm(monkeypatch, [{"beats": good_beats()}], [{"ok": True, "problems": []}])
    out = short_script.write_short_script(video(), 40)
    assert out[0]["subtitle"] == video()["short_hook"] and out[0]["scene"] == 1
    assert out[0]["on_screen_text"] == "21 DIN?"
    assert len(out) == 5 and calls == {"writer": 1, "checker": 1}


def test_rule_failure_is_fed_back_and_retried(monkeypatch):
    bad = good_beats()
    say(bad[0], "Average 70 din.")
    seen = []

    def gen(prompt, system=None, **k):
        if prompt.startswith("Compare"):
            return LLMResult('{"ok": true, "problems": []}', "f", "f")
        seen.append(prompt)
        return LLMResult(json.dumps({"beats": bad if len(seen) == 1 else good_beats()}), "f", "f")

    monkeypatch.setattr(short_script, "generate", gen)
    assert short_script.write_short_script(video(), 40)
    assert "never says" in seen[1] and "never says" not in seen[0]


def test_read_through_problems_rewrite_then_give_up(monkeypatch):
    no = {"ok": False, "problems": ["2: makes the claim stronger"]}
    calls = fake_llm(monkeypatch, [{"beats": good_beats()}] * 2, [no, no])
    assert short_script.write_short_script(video(), 40) is None
    assert calls == {"writer": 2, "checker": 2}


def test_read_through_problem_then_fixed(monkeypatch):
    calls = fake_llm(monkeypatch, [{"beats": good_beats()}] * 2,
                     [{"ok": False, "problems": ["1: wrong"]}, {"ok": True, "problems": []}])
    assert short_script.write_short_script(video(), 40)
    assert calls == {"writer": 2, "checker": 2}


def test_ok_true_with_problems_is_not_ok(monkeypatch):
    fake_llm(monkeypatch, [{"beats": good_beats()}] * 2, [{"ok": True, "problems": ["3: new fact"]}] * 2)
    assert short_script.write_short_script(video(), 40) is None


@pytest.mark.parametrize("writer, checker", [
    ([AIError("down")] * 3, []),
    ([{"beats": "nope"}] * 3, []),
    ([{"beats": good_beats()}], [AIError("down")] * 3),
    ([{"beats": good_beats()}], [{"nothing": 1}] * 3),
])
def test_any_failure_returns_none(monkeypatch, writer, checker):
    fake_llm(monkeypatch, writer, checker)
    assert short_script.write_short_script(video(), 40) is None


def test_no_hook_or_no_room_means_no_ai_call(monkeypatch):
    monkeypatch.setattr(short_script, "generate", lambda *a, **k: pytest.fail("should not call the model"))
    v = video()
    v["short_hook"] = ""
    assert short_script.write_short_script(v, 40) is None
    assert short_script.write_short_script(video(), 12) is None


def test_prompt_has_hook_verdict_and_numbered_video():
    p = short_script._prompt(video(), 80)
    assert video()["short_hook"] in p and "verdict MYTH once" in p and "\n2: London" in p
    long = video()
    long["scenes"] = long["scenes"] * 200
    assert len(short_script._video_text(long)) <= short_script.VIDEO_TEXT_LIMIT + 60


def test_word_budget():
    assert short_script.word_budget(40, 6) == int((40 - 1.2) * 140 / 60)


def test_english_beats(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif_en")
    v = video("UNLIKELY")
    for sc in v["scenes"]:
        sc["narration_tts"] = sc["subtitle"]
    beats = [{"subtitle": "The study found 66 days, not 21.", "scene": 3},
             {"subtitle": "So where did 21 come from? A 1960 book.", "scene": 2},
             {"subtitle": "Is it impossible to build a habit fast? Not quite.", "scene": 5},
             {"subtitle": "It's unlikely. The range ran from 18 to 254 days.", "scene": 6}]
    out = short_script.check_beats(beats, v, 80)
    assert all(b["narration_tts"] == b["subtitle"] for b in out)
    beats[3]["subtitle"] = "The range ran from 18 to 254 days."  # "impossible" earlier is not the verdict
    with pytest.raises(ValueError, match="must say the verdict UNLIKELY"):
        short_script.check_beats(beats, v, 80)


def test_make_short_uses_beat_pictures(monkeypatch, tmp_path):
    rendered = []
    monkeypatch.setattr(shorts, "_render", lambda i, img, aud, dur, sc, work: rendered.append((img.name, sc["subtitle"]))
                        or tmp_path / f"c{i}.mp4")
    monkeypatch.setattr(shorts, "_run", lambda *a, **k: None)
    images = [tmp_path / f"img{i}.png" for i in range(8)]
    beats = [{"audio": tmp_path / "a.mp3", "duration": 3.0, "subtitle": f"b{n}", "on_screen_text": "", "scene": s}
             for n, s in enumerate([1, 3, 2, 6])]
    shorts.make_short(images, [], [], tmp_path, tmp_path / "short.mp4", beats=beats)
    assert rendered == [("img1.png", "b0"), ("img3.png", "b1"), ("img2.png", "b2"), ("img6.png", "b3")]


def _own_short_setup(monkeypatch, tmp_path, seconds):
    beats = [{"subtitle": "s", "narration_tts": "s", "on_screen_text": "", "scene": i} for i in range(5)]
    monkeypatch.setattr(short_script, "write_short_script", lambda s, m: [dict(b) for b in beats])
    monkeypatch.setattr(main, "synthesize", lambda sc, d: [(tmp_path / "a.mp3", seconds)] * len(sc))
    made = []
    monkeypatch.setattr(main, "make_short", lambda *a, **k: made.append(k["beats"]) or tmp_path / "short.mp4")
    return made


def test_own_short_is_made_and_saved(monkeypatch, tmp_path):
    made = _own_short_setup(monkeypatch, tmp_path, 7.0)
    assert main.make_own_short(video(), [], tmp_path) == tmp_path / "short.mp4"
    saved = json.loads((tmp_path / "short_script.json").read_text(encoding="utf-8"))
    assert len(saved) == 5 and saved[0]["duration"] == 7.0 and made[0][0]["audio"] == tmp_path / "a.mp3"


def test_own_short_too_long_falls_back(monkeypatch, tmp_path):
    made = _own_short_setup(monkeypatch, tmp_path, 12.0)  # 5 x 12s = 60s > 40 x 1.25
    assert main.make_own_short(video(), [], tmp_path) is None
    assert not made and not (tmp_path / "short_script.json").exists()


def test_own_short_voice_failure_falls_back(monkeypatch, tmp_path):
    _own_short_setup(monkeypatch, tmp_path, 7.0)

    def boom(sc, d):
        raise RuntimeError("voice down")

    monkeypatch.setattr(main, "synthesize", boom)
    assert main.make_own_short(video(), [], tmp_path) is None


def test_own_short_voice_outage_skips_the_hook_retry(monkeypatch, tmp_path):
    """The voice service already used its retry budget on the own Short, so the cut Short goes without the hook
    line instead of waiting the budget out a second time."""
    from pipeline.tts import TTSFailed

    _own_short_setup(monkeypatch, tmp_path, 7.0)

    def down(sc, d):
        raise TTSFailed("Voiceover failed for scene 0")

    monkeypatch.setattr(main, "synthesize", down)
    report = {}
    assert main.make_own_short(video(), [], tmp_path, report) is None
    assert report == {"short_voice_failed": True}


# Fixes from the separate bug check (16 Dec 2026)

def test_verdict_said_early_as_a_statement_is_rejected_but_a_question_is_fine():
    beats = good_beats()
    say(beats[0], "Sach bataun toh ye ek myth hai, average 66 din lage.")
    with pytest.raises(ValueError, match="gives the verdict away"):
        short_script.check_beats(beats, video(), BUDGET)
    beats = good_beats()
    say(beats[1], "Toh kya 21 din ek myth hai? Ek 1960 ki book se aaya.")
    assert short_script.check_beats(beats, video(), BUDGET)


def test_aadha_sach_never_counts_as_sach():
    beats = good_beats("SACH")
    say(beats[3], "Range 18 se 254 din thi, toh ye aadha sach hai.")
    beats[3]["on_screen_text"] = ""
    with pytest.raises(ValueError, match="must say the verdict SACH"):
        short_script.check_beats(beats, video("SACH"), BUDGET)
    beats[3]["on_screen_text"] = "SACH"
    with pytest.raises(ValueError, match="says AADHA SACH"):
        short_script.check_beats(beats, video("SACH"), BUDGET)
    assert short_script.check_beats(good_beats("SACH"), video("SACH"), BUDGET)


def test_very_short_beat_is_rejected():
    beats = good_beats()
    say(beats[2], "Kyun?")
    with pytest.raises(ValueError, match="at least"):
        short_script.check_beats(beats, video(), BUDGET)


def test_read_through_sees_what_the_voice_says(monkeypatch):
    prompts = []

    def gen(prompt, system=None, **k):
        prompts.append(prompt)
        return LLMResult('{"ok": true, "problems": []}', "f", "f")

    monkeypatch.setattr(short_script, "generate", gen)
    beats = short_script.check_beats(good_beats(), video(), BUDGET)
    short_script._faithful(video(), beats)
    assert "VOICE: यह London" in prompts[0] and "last two lines" in prompts[0]


def test_long_video_keeps_its_closing_scenes():
    v = video()
    v["scenes"] = [dict(v["scenes"][0], subtitle=f"Scene {i} " + "x" * 220) for i in range(60)]
    text = short_script._video_text(v)
    assert len(text) <= short_script.VIDEO_TEXT_LIMIT + 60
    assert text.startswith("0: Scene 0") and "\n59: Scene 59" in text and "middle of the video left out" in text


def test_read_through_problem_stays_in_the_feedback_after_a_rule_rejection(monkeypatch):
    bad = good_beats()
    say(bad[0], "Average 70 din.")
    writes, checks = [good_beats(), bad, good_beats()], iter([{"ok": False, "problems": ["2: adds a fact"]},
                                                               {"ok": True, "problems": []}])
    seen = []

    def gen(prompt, system=None, **k):
        if prompt.startswith("Compare"):
            return LLMResult(json.dumps(next(checks)), "f", "f")
        seen.append(prompt)
        return LLMResult(json.dumps({"beats": writes[len(seen) - 1]}), "f", "f")

    monkeypatch.setattr(short_script, "generate", gen)
    assert short_script.write_short_script(video(), 40)
    assert "adds a fact" in seen[1] and "adds a fact" in seen[2] and "never says" in seen[2]


def test_too_short_clip_is_not_a_voice_outage(monkeypatch, tmp_path):
    from pipeline.tts import TTSFailed

    _own_short_setup(monkeypatch, tmp_path, 7.0)

    def short_clip(sc, d):
        raise TTSFailed("Voiceover for scene 2 is too short (0.40s)")

    monkeypatch.setattr(main, "synthesize", short_clip)
    report = {}
    assert main.make_own_short(video(), [], tmp_path, report) is None and report == {}


def test_old_short_script_json_is_removed_when_the_short_is_cut(monkeypatch, tmp_path):
    _own_short_setup(monkeypatch, tmp_path, 12.0)  # too long, so the Short is cut
    (tmp_path / "short_script.json").write_text("[]", encoding="utf-8")
    assert main.make_own_short(video(), [], tmp_path) is None
    assert not (tmp_path / "short_script.json").exists()
