"""Try one open TTS engine on the sample lines and log how fast it runs on this machine.
Each engine runs in its own virtualenv (their torch versions clash), set up by the workflow.

    python tools/tts_trial.py <engine> <text_file> <out_dir> [ref_wav ref_txt]

Engines: chatterbox (MIT, clones a voice, Hindi), pocket_hindi (CC-BY-4.0, clones a voice, Hindi),
indus_pocket (CC-BY-4.0, fixed female voice, Hinglish, no cloning).
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[।.?!])\s+", text) if s.strip()]


def duration(path: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                 "default=nw=1:nk=1", str(path)], capture_output=True, text=True).stdout.strip())


def join(parts: list[Path], out: Path, pause: float = 0.25) -> None:
    ins, filt = [], []
    for i, p in enumerate(parts):
        ins += ["-i", str(p)]
        filt.append(f"[{i}:a]aresample=24000,aformat=channel_layouts=mono,apad=pad_dur={pause}[a{i}]")
    chain = ";".join(filt) + ";" + "".join(f"[a{i}]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=0:a=1[o]"
    subprocess.run(["ffmpeg", "-y", "-v", "error", *ins, "-filter_complex", chain, "-map", "[o]", "-b:a", "96k",
                    str(out)], check=True)


def main() -> int:
    engine, text_file, out_dir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    ref_wav = sys.argv[4] if len(sys.argv) > 4 else None
    out_dir.mkdir(parents=True, exist_ok=True)
    parts = []
    start = time.time()
    lines = sentences(text_file.read_text(encoding="utf-8"))
    if engine == "chatterbox":
        import torchaudio as ta
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        model = ChatterboxMultilingualTTS.from_pretrained(device="cpu")
        load_s = time.time() - start
        for i, line in enumerate(lines):
            wav = model.generate(line, language_id="hi", audio_prompt_path=ref_wav)
            p = out_dir / f"_cb_{i}.wav"
            ta.save(str(p), wav, model.sr)
            parts.append(p)
    elif engine == "pocket_hindi":
        load_s = 0.0
        for i, line in enumerate(lines):
            p = out_dir / f"_ph_{i}.wav"
            subprocess.run(["pocket-tts", "generate", "--config", "hf://saryps-labs/pocket-tts-hindi/config.yaml",
                            "--voice", ref_wav, "--text", line.rstrip("।.?!"), "--output-path", str(p)], check=True)
            parts.append(p)
    elif engine == "indus_pocket":
        sys.path.insert(0, str(Path("indus-pocket-tts").resolve()))
        from speak import load, synthesize

        model, voice = load(int8=False, threads=4)
        load_s = time.time() - start
        for i, line in enumerate(lines):
            p = out_dir / f"_ip_{i}.wav"
            synthesize(model, voice, line, str(p))
            parts.append(p)
    else:
        raise SystemExit(f"unknown engine {engine}")
    took = time.time() - start - load_s
    out = out_dir / f"open_{engine}.mp3"
    join(parts, out)
    for p in parts:
        p.unlink()
    audio = duration(out)
    report = {"engine": engine, "audio_seconds": round(audio, 1), "synth_seconds": round(took, 1),
              "load_seconds": round(load_s, 1), "minutes_for_8_min_video": round(took / audio * 8, 1)}
    print(json.dumps(report))
    (out_dir / f"timing_{engine}.json").write_text(json.dumps(report), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
