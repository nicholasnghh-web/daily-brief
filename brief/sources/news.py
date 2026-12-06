"""News sources: RSS/Atom feeds, Google News search, Hacker News."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from urllib.parse import quote_plus

import feedparser

from brief import http
from brief.models import Item

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
GNEWS_URL = "https://news.google.com/rss/search?q={q}&{locale}"


def clean(text: str, limit: int = 400) -> str:
    text = html.unescape(TAG_RE.sub(" ", text or ""))
    text = WS_RE.sub(" ", text).strip()
    if len(text) > limit:
        text = text[: limit - 1].rsplit(" ", 1)[0] + "…"
    return text


def _entry_time(e) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        t = e.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc)
    return None


def parse_feed(content: bytes | str, section: str, source: str, weight: float = 1.0) -> list[Item]:
    feed = feedparser.parse(content)
    if feed.bozo and not feed.entries:
        raise ValueError(f"unreadable feed: {feed.get('bozo_exception')}")
    items = []
    for e in feed.entries:
        title = clean(e.get("title", ""), 220)
        link = e.get("link", "")
        if not title or not link:
            continue
        items.append(Item(
            section=section, title=title, url=link, source=source,
            published=_entry_time(e), summary=clean(e.get("summary", "")), weight=weight,
        ))
    return items


def split_gnews_title(title: str) -> tuple[str, str]:
    """Google News titles end with ' - Publisher'. Split that off."""
    if " - " in title:
        head, _, pub = title.rpartition(" - ")
        if head and 0 < len(pub) <= 60:
            return head.strip(), pub.strip()
    return title, "Google News"


def fetch_rss(src: dict, section: str) -> list[Item]:
    r = http.fetch(src["url"])
    return parse_feed(r.content, section, src.get("name", src["url"]), float(src.get("weight", 1.0)))


def gnews_url(q: str, cfg: dict) -> str:
    g = cfg.get("gnews", {})
    window = g.get("window", "when:2d")
    query = f"{q} {window}".strip()
    return GNEWS_URL.format(q=quote_plus(query), locale=g.get("locale", "hl=en-US&gl=US&ceid=US:en"))


def fetch_gnews(src: dict, section: str, cfg: dict) -> list[Item]:
    r = http.fetch(gnews_url(src["q"], cfg))
    items = parse_feed(r.content, section, "Google News", float(src.get("weight", 1.0)))
    for it in items:
        it.title, it.source = split_gnews_title(it.title)
        # Google News blurbs just repeat the headline; drop them.
        if it.summary.startswith(it.title[:40]):
            it.summary = ""
    return items


HN_TOP = "https://hacker-news.firebaseio.com/v0/topstories.json"
HN_ITEM = "https://hacker-news.firebaseio.com/v0/item/{id}.json"


def fetch_hn(src: dict, section: str, limit: int = 60) -> list[Item]:
    ids = http.fetch_json(HN_TOP)[:limit]
    min_points = int(src.get("min_points", 50))
    items = []
    for i in ids:
        try:
            d = http.fetch_json(HN_ITEM.format(id=i), retries=0)
        except http.FetchError:
            continue
        if not d or d.get("type") != "story" or d.get("score", 0) < min_points:
            continue
        url = d.get("url") or f"https://news.ycombinator.com/item?id={i}"
        items.append(Item(
            section=section, title=clean(d.get("title", ""), 220), url=url, source="Hacker News",
            published=datetime.fromtimestamp(d.get("time", 0), tz=timezone.utc),
            summary=f"{d.get('score', 0)} points · {d.get('descendants', 0)} comments on Hacker News",
            weight=float(src.get("weight", 1.0)), points=int(d.get("score", 0)),
        ))
    return items


def source_label(src: dict) -> str:
    if src["type"] == "gnews":
        return f"gnews:{src['q']}"
    if src["type"] == "hn":
        return "hn"
    return src.get("name", src.get("url", "rss"))


def fetch_source(src: dict, section: str, cfg: dict) -> list[Item]:
    t = src["type"]
    if t == "rss":
        return fetch_rss(src, section)
    if t == "gnews":
        return fetch_gnews(src, section, cfg)
    if t == "hn":
        return fetch_hn(src, section)
    raise ValueError(f"unknown source type {t}")
