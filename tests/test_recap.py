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

    def test_film_list(self):
        films = json.loads((RECAPS / "films.json").read_text(encoding="utf-8"))["films"]
        self.assertEqual(len({f["id"] for f in films}), len(films))


if __name__ == "__main__":
    unittest.main()
