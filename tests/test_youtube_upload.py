"""Offline tests for pipeline.youtube_upload: a fake YouTube that really stores the bytes it is sent."""
import json
import re

import pytest
import requests

from pipeline import config, publish
from pipeline import youtube_upload as U


KSM = {"name": "Kya Sach Me?", "id": "UCMa5H_fFiU4Xz9jUcydYoXA", "sources": ["myth", "whatif"],
       "videos": ["long", "short"], "number": 1}


class Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class FakeYouTube:
    """Acts as the requests session. `faults` maps the n-th PUT to 'drop' (nothing arrives), 'lost' (it arrives but
    the reply is lost), 'half' (half the chunk is stored) or a status code."""

    def __init__(self, faults=None, channel=KSM["id"], titles=(), privacy=None, thumb=200):
        self.faults, self.channel, self.titles = faults or {}, channel, list(titles)
        self.privacy, self.thumb = privacy, thumb
        self.headers, self.sessions, self.videos, self.puts, self.thumbs = {}, [], [], 0, []

    def get(self, url, params=None, timeout=None):
        if url.endswith("/channels"):
            return Resp(200, {"items": [{"id": self.channel,
                                         "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})
        if url.endswith("/playlistItems"):  # two pages
            page = int((params or {}).get("pageToken", 0))
            item = [{"snippet": {"title": t, "resourceId": {"videoId": f"old{page}"}}} for t in self.titles[page:page + 1]]
            return Resp(200, {"items": item, **({"nextPageToken": str(page + 1)} if page + 1 < len(self.titles) else {})})
        video = next(v for v in self.videos if v["id"] == params["id"])
        return Resp(200, {"items": [{"status": {"uploadStatus": "uploaded",
                                                "privacyStatus": self.privacy or video["body"]["status"]["privacyStatus"]}}]})

    def post(self, url, params=None, json=None, data=None, headers=None, timeout=None):
        if url.endswith("/thumbnails/set"):
            self.thumbs.append((params["videoId"], data))
            return Resp(self.thumb, {"error": {"message": "forbidden"}} if self.thumb != 200 else {})
        self.sessions.append({"body": json, "size": int(headers["X-Upload-Content-Length"]), "data": b"", "id": None})
        return Resp(200, headers={"Location": f"https://up/{len(self.sessions) - 1}"})

    def put(self, url, data=None, headers=None, timeout=None, allow_redirects=None):
        self.puts += 1
        fault = self.faults.get(self.puts)
        if fault == "drop":
            raise requests.ConnectionError("dropped")
        if isinstance(fault, int):
            return Resp(fault, {"error": {"message": "nope"}})
        s = self.sessions[int(url.rsplit("/", 1)[1])]
        m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", headers["Content-Range"])
        if m:
            start, end, total = map(int, m.groups())
            assert (start, end - start + 1, total) == (len(s["data"]), len(data), s["size"])
            s["data"] += data[:len(data) // 2] if fault == "half" else data
        else:
            assert headers["Content-Range"] == f"bytes */{s['size']}" and data == b""
        if fault == "lost":
            if len(s["data"]) == s["size"]:
                self._finish(s)
            raise requests.ReadTimeout("reply lost")
        if len(s["data"]) == s["size"]:
            return Resp(200, {"id": self._finish(s)})
        return Resp(308, headers={"Range": f"bytes=0-{len(s['data']) - 1}"} if s["data"] else {})

    def _finish(self, s):
        if not s["id"]:
            s["id"] = f"vid{len(self.videos)}"
            self.videos.append(s)
        return s["id"]


@pytest.fixture
def package(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FORMAT", "myth")
    monkeypatch.setattr(U, "CHUNK", 1000)
    script = {"title": "Air Purifier Real or Fake?", "short_title": "Purifier sach mein kaam karta hai?",
              "description": "Purifier <b>dhool</b> pakadta hai.", "verdict": "AADHA SACH", "tags": ["air purifier"]}
    publish.write_upload_package(script, [{"title": "WHO <x>", "url": "https://who.int"}], tmp_path, has_short=True)
    (tmp_path / "video.mp4").write_bytes(bytes(range(256)) * 13)  # 3328 bytes: 4 chunks
    (tmp_path / "short.mp4").write_bytes(b"s" * 1000)             # exactly one chunk
    (tmp_path / "thumbnail.jpg").write_bytes(b"jpg")
    return tmp_path


def go(fake, folder, privacy="private"):
    return U.upload_package(client(fake), folder, privacy, KSM, sleep=lambda s: None)


def test_uploads_both_as_private_with_same_fields_as_the_text_file(package):
    fake = FakeYouTube(titles=["Something else"])
    done, error = go(fake, package)
    assert error == "" and [d["kind"] for d in done] == ["long", "short"]
    assert [d["warnings"] for d in done] == [[], []]
    long, short = fake.videos
    assert long["data"] == (package / "video.mp4").read_bytes() and short["data"] == b"s" * 1000
    for v in (long, short):
        assert v["body"]["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                                       "containsSyntheticMedia": True}
        assert v["body"]["snippet"]["categoryId"] == "27" and v["body"]["snippet"]["defaultLanguage"] == "hi"
        details = (package / "upload_details.txt").read_text(encoding="utf-8")
        assert v["body"]["snippet"]["title"] in details and v["body"]["snippet"]["description"] in details
        assert ", ".join(v["body"]["snippet"]["tags"]) in details
    assert short["body"]["snippet"]["title"].endswith("#shorts")
    assert fake.thumbs == [("vid0", b"jpg")]


@pytest.mark.parametrize("faults", [
    {1: "drop"}, {2: "lost"}, {2: "half"}, {2: 503, 3: 503}, {4: "lost"}, {5: "lost"}, {1: 429}, {1: "lost", 2: "drop"},
])
def test_network_trouble_never_corrupts_or_duplicates(package, faults):
    fake = FakeYouTube(faults)
    done, error = go(fake, package)
    assert error == "" and len(done) == 2
    assert len(fake.videos) == len(fake.sessions) == 2  # one upload per file, always resumed
    assert fake.videos[0]["data"] == (package / "video.mp4").read_bytes()


def test_gives_up_when_nothing_gets_through(package):
    fake = FakeYouTube({n: "drop" for n in range(1, 100)})
    done, error = go(fake, package)
    assert done == [] and "long was not uploaded" in error and fake.puts == U.MAX_RETRIES + 1
    fake = FakeYouTube({n: "drop" for n in range(1, 100, 2)})  # it answers questions but every send is lost
    done, error = go(fake, package)
    assert done == [] and "stopped at 0%" in error


def test_refusal_is_not_retried_and_short_is_not_sent_alone(package):
    fake = FakeYouTube({1: 403})
    done, error = go(fake, package)
    assert done == [] and "HTTP 403: nope" in error and fake.puts == 1 and len(fake.sessions) == 1


def test_rerun_skips_what_is_already_there(package):
    titles = [v["title"] for v in json.loads((package / "upload.json").read_text())["videos"]]
    fake = FakeYouTube(titles=["Other", "  " + titles[0].upper()])  # on the second page, other spacing and case
    done, _ = go(fake, package)
    assert [d["kind"] for d in done] == ["short"]
    fake = FakeYouTube(titles=titles)
    assert go(fake, package) == ([], "") and fake.sessions == []


def test_wrong_channel_uploads_nothing(package):
    fake = FakeYouTube(channel="UCother")
    with pytest.raises(U.UploadError, match="UCother"):
        go(fake, package)
    assert fake.sessions == []


def test_bad_packages_are_refused_before_any_upload(package):
    (package / "short.mp4").unlink()
    fake = FakeYouTube()
    with pytest.raises(U.UploadError, match="short.mp4"):
        go(fake, package)
    assert fake.sessions == []


def test_warnings_reach_the_review_note(package):
    done, error = go(FakeYouTube(privacy="unlisted", thumb=403), package)
    assert error == ""
    text = U.review_text(done, "private")
    assert "youtube.com/verify" in text and "asked for private, but YouTube set it to unlisted" in text
    assert "https://studio.youtube.com/video/vid0/edit" in text and "Only you can see these" in text
    assert "Only you can see these" not in U.review_text(done, "public")


FULL = {"https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"}
SECOND = {"name": "Second", "id": "UC" + "b" * 22, "sources": ["verdict-hi"], "videos": ["short"]}


@pytest.fixture
def main(package, monkeypatch, tmp_path_factory):
    """Runs the whole program with fake sign-ins: token t1 opens fakes[1], t2 opens fakes[2]."""
    def run(fakes, channels=(KSM, SECOND), privacy="private", scopes=FULL, event="workflow_run", tokens=(1, 2)):
        path = tmp_path_factory.mktemp("cfg") / "channels.json"
        path.write_text(json.dumps({"privacy": privacy, "channels": list(channels)}))
        monkeypatch.setattr(U, "CHANNELS_FILE", path)
        monkeypatch.setenv("EVENT", event)
        monkeypatch.setenv("YT_CLIENT_ID", "id")
        monkeypatch.setenv("YT_CLIENT_SECRET", "secret")
        for n in (1, 2):
            monkeypatch.setenv(f"YT_REFRESH_TOKEN_{n}", f"t{n}" if n in tokens else "")
        monkeypatch.setattr(U, "get_token", lambda i, s, t: (t, scopes))
        monkeypatch.setattr(U, "Client", lambda t: client(fakes[int(t[1:])]))
        return U.main([str(package)])
    return run


def client(fake, real=U.Client):
    c = real("t")
    c.s = fake
    return c


def add_reel(package, lang="hi"):
    from pipeline import verdict_reel

    v = {"title": "Gold setup?", "caption": "Humne test kiya.", "hashtags": ["#Gold", "#MythVsFact"], "lang": lang}
    d = package / "gold"
    d.mkdir()
    (d / "reel.mp4").write_bytes(b"r" * 500)
    (d / "upload.json").write_text(verdict_reel.upload_json(v), encoding="utf-8")


def test_each_kind_goes_to_its_own_channel(main, package):
    add_reel(package)
    one, two = FakeYouTube(), FakeYouTube(channel=SECOND["id"])
    assert main({1: one, 2: two}) == 0
    assert len(one.videos) == 2 and [v["body"]["snippet"]["title"] for v in two.videos] == ["Gold setup?"]
    assert two.videos[0]["body"]["snippet"]["tags"] == ["Gold", "MythVsFact"] and two.videos[0]["data"] == b"r" * 500
    assert {v["body"]["status"]["privacyStatus"] for v in one.videos + two.videos} == {"private"}
    text = (package / "review.md").read_text(encoding="utf-8")
    assert "Kya Sach Me?, Long video" in text and "Second, Short" in text


def test_shorts_only_channel_gets_no_long_video(main, package):
    one = FakeYouTube()
    assert main({1: one}, channels=[{**KSM, "videos": ["short"]}]) == 0
    assert [v["data"] for v in one.videos] == [b"s" * 1000] and one.thumbs == []


def test_swapped_signins_upload_nothing(main, package):
    add_reel(package)
    one, two = FakeYouTube(channel=SECOND["id"]), FakeYouTube(channel=KSM["id"])
    assert main({1: one, 2: two}) == 1
    assert one.sessions == two.sessions == [] and not (package / "review.md").exists()


def test_one_broken_channel_does_not_stop_the_other(main, package):
    add_reel(package)
    one, two = FakeYouTube({1: 403}), FakeYouTube(channel=SECOND["id"])
    assert main({1: one, 2: two}) == 1
    assert len(two.videos) == 1 and "Second" in (package / "review.md").read_text(encoding="utf-8")


def test_channel_not_connected_is_quiet_after_a_run_but_an_error_by_hand(main, package, capsys):
    assert main({}, tokens=()) == 0
    assert "::notice::Not uploaded: Kya Sach Me? is not connected yet: add YT_REFRESH_TOKEN_1" in capsys.readouterr().out
    assert main({}, tokens=(), event="workflow_dispatch") == 1


def test_source_nobody_takes_is_not_uploaded(main, package):
    add_reel(package, "en")
    one, two = FakeYouTube(), FakeYouTube(channel=SECOND["id"])
    assert main({1: one, 2: two}) == 0 and two.sessions == []


def test_by_hand_is_always_private_and_public_needs_the_file(main, package):
    one = FakeYouTube()
    assert main({1: one}, privacy="public", event="workflow_dispatch") == 0
    assert {v["body"]["status"]["privacyStatus"] for v in one.videos} == {"private"}
    one = FakeYouTube()
    assert main({1: one}, privacy="public") == 0
    assert {v["body"]["status"]["privacyStatus"] for v in one.videos} == {"public"}


@pytest.mark.parametrize("channels, privacy", [
    ([{**KSM, "id": ""}], "private"), ([KSM, {**SECOND, "sources": ["myth"]}], "private"), ([KSM], "everyone"),
    ([{**KSM, "videos": ["reel"]}], "private"), ([{"name": "x"}], "private")])
def test_bad_channel_list_uploads_nothing(main, package, channels, privacy):
    one = FakeYouTube()
    assert main({1: one, 2: one}, channels=channels, privacy=privacy) == 1 and one.sessions == []


def test_read_only_signin_is_refused(main, package, capsys):
    one = FakeYouTube()
    assert main({1: one}, scopes={"https://www.googleapis.com/auth/youtube.readonly"}) == 1
    assert "may not upload" in capsys.readouterr().out and one.sessions == []


def test_no_package(main, package):
    (package / "upload.json").unlink()
    assert main({}) == 0 and main({}, event="workflow_dispatch") == 1


def test_the_real_channel_list_is_valid_and_private():
    privacy, channels = U.load_channels(U.CHANNELS_FILE)
    assert privacy == "private" and channels[0]["name"] == "Kya Sach Me?" and len(channels) <= 2  # two tokens wired


@pytest.mark.parametrize("code, says", [("invalid_grant", "expired"), ("invalid_client", "wrong"), ("odd", "HTTP 400")])
def test_signin_errors_never_show_a_secret(monkeypatch, code, says):
    monkeypatch.setattr(U.requests, "post", lambda *a, **k: Resp(400, {"error": code}))
    with pytest.raises(U.UploadError, match=says) as e:
        U.get_token("IDVALUE", "SECRETVALUE", "REFRESHVALUE")
    assert not any(s in str(e.value) for s in ("IDVALUE", "SECRETVALUE", "REFRESHVALUE"))


def test_get_token_returns_permissions(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(U.requests, "post", lambda *a, **k: Resp(200, {"access_token": "at", "scope": "a b"}))
    assert U.get_token("i", "s", "r") == ("at", {"a", "b"})
