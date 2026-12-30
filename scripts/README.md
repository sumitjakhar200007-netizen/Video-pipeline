# Written scripts

One JSON file per video, written and fact-checked by hand before it is committed. The daily run (6:00 PM IST) makes the
first file, by name, of that day's series that is not in the history yet. No file waiting means no video that day.
A run started from it uses no AI for the text: only voice, pictures and editing. Typing a file's `id` as the topic in
Run workflow makes that one again.

Check every file before a merge: `python -m pytest -q tests/test_written.py`

| Key | What it holds |
|---|---|
| `id` | Lower case and hyphens. The file is `<number>-<id>.json`; the number sets the order |
| `format` | `myth` (odd dates) or `whatif` (even dates) |
| `checked_on`, `sources`, `claims` | When the facts were checked, the pages opened (title and https link), and every fact used, each with its source |
| `topic` | Same text as in `topics.txt` when it comes from there, so the topic is not made twice |
| `title`, `thumbnail_text`, `title_versions` | Never give the verdict away. Up to 3 versions, the one to upload first at the top |
| `description`, `tags`, `chapters`, `short_title` | Upload text. The verdict, chapters, sources and comment question are added by the pipeline |
| `scenes` | `subtitle` (Roman letters), `narration_tts` (the same words, Hindi in Devanagari and English in Latin letters), `on_screen_text` (up to 4 words, or empty), `image_prompt` (English, up to 60 words; say what an unusual object looks like. Scene 1 is also the thumbnail and the Short's first picture: subject on the right, readable when small) and `section` (chapter number from 0) |
| `picture_seed` | any number; the same number and prompts draw the same pictures again, so one bad picture can be fixed alone (optional) |
| `thumbnail_scenes` | which scenes' pictures the three thumbnails use, e.g. `[2, 4, 2]` (optional); keep the left half of those pictures plain, the words go there |
| `short_hook`, `short_hook_tts`, `short` | The Short: its first line, then 3 to 5 beats, each naming the `scene` whose picture it shows |

Rules (Sj, 23 Dec 2026: no bland scripts): most sentences are 4 to 10 words, none over 14. Fact first, then the
reaction. Tease the claim, never the viewer. Every fact comes from a page that was opened, and a result that does not fit
the verdict is said too. No invented stories told as real. The verdict comes in the last 4 scenes, once.
