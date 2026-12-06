"""Telegram delivery: a short HTML-formatted digest with a link to the full edition."""
from __future__ import annotations

import html
import os

import requests

LIMIT = 4096


def esc(s: str) -> str:
    return html.escape(s or "", quote=False)


def build_message(edition: dict, url: str = "") -> str:
    lines = [f"☀️ <b>{esc(edition['edition_name'])}</b> · {esc(edition['date_label'])}", ""]
    if edition.get("take"):
        lines += [f"🧠 <i>{esc(edition['take'])}</i>", ""]
    for b in edition.get("telegram", []):
        lines.append(f"• {esc(b)}")
    data = edition.get("data", {})
    ticks = []
    for t in (data.get("crypto") or []) + (data.get("indices") or []):
        ch = t.get("change")
        ticks.append(f"{esc(t['label'])} {t['price']:,.0f}" + (f" ({ch:+.1f}%)" if ch is not None else ""))
    fx_bits = [f"{esc(t['label'])} {t['price']:,.0f}" if t["price"] >= 100 else f"{esc(t['label'])} {t['price']:.4f}"
               for t in data.get("fx") or []]
    if ticks:
        lines += ["", "📈 " + " · ".join(ticks)]
    if fx_bits:
        lines.append("💱 " + " · ".join(fx_bits))
    wx = [f"{w['icon']} {esc(w['name'])} {w['hi']}°/{w['lo']}°" for w in data.get("weather") or []]
    if wx:
        lines.append(" · ".join(wx))
    if edition.get("canucks"):
        lines.append(f"🏒 {esc(edition['canucks'])}")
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
