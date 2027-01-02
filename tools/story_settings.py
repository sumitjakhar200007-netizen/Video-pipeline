"""Puts the settings of "Make true story" into the run's environment: from the Run workflow form, or from
stories/request.json on a branch. Values are only ever passed on as text, never run."""
import json
import os
import secrets
import sys
from pathlib import Path

KEYS = ("script", "script_2", "topic", "ready", "preview", "anyway", "number", "redraw", "check_only")

given = json.loads(os.environ.get("SETTINGS") or "null") or {}
request = Path("stories/request.json")
if not given and request.exists():
    given = json.loads(request.read_text(encoding="utf-8"))
if not given:
    sys.exit("No settings: nothing to make.")
with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
    for key in KEYS:
        value = given.get(key)
        text = "" if value in (None, False) else "true" if value is True else str(value).strip()
        if key == "number":
            text = "".join(c for c in text if c.isdigit())
            if value and not text:
                sys.exit(f"The video number must be a number, not {value!r}.")
        mark = secrets.token_hex(16)
        env.write(f"{key.upper()}<<{mark}\n{text}\n{mark}\n")
        print(f"{key}: {len(text)} characters" if len(text) > 40 else f"{key}: {text}")
