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
