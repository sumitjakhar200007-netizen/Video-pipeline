"""The watermark is on every frame's picture, moves at every cut and stays clear of captions and big text."""
import re
import subprocess

import pytest
from PIL import Image, ImageChops

from pipeline import config, shorts, verdict_reel, video, watermark


def test_long_video_spot_changes_at_every_cut():
    for shots in ([1] * 20, [3] * 20, [3, 1, 2, 1, 3, 3, 2, 1, 1, 2] * 3):
        spots = [s for i, n in enumerate(shots) for s in watermark.scene_spots(i, n)]
        assert all(a != b for a, b in zip(spots, spots[1:]))


@pytest.mark.parametrize("spots", [watermark.LONG_SPOTS, watermark.SHORT_SPOTS, watermark.REEL_SPOTS])
def test_spots_are_all_different(spots):
    assert len(set(spots)) == len(spots) >= 4


@pytest.mark.parametrize("spots, size, top, bottom", [
    (watermark.LONG_SPOTS, (1920, 1080), 240, 840),     # between the big text and two caption lines
    (watermark.SHORT_SPOTS, (1080, 1920), 536, 1144),   # on the sharp picture, not on the blur
    (watermark.REEL_SPOTS, (1080, 1920), verdict_reel.CARD[3], 1420),
])
def test_watermark_stays_in_its_area(tmp_path, spots, size, top, bottom):
    height = watermark.HEIGHT if size[0] > size[1] else watermark.VERTICAL_HEIGHT
    w, h = Image.open(watermark.make(tmp_path, height)).size
    for x, y in spots:
        assert w / 2 + 10 <= x * size[0] <= size[0] - w / 2 - 10
        assert top <= y * size[1] - h / 2 and y * size[1] + h / 2 <= bottom


def test_watermark_is_see_through_and_can_be_switched_off(tmp_path, monkeypatch):
    alpha = Image.open(watermark.make(tmp_path)).getchannel("A").getextrema()
    assert alpha == (0, round(255 * 0.4))
    monkeypatch.setenv("WATERMARK_OPACITY", "7")  # out of range: capped
    assert Image.open(watermark.make(tmp_path)).getchannel("A").getextrema() == (0, 255)
    monkeypatch.setenv("WATERMARK", "0")
    assert watermark.make(tmp_path) is None
    assert "overlay" not in video.video_filter(0, 100, "s.ass", 2)


def _inputs(tmp_path, n):
    img = tmp_path / "i.png"
    Image.new("RGB", (640, 360), (60, 60, 60)).save(img)
    aud = tmp_path / "a.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000", "-t", "1", str(aud)],
                   check=True)
    return [img] * n, [(aud, 1.0)] * n, [{"subtitle": ""} for _ in range(n)]


def _marked_at(path, frame, area=None):
    """Centre of whatever differs from the flat grey picture in one frame, as shares of the frame."""
    out = path.with_suffix(f".{frame}.png")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-vf", f"select=eq(n\\,{frame})", "-frames:v", "1",
                    str(out)], check=True)
    img = Image.open(out).convert("L")
    if area:
        img = img.crop(area)
    diff = ImageChops.difference(img, Image.new("L", img.size, img.getpixel((2, 2)))).point(lambda p: 255 * (p > 20))
    x0, y0, x1, y1 = diff.getbbox()
    ox, oy = (area[0], area[1]) if area else (0, 0)
    w, h = Image.open(out).size
    return (ox + (x0 + x1) / 2) / w, (oy + (y0 + y1) / 2) / h


def _near(got, want):
    return abs(got[0] - want[0]) < 0.02 and abs(got[1] - want[1]) < 0.02


def test_long_video_frames_carry_the_moving_mark(tmp_path):
    (img, *_), ((aud, _), *_), _ = _inputs(tmp_path, 1)
    mark = watermark.make(tmp_path)
    # start=0 and 6.8 s: three shots of 70, 52 and 53 frames.
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(aud), "-af", "apad", "-t", "6.8", str(tmp_path / "b.wav")],
                   check=True)
    clip = video.render_scene(4, img, tmp_path / "b.wav", 6.8, "", tmp_path, start=0.0, mark=mark)
    spots = watermark.scene_spots(4, 3)
    for frame, spot in ((0, 0), (69, 0), (70, 1), (121, 1), (122, 2), (174, 2)):  # either side of both cuts
        assert _near(_marked_at(clip, frame), spots[spot]), frame


def test_short_frames_carry_the_moving_mark(tmp_path):
    images, audios, scenes = _inputs(tmp_path, 3)
    out = shorts.make_short(images, audios, scenes, tmp_path / "w", tmp_path / "s.mp4")
    per = 30  # 1.2 s at 25 fps
    for n in range(3):
        assert _near(_marked_at(out, n * per + 15, (20, 550, 1060, 1130)), watermark.SHORT_SPOTS[n])


def test_reel_beat_gets_the_mark(tmp_path, monkeypatch):
    seen = []

    class Stop(Exception):
        pass

    def popen(cmd, **k):
        seen.append(cmd)
        raise Stop

    v = verdict_reel.load(sorted((config.ROOT / "verdicts").glob("*.json"))[0])
    _, ((aud, _), *_), _ = _inputs(tmp_path, 1)
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(verdict_reel, "mouth_track", lambda a, d, frames: [False] * frames)
    with pytest.raises(Stop):
        verdict_reel.render_beat(v, 1, v["beats"][1], aud, 1.0, tmp_path, mark=watermark.make(tmp_path))
    graph = seen[0][seen[0].index("-filter_complex") + 1]
    x, y = watermark.REEL_SPOTS[1]
    assert f"W*{x}-w/2" in graph and re.search(r"\[2:v\]overlay=.*,ass=", graph)
