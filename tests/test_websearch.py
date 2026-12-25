"""Web search: free Tavily key first, keyless engines with spaced retries otherwise."""
import pytest
import requests

from pipeline import factcheck

ROW = {"title": "T", "url": "https://x.org/a", "snippet": "s"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    monkeypatch.setattr(factcheck, "_tavily_off", False)
    monkeypatch.setattr(factcheck, "_search_waited", 0)
    waits = []
    monkeypatch.setattr(factcheck.time, "sleep", waits.append)
    return waits


class Reply:
    def __init__(self, status, js=None):
        self.status_code, self._js = status, js

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._js


def test_refused_search_is_asked_again(monkeypatch, clean):
    replies = iter([[], [], [ROW]])
    monkeypatch.setattr(factcheck, "_ddg", lambda q: next(replies))
    assert factcheck._web("q") == [ROW]
    assert clean == [15, 30]


def test_good_search_does_not_wait(monkeypatch, clean):
    monkeypatch.setattr(factcheck, "_ddg", lambda q: [ROW])
    assert factcheck._web("q") == [ROW] and clean == []


def test_waiting_is_capped_for_the_run(monkeypatch, clean):
    calls = []
    monkeypatch.setattr(factcheck, "_ddg", lambda q: calls.append(q) or [])
    for i in range(60):
        assert factcheck._web(f"q{i}") == []
    assert sum(clean) <= factcheck.SEARCH_WAIT_BUDGET
    assert len(calls) < 60 + 2 * 60  # later searches are still tried once each
    assert calls[-1] == "q59"


def test_tavily_is_used_first_when_the_key_is_set(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setattr(factcheck, "_ddg", lambda q: pytest.fail("not needed"))
    sent = {}

    def post(url, **k):
        sent.update(k)
        return Reply(200, {"results": [{"title": "A", "url": "https://a.org", "content": "fact"}, {"title": "no url"}]})

    monkeypatch.setattr(factcheck.requests, "post", post)
    assert factcheck._web("q") == [{"title": "A", "url": "https://a.org", "snippet": "fact"}]
    assert sent["headers"]["Authorization"] == "Bearer k"


@pytest.mark.parametrize("status,calls_expected", [(401, 1), (432, 1), (500, 2)])
def test_tavily_failure_falls_back(monkeypatch, status, calls_expected):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    calls = []
    monkeypatch.setattr(factcheck.requests, "post", lambda url, **k: calls.append(1) or Reply(status))
    monkeypatch.setattr(factcheck, "_ddg", lambda q: [ROW])
    assert factcheck._web("a") == [ROW] and factcheck._web("b") == [ROW]
    assert len(calls) == calls_expected  # a refused key or used-up plan is not asked again


@pytest.mark.parametrize("body", [None, [], {"results": None}, {"results": ["text"]}])
def test_tavily_odd_replies_do_not_crash(monkeypatch, body):
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    monkeypatch.setattr(factcheck.requests, "post", lambda url, **k: Reply(200, body))
    monkeypatch.setattr(factcheck, "_ddg", lambda q: [ROW])
    assert factcheck._web("q") == [ROW]
