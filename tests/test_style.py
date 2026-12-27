"""Offline tests for the punchier writing style (Sj, 23 Dec 2026: scripts sound boring and bland)."""
import json

import pytest

from pipeline import config, packaging, script, short_script, style, voice
from pipeline.llm import LLMResult
from tests.test_short_script import good_beats, say, video


@pytest.fixture(autouse=True)
def _hinglish(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")


LONG = "Yeh ek bahut lamba sentence hai jo khatam hone ka naam hi nahi le raha hai yaar"


def test_notes_find_long_and_textbook_lines_only():
    assert style.notes({"subtitle": "66 din. Average! 21 wala number toh gaya."}) == []
    assert "split" in style.notes({"subtitle": LONG + "."})[0]
    assert "textbook" in style.notes({"subtitle": "Yeh jaanna zaroori hai ki proof kya hai."})[0]
    assert len(style.sentences("Sirf 2.5 percent. Bas!")) == 2


def test_first_sentence_of_the_video_is_held_to_a_shorter_limit():
    line = {"subtitle": "Subah uthte hi family group mein ek naya forward aa gaya."}  # 11 words
    assert style.notes(line, 0) and not style.notes(line, 1) and not style.notes(line)


def test_english_scripts_are_left_alone(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif_en")
    assert style.notes({"subtitle": LONG}) == []
    assert "Attitude (" not in script.writer_system()


def test_attitude_reaches_both_hinglish_writers(monkeypatch):
    myth = script.writer_system()
    monkeypatch.setattr(config, "FORMAT", "whatif")
    whatif = script.writer_system()
    assert "Attitude (" in myth and "Attitude (" in whatif and myth != whatif
    assert "{side}" not in myth + whatif and "{examples}" not in myth + whatif
    assert "communities" in whatif  # history stays respectful
    assert "every scene with an imagined event" in whatif and "every scene with an imagined event" not in myth


def test_measure():
    m = style.measure({"scenes": [{"subtitle": "66 din. " + LONG + "."}, {"subtitle": "Seriously?"}]})
    assert m["sentences"] == 3 and m["over_limit"] == 1 and m["longest"] == len(LONG.split())
    assert style.measure({"scenes": []}) == {}


def test_punch_lines_keep_their_stop_but_lead_ins_and_continuers_join():
    assert voice.flow_punctuation("66 दिन। 21 वाला number तो गया।") == "66 दिन। 21 वाला number तो गया।"
    assert voice.flow_punctuation("अब सुनो। बाल सफ़ेद होते हैं।") == "अब सुनो, बाल सफ़ेद होते हैं।"
    assert voice.flow_punctuation("यह बिकता है। लेकिन क्यों?") == "यह बिकता है, लेकिन क्यों?"


def test_polish_gets_a_fix_note_only_for_flat_scenes():
    scenes = [{"subtitle": "66 din. Bas!", "narration_tts": "66 दिन। बस!", "image_prompt": "x"},
              {"subtitle": LONG + ".", "narration_tts": "यह लंबा है।", "image_prompt": "x"}]
    seen = []

    def ask(prompt, check, *a):
        seen.append(prompt)
        raise RuntimeError("stop here")
    voice.polish_script({"verdict": "MYTH", "scenes": scenes}, ask)
    sent = json.JSONDecoder().raw_decode(seen[0].split("SCENES:\n")[1])[0]
    assert "FIX" not in sent["0"] and "split" in sent["1"]["FIX"]


def _writer(monkeypatch, replies):
    seen, it = [], iter(replies)

    def gen(prompt, system=None, **k):
        if prompt.startswith("Compare"):
            return LLMResult('{"ok": true, "problems": []}', "f", "f")
        seen.append(prompt)
        return LLMResult(json.dumps(next(it)), "f", "f")
    monkeypatch.setattr(short_script, "generate", gen)
    return seen


def _flat_beats():
    beats = good_beats()
    say(beats[0], "Yeh jaanna zaroori hai ki average 66 din lage.")
    return beats


def test_flat_short_gets_one_more_try(monkeypatch):
    seen = _writer(monkeypatch, [{"beats": _flat_beats()}, {"beats": good_beats()}])
    out = short_script.write_short_script(video(), 40)
    assert len(seen) == 2 and "textbook" in seen[1] and out[1]["subtitle"].startswith("London")


def test_flat_short_is_used_when_the_retries_break_the_rules(monkeypatch):
    seen = _writer(monkeypatch, [{"beats": _flat_beats()}, {"beats": "nope"}, {"beats": []}, {"beats": 1}])
    out = short_script.write_short_script(video(), 40)
    assert len(seen) == 4 and "jaanna zaroori" in out[1]["subtitle"]


HOOK = "Sab kehte hain 21 din mein habit banti hai. Research ulta bolti hai."
SPOKEN = "सब कहते हैं 21 दिन में habit बनती है। Research उल्टा बोलती है।"


def test_hook_is_spelt_for_the_hindi_voice(monkeypatch):
    _writer(monkeypatch, [{"hook_tts": SPOKEN, "beats": good_beats()}])
    out = short_script.write_short_script(video(), 40)
    assert out[0]["subtitle"] == HOOK and out[0]["narration_tts"] == SPOKEN


@pytest.mark.parametrize("bad", [None, 5, "", HOOK, SPOKEN.replace("21", "66"), "सब गलत है 21",
                                 SPOKEN.replace("habit", "routine")])
def test_a_wrong_hook_spelling_falls_back_to_the_checked_line(bad):
    assert short_script.hook_voice(bad, HOOK) == HOOK


def test_hook_that_keeps_the_answer_open_beats_one_that_gives_it_away():
    ctx = packaging.Context("Habits form in exactly 21 days", "MYTH", script.VERDICTS,
                            [{"title": "Lally", "snippet": "average 66 days, range 18 to 254"}])
    given = "MYTH! Habit banne mein average 66 din lagte hain."
    held = "21 din mein habit? Kisi ko 254 din lage."
    generic = "Habit ke baare mein yeh baat koi nahi batata."
    best, rows = packaging.pick_hook([given, generic, held], ctx)
    assert best == held, rows


# Faults found in the logs of the 21 and 22 Dec videos

def test_scenes_that_open_the_same_way_are_flagged_from_the_third():
    scenes = [{"subtitle": f"Kalpana karo, baat number {w}."} for w in ("ek", "do", "teen", "chaar")]
    assert set(style.script_notes(scenes)) == {2, 3}


def test_spoken_source_date_is_flagged():
    assert "date" in style.notes({"subtitle": "Mayo Clinic, Mar 7, 2025, ne yeh bataya."})[0]
    assert style.notes({"subtitle": "15 August 1947 ki raat thi."}) == []


def _script(words_per_scene, n=25):
    pool = [f"shabd{i}" for i in range(words_per_scene * n)]
    subs = [" ".join(pool[i * words_per_scene:(i + 1) * words_per_scene]) for i in range(n)]
    return {"title": "t", "description": "d", "claims": ["c"], "verdict": "MYTH", "thumbnail_text": "T", "tags": [],
            "target_words": 600, "scenes": [{"subtitle": s, "narration_tts": "यह " + s, "image_prompt": "x"}
                                            for s in subs]}


@pytest.mark.parametrize("cut_to, used", [(15, True), (10, False)])
def test_a_tighter_polish_is_kept_but_a_gutted_one_is_not(monkeypatch, cut_to, used):
    """21 Dec: 25 scenes tightened to 399 words were thrown away because the floor was 420."""
    checked = _script(20)

    def polish(s, ask):
        new = json.loads(json.dumps(s))
        for sc in new["scenes"]:
            for k in ("subtitle", "narration_tts"):
                sc[k] = " ".join(sc[k].split()[:cut_to])
        return new
    monkeypatch.setattr(voice, "polish_script", polish)
    out = voice.finalize(checked, lambda *a: None)
    assert (script.word_count(out) == cut_to * 25) is used
    assert script.target_words(out) == (375 if used else 600)
    script.validate_script(out, script.target_words(out))


def test_lakh_matches_the_same_number_written_out():
    assert short_script._numbers("1.5 lakh log, 1 लाख aur 2 crore") == {"150000", "100000", "20000000"}
    assert short_script._numbers("150,000") == {"150000"} and short_script._numbers("2.5 percent") == {"2.5"}


def test_roman_only_beats_are_respelt_for_the_voice():
    beats = good_beats()
    beats[0]["narration_tts"] = beats[0]["subtitle"]
    out = short_script.check_beats(beats, video(), 80)
    assert short_script.DEVANAGARI.search(out[0]["narration_tts"])


def test_every_earlier_reason_stays_in_the_feedback(monkeypatch):
    first, second = good_beats(), good_beats()
    say(first[0], "Average 70 din.")
    second[1]["scene"] = 99
    seen = _writer(monkeypatch, [{"beats": first}, {"beats": second}, {"beats": good_beats()}])
    assert short_script.write_short_script(video(), 40)
    assert "never says" in seen[2] and "needs 'scene'" in seen[2]


# Faults of the 26 Dec what-if video

def test_a_reused_picture_is_swapped_for_the_nearest_free_one():
    beats = good_beats()
    beats[1]["scene"], beats[2]["scene"] = 3, 1  # used by beat 1, used by the hook
    assert [b["scene"] for b in short_script.check_beats(beats, video(), 80)] == [3, 4, 2, 6]


def test_number_words_match_digits():
    same = short_script.same_numbers
    assert same("Sirf 3 hafte ke paise.", "सिर्फ तीन हफ़्ते के पैसे।") and same("1 lakh log", "एक लाख लोग")
    assert same("Ek idea, 66 din.", "एक idea, 66 दिन।") and same("3 hafte", "3 हफ़्ते")
    assert not same("Sirf 3 hafte.", "सिर्फ चार हफ़्ते।") and not same("66 din", "दिन")


def test_speaker_label_is_not_spoken():
    assert voice.normalize_subtitle("Bunty: Yahan se kahani alag hai.") == "Yahan se kahani alag hai."
    assert voice.normalize_tts("बंटी: यहाँ से कहानी अलग है।") == "यहाँ से कहानी अलग है।"
    assert voice.normalize_subtitle("Bunty ne dekha.") == "Bunty ne dekha."


def _whatif(lines_by_part):
    return {"verdict": "SHAYAD", "title": "t", "claims": ["c"], "scenes": [
        {"subtitle": s, "narration_tts": s, "section": p} for p, part in enumerate(lines_by_part) for s in part]}


PARTS = [["1991 mein paisa khatam tha."], ["Sona girvi rakha gaya."],
         ["Shayad reform nahi aate.", "Private bank khul gaye.", "Mobile har haath mein tha."],
         ["Is timeline mein phone ki line lambi hoti.", "a", "b", "Shayad.", "c"]]


def test_scene_worlds_reach_the_checker_and_lint_flags_unframed_runs(monkeypatch):
    from pipeline import factcheck
    from pipeline.lint import lint_script
    s = _whatif(PARTS)
    assert script.scene_world(s, 0) == "" and "CHANGED TIMELINE" not in factcheck._prompt(s, [], 0, 5)
    monkeypatch.setattr(config, "FORMAT", "whatif")
    assert [script.scene_world(s, i) for i in (0, 1, 2, 5)] == ["real", "real", "imagined", "finale"]
    p = factcheck._prompt(s, [], 0, 5)
    assert "[0] (REAL HISTORY)" in p and "[3] (CHANGED TIMELINE)" in p and "Fail a CHANGED TIMELINE scene" in p
    assert [x["scene"] for x in lint_script(s) if "as if it really" in x["issue"]] == [4]


@pytest.mark.parametrize("index, rule", [(0, "REAL HISTORY only"), (1, "REAL HISTORY only"),
                                         (2, "CHANGED TIMELINE"), (3, "CHANGED TIMELINE")])
def test_each_part_is_told_its_world(monkeypatch, index, rule):
    monkeypatch.setattr(config, "FORMAT", "whatif")
    seen = []
    monkeypatch.setattr(script, "_ask_json", lambda p, *a, **k: seen.append(p) or {"scenes": []})
    script.write_section({"title": "t", "verdict": "SHAYAD", "sections": [{"heading": "h", "points": []}] * 4}, index, "")
    assert rule in seen[0] and ("REAL HISTORY only" in seen[0]) != ("CHANGED TIMELINE" in seen[0])
