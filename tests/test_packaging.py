"""Offline tests for the hook scoring and the title + thumbnail check (pipeline/packaging.py)."""
import json

import pytest

from pipeline import config, packaging as P, script
from pipeline.llm import LLMResult

TOPIC = "Air purifiers actually clean the air inside Indian homes during winter smog"
NOTES = [{"title": "Indoor air study", "url": "https://x.org/1",
          "snippet": "Indoor PM2.5 fell by about 50% in closed bedrooms with a HEPA purifier running."}]


def ctx(verdict="AADHA SACH", notes=NOTES, title="Air Purifier Real or Fake?"):
    return P.Context(TOPIC, verdict, script.VERDICTS, notes, "Bunty", title_hint=title)


# ------------------------------------------------------------------ hooks
def test_hook_hard_rules_reject_greetings_made_up_numbers_and_the_wrong_verdict():
    c = ctx()
    assert "greeting" in P.score_hook("Namaste dosto, aaj hum air purifier check karenge.", c)["rejected"]
    assert "comment" in P.score_hook("Air purifier sach hai ya nahi, comment mein batao.", c)["rejected"]
    assert "number" in P.score_hook("Purifier se 90% bimari khatam, par sirf band kamre mein.", c)["rejected"]
    assert "MYTH" in P.score_hook("MYTH! Air purifier bilkul kaam nahi karta, paisa barbaad.", c)["rejected"]
    assert "words" in P.score_hook("Purifier?", c)["rejected"]
    assert "Hindi" in P.score_hook("Air purifier सच में kaam karta hai kya?", c)["rejected"]
    # A number from the notes, single-digit story steps and an either/or question are all fine.
    assert not P.score_hook("Aadha sach! Purifier hawa 50% saaf karta hai, par band kamre mein.", c)["rejected"]
    assert not P.score_hook("Day 1 purifier on, lekin khidki khuli toh kya hota hai?", c)["rejected"]
    assert not P.score_hook("Air purifier myth ya sach? Jawab ek shart mein chhupa hai.", c)["rejected"]


def test_hook_score_prefers_specific_on_topic_open_lines_over_hype():
    c = ctx()
    strong = P.score_hook("Aadha sach! Purifier hawa 50% saaf karta hai, par sirf band kamre mein.", c)
    vague = P.score_hook("Yeh baat jaanke tum hairan ho jaoge, sach mein shocking hai!", c)
    long = P.score_hook("Air purifier ke baare mein bahut saari baatein hain jo log internet pe bolte hain "
                        "lekin sach kuch aur hi hai", c)
    assert strong["score"] > vague["score"] and strong["score"] > long["score"]
    assert strong["properties"]["ON_TOPIC"] == 100 and vague["properties"]["ON_TOPIC"] < 50
    assert "words" in long["rejected"]  # over 16 words: too long to say before the swipe


def test_pick_hook_keeps_the_first_on_a_tie_and_returns_nothing_when_all_break_rules():
    c = ctx()
    same = "Air purifier kaam karta hai, lekin ek shart ke saath."
    best, _ = P.pick_hook([same, same.replace("shart", "condition")], c)
    assert best == same
    best, rows = P.pick_hook(["Namaste dosto!", "Hello, welcome to the channel"], c)
    assert best == "" and all(r["rejected"] for r in rows)


def test_hook_candidates_accept_objects_strings_and_drop_duplicates():
    outline = {"short_hook": "A b c d", "short_hook_options": [{"formula": "statistic", "line": "E f g h"},
                                                                "A b c d", None, {"line": ""}, "I j k l"]}
    assert P.hook_candidates(outline) == ["A b c d", "E f g h", "I j k l"]
    assert P.hook_candidates({"short_hook_options": "not a list"}) == []


# ------------------------------------------------------------------ title + thumbnail
def test_title_rules():
    c = ctx(title="Air purifier Real or Fake? Kya Sach Me Air Purifier Clean Karta Hai?")
    old = P.check_title("Air purifier Real or Fake? Kya Sach Me Air Purifier Clean Karta Hai?", c)
    assert {k for k, _, _ in old["issues"]} == {"length", "repeat"}  # 68 chars, says "purifier" twice
    assert "host" in P.check_title("Air Purifier Real or Fake? Bunty Ka Sach", c)["rejected"]
    assert "answer" in P.check_title("Air Purifier Aadha Sach Hai", c)["rejected"]
    assert "number" in P.check_title("Air Purifier 99% Bimari Rokta Hai?", c)["rejected"]
    assert not P.check_title("Air Purifier Real or Fake? Myth Ya Sach?", c)["rejected"]  # either/or asks
    hype = P.check_title("Ye Shocking Baat Jaanke Hairan Ho Jaoge! Air Purifier Ka Sach", c)
    assert {"mobile", "vague"} <= {k for k, _, _ in hype["issues"]}
    assert "limit" in P.check_title("Air purifier " + "a" * 100, c)["rejected"]


def test_thumbnail_rules():
    c = ctx()
    title = "Air Purifier Real or Fake? Khidki Khuli To Bekaar?"
    issues = lambda th: {k for k, _, _ in P.check_thumbnail(th, title, c)["issues"]}  # noqa: E731
    assert issues("KHIDKI KHULI?") == {"duplicate"}
    assert issues("SACH YA JHOOTH?") == {"generic"}
    assert issues("BAND KAMRA YA KHULI KHIDKI WALA GHAR?") >= {"thumb-length"}
    assert issues("SIRF 50%?") == set()
    assert P.check_thumbnail("AADHA SACH", title, c)["rejected"]       # answers before the click
    assert P.check_thumbnail("MYTH!", title, c)["rejected"]
    assert P.check_thumbnail("सच?", title, c)["rejected"]


def test_pick_package_finds_the_best_pair_and_reports_every_pair():
    c = ctx(title="Air purifier Real or Fake? Kya Sach Me Air Purifier Clean Karta Hai?")
    titles = ["Air purifier Real or Fake? Kya Sach Me Air Purifier Clean Karta Hai?",
              "Air Purifier Real or Fake? Khidki Khuli To Bekaar?"]
    thumbs = ["SACH YA JHOOTH?", "KHIDKI KHULI?", "SIRF 50%?"]
    title, thumb, rows = P.pick_package(titles, thumbs, c)
    assert (title, thumb) == (titles[1], "SIRF 50%?") and len(rows) == 6
    assert P.pick_package(["Bunty Ka Sach"], ["MYTH"], c)[:2] == ("", "")


def test_english_series_rules(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif_en")
    c = P.Context("What if you never slept again?", "IMPOSSIBLE", script.EN_WHATIF_VERDICTS,
                  [{"title": "n", "snippet": "Randy Gardner stayed awake for 11 days."}])
    assert "series" in {k for k, _, _ in P.check_title("You Never Sleep Again", c)["issues"]}
    assert not P.check_title("What If You Never Slept Again?", c)["issues"]
    # IMPOSSIBLE is this video's verdict; POSSIBLE inside it is not another verdict.
    assert not P.score_hook("You never sleep again. By day 11 it gets impossible.", c)["rejected"]
    assert "POSSIBLE" in P.score_hook("Never sleeping again is totally possible, say scientists.", c)["rejected"]
    assert "Day <number>" in P.formulas_prompt() and "Sab kehte hain" not in P.formulas_prompt()


# ------------------------------------------------------------------ improve(): the step write_script calls
OUTLINE = {
    "title": "Air purifier Real or Fake? Kya Sach Me Air Purifier Clean Karta Hai?",
    "title_options": ["Air Purifier Real or Fake? Khidki Khuli To Bekaar?"],
    "thumbnail_text": "SACH YA JHOOTH?", "thumbnail_options": ["KHIDKI KHULI?", "SIRF 50%?"],
    "verdict": "AADHA SACH",
    "short_hook": "Air purifier ke baare mein yeh baat koi nahi batata, shocking hai!",
    "short_hook_options": [{"formula": "statistic",
                            "line": "Aadha sach! Purifier hawa 50% saaf karta hai, par sirf band kamre mein."},
                           {"formula": "question", "line": "Namaste dosto, aaj air purifier check karte hain."}],
}
PICKED = ("title", "thumbnail_text", "short_hook")


def _copy(outline):
    return json.loads(json.dumps(outline))


def test_improve_picks_the_best_candidates():
    o = _copy(OUTLINE)
    report = P.improve(o, TOPIC, NOTES, script.VERDICTS, "Bunty")
    assert o["title"] == "Air Purifier Real or Fake? Khidki Khuli To Bekaar?" and o["thumbnail_text"] == "SIRF 50%?"
    assert o["short_hook"].startswith("Aadha sach! Purifier hawa 50%")
    assert report["hooks"][0]["hook"] == o["short_hook"] and report["hooks"][-1]["rejected"]
    json.dumps(report)  # goes into script_draft.json


def test_improve_without_options_changes_nothing():
    o = {k: OUTLINE[k] for k in PICKED + ("verdict",)}
    before = dict(o)
    assert P.improve(o, TOPIC, NOTES, script.VERDICTS, "Bunty") == {} and o == before


def test_improve_keeps_the_outline_choice_when_every_option_breaks_a_rule():
    o = {"title": "Bunty Ka Sach: Air Purifier", "title_options": ["Air Purifier Aadha Sach Hai"],
         "thumbnail_text": "MYTH", "thumbnail_options": ["AADHA SACH"], "verdict": "AADHA SACH",
         "short_hook": "Namaste dosto!", "short_hook_options": ["Hello welcome back"]}
    before = dict(o)
    P.improve(o, TOPIC, NOTES, script.VERDICTS, "Bunty")
    assert o == before


def test_improve_never_raises_and_changes_nothing_on_an_error(monkeypatch):
    for target in ("pick_package", "pick_hook"):  # an error in the hook step must not leave a half-changed title
        def boom(*a, **k):
            raise RuntimeError("bug")
        monkeypatch.setattr(P, target, boom)
        o = _copy(OUTLINE)
        report = P.improve(o, TOPIC, NOTES, script.VERDICTS, "Bunty")
        assert "bug" in report["error"] and o == OUTLINE
        monkeypatch.undo()
    # Garbage option fields are ignored, not fatal.
    junk = dict(_copy(OUTLINE), title_options="x", thumbnail_options=[1, None], short_hook_options={"a": 1})
    assert "error" not in P.improve(junk, TOPIC, NOTES, script.VERDICTS, "Bunty")
    assert "error" not in P.improve({"title": None, "short_hook": 5}, TOPIC, None, script.VERDICTS, "")


# ------------------------------------------------------------------ cases from the independent review
def test_stated_verdicts_are_caught_even_with_an_or_or_ya_elsewhere():
    myth = ctx(verdict="MYTH")
    assert P.score_hook("Ek ya do din mein? Pura MYTH hai, purifier se kuch nahi hota.", ctx())["rejected"]
    assert P.check_title("Air Purifier Real or Fake? Pura MYTH Hai", ctx(verdict="MYTH"))["rejected"]
    # "sach" stated as the answer is a verdict; the everyday "sach" is not.
    assert "SACH" in P.score_hook("Yeh sach hai! Purifier hawa 50% saaf karta hai.", myth)["rejected"]
    assert "SACH" in P.score_hook("BILKUL SACH: purifier hawa 50% saaf karta hai.", ctx())["rejected"]
    for fine in ("Air purifier ka sach: hawa 50% saaf, par band kamre mein.",
                 "Kya sach mein purifier hawa saaf karta hai? Jawab ulta hai.",
                 "Kya yeh sach hai? Purifier ka 50% wala dawa check karte hain.",
                 "Air purifier myth ya sach? Jawab ek shart mein chhupa hai."):
        assert not P.score_hook(fine, myth)["rejected"], fine
    assert P.score_hook("Jhootha hai yeh purifier ka dawa, sirf 50% kaam.", ctx())["rejected"]
    # A SACH video must not give its answer away in the title either.
    assert P.check_title("Air Purifier Bilkul Sach Hai", ctx(verdict="SACH"))["rejected"]
    assert not P.check_title("Air Purifier Ka Sach: Kaam Karta Hai?", ctx(verdict="SACH"))["rejected"]
    # A real question names a verdict word without stating it.
    wi = P.Context("Kya hota agar Netaji laut aate?", "SHAYAD", script.WHATIF_VERDICTS, [], "Bunty")
    assert not P.score_hook("Kya Netaji ka laut aana namumkin tha? Jawab chaunkane wala hai.", wi)["rejected"]
    assert P.score_hook("Netaji ka laut aana namumkin tha, sab yahi kehte hain.", wi)["rejected"]


def test_single_digits_with_a_size_need_a_source_and_host_variants_are_caught():
    c = ctx()
    for bad in ("Purifier ka bill 5 lakh tak jaata hai, sach mein.", "Purifier 3x saaf hawa deta hai, par kab?",
                "Sirf ₹9 mein purifier jaisi hawa? Koi nahi batata.", "Purifier ke 2 crore buyers galat hain."):
        assert "number" in P.score_hook(bad, c)["rejected"], bad
    assert not P.score_hook("Day 1 purifier on, lekin khidki khuli toh kya hota hai?", c)["rejected"]
    assert "host" in P.check_title("Bunty's Air Purifier Test: Real or Fake?", c)["rejected"]


def test_hook_lines_must_be_text():
    outline = {"short_hook": ["Aadha sach! Purifier hawa 50% saaf."],
               "short_hook_options": [{"line": ["Aadha sach!"]}, {"line": 42}, "Air purifier kaam karta hai kya?"]}
    assert P.hook_candidates(outline) == ["Air purifier kaam karta hai kya?"]


def test_a_verdict_plus_fact_hook_beats_a_fact_free_teaser():
    """The myth outline asks for "the verdict plus the most surprising fact"; the scorer must not undo that."""
    myth = ctx(verdict="MYTH")
    good = "MYTH! Purifier khidki khuli ho toh hawa saaf hi nahi karta."
    teaser = "Kya purifier sach mein kaam karta hai? Kyun koi nahi batata? Kaise?"
    best, rows = P.pick_hook([teaser, good], myth)
    assert best == good, rows


def test_english_topic_words_match_other_forms():
    c = P.Context("What if you never slept again?", "IMPOSSIBLE", script.EN_WHATIF_VERDICTS, [])
    assert c.names_subject("Skip sleep for a week and your brain does this.")
    assert c.names_subject("Sleeping less than you think? Here's the cost.")
    assert not c.names_subject("Your body has a problem with that.")


def test_whatif_titles_keep_the_series_opening(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif")
    c = P.Context("Kya hota agar Netaji laut aate?", "SHAYAD", script.WHATIF_VERDICTS, [], "Bunty")
    assert "series" in {k for k, _, _ in P.check_title("Netaji Laut Aate To?", c)["issues"]}
    assert "series" not in {k for k, _, _ in P.check_title("Kya Hota Agar Netaji Laut Aate?", c)["issues"]}


# ------------------------------------------------------------------ write_script end to end with a fake model
@pytest.mark.parametrize("fmt", ["myth", "whatif", "whatif_en"])
def test_write_script_asks_for_options_in_the_same_request(monkeypatch, fmt):
    monkeypatch.setattr(config, "FORMAT", fmt)
    monkeypatch.setattr(config, "TARGET_MINUTES", 4)
    notes = [dict(NOTES[0], title=f"n{i}") for i in range(10)]
    monkeypatch.setattr(script, "gather_research", lambda topic: notes)
    calls, sections = [], []
    verdict = script.verdicts()[0]

    def fake(prompt, **k):
        calls.append(prompt)
        if "sections\": [exactly" in prompt:
            n = int(prompt.split("exactly ")[1].split(" items")[0])
            sections.extend(range(n))
            out = {"title": "Air purifier Real or Fake? Kya Sach Me Air Purifier Clean Karta Hai?",
                   "thumbnail_text": "SACH YA JHOOTH?", "verdict": verdict, "description": "d", "tags": ["a"],
                   "claims": ["c"], "short_hook": "Air purifier ke baare mein yeh baat koi nahi batata.",
                   "title_options": ["Air Purifier Se Saaf Hawa? Band Kamre Ka Sach"],
                   "thumbnail_options": ["SIRF 50%?"],
                   "short_hook_options": [{"formula": "statistic", "line": "Purifier hawa 50% saaf karta hai, "
                                                                           "par sirf band kamre mein."}],
                   "sections": [{"heading": f"h{i}", "points": ["p"]} for i in range(n)]}
            if fmt == "whatif_en":
                out["title"], out["title_options"] = "What If You Never Opened A Window?", []
            return LLMResult(json.dumps(out))
        words = " ".join(["purifier"] * 26)
        return LLMResult(json.dumps({"scenes": [{"narration_tts": "हवा " + words, "subtitle": "hawa " + words,
                                                 "image_prompt": "stick figure"} for _ in range(10)]}))

    monkeypatch.setattr(script, "generate", fake)
    s = script.write_script(TOPIC)
    outline_prompt = calls[0]
    assert "HOOK FORMULAS" in outline_prompt and "short_hook_options" in outline_prompt
    assert "title_options" in outline_prompt and "thumbnail_options" in outline_prompt
    # One outline request plus one per part, exactly as before: choosing costs no extra AI request.
    assert len(calls) == 1 + len(sections) and sum("HOOK FORMULAS" in c for c in calls) == 1
    assert s["thumbnail_text"] == "SIRF 50%?"
    assert s["short_hook"].startswith("Purifier hawa 50%")
    if fmt != "whatif_en":
        assert s["title"] == "Air Purifier Se Saaf Hawa? Band Kamre Ka Sach"
        # The parts are written after the pick, so they follow the picked title.
        assert all("Band Kamre Ka Sach" in c for c in calls[1:])


# ------------------------------------------------------------------ cases from the second independent review
def test_fake_words_negations_and_rhetorical_questions():
    sach, myth = ctx(verdict="SACH"), ctx(verdict="MYTH")
    assert P.check_title("Air Purifier Real or Fake? Pura Scam Hai", sach)["rejected"]
    assert P.check_title("Air Purifier Real or Fake? Pura Scam Hai", myth)["rejected"]  # gives the answer away
    assert P.score_hook("Purifier fake hai? Haan, pura fake, sirf paisa barbaad.", ctx())["rejected"]
    assert "negated" in P.score_hook("Yeh myth nahi hai! Purifier hawa 50% saaf karta hai.", myth)["rejected"]
    en = P.Context("What if you never slept again?", "IMPOSSIBLE", script.EN_WHATIF_VERDICTS, [])
    assert "negated" in P.score_hook("Not impossible, scientists say, if you never sleep again.", en)["rejected"]
    assert P.score_hook("Kya aapko pata hai ki purifier ka dawa pura MYTH hai?", sach)["rejected"]
    assert P.score_hook("Yeh claim false hai, purifier hawa saaf karta hai.", sach)["rejected"]
    assert P.score_hook("Yeh baat bilkul true hai, purifier hawa 50% saaf karta hai.", myth)["rejected"]
    assert "three times" in P.score_hook("MYTH MYTH MYTH purifier kya kyun kaise lekin?", myth)["rejected"]
    assert P.check_title("Air Purifier का सच", myth)["rejected"]


def test_questions_and_reported_beliefs_state_no_verdict():
    for verdict in ("MYTH", "SACH", "AADHA SACH"):
        c = ctx(verdict=verdict)
        for title in ("Air Purifier: Myth or Fact?", "Air Purifier Myth Hai Ya Sach?"):
            assert not P.check_title(title, c)["rejected"], (verdict, title)
    sach = ctx(verdict="SACH")
    assert not P.score_hook("Sab kehte hain yeh myth hai. Research bilkul ulta bolti hai.", sach)["rejected"]
    assert not P.score_hook("Khuli khidki mein purifier bekaar, aur research yahi kehti hai.", ctx(verdict="MYTH"))[
        "rejected"]
    wi = P.Context("Kya hota agar Netaji laut aate?", "NAMUMKIN", script.WHATIF_VERDICTS, [], "Bunty")
    for hook in ("Netaji laut aate, toh kya yeh mumkin tha?", "Netaji ka laut aana mumkin tha kya?",
                 "Kaise mumkin tha Netaji ka lautna?"):
        assert not P.score_hook(hook, wi)["rejected"], hook
    en = P.Context("What if you never slept again?", "POSSIBLE", script.EN_WHATIF_VERDICTS, [])
    assert not P.score_hook("Everyone says it's impossible. Randy Gardner proved otherwise.", en)["rejected"]
    assert P.score_hook("Did you know never sleeping again is impossible?", en)["rejected"]


def test_sized_digits_and_english_fact_hooks():
    c = ctx()
    for bad in ("Sirf ₹ 9 mein purifier jaisi saaf hawa milti hai.", "Purifier ke 5-lakh buyers yeh galti karte hain.",
                "Sirf 9 rupaye mein ghar ki hawa saaf, purifier bekaar."):
        assert "number" in P.score_hook(bad, c)["rejected"], bad
    en = P.Context("What if you never slept again?", "IMPOSSIBLE", script.EN_WHATIF_VERDICTS,
                   [{"title": "n", "snippet": "Randy Gardner stayed awake for 11 days."}])
    fact = "Never sleep again? Impossible. Randy Gardner's brain failed by day 11."
    teaser = "Never sleeping again? Why would your body care? Nobody knows how."
    assert P.pick_hook([teaser, fact], en)[0] == fact


def test_write_script_never_speaks_a_list_hook(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")
    monkeypatch.setattr(script, "gather_research", lambda topic: NOTES * 10)
    outline = {"title": "Air Purifier Real or Fake?", "thumbnail_text": "SIRF 50%?", "verdict": "MYTH",
               "description": "d", "claims": ["c"], "tags": [], "sections": [{"heading": "h", "points": ["p"]}],
               "short_hook": ["MYTH! Purifier khuli khidki mein bekaar hai."]}
    monkeypatch.setattr(script, "write_outline", lambda *a, **k: outline)
    monkeypatch.setattr(script, "write_section", lambda *a, **k: [{"subtitle": "s", "narration_tts": "s"}])
    monkeypatch.setattr(script, "validate_script", lambda *a, **k: None)
    assert script.write_script(TOPIC)["short_hook"] == ""


def test_short_title_still_catches_a_verdict_after_an_either_or_pair():
    s = {"title": "Air purifier real or fake", "short_hook": ""}
    assert script.clean_short_title("Myth ya sach? Pura MYTH hai purifier", s) == ""
    assert script.clean_short_title("Purifier Myth Ya Sach? Jaano Abhi", s) == "Purifier Myth Ya Sach? Jaano Abhi"


# ------------------------------------------------------------------ 16 Dec fixes
PLASSEY = "Kya hota agar British Plassey ki ladai haar jaate 1757 mein?"
PLASSEY_NOTES = [{"title": "Battle of Plassey", "url": "https://x.org/p",
                  "snippet": "The Battle of Plassey in 1757 gave the East India Company control of Bengal."}]
LONG_SERIES = "Kya Hota Agar Plassey Mein British Haar Jaate? Bharat Ka Naqsha Badal Jaata?\u201d"
NO_SERIES = "Plassey Haarte Toh Kya French Bengal Pe Raj Karte?"


def test_stray_quote_marks_are_dropped_but_quoted_phrases_stay():
    assert P.tidy(LONG_SERIES).endswith("Jaata?")
    assert P.tidy("\u201cKya Hota Agar Netaji Laut Aate?\u201d") == "Kya Hota Agar Netaji Laut Aate?"
    assert P.tidy('"Kya Hota Agar Netaji Laut Aate?"') == "Kya Hota Agar Netaji Laut Aate?"
    assert P.tidy('Kya "Bhoot Bangla" Sach Hai?') == 'Kya "Bhoot Bangla" Sach Hai?'
    assert P.tidy('Kya Sach Mein "Bhoot Bangla"') == 'Kya Sach Mein "Bhoot Bangla"'
    assert P.tidy('\u201cBhoot\u201d aur \u201cChudail\u201d') == '\u201cBhoot\u201d aur \u201cChudail\u201d'
    assert P.tidy("  Air\n purifier  ") == "Air purifier" and P.tidy(None) == "" and P.tidy('"') == ""
    # Found by the separate check: a wrapped title with a quoted phrase inside, a stray quote after an inch mark,
    # and quote-only text.
    assert P.tidy('"Kya Hota Agar "Titanic" Na Doobta?"') == 'Kya Hota Agar "Titanic" Na Doobta?'
    assert P.tidy('Phone Ki 6.5" Screen Ka Sach?\u201d') == 'Phone Ki 6.5" Screen Ka Sach?'
    assert P.tidy('"""') == "" and P.tidy("Students' Ka Sach?") == "Students' Ka Sach?"
    for text in ('"Kya Hota Agar "Titanic" Na Doobta?"', '"""', '"a "b', 'x" "y', '\u201d\u201ca\u201d'):
        assert P.tidy(P.tidy(text)) == P.tidy(text)
    assert script.clean_short_title("Kya Hota Agar Netaji Laut Aate?\u201d", {"title": "x"}).endswith("?")
    assert script.clean_overlay("\u201cPLASSEY 1757\u201d") == "PLASSEY 1757"


def test_first_question_trims_long_two_question_titles_only(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")
    assert P.first_question(LONG_SERIES, PLASSEY) == ""  # myth videos keep their titles as written
    monkeypatch.setattr(config, "FORMAT", "whatif")
    assert P.first_question(LONG_SERIES, PLASSEY) == "Kya Hota Agar Plassey Mein British Haar Jaate?"
    assert P.first_question("Plassey Mein British Haar Jaate Toh Kya Hota? Bharat Ka Naqsha Badal Jaata?",
                            PLASSEY) == ""  # the first question has no series opening
    assert P.first_question("Kya Hota Agar Yeh Sab Ulta Ho Jaata? Plassey Ki Ladai Ka Doosra Ant Dekho Aaj",
                            PLASSEY) == ""  # the first question never names the topic
    assert P.first_question("Kya Hota Agar Netaji Laut Aate? Desh Badal Jaata?", PLASSEY) == ""  # short already
    assert P.first_question("Kya Yeh Sach Hai Ya Sirf Ek Afwaah? Air Purifier Ka Poora Sach Samjho", TOPIC) == ""
    assert P.first_question("Sach Ya Jhooth? Air Purifier Winter Smog Mein Kitna Kaam Karta Hai Ghar Pe", TOPIC) == ""
    assert P.first_question("Air Purifier Winter Smog Mein Kitna Kaam Karta Hai Band Kamre Mein Bhi Aaj", TOPIC) == ""


def test_whatif_16_dec_titles_keep_the_series_opening(monkeypatch):
    """16 Dec: the series title (77 characters with a stray quote) lost to a shorter one without "Kya Hota Agar"."""
    monkeypatch.setattr(config, "FORMAT", "whatif")
    o = {"title": LONG_SERIES, "title_options": [NO_SERIES], "thumbnail_text": "PLASSY 1757 BADLA",
         "verdict": "SHAYAD", "short_hook": "Plassey 1757 mein agar Clive haar jaata, toh kya hota?"}
    P.improve(o, PLASSEY, PLASSEY_NOTES, script.WHATIF_VERDICTS, "Bunty")
    assert o["title"] == "Kya Hota Agar Plassey Mein British Haar Jaate?"
    # Without the trimmed option, the full series title still beats the one without the opening.
    monkeypatch.setattr(P, "first_question", lambda t, topic: "")
    o2 = {"title": LONG_SERIES, "title_options": [NO_SERIES], "thumbnail_text": "PLASSY 1757 BADLA",
          "verdict": "SHAYAD"}
    P.improve(o2, PLASSEY, PLASSEY_NOTES, script.WHATIF_VERDICTS, "Bunty")
    assert o2["title"] == P.tidy(LONG_SERIES)


def test_whatif_title_without_series_still_wins_over_a_series_title_with_two_problems(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif")
    c = P.Context(PLASSEY, "SHAYAD", script.WHATIF_VERDICTS, PLASSEY_NOTES, "Bunty")
    bad = "Kya Hota Agar Unbelievable Shocking Cheez Ho Jaati Aur Duniya Hil Jaati Poori Tarah Se Aaj?"
    good = "Plassey Haarte Toh Kya Bengal French Ka Hota?"
    title, _, rows = P.pick_package([bad, good], ["CLIVE HAAR JAATA?"], c)
    assert title == good, rows


def test_english_series_weight(monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "whatif_en")
    c = P.Context("What if you stopped sleeping for a week", "IMPOSSIBLE", script.EN_WHATIF_VERDICTS, [], "Bunty")
    issues = P.check_title("Stop Sleeping For A Week And This Happens?", c)["issues"]
    assert ("series", 2.0) in {(k, w) for k, w, _ in issues}
    assert P.first_question("What If You Stopped Sleeping For A Week? Your Brain Would Do This Instead", c.topic) \
        == "What If You Stopped Sleeping For A Week?"
