# How an AI.recapclips recap is made

The approved example is `metropolis-1927.json` (version 3). Match it. One recap per run.

## The format

- A sci-fi film (or close to it) whose copyright has expired in the US **and** India. Next film: `films.json`.
- 8 to 10 minutes, English. Story starts **before 0:10**: two lines of hook tied to something true about today, then
  the story. Facts about today go at the end.
- Only real pictures from the film, 5 a second. Nothing generated. The picture always shows what is being said.
- Suspense, not a plain summary: short sentences, reveals held back, pauses after them. About 1,400 words.
- The film's own key dialogue, word for word, each character with their own voice.
- Soft, slightly creepy music, never energetic. The level is set in `recap_video.py`; leave it.
- The see-through AI.recapclips watermark moves at every shot change (automatic).
- Every fact outside the story (years, records, today's news) needs a source that you opened.

## Steps

1. `sheet` the film, one frame a minute, then closer looks. For a sound film, `listen` first and use its times.
2. Write a script that builds `recaps/<id>.json`. A line has `who`, `text`, `shots`, `overlay`, `pause`, `section`
   (chapter name or ""), and `label: true` on the line that names the film.
   `N` is the narrator and `D` the narrator's darker voice, for reveals. A shot is a start time, or
   `[start, seconds]` when a cut or a title card follows. Take `voices`, `tempo`, `music` and `watermark` from
   Metropolis; give new characters their own Edge voices, never the narrator's. `look` is in `films.json`.
3. `shots`, and look at every page: no title cards, no pictures that miss the words.
4. Commit and push on a `claude/` branch. The "Make recap voice" run records the lines; download its artifacts.
   `length` must say ok twice. Cut or tighten lines if it does not.
5. `music`, then `python -m pipeline.recap_video recaps/<id>.json film.mp4 voice/ out/ music/` (about 5 minutes).
6. `check` must pass. Then look at one frame every 2 seconds of the finished video, and fix what is wrong.
7. Thumbnail from real frames, 1280x720: one big face, two or three huge words, a small line about today.
8. Upload details as a text file: title, backup title, description, chapters, music credit (the licence requires it),
   sources, tags, settings.
9. `pack` makes three 1080p sizes, because the phone refuses the biggest files.
10. Mark the film as made in `films.json`.

`sheet`, `shots`, `listen`, `length`, `music`, `check` and `pack` are commands of `pipeline/recap_tools.py`.
