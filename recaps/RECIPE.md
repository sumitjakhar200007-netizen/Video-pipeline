# How an AI.recapclips recap is made

The approved example is `metropolis-1927.json` (version 3). Match it. One recap per run.

## The format

- A sci-fi film (or close to it) whose copyright has expired in the US **and** India. Next film: `films.json`.
- 8 to 10 minutes, English. Story starts **before 0:10**: two lines of hook, the film's premise tied to something
  true about today, then the story. Facts about today go at the end.
- Only real pictures from the film, 5 a second. Nothing generated in the video (only the thumbnail is artwork). The picture always shows what is being said.
- Suspense, not a plain summary: short sentences, reveals held back, pauses after them. About 1,400 words.
- The film's own key dialogue, word for word, each character with their own voice.
- Soft, slightly creepy music, never energetic. The level is set in `recap_video.py`; leave it.
- The see-through AI.recapclips watermark moves at every shot change (automatic).
- Every fact outside the story (years, records, today's news) needs a source that you opened.

## What the channel's own numbers say (July 2025 to December 2026)

- People leave in the first minute. Iceman kept only 37% at 0:30 and Open Water 2 kept 30%; A.R.O.G kept
  60%, the best opening so far. After that the line is flat or rises to the end. So the story holds, the opening loses them: show what the
  title promises at once, no setup and no introducing the cast, and bring the first big event into the first minute.
- Some viewers jump to the ending. Raise the ending's question in the first seconds and answer it only at the end.
- The best video had a title that says the premise in plain words: "Scientists Revive a 40,000-Year-Old Neanderthal".
  Do the same: who, what impossible thing, then the film's name and "Movie Recap" at the end. No riddles, no hashtags.
  "Ending Explained" at the end of the title is worth testing on some of them.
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
   A film with dark night scenes needs `"lift": 58` in `look`: it brightens only the dark shots.
3. `shots`, and look at every page: no title cards, no pictures that miss the words.
4. Commit and push on a `claude/` branch. The "Make recap voice" run records the lines; download its artifacts.
   `length` must say ok twice. Cut or tighten lines if it does not.
5. `music`, then `python -m pipeline.recap_video recaps/<id>.json film.mp4 voice/ out/ music/` (about 5 minutes).
6. `check` must pass. Then look at one frame every 2 seconds of the finished video, and fix what is wrong.
7. Thumbnail: original artwork that shows the essence of the story, **never a picture from the film**. Write
   `recaps/art/<id>.json` like `last-man-on-earth-1964-scenes.json` (3 to 5 ideas). What the big recap channels do
   (24 thumbnails looked at, 27 Dec 2026): one realistic, bright, wide scene that looks like a still from a modern big
   film and shows one impossible situation, often one small ordinary person facing something huge, and no words. The
   title tells the premise. Describe an original character, never the film's actor. Push it; the "Make recap art" run
   draws the pictures. Look at each one (hands, eyes, stray logos) and check it at 168x94. Words are the exception:
   `python -m pipeline.recap_art words` adds two or three.
8. Upload details as a text file: title, backup title, description, chapters, music credit (the licence requires it),
   sources, tags, settings.
9. `pack` makes the one file to deliver: 1080p, best quality, under 150 MB. Do not make other sizes.
10. Mark the film as made in `films.json`.

`sheet`, `shots`, `listen`, `length`, `music`, `check` and `pack` are commands of `pipeline/recap_tools.py`.
