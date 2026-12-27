"""Original artwork for a recap's thumbnail (recaps/art/<id>.json), drawn by the free Cloudflare FLUX.2 model.

    python -m pipeline.recap_art recaps/art/last-man-on-earth-1964.json out/

Needs CF_ACCOUNT_ID and CF_API_TOKEN, so it runs in the "Make recap art" workflow. One picture uses about 104 of the
10,000 free daily neurons, which the daily videos share: MAX_PICTURES keeps a run small. The words are added later,
because image models misspell them.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path

import requests

MODEL = "@cf/black-forest-labs/flux-2-klein-4b"
SIZE = (1280, 720)
MAX_PICTURES = 8


def picture(response: requests.Response) -> bytes:
    if response.headers.get("content-type", "").startswith("image/"):
        return response.content
    return base64.b64decode(response.json()["result"]["image"])


def draw(prompt: str, seed: int) -> bytes:
    url = f"https://api.cloudflare.com/client/v4/accounts/{os.environ['CF_ACCOUNT_ID']}/ai/run/{MODEL}"
    form = {"prompt": prompt, "width": SIZE[0], "height": SIZE[1], "seed": seed}
    for wait in (5, 15, None):
        r = requests.post(url, headers={"Authorization": f"Bearer {os.environ['CF_API_TOKEN']}"},
                          files={k: (None, str(v)) for k, v in form.items()}, timeout=120)
        if r.status_code == 200:
            return picture(r)
        if wait is None or r.status_code in (400, 401, 403):
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
        time.sleep(wait)


def main(source: Path, out: Path) -> None:
    art = json.loads(source.read_text(encoding="utf-8"))
    if len(art["pictures"]) > MAX_PICTURES:
        raise ValueError(f"at most {MAX_PICTURES} pictures a run")
    out.mkdir(parents=True, exist_ok=True)
    for p in art["pictures"]:
        (out / f"{p['name']}.jpg").write_bytes(draw(f"{p['prompt']} {art['style']}", p["seed"]))
        print(p["name"], "ok", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
