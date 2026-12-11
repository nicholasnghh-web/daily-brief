"""Rank items against the interest profile, drop stale/blocked ones, and remove near-duplicates."""
from __future__ import annotations

import re
from datetime import datetime

from brief.models import Item

WORD_RE = re.compile(r"[a-z0-9+&]+")
STOP = {"the", "a", "an", "of", "to", "in", "on", "for", "and", "is", "at", "with", "as", "by", "from", "after",
        "its", "it", "new", "says", "say", "be", "are", "will", "how", "what", "why", "over", "up"}


def words(text: str) -> set[str]:
    return {w for w in WORD_RE.findall(text.lower()) if w not in STOP and len(w) > 1}


def similar(a: str, b: str) -> bool:
    """Same story told twice? Needs real word overlap, so short generic headlines don't collide."""
    wa, wb = words(a), words(b)
    if not wa or not wb:
        return False
    shared = len(wa & wb)
    return (shared >= 4 and shared / min(len(wa), len(wb)) >= 0.75) or shared / max(len(wa), len(wb)) >= 0.8


def blocked(item: Item, blocklist: list[str]) -> bool:
    text = f"{item.title} {item.summary}".lower()
    return any(b.lower() in text for b in blocklist)


def keyword_score(item: Item, keywords: dict) -> float:
    text = f" {item.title} {item.summary} ".lower()
    title = item.title.lower()
    score = 0.0
    for kw in keywords.get("high", []):
        k = kw.lower()
        if k in text:
            score += 3 + (1 if k in title else 0)
    for kw in keywords.get("normal", []):
        if kw.lower() in text:
            score += 1
    return min(score, 14)


def score_item(item: Item, section: dict, now: datetime) -> float:
    max_age = float(section.get("max_age_hours", 48))
    recency = 1.0
    if item.published:
        age_h = max((now - item.published).total_seconds() / 3600, 0)
        recency = max(0.0, 1 - age_h / max_age)
    hn_bonus = min(item.points / 150, 3) if item.points else 0
    return round((keyword_score(item, section.get("keywords", {})) + 2 * recency + hn_bonus) * item.weight, 3)


def fresh(item: Item, section: dict, now: datetime) -> bool:
    if item.published is None:
        return True  # undated: keep, recency bonus defaults to neutral
    age_h = (now - item.published).total_seconds() / 3600
    return -6 <= age_h <= float(section.get("max_age_hours", 48))


def dedupe(items: list[Item]) -> list[Item]:
    """Keep the best-scoring copy of each story (same URL or near-identical headline)."""
    kept: list[Item] = []
    seen_urls: set[str] = set()
    for it in sorted(items, key=lambda i: i.score, reverse=True):
        if it.url in seen_urls or any(similar(it.title, k.title) for k in kept):
            continue
        seen_urls.add(it.url)
        kept.append(it)
    return kept


def rank_section(items: list[Item], section: dict, now: datetime, blocklist: list[str],
                 already_seen: set[str] | None = None) -> list[Item]:
    already_seen = already_seen or set()
    pool = []
    for it in items:
        if (it.url in already_seen or blocked(it, blocklist) or not fresh(it, section, now)
                or any(p in it.url for p in section.get("skip_url", []))):
            continue
        it.score = score_item(it, section, now)
        pool.append(it)
    return dedupe(pool)[: int(section.get("max_candidates", 25))]
