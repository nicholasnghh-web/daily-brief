import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from brief import http

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 6, 23, 30, tzinfo=timezone.utc)  # 06:30 Phnom Penh, 7 Dec


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self.content = body
        self.status_code = status

    @property
    def text(self):
        return self.content.decode("utf-8")

    def json(self):
        return json.loads(self.content)


HN_ITEMS = {
    "1": {"type": "story", "title": "Anthropic releases new Claude agent toolkit", "url": "https://example.com/claude",
          "score": 420, "descendants": 180, "time": int(NOW.timestamp()) - 3600},
    "2": {"type": "story", "title": "Show HN: my weekend project", "url": "https://example.com/show",
          "score": 12, "descendants": 3, "time": int(NOW.timestamp()) - 3600},
}

ROUTES = [
    ("news.google.com", "gnews.xml"),
    ("open-meteo.com", "meteo.json"),
    ("coingecko.com", "coingecko.json"),
    ("er-api.com", "fx.json"),
    ("finance.yahoo.com", "yahoo.json"),
    ("eventspastleague", "sdb_past.json"),
    ("eventsnextleague", "sdb_next.json"),
    ("searchteams", "sdb_team.json"),
    ("eventslast", "sdb_last.json"),
    ("eventsnext.php", "sdb_teamnext.json"),
    ("category=10416", "cna_sg.xml"),
    ("wsj.com", "podcast.xml"),
    ("bbci.co.uk", "podcast.xml"),
]


class FakeHTTP:
    """Routes URLs to fixture files. Anything listed in `fail` raises FetchError."""

    def __init__(self):
        self.fail: set[str] = set()
        self.calls: list[str] = []

    def fetch(self, url, params=None, retries=2, timeout=20, **_):
        self.calls.append(url)
        for frag in self.fail:
            if frag in url:
                raise http.FetchError(f"{url}: HTTP 503")
        if "topstories" in url:
            return FakeResponse(json.dumps(["1", "2"]).encode())
        if "/item/" in url:
            key = url.rsplit("/", 1)[1].split(".")[0]
            return FakeResponse(json.dumps(HN_ITEMS[key]).encode())
        for frag, fname in ROUTES:
            if frag in url:
                return FakeResponse((FIX / fname).read_bytes())
        return FakeResponse((FIX / "rss.xml").read_bytes())  # any other feed

    def fetch_json(self, url, **kw):
        return self.fetch(url, **kw).json()


@pytest.fixture
def fake_http(monkeypatch):
    fake = FakeHTTP()
    monkeypatch.setattr(http, "fetch", fake.fetch)
    monkeypatch.setattr(http, "fetch_json", fake.fetch_json)
    from brief.sources import world
    monkeypatch.setattr(world, "link_alive", lambda url: True)   # no real network in tests
    return fake


@pytest.fixture
def now():
    return NOW


@pytest.fixture
def cfg():
    from brief.config import load
    return load()


@pytest.fixture(autouse=True)
def no_secrets(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "SITE_URL"):
        monkeypatch.delenv(k, raising=False)
