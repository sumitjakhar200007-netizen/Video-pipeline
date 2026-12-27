"""Upload finished videos to our YouTube channels with the official Data API.

Run: python -m pipeline.youtube_upload FOLDER
Every upload.json under FOLDER is one package: publish.py (long video + Short) and verdict_reel.py (reel) write it
only for videos that passed every check, next to the video files. Its "source" (myth, whatif, whatif_en, verdict-hi,
verdict-en) decides the channel: channels.json lists which sources each channel takes, and which videos of them.
A source no channel takes is not uploaded.

Secrets (see YOUTUBE_SETUP.md): the first channel in channels.json signs in with YT_REFRESH_TOKEN_1, the second with
YT_REFRESH_TOKEN_2. Both use YT_CLIENT_ID and YT_CLIENT_SECRET.

Videos go up as "privacy" in channels.json says: private, so nothing is visible until Sj makes it public.
Safe to run twice: a video whose title is already on the channel is skipped.
This repo is public, so its logs are too: tokens are never printed.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import requests

TOKEN_URL = "https://oauth2.googleapis.com/token"
DATA_URL = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3"
UPLOAD_SCOPES = {"https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube",
                 "https://www.googleapis.com/auth/youtube.force-ssl"}
READ_SCOPES = {"https://www.googleapis.com/auth/youtube.readonly", "https://www.googleapis.com/auth/youtube",
               "https://www.googleapis.com/auth/youtube.force-ssl"}
CHANNELS_FILE = Path(__file__).resolve().parent.parent / "channels.json"
EDUCATION = "27"
CHUNK = 16 * 1024 * 1024  # must be a multiple of 256 KB
MAX_RETRIES = 6           # in a row, without any progress
TIMEOUT = 300
PRIVACY = ("private", "unlisted", "public")


class UploadError(Exception):
    pass


class NotSetUp(UploadError):
    """A secret is missing: fine after an automatic run (Sj has not connected that channel), an error by hand."""


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"HTTP {status}: {message}")


def _error_text(resp: requests.Response) -> str:
    try:
        err = resp.json().get("error")
    except ValueError:
        return resp.text[:300]
    return str(err.get("message") or err.get("status") or err if isinstance(err, dict) else err)[:300]


def get_token(client_id: str, client_secret: str, refresh_token: str) -> tuple[str, set[str]]:
    """Trade the refresh token for (access token, granted permissions). Error texts never hold a secret."""
    r = requests.post(TOKEN_URL, timeout=60, data={"client_id": client_id, "client_secret": client_secret,
                                                   "refresh_token": refresh_token, "grant_type": "refresh_token"})
    if r.status_code != 200:
        try:
            code = r.json().get("error", "")
        except ValueError:
            code = ""
        if code == "invalid_grant":
            raise UploadError("This channel's refresh token is expired or revoked. Redo step 2 of YOUTUBE_SETUP.md.")
        if code in ("invalid_client", "unauthorized_client"):
            raise UploadError("YT_CLIENT_ID or YT_CLIENT_SECRET is wrong, or the token was made with other credentials "
                              "(the Playground forgets yours on a page reload). Redo step 2 of YOUTUBE_SETUP.md.")
        raise UploadError(f"Could not sign in to Google: HTTP {r.status_code} {code}")
    token = r.json()["access_token"]
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::add-mask::{token}")
    return token, set((r.json().get("scope") or "").split())


class Client:
    def __init__(self, token: str):
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token}"

    def get(self, url: str, params: dict | None = None) -> dict:
        r = self.s.get(url, params=params, timeout=60)
        if r.status_code != 200:
            raise ApiError(r.status_code, _error_text(r))
        return r.json()


def load_channels(path: Path) -> tuple[str, list[dict]]:
    """(privacy, channels) from channels.json, refusing anything that could send a video to the wrong place."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["privacy"] not in PRIVACY:
        raise UploadError(f"channels.json: privacy must be one of {', '.join(PRIVACY)}")
    taken: set[str] = set()
    for n, ch in enumerate(data["channels"], 1):
        ch["number"] = n
        if ch["sources"] and not re.fullmatch(r"UC[\w-]{22}", ch["id"]):
            raise UploadError(f"channels.json: channel {n} takes videos but has no channel id (UC...)")
        if taken & set(ch["sources"]) or len(set(ch["sources"])) < len(ch["sources"]):
            raise UploadError("channels.json: a source is listed twice; each kind of video goes to one channel")
        if set(ch["videos"]) - {"long", "short"}:
            raise UploadError(f"channels.json: channel {n}: videos can only be long and short")
        taken |= set(ch["sources"])
    return data["privacy"], data["channels"]


def load_package(folder: Path, kinds: list[str]) -> list[dict]:
    """The package's videos of the wanted kinds."""
    videos = json.loads((folder / "upload.json").read_text(encoding="utf-8"))["videos"]
    videos = [v for v in videos if v["kind"] in kinds]
    for v in videos:  # check everything before the first upload, so a bad package never goes up half
        file = folder / v["file"]
        if not file.is_file() or not file.stat().st_size:
            raise UploadError(f"{v['file']} is missing or empty")
        if not v["title"].strip() or len(v["title"]) > 100 or set("<>") & set(v["title"] + v["description"]):
            raise UploadError(f"{v['kind']}: YouTube would not accept this title or description")
        if len(v["description"].encode("utf-8")) > 5000:
            raise UploadError(f"{v['kind']}: description is over YouTube's 5,000 byte limit")
    return videos


def body_for(v: dict, privacy: str) -> dict:
    return {
        "snippet": {"title": v["title"], "description": v["description"], "tags": v.get("tags") or [],
                    "categoryId": EDUCATION, "defaultLanguage": v["language"], "defaultAudioLanguage": v["language"]},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": bool(v["synthetic"])},
    }


def _key(title: str) -> str:
    return " ".join(title.split()).casefold()


def channel_uploads(c: Client, channel: dict) -> dict[str, str]:
    """{title: video id} of everything on the channel, private videos included. Stops on the wrong channel."""
    items = c.get(f"{DATA_URL}/channels", {"part": "contentDetails", "mine": "true"}).get("items") or []
    found = items[0]["id"] if items else "none"
    if found != channel["id"]:
        raise UploadError(f"This Google sign-in is for channel {found}, not {channel['name']} ({channel['id']}). "
                          "Nothing was uploaded. Redo step 2 of YOUTUBE_SETUP.md and pick the right channel.")
    playlist = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    out, page = {}, None
    while True:
        params = {"part": "snippet", "playlistId": playlist, "maxResults": 50}
        if page:
            params["pageToken"] = page
        resp = c.get(f"{DATA_URL}/playlistItems", params)
        for i in resp.get("items") or []:
            out.setdefault(_key(i["snippet"]["title"]), i["snippet"]["resourceId"]["videoId"])
        page = resp.get("nextPageToken")
        if not page:
            return out


def _start(c: Client, body: dict, size: int, sleep) -> str:
    """Open a resumable upload and return its address. Safe to retry: no video exists until the file is sent."""
    for attempt in range(MAX_RETRIES + 1):
        try:
            r = c.s.post(f"{UPLOAD_URL}/videos", params={"uploadType": "resumable", "part": "snippet,status"},
                         json=body, timeout=TIMEOUT,
                         headers={"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"})
        except requests.RequestException as e:
            error = type(e).__name__
        else:
            if r.status_code == 200 and r.headers.get("Location"):
                return r.headers["Location"]
            if r.status_code < 500:
                raise ApiError(r.status_code, _error_text(r))
            error = f"HTTP {r.status_code}"
        if attempt < MAX_RETRIES:
            sleep(2 ** attempt)
    raise UploadError(f"YouTube did not start the upload after {MAX_RETRIES + 1} tries ({error})")


def _next_byte(r: requests.Response) -> int:
    """First byte YouTube still needs, from a 308 reply's 'Range: bytes=0-N' (no Range: it has nothing yet)."""
    rng = r.headers.get("Range")
    return int(rng.rsplit("-", 1)[1]) + 1 if rng else 0


def send_file(c: Client, path: Path, body: dict, sleep=time.sleep) -> str:
    """Upload one file and return its video id. After any network error it asks YouTube how much arrived and carries
    on in the same upload, so a lost reply never makes a second copy."""
    size = path.stat().st_size
    url = _start(c, body, size, sleep)
    pos, failures, ask = 0, 0, False
    with path.open("rb") as fh:
        while True:
            if ask or pos >= size:
                headers, data = {"Content-Range": f"bytes */{size}"}, b""
            else:
                fh.seek(pos)
                data = fh.read(CHUNK)
                headers = {"Content-Range": f"bytes {pos}-{pos + len(data) - 1}/{size}", "Content-Type": "video/mp4"}
            try:
                r = c.s.put(url, data=data, headers=headers, timeout=TIMEOUT, allow_redirects=False)
            except requests.RequestException as e:
                error = type(e).__name__
            else:
                if r.status_code in (200, 201):
                    return r.json()["id"]
                if r.status_code == 308:
                    asked, new = not data, _next_byte(r)
                    if new > pos:
                        failures = 0
                    progress, pos, ask = new > pos, new, False
                    if progress or (asked and pos < size):  # an answer to "how much arrived?": send from there
                        continue
                    error = "no progress"
                elif r.status_code < 500 and r.status_code != 429:
                    raise ApiError(r.status_code, _error_text(r))
                else:
                    error = f"HTTP {r.status_code}"
            failures += 1
            if failures > MAX_RETRIES:
                raise UploadError(f"Upload of {path.name} stopped at {pos * 100 // size}% ({error})")
            ask = True
            sleep(2 ** failures)


def set_thumbnail(c: Client, video_id: str, path: Path) -> str:
    """'' when set, otherwise what went wrong: a missing thumbnail must not undo a good upload."""
    try:
        r = c.s.post(f"{UPLOAD_URL}/thumbnails/set", params={"videoId": video_id}, data=path.read_bytes(),
                     headers={"Content-Type": "image/jpeg"}, timeout=TIMEOUT)
    except (requests.RequestException, OSError) as e:
        return f"thumbnail not set ({type(e).__name__}); add it by hand"
    if r.status_code == 200:
        return ""
    hint = "; custom thumbnails need a verified phone: https://www.youtube.com/verify" if r.status_code == 403 else ""
    return f"thumbnail not set (HTTP {r.status_code}: {_error_text(r)}{hint}); add it by hand"


def check_status(c: Client, video_id: str, privacy: str) -> str:
    """'' when YouTube shows the video as asked, otherwise a warning."""
    try:
        items = c.get(f"{DATA_URL}/videos", {"part": "status", "id": video_id}).get("items") or []
    except (ApiError, requests.RequestException) as e:
        return f"could not check it afterwards ({type(e).__name__})"
    if not items:
        return "YouTube does not list it yet; check it in Studio"
    st = items[0]["status"]
    if st.get("uploadStatus") in ("rejected", "failed", "deleted"):
        return f"YouTube {st['uploadStatus']} it: {st.get('rejectionReason') or st.get('failureReason') or 'no reason'}"
    if st.get("privacyStatus") != privacy:
        return f"asked for {privacy}, but YouTube set it to {st.get('privacyStatus')}"
    return ""


def review_text(done: list[dict], privacy: str) -> str:
    lines = []
    for d in done:
        name = "Long video" if d["kind"] == "long" else "Short"
        lines += [f"### {d['channel']}, {name}: {d['title']}", f"- Watch: https://youtu.be/{d['id']}",
                  f"- Open in Studio: https://studio.youtube.com/video/{d['id']}/edit"]
        lines += [f"- Warning: {w}" for w in d["warnings"]] + [""]
    if privacy == "private":
        lines += ["**Only you can see these.** Watch them signed in as the channel. Good? Open each one in Studio, set "
                  "Visibility to **Public** and save, long video first. Not good? Leave it private or delete it.", ""]
    if len({d["kind"] for d in done}) == 2:
        lines += ["YouTube only lets you do this by hand: in the Short's settings, set **Related video** to the long "
                  "video."]
    return "\n".join(lines).rstrip() + "\n"


def upload_package(c: Client, folder: Path, privacy: str, channel: dict, sleep=time.sleep) -> tuple[list[dict], str]:
    """Upload what is not on the channel yet. Returns (uploaded videos, error or '')."""
    videos = load_package(folder, channel["videos"])
    existing = channel_uploads(c, channel)
    done: list[dict] = []
    for v in videos:
        if _key(v["title"]) in existing:
            print(f"::notice::Skipped the {v['kind']}: this title is already on the channel "
                  f"(https://youtu.be/{existing[_key(v['title'])]})")
            continue
        try:
            video_id = send_file(c, folder / v["file"], body_for(v, privacy), sleep)
        except (UploadError, ApiError, requests.RequestException) as e:
            # Stop here: a Short that points to a long video nobody uploaded is no use.
            return done, f"The {v['kind']} was not uploaded: {e}"
        warnings = []
        if v.get("thumbnail"):
            warnings.append(set_thumbnail(c, video_id, folder / v["thumbnail"]))
        warnings.append(check_status(c, video_id, privacy))
        done.append({"channel": channel["name"], "kind": v["kind"], "title": v["title"], "id": video_id, "warnings": [w for w in warnings if w]})
        print(f"Uploaded the {v['kind']} as {privacy}: https://youtu.be/{video_id}")
    return done, ""


def sign_in(channel: dict) -> Client:
    n = channel["number"]
    names = ["YT_CLIENT_ID", "YT_CLIENT_SECRET", f"YT_REFRESH_TOKEN_{n}"]
    values = [os.environ.get(k, "").strip() for k in names]
    if not all(values):
        missing = ", ".join(k for k, v in zip(names, values) if not v)
        raise NotSetUp(f"{channel['name']} is not connected yet: add {missing} (YOUTUBE_SETUP.md)")
    token, scopes = get_token(*values)
    if not (scopes & UPLOAD_SCOPES and scopes & READ_SCOPES):
        raise UploadError(f"The sign-in for {channel['name']} may not upload and read the channel. Redo step 2 of "
                          "YOUTUBE_SETUP.md with both permissions.")
    return Client(token)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("Usage: python -m pipeline.youtube_upload FOLDER")
        return 2
    folder = Path(argv[0])
    by_hand = os.environ.get("EVENT", "") != "workflow_run"
    try:
        privacy, channels = load_channels(CHANNELS_FILE)
    except (UploadError, KeyError, ValueError) as e:
        print(f"::error::channels.json is not usable: {e}")
        return 1
    if by_hand:
        privacy = "private"
    packages = sorted(p.parent for p in folder.rglob("upload.json"))
    if not packages:
        print(f"::{'error' if by_hand else 'notice'}::No finished video here: a test run, a rejected video, a run from "
              "before automatic upload existed, or files already deleted. Nothing was uploaded.")
        return 1 if by_hand else 0
    done, failed, clients = [], False, {}
    for package in packages:
        source = ""
        try:
            source = json.loads((package / "upload.json").read_text(encoding="utf-8"))["source"]
            channel = next((ch for ch in channels if source in ch["sources"]), None)
            if channel is None:
                raise NotSetUp(f"no channel in channels.json takes {source} videos")
            if channel["number"] not in clients:
                clients[channel["number"]] = sign_in(channel)
            new, error = upload_package(clients[channel["number"]], package, privacy, channel)
            done += new
            if error:
                raise UploadError(error)
        except NotSetUp as e:
            print(f"::{'error' if by_hand else 'notice'}::Not uploaded: {e}")
            failed = failed or by_hand
        except (UploadError, ApiError, requests.RequestException, KeyError, ValueError) as e:
            print(f"::error::{source or package.name}: {e if isinstance(e, (UploadError, ApiError)) else type(e).__name__}")
            failed = True  # the other packages still go up
    if done:
        text = review_text(done, privacy)
        (folder / "review.md").write_text(text, encoding="utf-8")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(text)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
