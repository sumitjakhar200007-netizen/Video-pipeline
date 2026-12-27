# Setup (all doable from a phone browser)

Secrets go in your repo: **Settings → Secrets and variables → Actions → New repository secret**. Never paste keys in chat.

## 1. AI (writes and fact-checks the script), free only
The pipeline uses only free services, in this order:
1. **Cloudflare Workers AI** (`gpt-oss-120b`): uses the same `CF_ACCOUNT_ID` + `CF_API_TOKEN` secrets as the images (section below), no extra key. Text is capped at 6,500 of the 10,000 free daily neurons so the images still get made.
2. **OpenRouter** free models: secret `OPENROUTER_API_KEY` (https://openrouter.ai → Keys → Create Key). About 50 free requests a day, enough for about 2 runs. These are slow, so they come last.

Both reset at 00:00 UTC (5:30 AM IST). If both are used up, the run stops with a clear message saying so; just run it again after the reset.

Nothing else is needed. (Optional: a free Cerebras key in `CEREBRAS_API_KEY` adds more free capacity; the pipeline skips it when it is not set.)

Optional, recommended: the free OpenRouter models can be very slow (on 17 Dec one run hit the 150-minute limit). A free key from Groq (https://console.groq.com/keys) in the `GROQ_API_KEY` secret, or from Google AI Studio (https://aistudio.google.com/apikey) in `GEMINI_API_KEY`, makes these fast services the first choice. Each is skipped when its secret is not set. Their free daily limits are small, so Cloudflare and OpenRouter still take over when they run out.

Optional, recommended: a free Tavily key (https://app.tavily.com, 1,000 searches a month, no card) in the `TAVILY_API_KEY` secret. Without it the web search depends on search engines that often refuse GitHub's machines, and a run with too few facts is rejected. If the key is missing or its free searches run out, the keyless search takes over.

## 2. First test
1. In the repo, open **Actions → Make video → Run workflow**.
2. Tick **dry_run** for a test (the topic will not be marked as done), then run.
3. After about 25 to 40 minutes, open the run and download `video-…` at the bottom of the page.

## 3. Daily routine (uploading by hand)
Automatic upload is in [YOUTUBE_SETUP.md](YOUTUBE_SETUP.md). The steps below are the manual way.

A new video is made every day at 6:00 PM IST. Each day:
1. Open **Actions**, tap the latest **Make video** run, and download `video-…` (a zip file). Files are deleted after 14 days.
2. The zip has `video.mp4`, `thumbnail.jpg` and `upload_details.txt` (title, description with sources, tags and settings).
3. **Watch the video before posting it.** The AI fact check catches a lot but isn't perfect. It opens the source pages and compares every number in the script with them, but names (apps, people, companies) are only checked against search results.
4. In the YouTube app, upload `video.mp4` and paste the title, description and tags. Set the thumbnail (custom thumbnails need a phone-verified channel: https://www.youtube.com/verify).

If a run says **REJECTED-do-not-upload**, it failed a quality gate. Read the reason at the top of the run page and don't post that video.

## 4. If image generation fails (optional free backup)
Pollinations works without a key but sometimes has rate limits. As a backup:
- **Pollinations key:** sign up at https://enter.pollinations.ai and add the secret `POLLINATIONS_API_KEY`.
- **Cloudflare Workers AI (free daily allowance):** create a free Cloudflare account. Copy your **Account ID** from the dashboard. Then create an API token with the **Workers AI** permission. Add the secrets `CF_ACCOUNT_ID` and `CF_API_TOKEN`.

## 5. Settings
- Add topics to `topics.txt` (one per line), or leave it empty and the AI picks trending ones. You can edit it in the GitHub app.
- To change the time, edit the `cron` line in `.github/workflows/make-video.yml`. It's in UTC, so 12:30 UTC is 6:00 PM IST.
- A topic that fails the fact check twice is skipped automatically.
