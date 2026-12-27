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

## What the channel's own numbers say (July 2025 to December 2026)

- Viewers of the longer recaps leave after 1:20 to 3:30 on average, and the best one kept 27%. So the first three minutes
  matter most: put the film's strangest event before 1:30, skip backstory, and cut anything that does not move the
  story. End each chapter on an open question, and never answer the title's question early.
- The best video had a title that says the premise in plain words: "Scientists Revive a 40,000-Year-Old Neanderthal".
  Do the same: who, what impossible thing, then the film's name and "Movie Recap" at the end. No riddles, no hashtags.
- The hook shows that same premise, so the viewer gets what the title promised within 10 seconds.
- No Shorts: 31 of them brought 1 subscriber and under 10 hours.
- The best video needed eight months to take off. Do not change the format because of one slow week.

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
