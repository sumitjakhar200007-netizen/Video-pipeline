"""Every hand-written script in scripts/ must pass the pipeline's free rules before it is merged."""
import json

import pytest

from pipeline import config, lint, main, short_script, style, versions, voice, written
from pipeline.shorts import MAX_SECONDS

FILES = sorted(written.SCRIPTS_DIR.glob("*.json"))


@pytest.fixture(params=FILES, ids=lambda p: p.stem)
def script(request, monkeypatch):
    s = written.load(request.param)
    monkeypatch.setattr(config, "FORMAT", s["format"])
    return s


def test_passes_the_structure_rules_and_loses_nothing(script):
    ready = written.prepare(script)
    assert len(ready["scenes"]) == len(script["scenes"])
    # The clean-up must not silently drop or change what was written.
    assert [s["on_screen_text"] for s in ready["scenes"]] == [s["on_screen_text"] for s in script["scenes"]]
    assert [s["subtitle"] for s in ready["scenes"]] == [s["subtitle"] for s in script["scenes"]]
    assert ready["written"] and ready["sources"] == script["sources"]


def test_is_not_flat(script):
    assert style.script_notes(script["scenes"]) == {}


def test_voice_and_subtitle_say_the_same(script):
    for i, s in enumerate(script["scenes"] + script["short"]):
        assert short_script.same_numbers(s["subtitle"], s["narration_tts"]), i
        assert voice.DEVANAGARI.search(s["narration_tts"]) and not voice.DEVANAGARI.search(s["subtitle"]), i
        assert len(s["subtitle"].split()) == len(s["narration_tts"].split()), (i, "words differ")


def test_short_is_its_own_script(script):
    beats = written.short_beats(written.prepare(script), MAX_SECONDS)
    assert beats[0]["subtitle"] == script["short_hook"]
    assert voice.DEVANAGARI.search(beats[0]["narration_tts"])  # not the Roman fallback
    assert [b["scene"] for b in beats[1:]] == [b["scene"] for b in script["short"]]  # no picture swapped
    assert [b["on_screen_text"] for b in beats[1:]] == [b["on_screen_text"] for b in script["short"]]
    assert not [n for b in beats for n in style.notes(b)]


def test_title_versions_fit_youtube(script):
    got = versions.build(script, script["thumbnail_text"])
    assert 1 <= len(got) <= 3 and all(len(v["title"]) <= 100 for v in got)
    assert all(script["verdict"].lower() not in (v["title"] + v["thumbnail_text"]).lower() for v in got)


def _write(folder, name, **changes):
    s = {**json.loads(FILES[0].read_text(encoding="utf-8")), **changes}
    (folder / f"{name}.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")


def test_pick_order_format_and_topic(tmp_path, monkeypatch):
    monkeypatch.setattr(written, "SCRIPTS_DIR", tmp_path)
    monkeypatch.setattr(config, "FORMAT", "myth")
    _write(tmp_path, "001-w", id="w", format="whatif", topic="W")
    _write(tmp_path, "002-a", id="a", topic="A")
    _write(tmp_path, "003-b", id="b", topic="B")
    assert written.pick([])["id"] == "a"
    assert written.pick([{"topic": "a "}])["id"] == "b"
    assert written.pick([{"topic": "A"}, {"topic": "B"}]) is None
    assert written.pick([{"topic": "A"}], "a")["id"] == "a"  # asked for by name: made again
    assert written.pick([], "another topic") is None


def test_load_refuses_a_file_without_sources(tmp_path):
    _write(tmp_path, "001-a", id="a", sources=[])
    with pytest.raises(ValueError, match="sources"):
        written.load(tmp_path / "001-a.json")


def _setup(tmp_path, monkeypatch):
    from pipeline import factcheck, llm, publish, script as sc

    for name, value in {"OUTPUT_DIR": tmp_path / "out", "HISTORY_FILE": tmp_path / "history.json",
                        "FAILED_TOPICS_FILE": tmp_path / "failed.json", "TOPIC_OVERRIDE": None, "FORMAT": "myth",
                        "DRY_RUN": False, "WRITTEN_ONLY": True, "IMAGE_PROVIDERS": [],
                        "MAX_FALLBACK_IMAGE_SHARE": 1.0, "IMAGE_DELAY_SECONDS": 0}.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "gh"))
    boom = lambda *a, **k: pytest.fail("a written script must not use the AI")  # noqa: E731
    for mod, name in ((llm, "generate"), (sc, "generate"), (sc, "write_script"), (factcheck, "fact_check_loop"),
                      (short_script, "generate"), (main, "polish_description")):
        monkeypatch.setattr(mod, name, boom)


def test_scheduled_run_without_a_script_makes_nothing(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(written, "SCRIPTS_DIR", tmp_path / "none")
    assert main.run() == 0
    assert (tmp_path / "gh").read_text() == "made=false\n"
    assert json.loads((tmp_path / "out" / "run.json").read_text())["status"] == "nothing to make"
    assert not (tmp_path / "history.json").exists()


def test_full_run_from_a_written_script_uses_no_ai(tmp_path, monkeypatch):
    from pipeline import tts

    _setup(tmp_path, monkeypatch)
    folder = tmp_path / "scripts"
    folder.mkdir()
    _write(folder, "001-detox-foot-patch")
    monkeypatch.setattr(written, "SCRIPTS_DIR", folder)

    def silent(scenes, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        got = []
        for i, s in enumerate(scenes):
            p = out_dir / f"s{i}.mp3"
            tts._silent(len(s["subtitle"].split()) / 2.5, p)
            got.append((p, tts.media_duration(p)))
        return got

    monkeypatch.setattr(main, "synthesize", silent)
    monkeypatch.setattr(main, "assemble", _blank_video)
    monkeypatch.setattr(main, "make_short", _blank_short)
    assert main.run() == 0
    out = tmp_path / "out"
    report = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert report["status"] == "ready to upload" and report["writer"] == "written script"
    assert report["short_script"] == "own" and report["short_seconds"] <= 50
    details = (out / "upload_details.txt").read_text(encoding="utf-8")
    assert "Sources checked:" in details and "ftc.gov" in details
    assert (out / "thumbnail_3.jpg").exists()
    assert json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))[0]["topic"]
    assert not (tmp_path / "gh").exists()
    assert written.pick(main.load_history()) is None  # not made twice


def _blank_short(images, audios, scenes, work, final, hook=None, beats=None):
    assert beats and all(images[b["scene"]].exists() for b in beats)
    return _blank_video(None, [(b["audio"], b["duration"]) for b in beats], [{} for _ in beats], work, final)


def _blank_video(images, audios, scenes, work, final):
    """Rendering has its own tests; here only its length and the scenes' start times matter."""
    import subprocess

    t = 0.0
    for s, (_, d) in zip(scenes, audios):
        s["start"], s["end"] = t, t + d
        t += d + 0.2
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x36:r=5", "-t", f"{t:.1f}",
                    "-c:v", "libx264", "-preset", "ultrafast", str(final)], check=True)
    return final
