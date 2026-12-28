"""Competitor Facebook posts, read from the ev-competitor-watch repo's history CSV (public posts only)."""
from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from brief.models import Item
from brief.sources.news import clean

PP = ZoneInfo("Asia/Phnom_Penh")

FB = "https://www.facebook.com"
_BARE_ID = re.compile(r"^https?://(?:www\.|m\.)?facebook\.com/(\d+)/?$")
_PERMALINK_ID = re.compile(r"[?&]id=(\d+)")
_PAGE_POSTS = re.compile(r"facebook\.com/([A-Za-z0-9.\-]+)/posts/")
_NOT_A_PAGE = {"groups", "people", "permalink.php", "profile.php", "photo", "watch", "share", "p"}


def page_ref_from_url(url: str) -> str:
    """The page's id or username in a page or post URL ('' if there isn't one)."""
    m = _PERMALINK_ID.search(url)
    if m:
        return m.group(1)
    m = re.search(r"facebook\.com/p/[^/?]*?-(\d{6,})/?", url)
    if m:
        return m.group(1)
    m = _PAGE_POSTS.search(url) or re.search(r"facebook\.com/([A-Za-z0-9.\-]+)/?$", url)
    if m and m.group(1) not in _NOT_A_PAGE and not _BARE_ID.match(url):
        return m.group(1)
    return ""


def load_page_urls(path: Path) -> dict[str, str]:
    """Page name → page URL from the competitor watch's data/pages.json, when it's there."""
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {r["name"]: r["url"] for r in rows if isinstance(r, dict) and r.get("name") and r.get("url")}


def learn_page_refs(rows: list[dict], page_urls: dict[str, str]) -> dict[str, str]:
    """Each page's id or username: from the page list first, else the most common one in its own post links."""
    seen: dict[str, Counter] = {}
    for row in rows:
        ref = page_ref_from_url(row.get("post_url") or "")
        if ref and row.get("page"):
            seen.setdefault(row["page"], Counter())[ref] += 1
    refs = {page: c.most_common(1)[0][0] for page, c in seen.items()}
    for page, url in page_urls.items():
        ref = page_ref_from_url(url)
        if ref:
            refs[page] = ref
    return refs


def fix_post_url(url: str, page: str, page_refs: dict[str, str], page_urls: dict[str, str]) -> str:
    """A Facebook link that opens, on the app as well as the web.

    The scraper sometimes saves only the post's own number (facebook.com/1221...), which Facebook can't
    open without the page it belongs to. Those get the page put back in; a link to a person's profile
    rather than a post falls back to the page; anything else is kept as it is.
    """
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return page_urls.get(page, "")  # the watch keys link-less posts as "Page|time": link the page
    bare = _BARE_ID.match(url)
    if bare:
        ref = page_refs.get(page) or page_ref_from_url(page_urls.get(page, ""))
        if ref.isdigit():
            return f"{FB}/permalink.php?story_fbid={bare.group(1)}&id={ref}"
        if ref:
            return f"{FB}/{ref}/posts/{bare.group(1)}"
        return page_urls.get(page, "")
    if re.match(r"^https?://(?:www\.|m\.)?facebook\.com/people/", url):
        return page_urls.get(page, "")
    return url


def load_competitor_posts(path: Path | str, now: datetime, max_age_hours: int = 48,
                          section: str = "ev", weight: float = 1.6) -> list[Item]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"competitor history not found at {path}")
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    page_urls = load_page_urls(path.parent / "pages.json")
    page_refs = learn_page_refs(rows, page_urls)
    items = []
    for row in rows:
        try:
            posted = datetime.strptime(row["post_time"], "%Y-%m-%d %H:%M").replace(tzinfo=PP)
        except (KeyError, ValueError):
            continue
        if now - posted > timedelta(hours=max_age_hours):
            continue
        if "🎉" in (row.get("tags") or ""):
            continue  # festival greetings: no signal
        text = clean(row.get("text_en") or row.get("text_original") or "", 600)
        if not text:
            continue
        extras = [f"{k}: {row[k]}" for k in ("kw", "guns", "price", "place") if row.get(k)]
        items.append(Item(
            section=section, title=clean(text, 140),
            url=fix_post_url(row.get("post_url", ""), row.get("page", ""), page_refs, page_urls),
            source=f"Competitor · {row.get('page', '?')}", published=posted,
            summary=(" | ".join(extras) + " — " if extras else "") + text, weight=weight,
            ))
    return items
