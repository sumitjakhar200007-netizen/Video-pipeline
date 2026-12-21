"""Verdict reels ("Reel Ka Sach"): run with `python -m pytest -q`. No network and no ffmpeg needed."""
import copy
import json
from pathlib import Path

import pytest

from pipeline import verdict_reel as vr
from pipeline.host import POSES, draw_host

ROOT = Path(__file__).resolve().parents[1]
FILES = sorted((ROOT / "verdicts").glob("*.json"))


def _good():
    return json.loads((ROOT / "verdicts" / "kronos-free-bloomberg.json").read_text(encoding="utf-8"))


def test_there_are_verdict_files():
    assert FILES, "verdicts/ should hold at least one verdict file"


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_every_verdict_file_passes(path):
    v = json.loads(path.read_text(encoding="utf-8"))
    assert vr.validate(v) == []
    assert v["id"] == path.stem


def test_number_not_in_list_is_caught():
    v = _good()
    v["beats"][1]["say"] = v["beats"][1]["say"].replace("93", "97")
    assert any("97" in p for p in vr.validate(v))


def test_number_in_caption_is_checked_too():
    v = _good()
    v["caption"] += " 3 din mein 40% profit."
    problems = vr.validate(v)
    assert any("40" in p for p in problems)


def test_chart_value_must_be_a_listed_number():
    v = _good()
    v["chart"]["bars"][0]["value"] = 61.2
    assert any("61.2" in p for p in vr.validate(v))


@pytest.mark.parametrize("phrase", ["Abhi buy karo", "Telegram pe join karo", "link in bio", "पक्का profit wala tip",
                                    "ये share खरीदो", "comment karo FORECAST"])
def test_selling_and_tip_words_are_caught(phrase):
    v = _good()
    v["beats"][-1]["say"] += " " + phrase
    assert vr.validate(v), phrase


def test_no_tagging_anyone():
    v = _good()
    v["caption"] += " Credit @somecreator"
    assert any("@" in p for p in vr.validate(v))


def test_subtitles_must_be_roman():
    v = _good()
    v["beats"][0]["subtitle"] = v["beats"][0]["say"]
    assert vr.validate(v)


def test_verdict_must_come_near_the_end_and_once():
    v = _good()
    beats = v["beats"]
    beats.insert(1, copy.deepcopy(beats[4]))  # a second verdict, early
    assert vr.validate(v)


def test_verdict_word_not_shown_before_the_verdict():
    v = _good()
    v["beats"][2]["card"] = "AADHA SACH?"
    assert vr.validate(v)


def test_unknown_verdict_is_caught():
    v = _good()
    v["verdict"] = "SHAYAD"
    assert vr.validate(v)


@pytest.mark.parametrize("pose", POSES)
def test_host_draws_every_pose(pose):
    for mouth in (False, True):
        img = draw_host(pose, mouth, height=300)
        assert img.mode == "RGBA" and img.height == 300
        assert img.getbbox() is not None  # something was drawn


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_every_beat_draws_a_full_frame(path):
    v = vr.load(path)
    for beat in v["beats"]:
        img = vr.draw_frame(v, beat, mouth_open=True)
        assert img.size == (vr.W, vr.H)


def test_upload_details_say_ai_and_education():
    v = _good()
    text = vr.upload_details(v, 40.0)
    assert "Education only" in text and "AI" in text
    assert "@" not in text


# ---------- animation, music, sound ----------

def _scene(kind="verdict", path=None):
    v = json.loads((path or FILES[0]).read_text(encoding="utf-8"))
    beat = next(b for b in v["beats"] if b["kind"] == kind)
    return v, beat, vr.Scene(v, beat)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_every_beat_animates_at_many_moments(path):
    v = json.loads(path.read_text(encoding="utf-8"))
    for beat in v["beats"]:
        scene = vr.Scene(v, beat, [True, False] * 100)
        for t in (0.0, 0.1, 0.3, 0.5, 1.0, 2.0, 5.0):
            img = scene.frame(t, t, 40.0)
            assert img.size == (vr.W, vr.H)


def test_card_starts_hidden_and_settles():
    v, beat, scene = _scene("claim")
    start = scene.frame(0.0, mouth_open=False)
    end = scene.frame(30.0, mouth_open=False)
    assert start.tobytes() != end.tobytes()
    assert scene.card(29.0).tobytes() == scene.card(30.0).tobytes()  # the card is still once settled (host bobs)


def test_draw_frame_is_the_settled_picture():
    v, beat, scene = _scene("takeaway")
    assert vr.draw_frame(v, beat, False).tobytes() == scene.frame(30.0, mouth_open=False).tobytes()


def test_chart_values_appear_only_after_their_bar_is_full():
    path = next(p for p in FILES if any(b.get("show") == "chart" for b in json.loads(p.read_text())["beats"]))
    v = json.loads(path.read_text(encoding="utf-8"))
    beat = next(b for b in v["beats"] if b.get("show") == "chart")
    scene = vr.Scene(v, beat)
    n = len(v["chart"]["bars"])
    # Halfway through the first bar's growth no value is drawn: the card equals the bars-only drawing.
    t = vr.BAR_AT + vr.BAR_IN / 2
    bars_only = scene.base.copy()
    grow = [vr._ease_out((t - vr.BAR_AT - i * vr.BAR_GAP) / vr.BAR_IN) for i in range(n)]
    vr._chart_bars(bars_only, v["chart"], grow, [0.0] * n)
    assert scene.card(t).tobytes() == bars_only.tobytes()
    # At the end every value is shown.
    full = scene.base.copy()
    vr._chart_bars(full, v["chart"], [1.0] * n, [1.0] * n)
    assert scene.card(30.0).tobytes() == full.tobytes()


def test_stamp_lands_with_a_shake_then_stops():
    _, _, scene = _scene("verdict")
    hit = vr.STAMP_AT + vr.STAMP_IN
    assert scene.shake(hit - 0.05) == (0, 0)
    assert scene.shake(hit + 0.02) != (0, 0)
    assert scene.shake(hit + 1.0) == (0, 0)


def test_sound_events_follow_the_animation():
    v = json.loads(FILES[0].read_text(encoding="utf-8"))
    first = vr.beat_events(v, v["beats"][0], 0.0, True)
    assert first == [("pop", 0.05)]  # no whoosh before the first beat
    verdict = next(b for b in v["beats"] if b["kind"] == "verdict")
    ev = vr.beat_events(v, verdict, 20.0, False)
    assert ("whoosh", 19.75) in ev and ("pop", round(20.0 + vr.STAMP_AT + vr.STAMP_IN, 6)) in \
        [(k, round(t, 6)) for k, t in ev]
    chart = next((b for b in v["beats"] if b.get("show") == "chart"), None)
    if chart:
        pops = [t for k, t in vr.beat_events(v, chart, 10.0, False) if k == "pop"]
        assert len(pops) == 1 + len(v["chart"]["bars"])


def test_captions_pop_in():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.ass"
        vr.write_ass("Ek do teen char paanch chhe", 3.0, p)
        text = p.read_text(encoding="utf-8")
    assert "\\fscx85" in text and "\\t(0,120,\\fscx100\\fscy100)" in text


# ---------- languages and the closing "send us a reel" beat ----------

def test_closing_beat_is_added_in_each_language_and_breaks_no_rule():
    for code, lang in vr.LANGS.items():
        v = {"lang": code, "beats": []}
        ask = vr.ask_beat(v)
        assert ask["kind"] == "ask" and ask["say"] and ask["subtitle"] and ask["card"]
        for text in (ask["say"], ask["subtitle"], ask["card"], lang["caption_ask"]):
            assert not vr._BANNED_RE.search(text), text
            assert not vr.numbers_in(text)
        assert not any(ch in ask["subtitle"] for ch in "अआकखगमहसय")


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_every_file_ends_with_the_closing_beat(path):
    v = json.loads(path.read_text(encoding="utf-8"))
    beats = vr.beats_with_ask(v)
    assert beats[-1]["kind"] == "ask" and beats[:-1] == v["beats"]
    img = vr.Scene(v, beats[-1]).frame(30.0, mouth_open=False)
    assert img.size == (vr.W, vr.H)


def test_english_files_pair_with_hinglish_ones_and_keep_their_numbers():
    en = [p for p in FILES if p.stem.endswith("-en")]
    assert en, "there should be English versions"
    for p in en:
        e = json.loads(p.read_text(encoding="utf-8"))
        h = json.loads((p.parent / (p.stem[:-3] + ".json")).read_text(encoding="utf-8"))
        assert e["lang"] == "en" and h.get("lang", "hi") == "hi"
        assert e["verdict"] == h["verdict"]
        assert [b["value"] for b in e["chart"]["bars"]] == [b["value"] for b in h["chart"]["bars"]]


def test_english_say_must_be_english():
    v = _good()
    v["lang"] = "en"
    assert any("must be English" in p for p in vr.validate(v))


def test_english_stamp_word_is_not_shown_early():
    v = json.loads((ROOT / "verdicts" / "nifty-vwap-9ema-en.json").read_text(encoding="utf-8"))
    v["beats"][1]["card"] = "FALSE claim?"
    assert any("before the verdict beat" in p for p in vr.validate(v))


def test_upload_details_carry_the_closing_ask_and_no_paid_checks():
    v = json.loads((ROOT / "verdicts" / "nifty-vwap-9ema-en.json").read_text(encoding="utf-8"))
    text = vr.upload_details(v, 45)
    assert vr.LANGS["en"]["caption_ask"] in text and "never offer paid checks" in text
    assert text.startswith("REEL REALITY CHECK")
