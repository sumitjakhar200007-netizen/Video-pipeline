"""Moving pictures for a true story, which has no film to take frames from (a recap file with "kind": "story").

The source is a folder of still pictures (<name>.png or .jpg) instead of a film. Every picture gets depth: near things
move more than far things when the camera moves, so a still looks like a filmed shot. Outdoor winter scenes, listed in
the story's "snow", get falling snow. A shot is [picture, move] with a move of in, out, left or right, or
[picture, "close", x, y] for a closer look at that point (in percent of the picture).

    python -m pipeline.story_video depth pictures/        # once: writes <name>.depth.png (needs torch, transformers)
    python -m pipeline.recap_video recaps/<id>.json pictures/ voice/ out/ music/
"""
from __future__ import annotations

import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np

W, H, FPS = 1920, 1080, 25
DEPTH_MODEL = "depth-anything/Depth-Anything-V2-Small-hf"
SHIFT = 26     # how far the nearest things move against the farthest, in pixels
CLOSE = 1.5    # zoom of a closer look


def find(folder: str | Path, name: str) -> Path:
    return next(p for p in (Path(folder) / f"{name}.png", Path(folder) / f"{name}.jpg") if p.exists())


def depth(folder: str) -> None:
    import torch
    from PIL import Image
    from transformers import pipeline

    torch.set_num_threads(4)
    model = pipeline("depth-estimation", DEPTH_MODEL)
    for path in sorted([*Path(folder).glob("*.png"), *Path(folder).glob("*.jpg")]):
        out = Path(folder) / f"{path.stem}.depth.png"
        if path.stem.endswith(".depth") or (out.exists() and out.stat().st_mtime > path.stat().st_mtime):
            continue
        model(Image.open(path).convert("RGB"))["depth"].save(out)
        print(out.name, flush=True)


@lru_cache(maxsize=2)
def load(folder: str, name: str):
    import cv2

    im = cv2.resize(cv2.imread(str(find(folder, name))), (W, H), interpolation=cv2.INTER_LANCZOS4)
    im = cv2.addWeighted(im, 1.45, cv2.GaussianBlur(im, (0, 0), 1.6), -0.45, 0)
    d = cv2.resize(cv2.imread(str(Path(folder) / f"{name}.depth.png"), 0), (W // 4, H // 4)).astype(np.float32)
    d = cv2.dilate(d, np.ones((5, 5)))                     # the edge of a near thing moves with it, not with the back
    d = cv2.GaussianBlur(d, (0, 0), 5)
    d = (d - d.min()) / max(1.0, d.max() - d.min()) - 0.5
    return im, cv2.resize(d, (W, H), interpolation=cv2.INTER_LINEAR)


def camera(move: list, p: float) -> tuple[float, float, float, float]:
    """Zoom, centre (x, y as shares of the picture) and sideways camera travel (-1 to 1) at moment p (0 to 1)."""
    e = p - 0.5
    kind = move[0]
    if kind == "in":
        return 1.05 + 0.10 * p, 0.5, 0.5, 0.9 * e
    if kind == "out":
        return 1.15 - 0.10 * p, 0.5, 0.5, -0.9 * e
    if kind in ("left", "right"):
        side = 1 if kind == "right" else -1
        return 1.13, 0.5 + side * 0.07 * e, 0.5, side * 1.6 * e
    if kind == "close":
        return CLOSE + 0.10 * p, int(move[1]) / 100, int(move[2]) / 100, 1.0 * e
    raise ValueError(f"unknown move {move}")


def view(im: np.ndarray, d: np.ndarray, move: list, p: float) -> np.ndarray:
    import cv2

    zoom, cx, cy, travel = camera(move, p)
    w, h = W / zoom, H / zoom
    edge = SHIFT * abs(travel) / 2 + 1                     # keeps the picture's own border out of sight
    x0 = min(max(cx * W - w / 2, edge), W - w - edge)
    y0 = min(max(cy * H - h / 2, 0), H - h - 1)
    near = cv2.warpAffine(d, np.float32([[1 / zoom, 0, x0], [0, 1 / zoom, y0]]), (W, H),
                          flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    gx = np.arange(W, dtype=np.float32)[None] / zoom + x0
    gy = np.repeat((np.arange(H, dtype=np.float32) / zoom + y0)[:, None], W, 1)
    return cv2.remap(im, gx + near * SHIFT * travel, gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


@lru_cache(maxsize=1)
def flakes() -> list:
    """Three sheets of snow, far to near: (picture, pixels down a second, pixels sideways a second)."""
    import cv2

    rng, sheets = np.random.default_rng(1980), []
    for count, size, light, down, side in ((420, 1.6, 120, 110, 25), (130, 3.0, 130, 210, 55), (26, 7.0, 90, 380, 110)):
        a = np.zeros((H, W), np.uint8)
        for x, y, s in zip(rng.integers(0, W, count), rng.integers(0, H, count), rng.uniform(0.6, 1.3, count)):
            cv2.circle(a, (int(x), int(y)), max(1, round(size * s)), int(light * s), -1, cv2.LINE_AA)
        a = cv2.GaussianBlur(a, (0, 0), size * 0.45)
        sheets.append((cv2.merge([a, a, a]), down, side))
    return sheets


def add_snow(frame: np.ndarray, t: float) -> np.ndarray:
    import cv2

    for sheet, down, side in flakes():
        frame = cv2.add(frame, np.roll(sheet, (int(t * down) % H, int(t * side) % W), (0, 1)))
    return frame


SHORTEST = 1.2  # seconds a picture stays at least


def cut_times(row: dict) -> list[float]:
    """When the pictures of a line change, in seconds from its start. An even split puts the next picture on the
    screen in the middle of a sentence, so each change moves to the nearest start of a sentence, if there is one close
    by. A line can also name the words where its pictures change: "cuts": ["Then comes", "The car"]."""
    from .recap_video import PICTURES

    line, n = row["line"], len(row["line"]["shots"])
    total = row["pictures"] / PICTURES
    text, at, pos = line["text"], [], 0
    for start, _, word in row["words"]:
        found = text.find(word, pos)
        if found < 0:
            continue
        before = text[:found].rstrip()
        at.append((max(0.0, start - row["lead"] - 0.08), found, not before or before[-1] in ".?!:"))
        pos = found + len(word)
    if line.get("cuts"):
        if len(line["cuts"]) != n - 1:
            raise ValueError(f"{len(line['cuts'])} cuts for {n} pictures: {text}")
        cuts, pos = [], 0
        for phrase in line["cuts"]:
            pos = text.index(phrase, pos)
            cuts.append(next(t for t, found, _ in at if found >= pos))
            pos += 1
    else:
        cuts, last = [], 0.0
        for k in range(1, n):
            even = total * k / n
            room = [t for t, _, first in at if first and last + SHORTEST <= t <= total - SHORTEST * (n - k)
                    and abs(t - even) <= 0.6 * total / n]
            last = min(room, key=lambda t: abs(t - even)) if room else even
            cuts.append(last)
        if any(b - a < SHORTEST for a, b in zip([0.0, *cuts], [*cuts, total])):
            return [total * k / n for k in range(1, n)]
    edges = [0.0, *cuts, total]
    if line.get("cuts") and any(b - a < 0.6 for a, b in zip(edges, edges[1:])):
        raise ValueError(f"a picture stays less than 0.6 s: {[round(e, 1) for e in edges]} {text}")
    return cuts


def render_line(job: dict) -> str:
    """One line of the story as a video file, like recap_video.render_line does for a film."""
    import cv2

    from .recap_video import PICTURES, watermark

    cv2.setNumThreads(1)
    out, shots = Path(job["out"]), job["shots"]
    n = job["pictures"] * FPS // PICTURES
    edges = [0, *(round(t * FPS) for t in job["cuts"]), n]
    counts = [b - a for a, b in zip(edges, edges[1:])]
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", "-vf", f"ass={job['ass']},format=yuv420p", "-frames:v", str(n),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-threads", "1", out.name],
        cwd=out.parent, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    done = 0
    for k, ((name, *move), count) in enumerate(zip(shots, counts)):
        im, d = load(job["film"], name)
        mark = np.asarray(watermark(job["mark"], job["first_shot"] + k)).astype(np.float32)
        ys, xs = np.nonzero(mark[..., 3])
        box = (slice(ys.min(), ys.max() + 1), slice(xs.min(), xs.max() + 1))
        alpha, ink = mark[box][..., 3:] / 255, mark[box][..., :3] * (mark[box][..., 3:] / 255)
        for j in range(count):
            frame = view(im, d, move, j / max(1, count - 1))
            if name in job["snow"]:
                frame = add_snow(frame, job["start"] + (done + j) / FPS)
            frame[box] = (frame[box] * (1 - alpha) + ink).astype(np.uint8)
            enc.stdin.write(frame.tobytes())
        done += count
    enc.stdin.close()
    err = enc.stderr.read().decode()
    if enc.wait():
        raise RuntimeError(err[-1000:])
    return out.name


if __name__ == "__main__":
    {"depth": depth}[sys.argv[1]](*sys.argv[2:])
