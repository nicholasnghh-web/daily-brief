"""Telegram delivery: a short HTML-formatted digest with a link to the full edition."""
from __future__ import annotations

import html
import os

import requests

LIMIT = 4096


def esc(s: str) -> str:
    return html.escape(s or "", quote=False)


def edition_url(site_url: str, date: str) -> str:
    """Link to one day's own page (site/d/YYYY-MM-DD.html), not the front page.

    The front page only changes once the Pages deploy finishes, so linking it could show an older edition.
    """
    if not site_url:
        return ""
    return f"{site_url.rstrip('/')}/d/{date}.html"


def build_message(edition: dict, url: str = "") -> str:
    lines = [f"☀️ <b>{esc(edition['edition_name'])}</b> · {esc(edition['date_label'])}", ""]
    if edition.get("take"):
        lines += [f"🧠 <i>{esc(edition['take'])}</i>", ""]
    world = [w for w in edition.get("world") or [] if w.get("headline")]
    if world:
        lines += ["🌍 <b>World headlines</b>"]
        lines += [f'• <a href="{html.escape(w["url"])}">{esc(w["headline"])}</a>' if w.get("url")
                  else f"• {esc(w['headline'])}" for w in world]
        lines.append("")
    for b in edition.get("telegram", []):
        if isinstance(b, dict):
            text, link = b.get("text", ""), b.get("url", "")
        else:  # older editions stored plain strings
            text, link = b, ""
        lines.append(f'• <a href="{html.escape(link)}">{esc(text)}</a>' if link else f"• {esc(text)}")
    sg = [b for b in edition.get("singapore") or [] if b.get("url") and b.get("text")]
    if sg:
        lines += ["", "🇸🇬 <b>Singapore (CNA)</b>"]
        lines += [f'• <a href="{html.escape(b["url"])}">{esc(b["text"])}</a>' for b in sg]
    data = edition.get("data", {})
    ticks = []
    for t in (data.get("crypto") or []) + (data.get("indices") or []):
        ch = t.get("change")
        ticks.append(f"{esc(t['label'])} {t['price']:,.0f}" + (f" ({ch:+.1f}%)" if ch is not None else ""))
    if ticks:
        lines += ["", "📈 <b>Markets</b>", *ticks]
    fx_bits = [f"{esc(t['label'])} {t['price']:,.0f}" if t["price"] >= 100 else f"{esc(t['label'])} {t['price']:.4f}"
               for t in data.get("fx") or []]
    if fx_bits:
        lines += ["", "💱 <b>Exchange rates</b>", *fx_bits]
    wx = [f"{w['icon']} {esc(w['name'])} {w['hi']}° / {w['lo']}°" for w in data.get("weather") or []]
    if wx:
        lines += ["", "🌤 <b>Weather</b>", *wx]
    if edition.get("canucks"):
        lines += ["", f"🏒 {esc(edition['canucks'])}"]
    if edition.get("mode") == "fallback":
        lines.append("⚠️ Headline-only edition today (editor unavailable).")
    if url:
        lines += ["", f'<a href="{esc(url)}">Read the full edition →</a>']
    msg = "\n".join(lines)
    if len(msg) > LIMIT:
        # Trim bullets from the end until it fits; keep the link.
        tail = f'\n\n<a href="{esc(url)}">Read the full edition →</a>' if url else ""
        msg = msg[: LIMIT - len(tail) - 2].rsplit("\n", 1)[0] + "\n…" + tail
    return msg


def send(text: str, token: str | None = None, chat_id: str | None = None, post=requests.post) -> bool:
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
    r = post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20, data={
        "chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "true"})
    if r.status_code != 200:
        # Never echo the token: report status and Telegram's description only.
        try:
            desc = r.json().get("description", "")
        except ValueError:
            desc = ""
        raise RuntimeError(f"Telegram send failed: HTTP {r.status_code} {desc}")
    return True
