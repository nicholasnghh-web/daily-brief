"""Daily pipeline: collect → rank → edit → archive → render → (Telegram).

Usage:
  python -m brief.main                 # full run (sends Telegram if secrets are set)
  python -m brief.main --no-telegram   # build the site only, no Telegram at all
  python -m brief.main --no-digest     # build the site; Telegram only gets an alert if the run fails
  python -m brief.main --render-only   # rebuild site/ from archive/ (no fetching, no Telegram)
  python -m brief.main --notify        # send today's digest from archive/ (after the site is live)
  python -m brief.main --warn "text"   # send a short ⚠️ warning to Telegram
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from brief import config as config_mod
from brief import editor, render, score, telegram
from brief.config import ROOT
from brief.models import Health, Item
from brief.sources import competitors, data as data_mod, news, world as world_mod

log = logging.getLogger("brief")


def collect_news(cfg: dict, health: Health, workers: int = 12) -> dict[str, list[Item]]:
    jobs = [(s["id"], src) for s in cfg["sections"] for src in s["sources"]]
    by_section: dict[str, list[Item]] = {s["id"]: [] for s in cfg["sections"]}

    def run(job):
        sid, src = job
        label = news.source_label(src)
        try:
            items = news.fetch_source(src, sid, cfg)
            return sid, label, items, None
        except Exception as e:  # noqa: BLE001 - one dead feed must not stop the rest
            return sid, label, [], e

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for sid, label, items, err in pool.map(run, jobs):
            if err is None:
                health.success(label)
                by_section[sid].extend(items)
            else:
                health.fail(label, err)
    return by_section


def recent_urls(archive_dir: Path, today: str, days: int = 3) -> set[str]:
    """URLs already published in the last few editions, so stories don't repeat."""
    urls: set[str] = set()
    for p in sorted(archive_dir.glob("*.json"), reverse=True)[: days + 1]:
        if p.stem == today:
            continue
        try:
            ed = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for s in ed.get("sections", []):
            urls.update(st.get("url", "") for st in s.get("stories", []))
    return urls


def yesterday_world(archive_dir: Path, today: str) -> list[str]:
    """Headlines of the last edition's world stories, so they aren't repeated without a new turn."""
    for p in sorted(archive_dir.glob("*.json"), reverse=True):
        if p.stem >= today:
            continue
        try:
            ed = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        return [w.get("headline", "") for w in ed.get("world") or []]
    return []


def run(cfg: dict, *, archive_dir: Path, site_dir: Path, now: datetime | None = None,
        send_telegram: bool = True, competitor_csv: str | None = None, client=None) -> dict:
    now = now or datetime.now(timezone.utc)
    ed_cfg = cfg.get("edition", {})
    tz = ZoneInfo(ed_cfg.get("timezone", "Asia/Phnom_Penh"))
    local = now.astimezone(tz)
    today = local.strftime("%Y-%m-%d")
    date_label = local.strftime("%A %-d %B %Y")
    health = Health()

    raw = collect_news(cfg, health)
    if competitor_csv:
        try:
            raw.setdefault("ev", []).extend(competitors.load_competitor_posts(competitor_csv, now))
            health.success("competitors")
        except Exception as e:  # noqa: BLE001
            health.fail("competitors", e)

    seen = recent_urls(archive_dir, today)
    blocklist = cfg.get("blocklist", [])
    candidates = {s["id"]: score.rank_section(raw.get(s["id"], []), s, now, blocklist, seen) for s in cfg["sections"]}
    n_candidates = sum(len(v) for v in candidates.values())
    log.info("collected %d raw, %d candidates", sum(len(v) for v in raw.values()), n_candidates)
    if n_candidates == 0:
        raise RuntimeError(f"no stories collected at all; failed sources: {list(health.failed)[:10]}")

    data = data_mod.collect_data(cfg, health, now)
    for k in ("weather", "crypto", "fx", "indices", "podcasts", "headlines"):
        data.setdefault(k, [])

    try:
        world = world_mod.collect(cfg, health, yesterday=yesterday_world(archive_dir, today))
    except Exception as e:  # noqa: BLE001 - the rest of the edition still goes out
        world = []
        health.fail("world", e)
    log.info("world headlines: %d stories", len(world))
    edition = editor.edit(candidates, cfg["sections"], data, date_label, health, client=client, world=world)
    edition.update({
        "date": today, "date_label": date_label,
        "edition_name": ed_cfg.get("name", "The Morning Edition"), "tagline": ed_cfg.get("tagline", ""),
        "goatcounter": ed_cfg.get("goatcounter", ""),
        "generated_label": local.strftime("%-d %b %H:%M") + " " + local.tzname(),
        "data": data, "health": health.to_dict(),
        "stats": {"candidates": n_candidates, "sources_ok": len(health.ok)},
    })

    archive_dir.mkdir(parents=True, exist_ok=True)
    (archive_dir / f"{today}.json").write_text(json.dumps(edition, ensure_ascii=False, indent=1, default=str),
                                               encoding="utf-8")
    render.build_site(archive_dir, site_dir)

    if send_telegram:
        url = telegram.edition_url(site_url(cfg), today)
        try:
            telegram.send(telegram.build_message(edition, url))
            log.info("telegram sent")
        except Exception as e:  # noqa: BLE001 - site still publishes
            log.error("telegram failed: %s", e)
            print(f"::error title=Telegram not sent::{e}")  # shows up on the Actions run page
            edition["health"]["failed"]["telegram"] = str(e)[:200]
            (archive_dir / f"{today}.json").write_text(
                json.dumps(edition, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return edition


def site_url(cfg: dict) -> str:
    return os.environ.get("SITE_URL") or cfg.get("edition", {}).get("site_url", "")


def today_local(cfg: dict, now: datetime | None = None) -> str:
    tz = ZoneInfo(cfg.get("edition", {}).get("timezone", "Asia/Phnom_Penh"))
    return (now or datetime.now(timezone.utc)).astimezone(tz).strftime("%Y-%m-%d")


def notify(cfg: dict, *, archive_dir: Path, date: str) -> None:
    """Send the digest for an edition that is already archived and published. Raises if it can't."""
    edition = json.loads((archive_dir / f"{date}.json").read_text(encoding="utf-8"))
    telegram.send(telegram.build_message(edition, telegram.edition_url(site_url(cfg), date)))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(config_mod.DEFAULT_CONFIG))
    ap.add_argument("--archive", default=str(ROOT / "archive"))
    ap.add_argument("--site", default=str(ROOT / "site"))
    ap.add_argument("--no-telegram", action="store_true", help="no Telegram at all")
    ap.add_argument("--no-digest", action="store_true", help="no digest; still alert Telegram if the run fails")
    ap.add_argument("--render-only", action="store_true", help="rebuild the site from archive/ only")
    ap.add_argument("--notify", nargs="?", const="today", metavar="DATE",
                    help="send the digest for an archived edition (default today)")
    ap.add_argument("--warn", metavar="TEXT", help="send a short warning to Telegram")
    ap.add_argument("--competitors", default=os.environ.get("COMPETITOR_CSV"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cfg = config_mod.load(args.config)
    archive_dir, site_dir = Path(args.archive), Path(args.site)

    if args.warn:
        telegram.send(f"⚠️ {telegram.esc(args.warn[:500])}")
        return 0
    if args.render_only:
        render.build_site(archive_dir, site_dir)
        return 0
    if args.notify:
        date = today_local(cfg) if args.notify == "today" else args.notify
        try:
            notify(cfg, archive_dir=archive_dir, date=date)
        except Exception as e:  # noqa: BLE001
            log.exception("digest not sent")
            print(f"::error title=Telegram not sent::{e}")
            return 1
        log.info("telegram sent for %s", date)
        return 0

    try:
        ed = run(cfg, archive_dir=archive_dir, site_dir=site_dir,
                 send_telegram=not (args.no_telegram or args.no_digest), competitor_csv=args.competitors)
    except Exception as e:  # noqa: BLE001
        log.exception("brief failed")
        if not args.no_telegram:
            try:
                telegram.send(f"⚠️ Morning Edition failed today: {telegram.esc(str(e)[:300])}")
            except Exception:  # noqa: BLE001
                pass
        return 1
    log.info("edition %s: %d sections, mode=%s, failed sources=%d", ed["date"], len(ed["sections"]),
             ed["mode"], len(ed["health"]["failed"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
