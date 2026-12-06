from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime


@dataclass
class Item:
    section: str
    title: str
    url: str
    source: str
    published: datetime | None = None
    summary: str = ""
    weight: float = 1.0
    points: int = 0          # e.g. Hacker News points
    score: float = 0.0
    id: str = field(default="")

    def __post_init__(self) -> None:
        if not self.id:
            self.id = make_id(self.url or self.title)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["published"] = self.published.isoformat() if self.published else None
        return d


def make_id(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


@dataclass
class Health:
    """Tracks which sources worked, so failures show up instead of breaking the run."""

    ok: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    def success(self, name: str) -> None:
        self.ok.append(name)

    def fail(self, name: str, err: Exception | str) -> None:
        self.failed[name] = str(err)[:200]

    def to_dict(self) -> dict:
        return {"ok": len(self.ok), "failed": self.failed}
