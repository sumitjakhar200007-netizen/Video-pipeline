"""The number check: opens source pages and compares what a number measures there (pipeline/numcheck.py)."""
import json

import pytest
import requests

from pipeline import config, factcheck, numcheck
from pipeline.llm import LLMResult

URL = "https://blog.example/budget"
PAGE = ("India's net household financial savings stood at just 5.1% of gross national disposable income in FY 2023-24. "
        "The rule comes from the 2005 book All Your Worth.")
BAD = "RBI ke mutabik aam Indian sirf 5.1% income bacha pata hai."


@pytest.fixture(autouse=True)
def _pages(monkeypatch):
    monkeypatch.setattr(numcheck, "_pages", {URL: PAGE})
    monkeypatch.setattr(numcheck, "_number_cache", {})
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("no network in tests"))


def make(*lines, topic="The 50-30-20 rule works in India", **extra):
    return {"topic": topic, "scenes": [{"subtitle": s, "narration_tts": s} for s in lines], **extra}


def run(script, *replies, evidence=None, judged=None):
    prompts = []

    def ask(prompt, system):
        prompts.append(prompt)
        return {"lines": [{"line": i + 1, **r} for i, r in enumerate(replies)]}

    problems = numcheck.check_numbers(script, lambda: evidence or [{"url": URL, "snippet": "x"}], ask,
                                      {} if judged is None else judged)
    return problems, prompts


@pytest.mark.parametrize("text,expected", [
    ("5.1%", [(5.1, True)]), ("5.1 percent.", [(5.1, True)]), ("6 se 8 percent", [(6, True), (8, True)]),
    ("10\u201120%", [(10, True), (20, True)]), ("₹2.95 lakh", [(295000, False)]), ("1,50,000", [(150000, False)]),
    ("100K", [(100000, False)]), ("१५ लाख", [(1500000, False)]), ("5.1 प्रतिशत", [(5.1, True)]),
    ("2 crore log", [(2e7, False)]), ("5-10 lakh", [(5e5, False), (1e6, False)]), ("US2005", []), ("3 kilo", [(3, False)]),
])
def test_find_numbers(text, expected):
    assert [(v, p) for v, p, _, _ in numcheck.find_numbers(text)] == expected


def test_same_number():
    assert numcheck._same((100000, False), (99800, False))
    assert not numcheck._same((5.1, True), (5.1, False)) and not numcheck._same((5.1, True), (5.2, True))
    assert not numcheck._same((2005, False), (2015, False))


def test_wrong_measure_is_a_problem_and_the_page_text_is_shown():
    problems, prompts = run(make("Chalo dekhte hain.", BAD),
                            {"status": "wrong", "page_measures": "share of gross national disposable income"})
    assert "gross national disposable income" in prompts[0]
    assert [p["scene"] for p in problems] == [1] and "gross national" in problems[0]["issue"]


def test_supported_needs_the_number_on_the_cited_page():
    ok, _ = run(make(BAD), {"status": "supported", "passages": ["P1"]})
    assert ok == []
    line = "Sirf 7.3% log bachate hain."
    for cited in (["P1"], [], ["P9"], None):
        bad, _ = run(make(line), {"status": "supported", "passages": cited})
        assert len(bad) == 1, cited


def test_examples_pass_and_missing_or_unknown_answers_fail():
    assert run(make("Maan lo salary ₹80,000 hai."), {"status": "example"})[0] == []
    assert len(run(make("Salary ₹80,000 hai."))[0]) == 1
    assert len(run(make("Salary ₹80,000 hai."), {"status": "looks fine"})[0]) == 1


@pytest.mark.parametrize("line,passages", [(1.0, ["P1"]), ("LINE 1", "P1"), ("1", [{"id": "P1"}])])
def test_sloppy_but_clear_replies_are_understood(line, passages):
    reply = {"lines": [{"line": line, "status": "Supported", "passages": passages}]}
    assert numcheck.check_numbers(make(BAD), lambda: [{"url": URL}], lambda p, s: reply, {}) == []


def test_skipped_lines_are_asked_again():
    answers = iter([{"lines": []}, {"lines": [{"line": 1, "status": "example"}]}])
    assert numcheck.check_numbers(make(BAD), lambda: [{"url": URL}], lambda p, s: next(answers), {}) == []


def test_topic_numbers_and_small_counts_cost_nothing():
    problems, prompts = run(make("50-30-20 rule mein 3 parts hain.", "Bas 20% bachao."))
    assert problems == [] and prompts == []


def test_each_line_is_judged_once_and_a_rewrite_is_judged_again():
    judged = {}
    assert len(run(make(BAD), {"status": "wrong"}, judged=judged)[0]) == 1
    problems, prompts = run(make(BAD), judged=judged)
    assert len(problems) == 1 and prompts == []  # unchanged: still wrong, no new request
    problems, prompts = run(make("Desh ki bachat national income ka 5.1% thi."),
                            {"status": "supported", "passages": ["P1"]}, judged=judged)
    assert problems == [] and len(prompts) == 1


def test_title_description_and_claims_are_checked():
    script = make("Hello.", title="5.1% ka sach", description="Pehla. Log 9.9% bachate hain.", claims=["Saves 5.1%"])
    problems, prompts = run(script, {"status": "wrong"}, {"status": "not_found"}, {"status": "wrong"})
    assert [p["scene"] for p in problems] == [None] * 3 and len(prompts) == 1


def test_many_lines_are_split_into_batches():
    script = make(*[f"Number {n} hai." for n in range(100, 123)])
    problems, prompts = run(script, *[{"status": "example"}] * numcheck.LINES_PER_ASK)
    assert problems == [] and len(prompts) == 3


def test_no_page_opened_does_not_reject(monkeypatch):
    monkeypatch.setattr(numcheck, "_pages", {URL: ""})
    assert run(make(BAD)) == ([], [])


def test_wikipedia_and_pubmed_text_is_used_when_the_page_is_blocked(monkeypatch):
    wiki = "https://en.wikipedia.org/wiki/Kalinga_War"
    monkeypatch.setattr(numcheck, "_pages", {wiki: "", URL: ""})
    rows = [{"url": wiki, "snippet": "100,000 were killed"}, {"url": URL, "snippet": "150,000 deported"}]
    assert numcheck.open_pages(rows) == {wiki: "100,000 were killed"}


def test_page_text_drops_scripts_and_survives_unclosed_tags():
    raw = "<style>p{width:99%}</style><nav><p>Real&nbsp;5.1%</p><script>var a='77%'</script><p>of GDP</p>"
    assert numcheck.page_text(raw) == "Real 5.1% of GDP"


class FakePage:
    encoding = "ISO-8859-1"

    def __init__(self, kind="text/html", body=b"<p>5.1% \xe2\x82\xb9</p>", error=None):
        self.headers, self.body, self.error = {"Content-Type": kind}, body, error

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        if self.error:
            raise requests.HTTPError(self.error)

    def iter_content(self, n):
        yield self.body


def test_fetch(monkeypatch):
    for page, expected in ((FakePage(), "5.1% ₹"), (FakePage("application/pdf"), ""), (FakePage(error="403"), "")):
        monkeypatch.setattr(requests, "get", lambda *a, _p=page, **k: _p)
        assert numcheck._fetch("https://a.example/x") == expected
    monkeypatch.setattr(requests, "get", lambda *a, **k: pytest.fail("must not open"))
    assert numcheck._fetch("https://news.google.com/rss/articles/x") == "" and numcheck._fetch("file:///etc/passwd") == ""


def test_loop_fixes_a_wrong_number_before_passing(monkeypatch):
    """The whole fact-check loop: the normal checker passes the script, the number check still sends it back."""
    monkeypatch.setattr(factcheck, "gather_evidence", lambda s: [
        {"id": f"E{i}", "title": "t", "url": u, "snippet": "s"} for i, u in enumerate([URL, "https://b.example", "https://c.example"], 1)])
    monkeypatch.setattr(numcheck, "_pages", {URL: PAGE, "https://b.example": "", "https://c.example": ""})
    monkeypatch.setattr(factcheck, "lint_script", lambda s: [])
    monkeypatch.setattr(config, "FACTCHECK_OPEN_SOURCES", True)

    def generate(prompt, system="", **k):
        if system == numcheck.SYSTEM:
            return LLMResult(json.dumps({"lines": [{"line": 1, "status": "wrong", "page_measures": "national income"}]}))
        return LLMResult('{"pass": true, "problems": [], "sources": ["E1"]}')

    fixed = []

    def revise(script, problems):
        fixed.append(problems)
        return {**script, "scenes": [{"subtitle": "Log kam bachate hain.", "narration_tts": "x"}]}

    monkeypatch.setattr(factcheck, "generate", generate)
    monkeypatch.setattr(factcheck, "revise_script", revise)
    script = make(BAD, title="T", thumbnail_text="T", verdict="MYTH", description="d", claims=["c"])
    final, report = factcheck.fact_check_loop(script)
    assert "5.1" not in final["scenes"][0]["subtitle"] and len(fixed) == 1
    assert "[number]" in fixed[0][0]["issue"] and report["rounds"][0]["passed"] is False


def test_a_long_problem_list_never_hides_a_scenes_own_problem(monkeypatch):
    from pipeline import script as sm

    prompts = []

    def ask(prompt, check, *a, **k):
        prompts.append(prompt)
        if "SCENES TO REWRITE" not in prompt:
            return {"verdict": "MYTH"}
        return {"scenes": {str(i): {"narration_tts": "x", "subtitle": "x", "image_prompt": "x"} for i in range(30)}}

    monkeypatch.setattr(sm, "_ask_json", ask)
    monkeypatch.setattr(sm, "validate_script", lambda *a: None)
    script = {"title": "t", "thumbnail_text": "t", "verdict": "MYTH", "description": "d", "claims": ["c"], "topic": "t",
              "scenes": [{"narration_tts": "a", "subtitle": "a", "image_prompt": "a"} for _ in range(30)]}
    problems = [{"scene": i, "issue": f"issue-{i}-" + "x" * 200} for i in range(30)]
    sm.revise_script(script, problems)
    rewrites = [p for p in prompts if "SCENES TO REWRITE" in p]
    for i in range(30):
        assert any(f"issue-{i}-" in p and f'"{i}": ' in p.split("SCENES TO REWRITE")[1] for p in rewrites), i
