"""Offline tests for the movie recap code: python -m unittest tests.test_recap"""
import json
import unittest
from pathlib import Path

from pipeline import recap_tools, recap_video

RECAPS = Path(__file__).parent.parent / "recaps"


class Recap(unittest.TestCase):
    def test_picture_box(self):
        self.assertEqual(recap_video.picture_box([10, 6, 630, 470]), (1560, 1080))
        self.assertEqual(recap_video.picture_box([0, 0, 1280, 720]), (1920, 1080))
        self.assertEqual(recap_video.picture_box([0, 90, 1280, 630]), (1920, 960))

    def test_compare_finds_missing_words_and_drift(self):
        said = [(0.0, "one"), (1.0, "two"), (2.0, "three")]
        errors, other = recap_tools.compare(said, [(0.5, "one"), (2.5, "three")])
        self.assertEqual([round(e, 2) for _, e in errors], [0.5, 0.5])
        self.assertEqual(other, [(1.0, "two", "")])

    def test_recaps_are_complete(self):
        for path in RECAPS.glob("*.json"):
            if path.name == "films.json":
                continue
            r = json.loads(path.read_text(encoding="utf-8"))
            sections = [x["section"] for x in r["lines"] if x.get("section")]
            self.assertEqual(sections[0], "Intro", path.name)
            self.assertTrue(all(x["who"] in r["voices"] and x["shots"] for x in r["lines"]), path.name)
            self.assertTrue(all(m["section"] in sections for m in r["music"]), path.name)

    def test_story_pictures_and_moves(self):
        from pipeline.story_video import camera

        for path in RECAPS.glob("*.json"):
            r = json.loads(path.read_text(encoding="utf-8"))
            if r.get("kind") != "story":
                continue
            drawn = {p["name"] for p in json.loads((RECAPS / "art" / path.name).read_text(encoding="utf-8"))["pictures"]}
            self.assertLessEqual(set(r["snow"]), drawn, path.name)
            for line in r["lines"]:
                for name, *move in line["shots"]:
                    self.assertIn(name, drawn)
                    for p in (0, 1):
                        zoom, x, y, _ = camera(move, p)
                        self.assertTrue(zoom > 1 and 0 < x < 1 and 0 < y < 1, (name, move))

    def test_film_list(self):
        films = json.loads((RECAPS / "films.json").read_text(encoding="utf-8"))["films"]
        self.assertEqual(len({f["id"] for f in films}), len(films))


if __name__ == "__main__":
    unittest.main()


def test_lift_brightens_only_dark_shots():
    from PIL import Image

    from pipeline.recap_video import lift

    dark, bright = Image.new("RGB", (64, 36), (20, 20, 20)), Image.new("RGB", (64, 36), (90, 90, 90))
    assert lift([dark], 58)[0].getpixel((9, 9))[0] > 40
    assert lift([bright], 58)[0].getpixel((9, 9)) == (90, 90, 90)
    assert lift([dark], 0)[0].getpixel((9, 9)) == (20, 20, 20)


def test_art_reads_both_kinds_of_answer():
    import base64
    from types import SimpleNamespace

    from pipeline.recap_art import picture

    raw = SimpleNamespace(headers={"content-type": "image/jpeg"}, content=b"jpg")
    coded = SimpleNamespace(headers={"content-type": "application/json"},
                            json=lambda: {"result": {"image": base64.b64encode(b"jpg").decode()}})
    assert picture(raw) == picture(coded) == b"jpg"


def test_art_words_leave_the_corner_free():
    from PIL import Image

    from pipeline.recap_art import SIZE, words

    for rows in (["LAST MAN", "|ALIVE"], ["DEAD WIFE |RETURNS"]):
        im = words(Image.new("RGB", SIZE, (90, 90, 90)), rows)
        colours = {c for _, c in im.getcolors(1 << 24)}
        assert (255, 255, 255) in colours and (255, 225, 0) in colours
        assert im.crop((1130, 0, *SIZE)).getcolors() == [((SIZE[0] - 1130) * SIZE[1], (90, 90, 90))]


def test_story_pictures_change_when_a_sentence_starts():
    from pipeline.story_video import cut_times

    words = [[0.0, 0.5, "First"], [0.6, 1.4, "comes this"], [3.0, 0.5, "Then"], [3.6, 1.0, "the second"]]
    row = dict(line=dict(text="First comes this. Then the second.", shots=[["a", "in"], ["b", "in"]]),
               words=words, lead=0.0, pictures=25)
    assert cut_times(row) == [2.92]  # an even split would be 2.5
    row["line"]["cuts"] = ["the second"]
    assert abs(cut_times(row)[0] - 3.52) < 1e-9
    short = dict(row, pictures=9, line=dict(text="First comes this.", shots=[["a", "in"], ["b", "in"]]), words=words[:2])
    assert cut_times(short) == [0.9]  # too short for both: even split
    crowded = dict(short, pictures=5, line=dict(text="First comes this.", shots=[["a", "in"]] * 3))
    assert len(cut_times(crowded)) == 2  # a pasted script may crowd a line: no error, just quick pictures
