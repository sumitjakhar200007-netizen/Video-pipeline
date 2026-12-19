"""Shared error type and JSON helper for AI replies."""
from __future__ import annotations

import json
import re


class AIError(RuntimeError):
    """An AI request failed or its reply could not be used."""


def extract_json(text: str):
    """Parse JSON from a model reply that may include code fences or prose."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise AIError(f"Could not parse JSON from model reply: {text[:300]}")
