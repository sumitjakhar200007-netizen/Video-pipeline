# Background music

This folder is for the long videos. The "Reel Ka Sach" verdict reels don't use it: they play our own track made by
`pipeline/music.py`, which needs no licence (YouTube Audio Library tracks are only cleared for YouTube, not for
Instagram or Facebook).

Put 5 to 10 calm instrumental tracks here (mp3, m4a, wav or ogg). Each long video picks one at random and plays it
quietly under the voice (about 23 dB lower, set by `MUSIC_VOLUME`). With no tracks here the video has no music.

Use only YouTube's own Audio Library, so the music is free and gives no copyright claims:

1. Open https://studio.youtube.com and pick the channel.
2. Click **Audio library** in the left menu (on newer layouts: **Create > Audio library**).
3. On the **Music** tab, filter **Attribution: No attribution required**, and a calm mood (Calm, Dramatic, Inspirational).
4. Pick tracks with no vocals. Click the download arrow on each.
5. Add the files to this folder on GitHub: open https://github.com/sumitjakhar200007-netizen/Video-pipeline/tree/main/assets/music,
   click **Add file > Upload files**, drop them in, and click **Commit changes**.

Keep the total under about 50 MB, since every run downloads the repo.
