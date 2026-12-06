from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "interests.yaml"


class ConfigError(ValueError):
    pass


def load(path: Path | str = DEFAULT_CONFIG) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    sections = cfg.get("sections")
    if not sections:
        raise ConfigError("config needs at least one section")
    seen = set()
    for s in sections:
        for key in ("id", "title", "sources"):
            if key not in s:
                raise ConfigError(f"section missing '{key}': {s.get('id', s)}")
        if s["id"] in seen:
            raise ConfigError(f"duplicate section id: {s['id']}")
        seen.add(s["id"])
        for src in s["sources"]:
            t = src.get("type")
            if t not in ("rss", "gnews", "hn"):
                raise ConfigError(f"unknown source type {t!r} in section {s['id']}")
            if t == "rss" and not src.get("url"):
                raise ConfigError(f"rss source without url in section {s['id']}")
            if t == "gnews" and not src.get("q"):
                raise ConfigError(f"gnews source without q in section {s['id']}")
