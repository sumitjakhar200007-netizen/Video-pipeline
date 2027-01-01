import logging, sys
from pathlib import Path
sys.path.insert(0, ".")
logging.basicConfig(level=logging.INFO)
from pipeline import story_check as C, story_text as T, story_write as W
s = T.parse(Path("stories/good2.txt").read_text())
pages = C.open_sources(s["sources"], [])
f = C.facts(s, pages, W.ask)
for p in f: print("EVAL good2", p["kind"], "|", p["text"][:110], "|", p["issue"][:200])
print("EVAL", C.verdict(f, len(s["lines"]))[0])
