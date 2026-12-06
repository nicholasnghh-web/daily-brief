"""Competitor Facebook posts, read from the ev-competitor-watch repo's history CSV (public posts only)."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from brief.models import Item
from brief.sources.news import clean

PP = ZoneInfo("Asia/Phnom_Penh")


def load_competitor_posts(path: Path | str, now: datetime, max_age_hours: int = 48,
                          section: str = "ev", weight: float = 1.6) -> list[Item]:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"competitor history not found at {path}")
    items = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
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
                section=section, title=clean(text, 140), url=row.get("post_url", ""),
                source=f"Competitor · {row.get('page', '?')}", published=posted,
                summary=(" | ".join(extras) + " — " if extras else "") + text, weight=weight,
            ))
    return items
