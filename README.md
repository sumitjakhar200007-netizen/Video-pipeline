# Myth-busting video pipeline (free)

Makes a long Hinglish YouTube video with AI stick figure visuals every day, using only free services. You review it and upload it yourself.

**Each run:** pick a topic → write the script in parts (free AI: OpenRouter free models, then Cloudflare Workers AI) → pick the best Short hook and title + thumbnail pair from the plan's options → fact-check it against free web search results (Tavily with a free key, else keyless search engines; plus Wikipedia, news and PubMed) and rewrite until it passes, or stop → stick figure images (free AI image API) → Hinglish voiceover (Microsoft Edge voices, free) → edit with slow zoom and pan plus subtitles (ffmpeg) → thumbnail → a 40-second Short with its own script → a ready-to-post package (video, thumbnail, and title, description and tags with sources).

It runs on **GitHub Actions** every day at 6:00 PM IST. Nothing has to run on your phone or computer.

Setup steps are in [SETUP.md](SETUP.md).

## Hook and title check (free, no extra AI request)
The plan now comes with 5 candidate first lines for the Short (each built on a different hook formula), 3 titles and
3 thumbnail texts, all in the same AI reply. `pipeline/packaging.py` scores them with fixed rules and keeps the best
before the fact check, so the fact check still reads whatever is picked:
- **Hook:** names the topic, specific (a number from the research notes), leaves a question open, 6 to 12 words. A
  hook with a greeting, a teaser, a number the notes don't have, or a different verdict is never picked.
- **Title + thumbnail, checked as a pair:** the subject within the first 40 characters (what a phone feed shows),
  under 60 to 70 characters, no word said twice, no vague hype words, no host name, no answer before the click, and
  thumbnail words the title doesn't already use (at most 4 words, so the Short's opening overlay shows them).
  In the two What If series, a title without the series opening ("Kya Hota Agar" / "What If You...?") counts as two
  problems, and a long two-question series title also gets its first question as an option. Stray quote marks at
  the ends of titles and thumbnails are dropped.
If the AI skips the options or anything goes wrong, the plan's own first choice is used, exactly as before. Each run's
`script_draft.json` has a `packaging` entry with the scores, taken before the fact check (a fact-check rewrite can
still change the words later). A score only ranks lines written for the same video; it does not predict views.
Adapted from youtube-agent-skill by Jake Schincariol (MIT).

## The Short's own script
The Short used to be the hook line plus scenes cut from the long video. Those scenes were written for the middle of a
6 minute story, so the Short lost most viewers by second 10. Now `pipeline/short_script.py` writes the Short its own
beats after the video is finished and fact-checked: the picked hook line word for word, then the most specific number
from the video, the exact question the video answers, a second open question, and the verdict once at the end. Each beat
reuses the picture of a different video scene.
- **No new facts:** the writer only sees the checked video. Free rules reject a beat with a number the video never
  says, the verdict before the last two beats or a different verdict, a teaser line, Devanagari in subtitles, or the
  wrong length; then one AI read-through checks that no beat says more than the video.
- **Never costs a video:** if anything fails (the writer, the read-through, the voice, or a Short over 50 seconds),
  the Short is cut from the long video exactly as before. `run.json` says which one was made (`short_script`: `own`
  or `cut from the video`), and the download has `short_script.json` with the beats.
Adapted from a hook script builder prompt by Razvan Paraschiv (cut from 60 to 40 seconds).

## Quality gates (the run is marked failed and the download is named REJECTED if any of these fail)
- The web search finds too little evidence, or the script still has problems after 4 rewrites and one last rewrite
  with a check of the whole script.
- None of the fact-check sources can be confirmed.
- More than 15% of scenes have no AI image.
- The video is under 60% of the target length.

## Settings (optional repository variables)
| Variable | Default | What it does |
|---|---|---|
| `CHANNEL_NAME` | Myth Ya Sach | Name the script uses |
| `TARGET_MINUTES` | 9 | Video length |
| `TTS_VOICE` | hi-IN-MadhurNeural | Voice (`hi-IN-SwaraNeural` is female) |
| `LLM_PROVIDERS` | gemini,groq,cerebras,cloudflare,openrouter | Order of AI services to try (only those with a key are used; gemini, groq and cerebras are optional). A model that takes over `LLM_SLOW_SECONDS` (180) to answer is tried after the others for the rest of the run, and one that needs over `LLM_REQUEST_SECONDS` (300) is dropped for the run |
| `CF_TEXT_NEURON_BUDGET` | 6500 | Cloudflare neurons a run may spend on text (rest of the free 10,000 is kept for images) |
| `WHATIF_CHANNEL_NAME` | Kya Hota Agar | Channel name used in the "what if" series scripts |
| `IMAGE_PROVIDERS` | cloudflare,pollinations | Order of image services to try (Cloudflare is skipped when its secrets are not set; free Pollinations without a key is limited to 1 image per 45 s) |
| `THUMB_VERDICT` | off | `on` puts the verdict badge (MYTH / SACH / SHAYAD...) back on Hindi thumbnails. Off because the badge answers the title's question before anyone clicks |
| `SHORT_MAX_SECONDS` | 40 | Longest Short. Was 58; viewers left the 56-second air purifier Short after 9 seconds on average |

Background music: put royalty-free `.mp3` files (for example from the YouTube Audio Library) in `assets/music/`. With no files there, the video has no music.

## Test without any keys
```
OFFLINE_TEST=true python -m pipeline.main
```
Renders a short sample with drawn stick figures and silent audio into `output/`.

## True-story videos for AI.recapclips ("Make true story")

Actions > Make true story > Run workflow makes one finished 8 to 10 minute video from a pasted script, a topic or a ready story in
`recaps/`: fact check, pictures, voice, music, captions, thumbnails and upload details, with free services only. The files land in
a draft release that only the owner can see. Steps for the phone and the prompt for a free chat: [STORY_GUIDE.md](STORY_GUIDE.md).

Code: `story_make.py` (the three stages), `story_text.py` (script format, upload details), `story_check.py` (what refuses a script),
`story_write.py` (topic to script), `story_pictures.py` (drawing and looking). Tests: `python tests/test_story.py`.

## Second series: "Kya Hota Agar" (alternate history)
Runs on even dates at 6:00 PM IST; the myth-busting video runs on odd dates, so each gets the full free quota. Topics come from `topics_whatif.txt`
(then AI suggestions); its history is kept separately in `data/history_whatif.json`. Real history is fact-checked;
the imagined timeline must be framed as imagination. To run it by hand: Actions → Make video → Run workflow →
format `whatif`. To stop the series, delete the `30 12 2-30/2 * *` schedule line in `.github/workflows/make-video.yml`.
(A 31-day month gives two myth videos in a row: the 31st and the 1st.)

## Third series: English "What If You..." (format `whatif_en`)
An English channel format in the style of "What If You..." videos: the viewer is the main character of a strange
scenario (the body pushed to an extreme, a superpower with side effects, being dropped into history...) and the video
follows what really would happen, step by step through time, ending with a reality check (POSSIBLE / UNLIKELY /
IMPOSSIBLE). Same pipeline as the Hindi videos (research, fact check, polish, lint), with English prompts, an English
voice (`en-US-AndrewNeural` at +8%, backup `en-US-GuyNeural`) and a faster edit: every scene of 4 seconds or more is
shown as two shots (wide, then a close-up of part of the picture), so the picture changes about every 4 seconds.
No verdict badge on the thumbnail. Topics come from `topics_whatif_en.txt`, then AI suggestions; history is in
`data/history_whatif_en.json`.

Workflow: `.github/workflows/make-video-english.yml` (Actions → Make English What If video → Run workflow).
Its daily schedule (7:00 AM IST) is **off** until the repository variable `EN_WHATIF_SCHEDULE` is `daily`.
A video needs about 30 AI requests; OpenRouter's free limit is 50 a day (1,000 a day once at least $10 of credit is
bought), and the Hindi videos use about 45, so only turn the schedule on once the quota has room for both.
Each run also takes about as long as a Hindi run (the 12 Dec Hindi What If run took 78 minutes). This repository is private, so check the Actions minutes left on the plan (Settings → Billing) before turning on a daily run.

| Variable | Default | What it does |
|---|---|---|
| `EN_WHATIF_SCHEDULE` | off | `daily` turns on the daily run |
| `EN_TARGET_MINUTES` | 8 | Planned length (shorter if the research finds few facts) |
| `EN_YT_CHANNEL`, `EN_YT_HANDLE` | the Hindi channel's | Channel named in the description, if the English videos get their own channel |
| `EN_CHANNEL_NAME` | What If | Channel name used in the scripts |
| `EN_TTS_VOICE`, `EN_TTS_RATE` | en-US-AndrewNeural, +8% | English voice and speed |
| `EN_SHOTS_PER_SCENE` | 2 | 1 turns the two-shot edit off |

Offline test: `OFFLINE_TEST=true VIDEO_FORMAT=whatif_en python -m pipeline.main`.

## Fourth series: "Reel Ka Sach" verdict reels (faceless, 25 to 50 seconds)
Short 9:16 reels that give our verdict (SACH / AADHA SACH / JHOOTH) on a viral money-making reel, using our own
backtest numbers. Hinglish voice (free Edge voice `hi-IN-MadhurNeural`), a code-drawn host with a yellow cap, cards,
one chart, burned-in captions and an `.srt` file. No AI writer and no image service, so no keys and no quota.

English versions use `"lang": "en"` (files ending `-en.json`): Indian English voice `en-IN-PrabhatNeural`, the series
name "REEL REALITY CHECK", and TRUE / HALF TRUE / FALSE on the stamp. Every reel, in either language, ends with a
short "send us a money reel you doubt" beat that also shows the education line; it promises nothing, since we pick
which reels to test.

Each reel comes from one checked file in `verdicts/` (format in `verdicts/README.md`). The checker refuses a file if a
number appears that is not in its `numbers` list, if it has buy/sell/tip/"link in bio"/"comment karo" wording, if it
tags anyone with `@`, or if the verdict shows up before the verdict beat. The last two cards show
"Education only. Not investment advice." and the upload details say the voice is AI.

- Test by hand: `OFFLINE_TEST=true python -m pipeline.verdict_reel verdicts/gold-first-red-candle.json` (silent audio).
- Real voice: Actions → Make verdict reel → Run workflow (empty = all files). It also runs by itself on a pull request
  that changes `verdicts/` or the reel code. Download **verdict-reels** from the run's Artifacts: each folder has
  `reel.mp4`, `cover.jpg`, `captions.srt` and `upload_details.txt`.
- Nothing is posted anywhere. Posting is by hand; turn on the platform's AI label when posting.
- Animation: each card pops in and its lines appear one by one, chart bars grow before their numbers show (so no
  in-between number is ever on screen), the verdict stamp slams down with a short shake, the host hops at each new
  beat and bobs while talking (mouth follows the voice), the grid drifts, and a thin progress bar runs along the top.
  Captions pop in. Sound effects: a soft whoosh on each change and a pop as cards, bars and the stamp land.
- Music: our own track, made by code in `pipeline/music.py` (A minor, 100 BPM, pad, bass, pluck and light drums; no
  samples, no downloads). Because we made it, it needs no licence and can't get a copyright claim on YouTube,
  Instagram or Facebook. It plays at `MUSIC_LEVEL` (0.12), roughly 17 to 19 dB under the voice; each run's `run.json`
  and the Actions summary show the mix level. Hear it alone with `python -m pipeline.music music.wav 45`.
