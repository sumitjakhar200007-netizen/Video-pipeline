# Verdict files ("Reel Ka Sach")

One JSON file per reel. `python -m pytest -q tests/test_verdict_reel.py` checks them all.

| Key | What it holds |
|---|---|
| `id` | Same as the file name without `.json`; lower case and hyphens |
| `lang` | `hi` (Hinglish) or `en` (English; name the file `<id>-en.json` and write `say` in English) |
| `verdict` | `SACH`, `AADHA SACH` or `JHOOTH` |
| `checked_on`, `source` | When and from which of our tests the numbers come |
| `numbers` | Every number the reel may say or show. Any other number anywhere in the file is refused |
| `title`, `caption`, `hashtags` | Upload text. No creator names, no `@`, no links |
| `chart` | `title`, `unit`, `note`, and 2 to 4 `bars` (`label`, `value`, optional `highlight`) |
| `beats` | 4 to 7 beats, in order |

Each beat has `kind` (`hook` first, then `claim`, one or more `check`, one `verdict` in the last two beats,
`takeaway`), `say` (what the voice reads: Hindi words in Devanagari, English words in Latin letters), `subtitle`
(the same words in Roman letters for the captions) and `card` (a few words for the card). Add `"show": "chart"` to a
check beat to show the chart instead of a card.

How the lines should sound (Sj, 23 Dec 2026: no bland scripts): the hook is under 12 words and leaves a question open,
never the verdict. Most sentences are 4 to 10 words, none over 14. Put the number first, then a short reaction
("71 trades. Jeete sirf 35.2 percent."). Tease the claim, never the viewer or the creator.

Rules the checker enforces: education only, no buy or sell calls, no tips, no "link in bio", no "comment karo",
no Telegram or WhatsApp groups, no "guaranteed" or "pakka profit". Keep the creator of the original reel unnamed.

Music and animation need nothing in the verdict file: every reel gets the same original background track
(`pipeline/music.py`, no licence needed) and the same moves. A chart's numbers appear only once its bar has finished
growing, so the number lock above still covers everything on screen.

Don't write the closing beat: every reel gets the same short "send us a money reel you doubt" beat at the end, in
its own language (`LANGS` in `pipeline/verdict_reel.py`). It adds about 3 seconds, so keep a file's own beats to
about 46 seconds.
