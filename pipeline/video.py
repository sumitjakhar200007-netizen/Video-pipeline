"""Assemble scenes: slow zoom/pan on each image, burned-in subtitles, voiceover, sound effects, optional music."""
from __future__ import annotations

import logging
import math
import random
import re
import subprocess
from pathlib import Path

from . import config, watermark

log = logging.getLogger(__name__)
# Breathing room after each scene; longer gaps made the narration sound disconnected. The English cut is
# faster paced, so its gap is shorter.
TAIL_PAD = 0.12 if config.LANG == "en" else 0.2
TWO_SHOT_MIN_SECONDS = 4.0  # scenes shorter than this stay one shot (two cuts in 3 s looks jumpy)
# The first 30 seconds decide whether a viewer stays, and retention guides advise a picture change every few seconds
# there. Scenes that start in this window get up to 3 shots (wide, then two close-ups), one shot per this many seconds.
OPENING_SECONDS = float(config.env("FAST_OPENING_SECONDS", "30"))
OPENING_SECONDS_PER_SHOT = 2.2
MAX_SHOTS = 3
ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,5,2,2,140,140,64,1
Style: Pop,{font},118,&H0000E6FF,&H0000E6FF,&H00000000,&HA0000000,-1,0,0,0,100,100,3,0,1,9,4,8,100,100,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
SUB_FONT = config.env("SUBTITLE_FONT", "Noto Sans")


def _run(cmd: list[str], cwd: Path | None = None) -> None:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {proc.stderr[-1500:]}")


def _ts(seconds: float) -> str:
    cs = max(0, int(round(seconds * 100)))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_escape(text: str) -> str:
    text = text.replace("\\", "/").replace("{", "(").replace("}", ")")
    return re.sub(r"\s+", " ", text).strip()


def chunk_subtitle(text: str, max_words: int = 7) -> list[str]:
    """Split into short caption chunks, preferring to break after punctuation."""
    words = text.split()
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= max_words or (len(cur) >= 3 and re.search(r"[.,!?;:।]$", w)):
            chunks.append(" ".join(cur))
            cur = []
    if cur:
        if chunks and len(cur) <= 2:
            chunks[-1] += " " + " ".join(cur)
        else:
            chunks.append(" ".join(cur))
    return chunks


# Overlay colours (ASS is &HBBGGRR): verdict words get their own colour, everything else is yellow.
OVERLAY_COLOURS = {"AADHA SACH": "&H0008B3EA&", "MYTH": "&H002626DC&", "JHOOTH": "&H002626DC&",
                   "FAKE": "&H002626DC&", "SACH": "&H004AA316&",
                   # English "What If You..." series: could this really happen to you
                   "POSSIBLE": "&H004AA316&", "UNLIKELY": "&H0008B3EA&", "IMPOSSIBLE": "&H002626DC&"}
POP_IN = r"{\fad(120,0)\fscx40\fscy40\t(0,170,\fscx118\fscy118)\t(170,300,\fscx100\fscy100)%s}"


def overlay_line(text: str, duration: float) -> str:
    """Big animated on-screen text at the top of the frame for the whole scene."""
    text = _ass_escape(text)
    if not text or duration <= 0.4:
        return ""
    # Only a plain verdict ("MYTH!", "AADHA SACH") is coloured; questions and phrases like "SACH NAHI" stay yellow.
    bare = re.sub(r"[^A-Z ]", "", text.upper()).strip()
    colour = OVERLAY_COLOURS.get(bare, "")
    tag = POP_IN % (f"\\c{colour}" if colour else "")
    return f"Dialogue: 1,{_ts(0.15)},{_ts(duration)},Pop,,0,0,0,,{tag}{text}"


def write_ass(text: str, duration: float, path: Path, overlay: str = "", overlay_until: float | None = None) -> None:
    chunks = chunk_subtitle(text)
    total = sum(len(c) for c in chunks) or 1
    t = 0.0
    lines = [ASS_HEADER.format(font=SUB_FONT)]
    pop = overlay_line(overlay, overlay_until if overlay_until is not None else duration)
    if pop:
        lines.append(pop)
    for c in chunks:
        span = duration * len(c) / total
        lines.append(f"Dialogue: 0,{_ts(t)},{_ts(t + span)},Default,,0,0,0,,{_ass_escape(c)}")
        t += span
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _motion(index: int, frames: int) -> str:
    n = max(frames - 1, 1)
    center = "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    kind = index % 4
    if kind == 0:
        return f"z='1+0.12*on/{n}':{center}"
    if kind == 1:
        return f"z='1.12-0.12*on/{n}':{center}"
    if kind == 2:
        return f"z='1.10':x='(iw-iw/zoom)*on/{n}':y='ih/2-(ih/zoom/2)'"
    return f"z='1.10':x='(iw-iw/zoom)*(1-on/{n})':y='ih/2-(ih/zoom/2)'"


def _punch_in(index: int) -> str:
    """Crop for a close-up shot: a 1/1.35 close-up of the left, centre or right of the picture."""
    x = ("0", "(iw-ow)/2", "iw-ow")[index % 3]
    return f"crop=iw/1.35:ih/1.35:{x}:(ih-oh)/2,scale=3840:2160:flags=lanczos"


def video_filter(index: int, frames: int, ass_name: str, shots: int = 1, mark: bool = False) -> str:
    """ffmpeg filter for one scene. shots=2 shows the picture wide, then cuts to a close-up of part of it, so the
    picture changes twice as often without needing another image; shots=3 adds a close-up of another part.
    mark: input 2 is the channel's watermark; it moves to a new spot at every cut."""
    size = f"s={config.WIDTH}x{config.HEIGHT}:fps={config.FPS}"
    tail = f"ass={ass_name},format=yuv420p[v];[1:a]aresample=48000,apad[a]"
    shots = max(1, min(MAX_SHOTS, shots, frames))
    if shots < 2:
        then = watermark.overlay(watermark.scene_spots(index, 1)) if mark else ","
        return f"[0:v]scale=3840:2160:flags=lanczos,zoompan={_motion(index, frames)}:d={frames}:{size}{then}{tail}"
    # The wide shot gets a little more time than each close-up.
    shares = [0.55, 0.45] if shots == 2 else [0.4, 0.3, 0.3]
    lengths = [max(1, round(frames * x)) for x in shares[:-1]]
    lengths.append(max(1, frames - sum(lengths)))
    labels = "".join(f"[i{k}]" for k in range(shots))
    parts = [f"[0:v]scale=3840:2160:flags=lanczos,split={shots}{labels}"]
    for k, n in enumerate(lengths):
        crop = "" if k == 0 else _punch_in(index + k - 1) + ","
        parts.append(f"[i{k}]{crop}zoompan={_motion(index + k, n)}:d={n}:{size},setsar=1[s{k}]")
    joined = "".join(f"[s{k}]" for k in range(shots))
    then = watermark.overlay(watermark.scene_spots(index, shots), lengths) if mark else ","
    return ";".join(parts) + f";{joined}concat=n={shots}:v=1:a=0{then}{tail}"


def shots_for(duration: float, start: float) -> int:
    """How many shots a scene gets: more picture changes in the opening, the configured number after it."""
    if duration < TWO_SHOT_MIN_SECONDS:
        base = 1
    else:
        base = config.SHOTS_PER_SCENE
    if start < OPENING_SECONDS and config.env_bool("FAST_OPENING", True):
        base = max(base, min(MAX_SHOTS, int(duration // OPENING_SECONDS_PER_SHOT)))
    return max(1, base)


def render_scene(index: int, image: Path, audio: Path, audio_dur: float, subtitle: str, work: Path,
                 overlay: str = "", start: float = OPENING_SECONDS, mark: Path | None = None) -> Path:
    dur = audio_dur + TAIL_PAD
    frames = math.ceil(dur * config.FPS)
    ass = work / f"scene_{index:03d}.ass"
    write_ass(subtitle, audio_dur, ass, overlay=overlay, overlay_until=dur)
    out = work / f"scene_{index:03d}.mp4"
    vf = video_filter(index, frames, ass.name, shots_for(dur, start), mark=mark is not None)
    _run([
        "ffmpeg", "-y", "-v", "error", "-i", str(image.resolve()), "-i", str(audio.resolve()),
        *(["-i", str(mark.resolve())] if mark else []),
        "-filter_complex", vf, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-r", str(config.FPS),
        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", out.name,
    ], cwd=work)
    return out


def assemble(images: list[Path], audios: list[tuple[Path, float]], scenes: list[dict], work: Path, final: Path) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    mark = watermark.make(work)
    clips = []
    starts: list[float] = []
    t = 0.0
    for i, (img, (aud, dur), scene) in enumerate(zip(images, audios, scenes, strict=True)):
        clip = render_scene(i, img, aud, dur, scene["subtitle"], work, scene.get("on_screen_text") or "", start=t,
                            mark=mark)
        clips.append(clip)
        starts.append(t)
        scene["start"] = round(t, 2)  # where the scene starts and ends in video.mp4 (chapters in the description)
        t += _duration(clip, dur + TAIL_PAD)
        scene["end"] = round(t, 2)
        if i % 10 == 0:
            log.info("Rendered scene %d/%d", i + 1, len(scenes))
    concat_list = work / "concat.txt"
    concat_list.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    joined = work / "joined.mp4"
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", concat_list.name,
          # re-encode audio: copying AAC across clips leaves a click/gap at every join
          "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", joined.name], cwd=work)

    final.parent.mkdir(parents=True, exist_ok=True)
    mix_audio(joined, final, work, sound_events(scenes, starts))
    return final


def _duration(path: Path, fallback: float) -> float:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                              "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True)
        return float(out.stdout.strip())
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        return fallback


# ---------------------------------------------------------------- sound
# Retention guides (and the voice tips Sj shared on 17 Dec) agree on three cheap layers under the voice: soft music
# about 20 to 25 dB below it, a whoosh on big transitions and a light pop when text appears, plus a little
# compression and warmth on the voice. All are made here with ffmpeg; nothing to download or pay for.
MUSIC_VOLUME = float(config.env("MUSIC_VOLUME", "0.07"))  # about -23 dB under the voice
WHOOSH_VOLUME, POP_VOLUME = 1.0, 0.25  # whoosh peaks ~-19 dB, pop ~-15 dB; Edge TTS voice peaks near -3 dB
WHOOSH_LEAD = 0.25  # the whoosh starts this long before the cut, so it peaks on it
VOICE_FILTER = ("highpass=f=70,equalizer=f=200:t=o:w=1:g=2,"
                "acompressor=threshold=0.1:ratio=3:attack=5:release=120:makeup=1.6")
WHOOSH_SRC = ("anoisesrc=d=0.5:c=pink:r=48000:a=0.6,highpass=f=500,lowpass=f=5000,"
              "afade=t=in:d=0.3:curve=exp,afade=t=out:st=0.3:d=0.2")
LIMITER = "alimiter=limit=0.95:level=0"  # level=0: keep the headroom (by default it boosts back to full scale)
POP_SRC = "aevalsrc='sin(2*PI*(500+1500*exp(-t*45))*t)*exp(-t*30)':d=0.15:s=48000"


def sound_events(scenes: list[dict], starts: list[float]) -> list[tuple[str, float]]:
    """(kind, time in seconds) of each sound effect: a whoosh on each cut in the opening and where a new part of
    the story starts, a pop when big on-screen text appears."""
    events: list[tuple[str, float]] = []
    for i, (sc, t) in enumerate(zip(scenes, starts)):
        new_part = i > 0 and sc.get("section") is not None and sc.get("section") != scenes[i - 1].get("section")
        if i > 0 and (t < OPENING_SECONDS or new_part):
            events.append(("whoosh", max(0.0, t - WHOOSH_LEAD)))
        if str(sc.get("on_screen_text") or "").strip():
            events.append(("pop", t + 0.15))  # when the overlay pops in (see overlay_line)
    return events


def mix_filter(events: list[tuple[str, float]], music: bool, sfx_inputs: dict[str, int], voice_fx: bool,
               music_volume: float | None = None) -> str:
    """The final audio graph: voice (input 0) polished, plus music and sound effects at fixed low levels."""
    parts = [f"[0:a]{VOICE_FILTER + ',' if voice_fx else ''}aresample=48000[v]"]
    mix = ["[v]"]
    if music:
        parts.append(f"[1:a]volume={MUSIC_VOLUME if music_volume is None else music_volume},aresample=48000[m]")
        mix.append("[m]")
    for kind, idx in sfx_inputs.items():
        times = [t for k, t in events if k == kind]
        if not times:
            continue
        vol = WHOOSH_VOLUME if kind == "whoosh" else POP_VOLUME
        outs = "".join(f"[{kind}{j}]" for j in range(len(times)))
        parts.append(f"[{idx}:a]volume={vol},aresample=48000,asplit={len(times)}{outs}" if len(times) > 1
                     else f"[{idx}:a]volume={vol},aresample=48000[{kind}0]")
        for j, t in enumerate(times):
            ms = int(round(t * 1000))
            parts.append(f"[{kind}{j}]adelay={ms}|{ms}[{kind}d{j}]")
            mix.append(f"[{kind}d{j}]")
    if len(mix) == 1:
        parts.append(f"[v]{LIMITER}[a]")
    else:
        parts.append("".join(mix) + f"amix=inputs={len(mix)}:duration=first:dropout_transition=0:normalize=0,"
                     f"{LIMITER}[a]")
    return ";".join(parts)


def mix_audio(joined: Path, final: Path, work: Path, events: list[tuple[str, float]], track: Path | None = None,
              music_volume: float | None = None) -> None:
    """`track`: use this music instead of a random one from assets/music (the verdict reels pass their own)."""
    music = [track] if track else sorted(
        p for p in config.MUSIC_DIR.glob("*") if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg"))
    sfx = config.env_bool("SFX", True)
    voice_fx = config.env_bool("VOICE_FX", True)
    if not music and not (sfx and events) and not voice_fx:
        _run(["ffmpeg", "-y", "-v", "error", "-i", str(joined), "-c", "copy", "-movflags", "+faststart", str(final)])
        return
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(joined)]
    if music:
        track = random.choice(music)
        log.info("Mixing background music: %s", track.name)
        cmd += ["-stream_loop", "-1", "-i", str(track)]
    else:
        log.info("No background music (add tracks to %s, see the README there)", config.MUSIC_DIR)
    sfx_inputs: dict[str, int] = {}
    if sfx and events:
        for kind, src in (("whoosh", WHOOSH_SRC), ("pop", POP_SRC)):
            if any(k == kind for k, _ in events):
                path = work / f"sfx_{kind}.wav"
                _run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", src, "-ac", "2", str(path)])
                sfx_inputs[kind] = 1 + bool(music) + len(sfx_inputs)
                cmd += ["-i", str(path)]
    graph = mix_filter(events if sfx else [], bool(music), sfx_inputs, voice_fx, music_volume)
    script = work / "mix_filter.txt"  # long graphs go in a file: a command line has a length limit
    script.write_text(graph, encoding="utf-8")
    cmd += ["-filter_complex_script", str(script), "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac",
            "-b:a", "160k", "-movflags", "+faststart", str(final)]
    _run(cmd)
