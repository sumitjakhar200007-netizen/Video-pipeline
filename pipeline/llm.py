"""One text-generation interface over the free AI providers this channel actually uses.

Tried in order, after the optional gemini and groq (only providers whose key is set are used):
  cerebras    CEREBRAS_API_KEY              optional, free tier, no card (https://cloud.cerebras.ai); skipped if not set
  cloudflare  CF_API_TOKEN + CF_ACCOUNT_ID  free 10,000 neurons a day, shared with the scene images,
                                            so text use is capped (CF_TEXT_NEURON_BUDGET) to leave room for images
  openrouter  OPENROUTER_API_KEY            free ":free" models, about 50 requests a day (resets 00:00 UTC), slow

Only big models are used: small ones (e.g. gpt-oss-20b) wrote scripts with made-up numbers that failed the fact check.
If every provider is out for the day, the run stops with a plain message saying so.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass

import requests

from . import config
from .aiutil import AIError, extract_json  # noqa: F401 - shared error type and JSON helper

log = logging.getLogger(__name__)
__all__ = ["LLMError", "LLMResult", "available_providers", "extract_json", "generate"]


class LLMError(AIError):
    """No provider could answer."""


@dataclass
class LLMResult:
    text: str
    provider: str = ""
    model: str = ""


@dataclass
class Provider:
    name: str
    base_url: str
    key_env: str
    default_models: str


PROVIDERS = {
    "openrouter": Provider("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "auto-free"),
    "cerebras": Provider("cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY", "gpt-oss-120b,qwen-3-235b-a22b-instruct-2507"),
    "cloudflare": Provider("cloudflare", "https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1", "CF_API_TOKEN",
                           "@cf/openai/gpt-oss-120b"),
    # Optional fast free services, used first when their key secret is set (each needs a free sign-up by the owner).
    # Groq free plan: gpt-oss-120b, 8K tokens a minute and 200K a day (console.groq.com/docs/rate-limits).
    "groq": Provider("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "openai/gpt-oss-120b"),
    # Google AI Studio free key (aistudio.google.com); limits are set per account by Google.
    "gemini": Provider("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY",
                       "gemini-flash-latest,gemini-2.5-flash"),
}
# Fast services first. 17 Dec: OpenRouter's free models took 3-15 minutes per answer and the run hit the
# 150-minute limit, so a model that answers slowly is also moved behind faster ones for the rest of the run.
# 24 Dec: Groq's daily tokens ran out during the fact check, then OpenRouter needed 42 minutes for one check and the
# video was lost, while Cloudflare (answers in seconds) was never asked. So OpenRouter comes last.
DEFAULT_ORDER = "gemini,groq,cerebras,cloudflare,openrouter"
# Cloudflare neurons per million tokens (developers.cloudflare.com/workers-ai/platform/pricing).
CF_NEURONS_PER_M = {"@cf/openai/gpt-oss-120b": (31818, 68182), "@cf/openai/gpt-oss-20b": (18182, 27273)}
# Text may use this many of the 10,000 free daily neurons; the rest is kept for FLUX images (~60 neurons each).
CF_TEXT_NEURON_BUDGET = float(config.env("CF_TEXT_NEURON_BUDGET", "6500"))
_cf_neurons_used = 0.0
# Preferred OpenRouter free models, best first (matched as substrings of the live ":free" model list).
OPENROUTER_PREFERENCE = ["gpt-oss-120b", "deepseek-chat", "deepseek-v3", "qwen3-235b", "kimi-k2", "llama-3.3-70b",
                         "glm-4", "deepseek", "qwen3", "llama-4", "mistral-large", "hermes"]
# Free models that kept failing in real runs (shared upstream quota or tiny models that cut off), tried last.
OPENROUTER_DEMOTE = ["gemma", "particle", "lfm", "ling", "ernie", "preview"]
OPENROUTER_MIN_BILLIONS = 30   # skip models whose name says they are smaller than this
OPENROUTER_MAX_MODELS = 8
RETRY_STATUS = {429, 500, 502, 503, 504}
# Highest max_tokens to ask for after an answer was cut off.
MAX_TOKENS_CAP = {"cloudflare": 8000, "cerebras": 8000, "openrouter": 16000, "groq": 8000, "gemini": 16000}
# Free OpenRouter models are mostly reasoning models that ignore "low effort" and think for thousands of tokens
# before answering, and OpenRouter has no per-minute token limit, so always give them plenty of room.
# 17 Dec: 6 answers were cut off at 8000 and each was asked again at 16000, costing 4-8 minutes every time, so start
# at 16000 (a model whose context is too small for that is asked again once at 8000).
MIN_MAX_TOKENS = {"openrouter": 16000}
MAX_TOKENS_FALLBACK = 8000
# Per-request output limits. Groq counts max_tokens against its 8K tokens-a-minute free limit, so keep it small.
HARD_MAX_TOKENS: dict[str, int] = {"groq": 4000}
DAILY_LIMIT_HINTS = ("per day", "per-day", "perday", "daily", "tokens per day", "byday", "per 86400s", "neurons")
ACCOUNT_LIMIT_HINTS = ("free-models-per-day",)
UPSTREAM_LIMIT_HINTS = ("upstream", "temporarily rate-limited")

_dead: set[str] = set()  # "provider:model" that failed for quota/availability this run
_strikes: dict[str, int] = {}  # per-request failures per "provider:model"; too many and it is dropped
MAX_STRIKES = 2
REQUEST_SECONDS = float(config.env("LLM_REQUEST_SECONDS", "300"))  # the whole answer must arrive within this time
SLOW_FAIL_SECONDS = 150  # a model that takes this long and then fails is dropped at once
SLOW_OK_SECONDS = float(config.env("LLM_SLOW_SECONDS", "180"))  # a good answer that took longer marks the model slow
_slow: set[str] = set()  # "provider:model" that answered slowly; tried after every other model for the rest of the run
_openrouter_models: list[str] | None = None


def _size_billions(model_id: str) -> float | None:
    """Total parameter count from a model id such as 'gemma-4-26b-a4b' (26) or 'lfm-3-1.7b' (1.7).
    Numbers after 'a' (active parameters, e.g. a4b) are ignored. None when the id does not say."""
    sizes = [float(m.group(1)) for m in re.finditer(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)b(?![a-z])", model_id.lower())]
    return max(sizes) if sizes else None


def _rank_openrouter(ids: list[str]) -> list[str]:
    def rank(model_id: str) -> tuple:
        low = model_id.lower()
        demoted = any(k in low for k in OPENROUTER_DEMOTE)
        pref = next((i for i, k in enumerate(OPENROUTER_PREFERENCE) if k in low), len(OPENROUTER_PREFERENCE))
        size = _size_billions(low)
        return (demoted, pref, size is None, -(size or 0))

    keep = []
    for model_id in ids:
        size = _size_billions(model_id)
        if size is not None and size < OPENROUTER_MIN_BILLIONS:
            continue
        keep.append(model_id)
    return sorted(keep, key=rank)[:OPENROUTER_MAX_MODELS]


def _openrouter_free_models() -> list[str]:
    global _openrouter_models
    if _openrouter_models is not None:
        return _openrouter_models
    try:
        r = requests.get("https://openrouter.ai/api/v1/models", timeout=30)
        r.raise_for_status()
        rows = r.json().get("data", [])
    except (requests.RequestException, ValueError) as exc:
        log.warning("Could not list OpenRouter models: %s", exc)
        rows = []
    free = [m["id"] for m in rows
            if str(m.get("id", "")).endswith(":free") and int(m.get("context_length") or 0) >= 32000]
    log.info("OpenRouter free models available (%d): %s", len(free), ", ".join(free))
    _openrouter_models = _rank_openrouter(free)
    log.info("OpenRouter free models to try, in order: %s", _openrouter_models)
    return _openrouter_models


def _models_for(p: Provider) -> list[str]:
    configured = config.env(f"{p.name.upper()}_MODELS", p.default_models)
    if configured == "auto-free":
        return _openrouter_free_models()
    return [m.strip() for m in configured.split(",") if m.strip()]


class _Skip(Exception):
    """This model can't be used right now; move on."""


def _count_neurons(model: str, usage: dict, max_tokens: int) -> None:
    """Adds this Cloudflare reply to the neuron count (estimates from max_tokens if usage is missing)."""
    global _cf_neurons_used
    per_in, per_out = CF_NEURONS_PER_M.get(model, CF_NEURONS_PER_M["@cf/openai/gpt-oss-120b"])
    tin = usage.get("prompt_tokens") or 4000
    tout = usage.get("completion_tokens") or max_tokens
    _cf_neurons_used += (tin * per_in + tout * per_out) / 1_000_000
    log.info("Cloudflare text neurons used so far: %.0f of %.0f", _cf_neurons_used, CF_TEXT_NEURON_BUDGET)


def _post(url: str, headers: dict, body: dict) -> requests.Response:
    """requests.post with a limit on the whole answer. Its own timeout restarts whenever a byte arrives, and
    OpenRouter sends keep-alive bytes while a model thinks (24 Dec: two answers took 16 and 17 minutes)."""
    done: queue.Queue = queue.Queue()

    def work() -> None:
        try:
            done.put(requests.post(url, headers=headers, json=body, timeout=REQUEST_SECONDS))
        except Exception as exc:  # noqa: BLE001 - raised again below, in the caller's thread
            done.put(exc)

    threading.Thread(target=work, daemon=True).start()  # daemon: a stuck request never keeps the run alive
    try:
        result = done.get(timeout=REQUEST_SECONDS)
    except queue.Empty:
        raise _Skip(f"no full answer within {REQUEST_SECONDS:.0f}s") from None
    if isinstance(result, Exception):
        raise result
    return result


def _chat(p: Provider, key: str, model: str, system: str | None, prompt: str, json_mode: bool,
          temperature: float, max_tokens: int) -> str:
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    max_tokens = max(max_tokens, MIN_MAX_TOKENS.get(p.name, 0))
    max_tokens = min(max_tokens, HARD_MAX_TOKENS.get(p.name, max_tokens))
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    # Reasoning tokens count against max_tokens and per-minute limits; keep them small.
    if p.name == "openrouter":
        body["reasoning"] = {"effort": "low"}  # ignored by models that do not reason
    elif "gpt-oss" in model or p.name == "gemini":
        body["reasoning_effort"] = config.env("LLM_EFFORT", "low")
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if p.name == "openrouter":
        headers["X-Title"] = "myth-buster-pipeline"
    last = ""
    grew = False
    for attempt in range(4):
        try:
            base = p.base_url.format(account=config.env("CF_ACCOUNT_ID") or "")
            r = _post(f"{base}/chat/completions", headers, body)
        except requests.RequestException as exc:
            last = str(exc)[:200]
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code == 200:
            try:
                data = r.json()
                if isinstance(data, dict) and data.get("error") and not data.get("choices"):
                    # OpenRouter sometimes reports an upstream failure inside a 200 reply.
                    raise _Skip(f"upstream error: {str(data['error'])[:200]}")
                choice = data["choices"][0]
                text = (choice.get("message") or {}).get("content") or ""
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise _Skip(f"bad response: {exc}: {r.text[:150]}") from exc
            if p.name == "cloudflare":
                _count_neurons(model, data.get("usage") or {}, body["max_tokens"])
            if choice.get("finish_reason") == "length":
                cap = min(MAX_TOKENS_CAP.get(p.name, max_tokens), HARD_MAX_TOKENS.get(p.name, 10**9))
                if not grew and body["max_tokens"] < cap:
                    grew = True
                    body["max_tokens"] = min(cap, body["max_tokens"] * 2)
                    log.warning("%s/%s answer cut off, retrying with max_tokens=%d", p.name, model, body["max_tokens"])
                    continue
                raise _Skip("output cut off (length)")
            if choice.get("finish_reason") == "content_filter":
                raise _Skip("bad response: blocked by content filter")
            if not text.strip():
                raise _Skip("empty reply")
            return text
        last = f"HTTP {r.status_code}: {r.text[:200]}"
        if r.status_code == 400 and ("reasoning" in body or "reasoning_effort" in body) and "reasoning" in r.text.lower():
            body.pop("reasoning", None)
            body.pop("reasoning_effort", None)
            continue
        if r.status_code == 400 and json_mode and "response_format" in body and "json" in r.text.lower():
            body.pop("response_format")  # some models do not support JSON mode; extract_json copes
            continue
        if (r.status_code == 400 and "token" in r.text.lower() and body["max_tokens"] > MAX_TOKENS_FALLBACK
                and p.name in MIN_MAX_TOKENS):
            # The model's context can't hold the prompt plus our large default output limit: ask once more smaller.
            body["max_tokens"] = MAX_TOKENS_FALLBACK
            log.warning("%s/%s refused max_tokens, retrying with %d", p.name, model, MAX_TOKENS_FALLBACK)
            continue
        if r.status_code == 413 or (r.status_code == 400 and "token" in r.text.lower()):
            raise _Skip(f"request too large: {last}")
        if r.status_code in RETRY_STATUS and attempt < 3:
            low = r.text.lower()
            if r.status_code == 429 and any(h in low for h in DAILY_LIMIT_HINTS):
                raise _Skip(last)
            if r.status_code == 429 and attempt >= 1 and any(h in low for h in UPSTREAM_LIMIT_HINTS):
                raise _Skip(last)  # shared free capacity is busy; another model is a better bet than waiting
            wait = 20 * (attempt + 1)
            retry_after = r.headers.get("retry-after")
            if retry_after and retry_after.replace(".", "", 1).isdigit():
                wait = min(90, max(wait, float(retry_after) + 1))
            log.warning("%s/%s busy (%s), retrying in %.0fs", p.name, model, r.status_code, wait)
            time.sleep(wait)
            continue
        raise _Skip(last)
    raise _Skip(last or "retries exhausted")


def available_providers() -> list[str]:
    order = [x.strip() for x in (config.env("LLM_PROVIDERS") or DEFAULT_ORDER).split(",")]
    out = []
    for name in order:
        if name == "cloudflare":
            if config.env("CF_ACCOUNT_ID") and config.env("CF_API_TOKEN"):
                out.append(name)
        elif name in PROVIDERS and config.env(PROVIDERS[name].key_env):
            out.append(name)
    return out


OUT_OF_QUOTA = ("Every free AI provider failed, usually because today's free quota is used up. "
                "OpenRouter and Cloudflare both reset at 00:00 UTC (5:30 AM IST); run the workflow again after that. "
                "Details: ")


def generate(prompt: str, system: str | None = None, json_mode: bool = False,
             temperature: float = 0.8, max_tokens: int = 4096) -> LLMResult:
    providers = available_providers()
    if not providers:
        raise LLMError("No AI provider is set up: the OPENROUTER_API_KEY secret or the CF_ACCOUNT_ID + CF_API_TOKEN "
                       "secrets are needed (see SETUP.md).")
    errors = []
    candidates = []
    for name in providers:
        try:
            candidates += [(name, model) for model in _models_for(PROVIDERS[name])]
        except Exception as exc:  # noqa: BLE001 - one service's model list failing must not stop the others
            errors.append(f"{name}: could not list models: {str(exc)[:150]}")
    # Slow models go last (stable sort keeps the configured order otherwise).
    candidates.sort(key=lambda c: f"{c[0]}:{c[1]}" in _slow)
    for name, model in candidates:
        if name == "cloudflare" and _cf_neurons_used >= CF_TEXT_NEURON_BUDGET:
            msg = f"cloudflare: text budget of {CF_TEXT_NEURON_BUDGET:.0f} neurons used (rest kept for images)"
            if msg not in errors:
                errors.append(msg)
            continue
        if f"{name}:*" in _dead:
            continue
        p = PROVIDERS[name]
        key = config.env(p.key_env)
        tag = f"{name}:{model}"
        if tag in _dead:
            continue
        started = time.monotonic()
        try:
            text = _chat(p, key, model, system, prompt, json_mode, temperature, max_tokens)
            took = time.monotonic() - started
            if took > SLOW_OK_SECONDS and tag not in _slow:
                _slow.add(tag)
                log.warning("%s took %.0fs; trying faster models first from now on", tag, took)
            return LLMResult(text, name, model)
        except _Skip as exc:
            msg = str(exc)
            errors.append(f"{tag}: {msg[:200]}")
            log.warning("%s not usable: %s", tag, msg[:200])
            # Size and format problems are per-request; quota and outages last for the run.
            # A model that keeps failing, or wastes minutes before failing, is dropped for the run too.
            if not msg.startswith(("request too large", "output cut off", "bad response", "empty reply")):
                _dead.add(tag)
            elif not msg.startswith("request too large"):
                _strikes[tag] = _strikes.get(tag, 0) + 1
                if _strikes[tag] >= MAX_STRIKES or time.monotonic() - started > SLOW_FAIL_SECONDS:
                    log.warning("%s dropped for this run (failed %d time(s))", tag, _strikes[tag])
                    _dead.add(tag)
            if any(h in msg.lower() for h in ACCOUNT_LIMIT_HINTS):
                _dead.add(f"{name}:*")  # the whole account is out of free requests for today
    raise LLMError(OUT_OF_QUOTA + " | ".join(errors[-6:]))
