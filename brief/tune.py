"""Monthly tune-up: look back at the last month of editions and send Nick a short Telegram report.

Reports: stories per section, sources that keep failing, headline-only days, and (if an API key is set)
Claude's concrete suggestions for config/interests.yaml. Run on the 1st of each month.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from brief import telegram
from brief.config import ROOT, load
from brief.editor import GEMINI_MODEL, GEMINI_URL, MODEL, READER

log = logging.getLogger("brief.tune")


def month_stats(archive_dir: Path, now: datetime, days: int = 31) -> dict:
    cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    eds = []
    for p in sorted(archive_dir.glob("*.json")):
        if p.stem >= cutoff:
            try:
                eds.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    per_section: Counter = Counter()
    failing: Counter = Counter()
    sources: Counter = Counter()
    for e in eds:
        for s in e.get("sections", []):
            per_section[s["title"]] += len(s.get("stories", []))
            for st in s.get("stories", []):
                sources[st.get("source", "?")] += 1
        for name in (e.get("health") or {}).get("failed", {}):
            failing[name] += 1
    return {
        "editions": len(eds),
        "fallback_days": sum(1 for e in eds if e.get("mode") == "fallback"),
        "stories_per_section": dict(per_section.most_common()),
        "chronic_failures": {k: v for k, v in failing.most_common() if v >= max(3, len(eds) // 3)},
        "top_sources": dict(sources.most_common(12)),
        "sample_headlines": [st["headline"] for e in eds[-7:] for s in e.get("sections", [])
                             for st in s.get("stories", [])[:1]][:40],
    }


def suggestions(stats: dict, cfg_text: str, client=None, post=None) -> str:
    prompt = (f"{READER}\n\nYou edit Nick's daily news brief. Here is last month's data:\n{json.dumps(stats)}\n\n"
              f"Current config (config/interests.yaml):\n{cfg_text[:12000]}\n\n"
              "Give at most 5 concrete tune-up suggestions as short lines starting with '- ': which sources to "
              "drop or replace (chronic failures), sections that are thin or bloated, keywords or searches to add. "
              "Plain text, no preamble, no em dashes.")
    gemini_key = os.environ.get("GEMINI_API_KEY")
    if gemini_key and client is None:
        import requests

        r = (post or requests.post)(GEMINI_URL.format(model=GEMINI_MODEL), timeout=120,
                                    headers={"x-goog-api-key": gemini_key},
                                    json={"contents": [{"role": "user", "parts": [{"text": prompt}]}]})
        if r.status_code != 200:
            raise RuntimeError(f"Gemini HTTP {r.status_code}")
        parts = (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts).strip()
    import anthropic

    client = client or anthropic.Anthropic()
    msg = client.messages.create(model=MODEL, max_tokens=4000, output_config={"effort": "low"},
                                 messages=[{"role": "user", "content": prompt}])
    return next((b.text for b in msg.content if b.type == "text"), "").strip()


def build_report(stats: dict, ideas: str = "") -> str:
    lines = [f"🔧 <b>Morning Edition monthly tune-up</b> · {stats['editions']} editions"]
    if stats["fallback_days"]:
        lines.append(f"⚠️ Headline-only days: {stats['fallback_days']}")
    if stats["stories_per_section"]:
        lines.append("📊 " + " · ".join(f"{telegram.esc(k)} {v}" for k, v in stats["stories_per_section"].items()))
    if stats["chronic_failures"]:
        lines.append("🧯 Keeps failing: " + ", ".join(telegram.esc(k) for k in list(stats["chronic_failures"])[:6]))
    if ideas:
        lines += ["", "<b>Suggestions</b>", telegram.esc(ideas)]
    lines += ["", "Reply to Claude with what to add, cut or change and it'll update config/interests.yaml."]
    return "\n".join(lines)


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    now = datetime.now(timezone.utc)
    stats = month_stats(ROOT / "archive", now)
    ideas = ""
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"):
        try:
            load()  # validate config before quoting it
            ideas = suggestions(stats, (ROOT / "config" / "interests.yaml").read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log.error("suggestions failed: %s", e)
    report = build_report(stats, ideas)
    print(report)
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        telegram.send(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
