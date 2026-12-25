"""Quick check of every outside service the pipeline uses, one small request each (a few minutes, not hours).

Run in Actions with the "probe" option, or locally: python -m pipeline.probe
Uses about 2 OpenRouter requests, ~1-2k Cloudflare neurons and 1 Pollinations image.
Never raises: prints PASS/FAIL per part so one broken service does not hide the others.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import tempfile
import time
from pathlib import Path

import requests

from . import config, factcheck, images, llm, numcheck

RESULTS: list[tuple[str, str, str]] = []
HINGLISH = ('Reply only with JSON {"line": "..."}: one short Hinglish sentence (Hindi in Roman script) saying '
            "that habits do not form in exactly 21 days.")


def check(name: str):
    def wrap(fn):
        start = time.monotonic()
        try:
            detail = fn() or ""
            status = "PASS"
        except Exception as exc:  # noqa: BLE001 - report every failure, keep going
            detail, status = f"{type(exc).__name__}: {str(exc)[:300]}", "FAIL"
        RESULTS.append((status, name, f"{detail} ({time.monotonic() - start:.0f}s)"))
        print(f"[{status}] {name}: {RESULTS[-1][2]}", flush=True)
        return fn
    return wrap


def _chat(provider: str, model: str) -> str:
    p = llm.PROVIDERS[provider]
    if provider == "cloudflare" and not (config.env("CF_ACCOUNT_ID") and config.env("CF_API_TOKEN")):
        raise RuntimeError("CF_ACCOUNT_ID / CF_API_TOKEN not set")
    text = llm._chat(p, config.env(p.key_env), model, None, HINGLISH, True, 0.3, 400)
    return text.strip().replace("\n", " ")[:160]


def main() -> int:
    acc, tok = config.env("CF_ACCOUNT_ID"), config.env("CF_API_TOKEN")

    @check("cloudflare: text models on this account")
    def _():
        if not (acc and tok):
            raise RuntimeError("not set: " + ", ".join(n for n, v in (("CF_ACCOUNT_ID", acc), ("CF_API_TOKEN", tok)) if not v))
        r = requests.get(f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/models/search",
                         params={"task": "Text Generation", "per_page": 200},
                         headers={"Authorization": f"Bearer {tok}"}, timeout=30)
        r.raise_for_status()
        names = sorted(m["name"] for m in r.json().get("result", []))
        print("  available:", ", ".join(names), flush=True)
        configured = [m.strip() for m in config.env("CLOUDFLARE_MODELS", llm.PROVIDERS["cloudflare"].default_models).split(",")]
        missing = [m for m in configured if m not in names]
        return f"{len(names)} models; configured missing: {missing or 'none'}"

    for model in config.env("CLOUDFLARE_MODELS", llm.PROVIDERS["cloudflare"].default_models).split(","):
        check(f"cloudflare text {model}")(lambda m=model.strip(): _chat("cloudflare", m))

    check("cloudflare image (flux-1-schnell)")(lambda: "size %sx%s" % images._cloudflare("a stick figure waving", 1).size)
    check("pollinations image (free)")(lambda: "size %sx%s" % images._pollinations("a stick figure reading", 2).size)

    @check("openrouter: free quota + 1 call")
    def _():
        if not config.env("OPENROUTER_API_KEY"):
            raise RuntimeError("OPENROUTER_API_KEY not set")
        r = requests.get("https://openrouter.ai/api/v1/key",
                         headers={"Authorization": f"Bearer {config.env('OPENROUTER_API_KEY')}"}, timeout=30)
        info = r.json().get("data", {}) if r.ok else {"error": r.status_code}
        models = llm._openrouter_free_models()
        return f"key info {json.dumps(info)[:160]}; reply: {_chat('openrouter', models[0])}"

    def _count(rows: list) -> str:
        if not rows:
            raise RuntimeError("0 results")
        return f"{len(rows)} results"

    @check("web search: 8 queries in a row, like a real run")
    def _():
        queries = ["does ghee cause weight gain", "ghee vs butter saturated fat calories", "FSSAI ghee adulteration",
                   "Instagram best time to post study", "how Instagram ranks feed posts Mosseri",
                   "RBI household financial savings", "21 day habit myth Lally study", "drinking water after fruit myth"]
        found = []
        for q in queries:
            rows = factcheck._web(q)
            found.append(len(rows))
            for row in rows:  # the research step only uses results of 25 words or more
                print(f"    {len(row['snippet'].split())} words | {q} | {row['url'][:80]}", flush=True)
        waited = f"results per query {found}, {factcheck._search_waited}s spent waiting for retries"
        if sum(1 for n in found if n) < 6:
            raise RuntimeError(waited)
        return waited

    def _engine(name: str) -> str:
        from ddgs import DDGS

        return _count(DDGS(timeout=20).text("does ghee cause weight gain", region="in-en", max_results=4, backend=name))

    for name in ("brave", "yahoo", "startpage", "duckduckgo", "mojeek"):
        check(f"search engine {name} (one of several; only information)")(lambda n=name: _engine(n))
    if config.env("TAVILY_API_KEY"):
        check("tavily web search")(lambda: _count(factcheck._tavily("does ghee cause weight gain")))
    check("wikipedia")(lambda: _count(factcheck._wiki("Habit")))

    @check("number check: catches a number used for the wrong thing")
    def _():
        # The mistake of 23 Dec 2026 (line 1), a correct number (line 2) and an example (line 3), with fixed page text.
        url = "https://example.com/budget"
        numcheck._pages[url] = (
            "The 50-30-20 rule recommends saving 20% of your income. According to the RBI's Annual Report 2024-25, "
            "India's net household financial savings stood at just 5.1% of gross national disposable income in FY "
            "2023-24. The gap between the recommended 20% and the actual 5.1% is where financial stress lives. "
            "The rule comes from the 2005 book All Your Worth by Elizabeth Warren and Amelia Warren Tyagi.")
        lines = ["RBI ke data ke mutabik, aam Indian apni income ka sirf 5.1% bacha pata hai.",
                 "Yeh rule 2005 ki book All Your Worth se popular hua.",
                 "Maan lo tumhari salary ₹80,000 hai."]
        script = {"topic": "The 50-30-20 budgeting rule works for Indian salaries",
                  "scenes": [{"subtitle": s} for s in lines]}
        found = numcheck.check_numbers(script, lambda: [{"url": url, "snippet": ""}], factcheck._ask_checker, {})
        if [p["scene"] for p in found] != [0]:
            raise RuntimeError(f"expected only line 0 to fail, got {json.dumps(found, ensure_ascii=False)[:250]}")
        return found[0]["issue"][:160]

    def _voice(voice: str) -> str:
        import edge_tts
        from .tts import media_duration
        path = Path(tempfile.mkdtemp()) / "t.mp3"
        last = None
        for attempt in range(3):
            try:
                asyncio.run(edge_tts.Communicate("Namaste dosto, aaj ek myth todte hain.", voice,
                                                 rate=config.TTS_RATE).save(str(path)))
                return f"{media_duration(path):.1f}s of audio (attempt {attempt + 1}, edge-tts {edge_tts.__version__})"
            except Exception as exc:  # noqa: BLE001
                last = exc
                time.sleep(3)
        raise RuntimeError(f"edge-tts {edge_tts.__version__}: {last}")

    check(f"voice (Edge TTS) {config.TTS_VOICE}")(lambda: _voice(config.TTS_VOICE))
    check("voice (Edge TTS) hi-IN-SwaraNeural")(lambda: _voice("hi-IN-SwaraNeural"))

    check("ffmpeg")(lambda: subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True,
                                           check=True).stdout.split("\n")[0])

    print("\nSUMMARY")
    for status, name, detail in RESULTS:
        print(f"  {status}  {name}: {detail[:200]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
