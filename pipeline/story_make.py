"""One true-story video from a topic or a pasted script, without anybody at a computer ("Make true story" workflow).

    python -m pipeline.story_make words  work/     # script: written or read, then checked. Stops here when it is bad
    python -m pipeline.story_make draw   work/     # pictures, each one checked; goes on the next day if the limit is reached
    python -m pipeline.story_make film   work/     # voice, music, video, checks, thumbnail, upload details -> work/give/

What to make comes from the environment: TOPIC, or SCRIPT + SCRIPT_2, or READY (the id of a story in recaps/); PREVIEW (first pictures only), ANYWAY (a person
checked the facts), REDRAW ("5, 12: new description"). Everything is kept in work/, so a later run can go on from there.
The message for Sj is written to work/message.md.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

from . import config, story_check, story_pictures, story_text, story_write
from .aiutil import AIError

log = logging.getLogger(__name__)

PREVIEW_PICTURES = 8
TRACKS = ["Darkest Child", "Metaphysik", "It is Lost", "Inexorable", "Lost Frontier"]   # soft and a little creepy
SHORTEST, LONGEST = 330, 660       # seconds; outside this the video is not delivered


class Stop(RuntimeError):
    """Ends the run with a message for Sj; nothing is broken."""


def load(work: Path) -> dict:
    return json.loads((work / "story.json").read_text(encoding="utf-8"))


def save(work: Path, state: dict) -> None:
    work.mkdir(parents=True, exist_ok=True)
    (work / "story.json").write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")


def message(work: Path, text: str) -> None:
    work.mkdir(parents=True, exist_ok=True)
    (work / "message.md").write_text(text.strip() + "\n", encoding="utf-8")
    print(text, flush=True)


# ---------- words ----------

def searches(story: dict) -> list[dict]:
    """Extra pages, so a wrong or invented link in the script does not decide alone."""
    from .factcheck import _search, is_relevant

    try:
        plan = story_write.ask("A true-story narration:\n" + " ".join(x["text"] for x in story["lines"])[:9000]
                               + "\n\nWrite 7 short English web searches that would find the pages to check its facts: one for the main "
                               'event, one for each other case, study or person in it. JSON: {"searches": ["..."]}')
        queries = [str(q) for q in plan.get("searches") or []][:7]
    except AIError as exc:
        log.warning("No search ideas: %s", exc)
        queries = []
    rows = []
    for q in queries or [story["title"]]:
        rows += [r for r in _search(q) if is_relevant(r, q) and not r.get("headline")]
    return rows


def read_ready(work: Path, name: str) -> None:
    """A story whose script, shots and picture list are already in recaps/: nothing is written or judged again."""
    root = config.ROOT / "recaps"
    name = re.sub(r"\.json$", "", name.strip())
    source, drawings = root / f"{name}.json", root / "art" / f"{name}.json"
    if not re.fullmatch(r"[a-z0-9-]+", name) or not source.exists() or not drawings.exists():
        raise Stop(f"NOTHING DONE: there is no ready story called \"{name}\". Look in the folder recaps/art for the exact names.")
    recap = json.loads(source.read_text(encoding="utf-8"))
    drawn = json.loads(drawings.read_text(encoding="utf-8"))
    if recap.get("kind") != "story":
        raise Stop(f"NOTHING DONE: \"{name}\" is a film recap, not a true story.")
    used = list(dict.fromkeys(x[0] for line in recap["lines"] for x in line["shots"]))
    prompts = {p["name"]: p for p in drawn["pictures"]}
    missing = [u for u in used if u not in prompts]
    if missing:
        raise Stop(f"NOTHING DONE: \"{name}\" has no description for the pictures {', '.join(missing[:8])}.")
    if config.env_bool("PREVIEW", False):
        used = used[:PREVIEW_PICTURES]
        end = next((i for i, line in enumerate(recap["lines"]) if any(x[0] not in used for x in line["shots"])), None)
        recap["lines"] = recap["lines"][:end]
        used = list(dict.fromkeys(x[0] for line in recap["lines"] for x in line["shots"]))
    number = {u: f"{k + 1:02d}" for k, u in enumerate(used)}
    art = [{"name": number[u], "seed": prompts[u].get("seed", 7), "whole": True,
            "prompt": f"{prompts[u]['prompt']} {drawn.get('style', '')}".strip()} for u in used]
    for line in recap["lines"]:
        line["shots"] = [[number[x[0]], *x[1:]] for x in line["shots"]]
    recap["snow"] = [number[x] for x in recap.get("snow", []) if x in number]
    words = root / "details" / f"{name}.txt"
    story = dict(title="", title2="", thumbnail="", style="", description="", tags=[], sources=[])
    if words.exists():
        story |= {k: v for k, v in story_text.labels(words.read_text(encoding="utf-8")).items() if k in story or k == "source_lines"}
    story["lines"] = recap["lines"]
    story_write.add_details(story)
    save(work, dict(story=story, art=art, notes=[], preview=config.env_bool("PREVIEW", False), recap=recap))
    print(f"ready story: {len(recap['lines'])} lines, {len(art)} pictures")


def read_words(work: Path) -> None:
    if config.env("REDRAW"):
        raise Stop("NOTHING DONE: to draw pictures again, also fill in the number of the video.")
    if config.env("READY"):
        return read_ready(work, config.env("READY"))
    raw = "\n".join(x for x in (config.env("SCRIPT"), config.env("SCRIPT_2")) if x)
    topic, preview, anyway = config.env("TOPIC"), config.env_bool("PREVIEW", False), config.env_bool("ANYWAY", False)
    notes: list[str] = []
    if raw:
        story = story_text.parse(raw)
        story_write.add_details(story)
        problems = story_check.shape(story)
        if preview:
            problems = [p for p in problems if p["line"] is not None]
        if any(p["kind"] == "shape" for p in problems):    # no AI is asked about a text that must change anyway
            raise Stop("NO VIDEO: the script needs changes. Copy everything below into the chat that wrote it.\n\n"
                       + story_check.report(problems))
        pages = story_check.open_sources(story["sources"], searches(story))
        opened = [u for u in story["sources"] if u in pages]
        problems += story_check.facts(story, pages, story_write.ask)
        for p in problems:
            log.info("Problem (%s) line %s: %s | %s", p["kind"], p["line"], p["issue"], p["text"][:100])
        ok, stop = story_check.verdict(problems, len(story["lines"]), anyway)
        if not ok:
            raise Stop("NO VIDEO: the fact check stopped this script. Copy everything below into the chat that wrote it. If you "
                       "opened the sources yourself and the script is right, run it again with \"I checked the facts myself\" on."
                       "\n\n" + story_check.report(stop))
        story["sources"] = opened or list(pages)[:10]
        story.pop("source_lines", None)       # only links that could be opened go into the description
    elif topic:
        story, problems = story_write.make(topic)
    else:
        raise Stop("NOTHING TO DO: give a topic, or paste a script.")
    notes += [f"Check this fact: \"{p['text'][:120]}\" ({p['issue']})" for p in problems if p["text"]]
    if preview:
        story = story_text.cut_preview(story, PREVIEW_PICTURES)
    seconds = story_text.words(story) / story_text.WORDS_PER_SECOND
    story_write.add_pictures(story, PREVIEW_PICTURES if preview else min(story_text.MAX_PICTURES - 4, round(seconds / 8.5)))
    art = story_text.number_pictures(story)
    story["snow"] = [p["name"] for p in art if re.search(r"falling snow|snowfall|snowstorm|blizzard|snow is falling", p["prompt"], re.I)]
    save(work, dict(story=story, art=art, notes=notes, preview=preview))
    print(f"script ok: {story_text.words(story)} words, {len(art)} pictures, {len(notes)} notes")


# ---------- pictures ----------

def draw(work: Path) -> None:
    state = load(work)
    story, art, folder = state["story"], state["art"], work / "pictures"
    thumbs = state.setdefault("thumbs", [{"name": f"thumb_{k}", "seed": 20 + k, "prompt": story["thumbnail"]}
                                         for k in ((1,) if state["preview"] else (1, 2)) if story["thumbnail"]])
    wish = config.env("REDRAW")
    words = re.search(r"(?:^|[,;])\s*(?:thumbnail\s+)?words\s*:\s*([^;]+)", wish, re.I)
    if words:        # only the big words of the thumbnail; nothing is drawn for that
        story["thumb_words"] = re.sub(r"[\"“”]", "", words[1]).strip().upper()
        wish = (wish[:words.start()] + wish[words.end():]).strip(" ;,")
        save(work, state)
    if wish:
        try:
            print("drawing again:", story_pictures.redo(art, folder, wish, thumbs))
        except ValueError as exc:
            raise Stop(f"NOTHING CHANGED: {exc}") from exc
        save(work, state)
    try:
        failed = story_pictures.draw_all(art, folder, story["style"])
        if story_pictures.draw_all(thumbs, work, story["style"]):
            log.warning("A thumbnail was refused")
    except story_pictures.NoMoreToday as exc:
        have = len([p for p in art if (folder / f"{p['name']}.jpg").exists()])
        raise Stop(f"NOT FINISHED: {have} of {len(art)} pictures are drawn, then the free pictures were used up. Everything is "
                   "kept. Wait until 24 hours after your last video was drawn, then press Run workflow again and put only this video's "
                   "number in \"Go on with, or fix, video number\".") from exc
    if failed and state.get("recap"):
        raise Stop(f"NOT FINISHED: the picture service refused picture {', '.join(failed)}. Press Run workflow again with this video's "
                   f"number, and give a new description in the last box, for example: {failed[0]}: a quiet empty room at night.")
    for name in failed:      # a refused description: the picture before it stays on screen longer
        for line in story["lines"]:
            line["names"] = [n for n in line["names"] if n != name]
    if failed:
        art[:] = [p for p in art if p["name"] not in failed]
        state["notes"] += [f"Picture {n} was refused by the picture service; the one before it stays longer." for n in failed]
        first = story["lines"][0]
        if not first["names"]:
            first["names"] = [art[0]["name"]]
    state["points"], state["picture_notes"] = story_pictures.check_all(art, folder, story["style"])
    state["thumb_points"], about = story_pictures.check_all(thumbs, work, story["style"], redraws=2)
    if not any((work / f"{t['name']}.jpg").exists() for t in thumbs):
        about = ["There is no thumbnail. Run it again with this video's number and write in the last box: thumbnail: what it shows"]
    state["picture_notes"] += [n.replace("Picture thumb_", "Thumbnail ").replace("thumb_", "thumbnail ") for n in about]
    save(work, state)


# ---------- film ----------

def pick_music(recap: dict, rows: list[dict], total: float, folder: Path) -> list[str]:
    """One soft track per chapter, only tracks that are long enough. Without the library our own music is used."""
    from .recap_tools import music

    if recap.get("music"):       # a ready story brings its own choice
        sections = {r["line"]["section"] for r in rows}
        recap["music"] = [m for m in recap["music"] if m["section"] in sections]
        (folder.parent / "tracks.json").write_text(json.dumps(recap), encoding="utf-8")
        music(str(folder.parent / "tracks.json"), str(folder))
        return list(dict.fromkeys(m["title"] for m in recap["music"]))
    recap["music"] = [{"title": t, "section": "", "at": 0} for t in TRACKS]
    (folder.parent / "tracks.json").write_text(json.dumps(recap), encoding="utf-8")
    recap["music"] = []
    try:
        music(str(folder.parent / "tracks.json"), str(folder))
    except Exception as exc:  # noqa: BLE001 - a music site that is down must not stop the video
        log.warning("Music library not available, using our own music: %s", str(exc)[:200])
        return []
    have = {t: float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                     str(folder / f"{t}.mp3")], capture_output=True, text=True, check=True).stdout) for t in TRACKS}
    starts = [(r["start"], r["line"]["section"]) for r in rows if r["line"]["section"]]
    cues, k = [], 0
    for n, (start, name) in enumerate(starts):
        need = (starts[n + 1][0] + 2 if n + 1 < len(starts) else total) - start + 1
        fits = [t for t in TRACKS[k % 5:] + TRACKS[:k % 5] if have[t] > need]
        if not fits:
            return []
        cues.append({"title": fits[0], "section": name, "at": 0})
        k = TRACKS.index(fits[0]) + 1
    recap["music"] = cues
    return list(dict.fromkeys(c["title"] for c in cues))


def voice_lines(source: Path, recap: dict, folder: Path) -> None:
    """Speaks the lines that are new or changed since the last run."""
    from . import recap_voice

    folder.mkdir(parents=True, exist_ok=True)
    for i, line in enumerate(recap["lines"]):
        note = folder / f"line_{i:03d}.txt"
        said = json.dumps([line["text"], recap["voices"][line["who"]]])
        if not note.exists() or note.read_text(encoding="utf-8") != said:
            (folder / f"line_{i:03d}.json").unlink(missing_ok=True)
            note.write_text(said, encoding="utf-8")
    if any(not (folder / f"line_{i:03d}.json").exists() for i in range(len(recap["lines"]))):
        asyncio.run(recap_voice.main(source, folder))


def film(work: Path) -> None:
    from . import recap_tools, recap_video
    from .story_video import depth

    state = load(work)
    story, art, pictures, give = state["story"], state["art"], work / "pictures", work / "give"
    shutil.rmtree(give, ignore_errors=True)
    give.mkdir(parents=True)
    recap = state.get("recap") or story_text.build(story, state.get("points"))
    source = work / "recap.json"
    source.write_text(json.dumps(recap, indent=1), encoding="utf-8")
    voice_lines(source, recap, work / "voice")
    rows = recap_video.plan(recap, work / "voice")
    total = rows[-1]["start"] + rows[-1]["pictures"] / recap_video.PICTURES
    if not state["preview"] and not SHORTEST <= total <= LONGEST:
        raise Stop(f"NO VIDEO: it would be {story_text.stamp(total)} long. It must be 8 to 10 minutes. Make the script "
                   f"{'longer' if total < SHORTEST else 'shorter'}.")
    credits = pick_music(recap, rows, total, work / "music")
    source.write_text(json.dumps(recap, indent=1), encoding="utf-8")
    depth(str(pictures))
    out = work / "out"
    shutil.rmtree(out, ignore_errors=True)
    recap_video.make(source, pictures, work / "voice", out, work / "music")
    notes = list(state["notes"]) + list(state.get("picture_notes", []))
    try:
        # 20 to 700: the length was checked above, this looks at sound, picture and whether every word is heard in time.
        if not recap_tools.check(str(source), str(work / "voice"), str(out), 20, 700):
            notes.append("The sound check was not happy. Listen to the whole video once.")
    except Exception as exc:  # noqa: BLE001 - the listening model is a download that can fail
        log.warning("Sound check not done: %r", exc)
        notes.append("The sound check could not run. Listen to the whole video once.")
    name = re.sub(r"[^a-z0-9]+", "-", story["title"].split("|")[0].lower()).strip("-")[:50].strip("-") or "story"
    recap_tools.pack(str(out / "video.mp4"), str(give), name)
    for k in (1, 2):
        if (work / f"thumb_{k}.jpg").exists():
            shutil.copy(work / f"thumb_{k}.jpg", give / f"thumbnail-{k}-no-words.jpg")
            if story.get("thumb_words"):
                story_pictures.with_words(Image.open(work / f"thumb_{k}.jpg"), story["thumb_words"],
                                          state.get("thumb_points", {}).get(f"thumb_{k}")).save(give / f"thumbnail-{k}.jpg", quality=92)
    story_pictures.overview(art, pictures, give / "all-pictures.jpg")
    timeline = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
    (give / "UPLOAD-DETAILS.txt").write_text(story_text.details(story, timeline, credits, notes), encoding="utf-8")
    (give / "TAGS.txt").write_text(story_text.tag_line(story["tags"]), encoding="utf-8")
    shutil.rmtree(out)
    message(work, f"READY{' (quick test, only the beginning)' if state['preview'] else ''}: {story['title']}\n\nLength "
            f"{story_text.stamp(total)}, {len(art)} pictures. Watch it once before you upload it.\n\n"
            + ("Look at these first:\n" + "\n".join(f"- {n}" for n in notes) if notes else "The checks found nothing to fix.")
            + "\n\nA wrong picture? Find its number in all-pictures.jpg, then press Run workflow again with this video's number and the "
              "picture numbers.")


def main(stage: str, work: Path) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        {"words": read_words, "draw": draw, "film": film}[stage](work)
        return 0
    except (Stop, story_text.BadScript, story_write.NotGoodEnough) as exc:
        text = str(exc)
        message(work, text if text[:2].isupper() else "NO VIDEO: " + text)
    except AIError as exc:
        message(work, "NO VIDEO: the free AI services did not answer. This is not about your script. Their free limits come back within "
                f"24 hours; try again tomorrow.\n\nDetails: {str(exc)[:600]}")
    except Exception as exc:  # noqa: BLE001 - Sj sees one clear line; the log keeps the whole error
        log.exception("failed")
        message(work, f"NO VIDEO: something broke ({type(exc).__name__}: {str(exc)[:300]}). Run it once more; if it breaks again, copy "
                "this message into a chat and ask for help.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], Path(sys.argv[2])))
