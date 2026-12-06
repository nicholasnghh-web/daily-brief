"""Render editions to static HTML (today + one page per day + an archive index)."""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from brief.config import ROOT

TEMPLATES = ROOT / "templates"


def fmt_price(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "–"
    if v >= 1000:
        return f"{v:,.0f}"
    if v >= 10:
        return f"{v:,.2f}"
    return f"{v:,.4f}"


def fmt_change(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return ""
    arrow = "▲" if v > 0 else "▼" if v < 0 else "■"
    return f"{arrow} {abs(v):.1f}%"


def short_time(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).strftime("%d %b")
    except ValueError:
        return ""


def env() -> Environment:
    e = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]),
                    trim_blocks=True, lstrip_blocks=True)
    e.filters.update(price=fmt_price, change=fmt_change, short_time=short_time)
    return e


def load_archive(archive_dir: Path) -> list[dict]:
    eds = []
    for p in sorted(archive_dir.glob("*.json"), reverse=True):
        try:
            eds.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return eds


def render_edition(edition: dict, archive_index: list[dict], prefix: str = "") -> str:
    return env().get_template("edition.html.j2").render(ed=edition, archive=archive_index[:14], prefix=prefix)


def build_site(archive_dir: Path, site_dir: Path) -> Path:
    """Rebuild the whole site from archive JSON. Returns path to index.html."""
    editions = load_archive(archive_dir)
    if not editions:
        raise RuntimeError("no editions to render")
    if site_dir.exists():
        shutil.rmtree(site_dir)
    (site_dir / "d").mkdir(parents=True)
    index = [{"date": e["date"], "label": e["date_label"],
              "headline": (e.get("cover") or {}).get("headline", "")} for e in editions]
    for e in editions:
        (site_dir / "d" / f"{e['date']}.html").write_text(render_edition(e, index, prefix="../"), encoding="utf-8")
    (site_dir / "index.html").write_text(render_edition(editions[0], index), encoding="utf-8")
    (site_dir / "archive.html").write_text(
        env().get_template("archive.html.j2").render(archive=index, ed=editions[0]), encoding="utf-8")
    (site_dir / ".nojekyll").write_text("")
    return site_dir / "index.html"
