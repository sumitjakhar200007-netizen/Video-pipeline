"""True-story videos from a pasted script: reading, checks, pictures. No network, no AI.

    python tests/test_story.py
"""
import copy
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from pipeline import story_check as C, story_make as M, story_pictures as P, story_text as T, story_write as W  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def pasted() -> str:
    """The approved first story in the format a chat would give it, without line breaks (GitHub's box removes them)."""
    recap = json.loads((ROOT / "recaps/frozen-true-story.json").read_text(encoding="utf-8"))
    out, seen = ["TITLE: A Woman Found Frozen Stiff Wakes Up | True Story **TITLE 2:** Second THUMBNAIL: a bed STYLE: Minnesota, 1980"], set()
    for x in recap["lines"]:
        if x["section"] not in ("", "Intro"):
            out.append("**CHAPTER:** " + x["section"])
        for s in x["shots"]:
            if s[0] not in seen:
                seen.add(s[0])
                out.append(f"PICTURE {len(seen)}: a {s[0]} in the snow")
        if x["overlay"]:
            out.append("SCREEN: " + x["overlay"])
        out.append(("SAY: " if x["who"] == "N" else "DARK: ") + x["text"])
    return " ".join(out) + " DESCRIPTION: Three. TAGS: a b, c SOURCES: https://a.org/x, https://b.org/y."


def test_reads_a_pasted_script_without_line_breaks():
    s = T.parse(pasted())
    recap = json.loads((ROOT / "recaps/frozen-true-story.json").read_text(encoding="utf-8"))
    assert [x["text"] for x in s["lines"]] == [T.clean(x["text"]) for x in recap["lines"]]
    assert [x["who"] for x in s["lines"]] == [x["who"] for x in recap["lines"]]
    assert s["title2"] == "Second" and s["sources"] == ["https://a.org/x", "https://b.org/y"] and s["tags"] == ["a b", "c"]
    assert s["lines"][2]["overlay"] == "-22\u00b0F / -30\u00b0C"      # the minus once got lost: 22 below became 22 above


def test_plain_text_and_nonsense():
    s = T.parse("He walks into the dark forest and never looks back again. " * 8 + "https://a.org/z")
    assert s["sources"] == ["https://a.org/z"] and s["lines"][0]["section"] == "Intro"
    try:
        T.parse("make me a video please")
    except T.BadScript:
        return
    raise AssertionError("a wish is not a script")


def test_numbers_from_words():
    for text, want in {"forty-six thousand years": "46000 years", "nineteen eighty": "1980", "one hundred and fifty thousand":
                       "150000", "a hundred days": "100 days", "two three": "2 3", "nineteen-year-old": "19-year-old",
                       "twenty twenty-three": "2023", "a person": "a person", "one hundred": "100"}.items():
        assert T.to_digits(text) == want, (text, T.to_digits(text))


def test_good_script_has_the_right_shape():
    assert C.shape(T.parse(pasted())) == []


def test_shape_refuses():
    good = T.parse(pasted())

    def issues(change) -> str:
        s = copy.deepcopy(good)
        change(s["lines"])
        return " | ".join(p["issue"] for p in C.shape(s))

    assert "words" in issues(lambda x: x.__delitem__(slice(40, None)))
    assert "already said" in issues(lambda x: x[60].update(text=x[20]["text"] + " " + x[21]["text"]))
    assert "filler" in issues(lambda x: x[30].update(text="But stay tuned, because it gets worse."))
    assert "hook" in issues(lambda x: x[0].update(text="word " * 40 + "."))
    assert "comments" in issues(lambda x: x[30].update(text="Tell me in the comments what you think."))


PAGES = {"https://a.org/x": "Jean Hilliard was 19 when Wally Nelson found her near Lengby, Minnesota. The temperature was minus 22 degrees "
                            "Fahrenheit. She lay there for six hours in December 1980. \"I can't explain why she's alive,\" the doctor said. "
                            "She spent 49 days in hospital. About 5,214 people live there."}


def look(text: str, overlay: str = "") -> list[str]:
    return [p["issue"] for p in C.lookup({"lines": [dict(text=text, overlay=overlay)]}, PAGES)]


def test_lookup_finds_what_no_page_has():
    assert look("In 1980, Jean Hilliard is found near Lengby. It is twenty-two below zero.") == []
    assert look("About five thousand people live here.") == []            # honest rounding
    assert look("It is minus thirty degrees Celsius.") == []              # the same temperature in another unit
    assert look("It is the winter of 1981.")                              # a year is never rounded
    assert look("It is forty-seven below zero.")
    assert look("Then a man named Walter Hendrix looks outside.")
    assert look("She stays for fifty-five days.")
    assert look('The doctor said, "I can\'t explain why she\'s alive."') == []
    assert look('She said, "Please do not tell my father about it."')
    assert look("The cold is here.", "900 DAYS")


def test_no_passage_is_longer_than_what_the_checker_sees():
    pool = C.chunks({"u": "One sentence here. " * 30 + "word " * 400 + ". End."})
    assert max(len(c["text"]) for c in pool) <= C.CHUNK + 80 and "End." in pool[-1]["text"]


def test_worked_out_numbers_go_to_the_reader():
    found = C.lookup({"lines": [dict(text="Forty-four years later, she is still alive.", overlay="")]}, PAGES)
    assert [p["kind"] for p in found] == ["doubt"] and not C.verdict([C.problem(0, "x", "fact")], 95)[0]


def test_judge_trusts_no_empty_words():
    s = {"title": "t", "lines": [dict(text=f"Jean Hilliard line {i}", overlay="") for i in range(3)]}
    pool = C.chunks(PAGES)
    answer = {"lines": [{"line": 1, "status": "supported", "passage": "P1"}, {"line": 2, "status": "supported", "passage": ""}]}
    found = C.judge(s, pool, lambda p, system: answer)
    assert [(p["line"], p["kind"]) for p in found] == [(1, "unsupported"), (2, "unsupported")]


def test_verdict():
    soft, wrong, shape = C.problem(1, "x", "unsupported"), C.problem(2, "y", "wrong"), C.problem(3, "z")
    assert C.verdict([soft] * 6, 95)[0] and not C.verdict([soft] * 7, 95)[0] and not C.verdict([wrong], 95)[0]
    assert C.verdict([wrong, soft], 95, override=True)[0] and not C.verdict([shape], 95, override=True)[0]


def test_recap_file_is_complete():
    s = T.parse(pasted())
    art = T.number_pictures(s)
    recap = T.build(s, {"01": [90, 10]})
    names = {p["name"] for p in art}
    assert len(art) <= T.MAX_PICTURES and {x[0] for line in recap["lines"] for x in line["shots"]} <= names
    assert all(line["shots"] for line in recap["lines"]) and recap["lines"][0]["section"] == "Intro"
    for line in recap["lines"]:
        assert all(a != b for a, b in zip(line["shots"], line["shots"][1:])), line


def test_too_many_pictures_are_thinned_evenly():
    s = {"lines": [dict(text="a b", pictures=["p", "q"], overlay="", section="", who="N") for _ in range(60)]}
    art = T.number_pictures(s)
    assert T.MAX_PICTURES - 2 <= len(art) <= T.MAX_PICTURES and any(x["names"] for x in s["lines"][-3:])


def test_chapters_follow_youtube():
    got = T.chapters([(0, "Intro"), (7.6, "The body"), (54, "The walk"), (160, "End"), (165, "Too short")], 170)
    assert got == [(0, "The body"), (54, "The walk"), (160, "End")], got


def test_redo():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        art = [{"name": f"{i:02d}", "prompt": "old", "seen": True} for i in range(1, 31)]
        for p in art:
            Image.new("RGB", (64, 36)).save(folder / f"{p['name']}.jpg")
        assert P.redo(art, folder, "5, 12: a red car, on an empty road, 30") == ["05", "12", "30"]
        assert art[11]["prompt"] == "a red car, on an empty road" and not (folder / "05.jpg").exists() and art[4]["prompt"] == "old"
        for bad in ("99", "the third one"):
            try:
                P.redo(art, folder, bad)
            except ValueError:
                continue
            raise AssertionError(bad)


def test_thumbnail():
    im = Image.new("RGB", (1280, 720), (90, 90, 90))
    for words in ("FROZEN | 40 YEARS", "ALIVE?", "STILL 1984?", "A VERY LONG ROW OF WORDS | AND ONE MORE LONG ROW"):
        for x in (5, 30, 50, 95):
            done = P.with_words(im, words, [x, 50])
            assert done.size == (1280, 720)
            assert max(done.crop((700, 0, 1280, 720)).getextrema()[0]) <= 91, "words must stay in the left half"
    assert P.with_words(im, " | ").getextrema() == im.getextrema()
    story = T.labels("TITLE: a THUMBNAIL: an old woman THUMBNAIL WORDS: \"Frozen | 40 years\" STYLE: 1969")
    assert (story["thumbnail"], story["thumb_words"]) == ("an old woman", "FROZEN | 40 YEARS"), story


def test_redo_thumbnail():
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d) / "pictures"
        folder.mkdir()
        art = [{"name": "05", "prompt": "a", "seed": 7}]
        thumbs = [{"name": "thumb_1", "prompt": "b", "seed": 21, "seen": True}, {"name": "thumb_2", "prompt": "b", "seed": 22}]
        assert P.redo(art, folder, "5, thumbnail", thumbs) == ["05", "thumb_1", "thumb_2"]
        assert P.redo(art, folder, "Thumbnail 2: a red car, at night; 5: x", thumbs) == ["thumb_2", "05"]
        assert thumbs[1]["prompt"] == "a red car, at night" and thumbs[0]["prompt"] == "b" and "seen" not in thumbs[0]


def test_pictures_stop_and_go_on(monkey=None):
    with tempfile.TemporaryDirectory() as tmp:
        folder, drawn, real = Path(tmp), [], P.draw
        raw = folder / "x.png"
        Image.new("RGB", (1280, 720)).save(raw)

        def fake(prompt, seed, limit=3):
            if len(drawn) >= limit:
                raise RuntimeError('HTTP 429: {"code":4006} you have used up your daily free allocation')
            drawn.append(prompt)
            return raw.read_bytes()

        art = [{"name": f"{i:02d}", "prompt": f"p{i}"} for i in range(1, 6)]
        try:
            P.draw = fake
            try:
                P.draw_all(art, folder, "")
                raise AssertionError("should stop")
            except P.NoMoreToday:
                pass
            P.draw = lambda prompt, seed: fake(prompt, seed, 99)
            assert P.draw_all(art, folder, "") == [] and len(drawn) == 5      # nothing was drawn twice
        finally:
            P.draw = real


def test_written_lines_are_joined():
    rows = [dict(who="N", text="The engine stops."), dict(who="N", text="Nobody speaks.", pictures=["a"]), dict(who="D", text="Then it falls.")]
    got = W._lines(rows, "One")
    assert [(x["who"], x["text"], x["section"]) for x in got] == [("N", "The engine stops. Nobody speaks.", "One"), ("D", "Then it falls.", "")]


def test_lines_that_passed_are_not_asked_again():
    asked = []

    def ask(prompt, system=None):
        asked.append(prompt)
        return {"lines": [{"line": i, "status": "story"} for i in range(1, 4)]}

    s = {"title": "t", "lines": [dict(text=f"Line {i}", overlay="") for i in range(3)]}
    passed = {"Line 0", "Line 2"}
    C.judge(s, C.chunks(PAGES), ask, passed)
    assert len(asked) == 1 and "2: Line 1" in asked[0] and "1: Line 0" not in asked[0]


def test_cut_lines_keep_picture_and_chapter():
    s = {"lines": [dict(text="a", pictures=["1"], section="Intro"), dict(text="", pictures=["2"], section="Two"),
                   dict(text="b", pictures=[], section="")]}
    assert W.drop_empty(s)["lines"][1] == dict(text="b", pictures=["2"], section="Two")


def test_ready_story():
    import os

    with tempfile.TemporaryDirectory() as tmp:
        os.environ["READY"], keep = "frozen-true-story", W.add_details
        W.add_details = lambda story: story.update(title="T | True Story")
        try:
            M.read_words(Path(tmp))
            state = M.load(Path(tmp))
            used = {x[0] for line in state["recap"]["lines"] for x in line["shots"]}
            assert used == {p["name"] for p in state["art"]} and len(state["recap"]["lines"]) == 95 and state["recap"]["snow"][0] == "03"
            assert P.described(state["art"][0], "x").count("Photorealistic") == 1
            os.environ["PREVIEW"] = "true"
            M.read_words(Path(tmp))
            assert len(M.load(Path(tmp))["art"]) == 8
            for name in ("../secrets", "metropolis-1927", "nothing"):
                os.environ["READY"] = name
                try:
                    M.read_words(Path(tmp))
                except M.Stop:
                    continue
                raise AssertionError(name)
        finally:
            W.add_details = keep
            os.environ.pop("READY"), os.environ.pop("PREVIEW", None)


def test_every_end_has_a_message():
    with tempfile.TemporaryDirectory() as tmp:
        assert M.main("words", Path(tmp)) == 1 and "NOTHING TO DO" in (Path(tmp) / "message.md").read_text(encoding="utf-8")
        assert M.main("draw", Path(tmp) / "none") == 1 and "something broke" in (Path(tmp) / "none/message.md").read_text(encoding="utf-8")


if __name__ == "__main__":
    bad = 0
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            try:
                test()
                print("ok  ", name)
            except Exception as exc:  # noqa: BLE001
                bad += 1
                print("FAIL", name, repr(exc)[:400])
    sys.exit(bool(bad))
