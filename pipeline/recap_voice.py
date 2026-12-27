"""Voice lines for a movie recap (recaps/<id>.json), made with the free Edge voices.

    python -m pipeline.recap_voice recaps/metropolis-1927.json out/ [shard shards]

Each line names its speaker; "voices" maps a speaker to [voice, rate, pitch]. Saves line_000.mp3 ... plus
line_000.json with the time of every word, so captions can follow the voice exactly. No AI writer, no pictures.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

RETRY_WAITS = (2, 4, 6, 10, 15, 20, 30, 45, 60, 60)  # the free service often drops for a moment


async def speak(text: str, voice: str, rate: str, pitch: str, path: Path) -> None:
    import edge_tts

    words = []
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
    with path.open("wb") as fh:
        async for part in comm.stream():
            if part["type"] == "audio":
                fh.write(part["data"])
            elif part["type"] == "WordBoundary":  # times are in 100-nanosecond units
                words.append([part["offset"] / 1e7, part["duration"] / 1e7, part["text"]])
    if path.stat().st_size < 1_000 or not words:
        raise RuntimeError("empty audio")
    path.with_suffix(".json").write_text(json.dumps(words), encoding="utf-8")


async def main(source: Path, out: Path, shard: int = 0, shards: int = 1) -> None:
    recap = json.loads(source.read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    slots = asyncio.Semaphore(2)  # a few lines at a time: quick, without tripping the service's rate limit

    async def one(i: int, line: dict) -> None:
        voice, rate, pitch = recap["voices"][line["who"]]
        async with slots:
            for wait in (*RETRY_WAITS, None):
                try:
                    await asyncio.wait_for(speak(line["text"], voice, rate, pitch, out / f"line_{i:03d}.mp3"), 45)
                    print(f"line {i} ok", flush=True)
                    return
                except Exception as exc:  # noqa: BLE001 - network errors vary by version
                    if wait is None:
                        raise
                    print(f"line {i} failed ({exc!r}); trying again in {wait}s", flush=True)
                    await asyncio.sleep(wait)

    await asyncio.gather(*(one(i, line) for i, line in enumerate(recap["lines"]) if i % shards == shard))
    print(f"voice lines saved to {out}")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), Path(sys.argv[2]), *map(int, sys.argv[3:5])))
