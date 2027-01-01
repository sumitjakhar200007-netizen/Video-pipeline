import json, logging, sys
from pathlib import Path
sys.path.insert(0, ".")
logging.basicConfig(level=logging.INFO)
from pipeline import story_check as C, story_text as T, story_write as W
pages = None
for name, keys in (("bad", ["forty-seven", "And three days later", "nine days", "forty minutes. She is not", "Michigan"]),
                   ("good", ["sees the boots", "no phone", "three times" , "beating about ten", "One hour goes", "seven weeks", "Nobody ever has", "around eighty", "doctors too", "fifty-seven", "hundred generations", "frozen solid? No", "three children", "takes out her blood", "one beat", "eyes are solid"])):
    s = T.parse(Path(f"stories/{name}.txt").read_text())
    pages = pages or C.open_sources(s["sources"], [])
    d = [C.problem(i, "", "unsupported", x["text"]) for i, x in enumerate(s["lines"]) if any(k in x["text"] for k in keys)]
    print("EVAL", name, len(d))
    for p in C.second_look(s, d, C.chunks(pages), W.ask):
        print("EVAL", name, p["kind"], "|", p["text"][:90], "|", p["issue"][:200])
