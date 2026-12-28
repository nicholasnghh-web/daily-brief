"""The editor: turns ranked candidates into the day's edition.

One LLM call returns structured JSON (picks, summaries, takes, Telegram bullets). Provider order:
  1. Google Gemini (free tier) if GEMINI_API_KEY is set: the default, costs nothing at one call a day.
     Busy/overloaded errors are retried with backoff, then a lighter backup model is tried.
  2. Claude if ANTHROPIC_API_KEY is set
  3. otherwise a plain headline edition built from the scores, so a morning never goes missing.
"""
from __future__ import annotations

import json
import logging
import os
import re

from brief.models import Item

log = logging.getLogger(__name__)

MODEL = os.environ.get("BRIEF_MODEL", "claude-opus-5-5")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
# Tried only if the main model keeps failing (it is usually less congested when Flash is overloaded).
GEMINI_BACKUP_MODEL = os.environ.get("GEMINI_BACKUP_MODEL", "gemini-2.5-flash-lite")
# Waits (seconds) before each retry of the same model when Google is busy (429/5xx/network).
GEMINI_RETRY_WAITS = (30, 60, 120)
GEMINI_BACKUP_RETRY_WAITS = (30, 60)
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
EFFORT = os.environ.get("BRIEF_EFFORT", "medium")

READER = """The reader is Nick: a founder based in Phnom Penh, often in Singapore. He is a partner in Charge+ \
Cambodia (EV charging network; Charge+ operates across six Southeast Asian countries), runs a lab-grown diamond \
business (production, wholesale and retail), is a senior advisor at SUM Business Consultants (helps foreign SMEs \
enter Cambodia and Cambodian firms expand abroad: setup, accounting, HR, marketing), and spent 20 years in food \
distribution. He is an AI geek who builds AI systems for his businesses and follows the AI business/investment side. \
Off duty: all sport but especially F1, Premier League, Champions League, NBA and NHL (a long-suffering Vancouver \
Canucks fan), running and strength training (loves new running shoes, especially Chinese brands like Li-Ning, \
Anta, Xtep, 361°), Marvel and sci-fi, notable gaming news, active travel. Not interested in luxury, cars \
(beyond EVs), books or medicine. Holds BTC and ETH; wants general US and China stock news."""

SYSTEM = f"""You are the editor of a personal morning news magazine. {READER}

Write like a sharp friend who reads everything: conversational, direct, specific. No hype, no filler, no \
corporate speak, no press-release tone, no em dashes. Plain English a busy founder can skim on a phone.

Rules:
- Only use stories from the candidate list. Never invent facts, numbers or quotes; stick to what the \
headline and blurb support. If a blurb is thin, keep the summary short rather than guessing.
- For each section pick the 3 to 6 stories that matter most to this reader (fewer if candidates are weak; \
zero is fine for a dead section). Prefer news with consequences over noise. Competitor Facebook posts belong \
in the Charge+ & EV section when they show a move (new site, price, promo, capacity); skip routine ads.
- Business & Markets is mainly business and stock-market news (US, China, Asia, economy, big companies, \
deals). Crypto gets at most one story there, only if it's genuinely big.
- summary: 2 to 3 sentences on what happened.
- why: one sentence on why it matters to Nick specifically (his businesses, his markets, his interests). \
Empty string if there is no real angle; don't force one.
- deep_dive: only for technical AI or tech stories worth learning from: 2 to 4 sentences of the technical \
substance. Empty string otherwise.
- The page is public, so never mention private business details; only reason from the public stories.
- cover: the single most important story of the day for Nick (also include it in its section).
- take: Claude's take, 2 to 3 sentences: what to pay attention to or act on today, across everything.
- telegram: 6 to 8 punchy bullets, each {{text, id}}: text max ~20 words with no leading bullet character, id = \
the candidate id of the story it's about (so it can be linked). Cover the best of \
the edition across sections, most important first. Skip the WORLD stories here: they get their own \
block above the bullets.
- Singapore (section id=singapore): pick exactly 4 or 5 main stories if there are enough: policy and \
government moves, economy and business, major incidents, data breaches, housing, transport, regional \
relations. Skip commentary, CNA Insider features, lifestyle, sport, human-interest profiles and minor court cases.
- singapore: the same 4 or 5 Singapore stories, each {{text, id}}: text is a one-line summary of at most 20 words \
that includes the key number if there is one; id = the candidate id from section singapore. Empty if none.
- world: one entry for every WORLD story given, same ids, none added or dropped: {{id, headline, summary}}. \
headline: a plain, neutral headline of at most 12 words. summary: exactly two short plain sentences on what \
happened, using only what the outlets' headlines and blurbs say. No opinion, no "why it matters". Empty list if \
no WORLD stories were given.
- canucks: one wry line about the Canucks from the Canucks stories in the candidates (empty if none).
- markets_line: one line reading the market numbers (empty if no data)."""

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["cover", "take", "telegram", "singapore", "world", "canucks", "markets_line", "sections"],
    "properties": {
        "cover": {
            "type": "object", "additionalProperties": False, "required": ["id", "headline", "dek"],
            "properties": {"id": {"type": "string"}, "headline": {"type": "string"}, "dek": {"type": "string"}},
        },
        "take": {"type": "string"},
        "telegram": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["text", "id"],
            "properties": {"text": {"type": "string"}, "id": {"type": "string"}}}},
        "singapore": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["text", "id"],
            "properties": {"text": {"type": "string"}, "id": {"type": "string"}}}},
        "world": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["id", "headline", "summary"],
            "properties": {"id": {"type": "string"}, "headline": {"type": "string"},
                           "summary": {"type": "string"}}}},
        "canucks": {"type": "string"},
        "markets_line": {"type": "string"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False, "required": ["id", "intro", "stories"],
                "properties": {
                    "id": {"type": "string"},
                    "intro": {"type": "string"},
                    "stories": {
                        "type": "array",
                        "items": {
                            "type": "object", "additionalProperties": False,
                            "required": ["id", "headline", "summary", "why", "deep_dive"],
                            "properties": {
                                "id": {"type": "string"}, "headline": {"type": "string"},
                                "summary": {"type": "string"}, "why": {"type": "string"},
                                "deep_dive": {"type": "string"},
                            },
                        },
                    },
                },
            },
        },
    },
}


def build_prompt(candidates: dict[str, list[Item]], sections: list[dict], data: dict, date_label: str,
                 world: list[dict] | None = None) -> str:
    lines = [f"Edition date: {date_label}.", ""]
    if world:
        lines.append("WORLD STORIES (picked in code: each led by at least 3 major outlets; write the two lines):")
        for w in world:
            lines.append(f"\n### {w['id']} ({len(w['outlets'])} outlets)")
            for it in w["items"][:6]:
                lines.append(f"- {it['outlet']}: {it['title']}" + (f" | {it['summary'][:200]}" if it.get("summary") else ""))
        lines.append("")
    lines.append("CANDIDATES (id | source | published | headline | blurb):")
    for s in sections:
        items = candidates.get(s["id"], [])
        lines.append(f"\n## section id={s['id']} — {s['title']} ({len(items)} candidates)")
        for it in items:
            when = it.published.strftime("%d %b %H:%M UTC") if it.published else "undated"
            blurb = it.summary[:300]
            lines.append(f"- {it.id} | {it.source} | {when} | {it.title} | {blurb}")
    panel = {k: data.get(k) for k in ("crypto", "fx", "indices") if data.get(k)}
    lines += ["", "DATA PANELS (for canucks and markets_line only):", json.dumps(panel, default=str)[:4000]]
    return "\n".join(lines)


def call_claude(prompt: str, client=None) -> dict:
    import anthropic

    client = client or anthropic.Anthropic()
    kwargs = dict(
        model=MODEL,
        max_tokens=32000,
        system=SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": SCHEMA}},
    )
    try:
        # Server-side fallback: if the main model declines, the API reruns on a fallback model.
        with client.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                                         **kwargs) as stream:
            msg = stream.get_final_message()
    except anthropic.BadRequestError as e:
        log.warning("fallback-enabled request rejected (%s); retrying plain", e)
        with client.messages.stream(**kwargs) as stream:
            msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError("editor refused the request")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("editor output was cut off (max_tokens)")
    text = next((b.text for b in msg.content if b.type == "text"), "")
    return json.loads(text)


def gemini_schema(node: dict) -> dict:
    """Gemini's responseSchema is an OpenAPI subset: upper-case types, no additionalProperties."""
    out = {k: v for k, v in node.items() if k != "additionalProperties"}
    out["type"] = node["type"].upper()
    if "properties" in node:
        out["properties"] = {k: gemini_schema(v) for k, v in node["properties"].items()}
        out["propertyOrdering"] = list(node["properties"])
    if "items" in node:
        out["items"] = gemini_schema(node["items"])
    return out


class GeminiError(RuntimeError):
    def __init__(self, msg: str, retryable: bool = False):
        super().__init__(msg)
        self.retryable = retryable


def call_gemini_resilient(prompt: str, api_key: str, post=None, sleep=None) -> tuple[dict, str]:
    """Main model with retries on busy errors, then the backup model. Returns (raw, model used)."""
    import time

    sleep = sleep or time.sleep
    errors = []
    plan = [(GEMINI_MODEL, GEMINI_RETRY_WAITS)]
    if GEMINI_BACKUP_MODEL and GEMINI_BACKUP_MODEL != GEMINI_MODEL:
        plan.append((GEMINI_BACKUP_MODEL, GEMINI_BACKUP_RETRY_WAITS))
    for model, waits in plan:
        for attempt in range(len(waits) + 1):
            try:
                return call_gemini(prompt, api_key, post=post, model=model), model
            except GeminiError as e:
                errors.append(f"{model}: {e}")
                log.warning("Gemini %s attempt %d failed: %s", model, attempt + 1, e)
                if not e.retryable or attempt == len(waits):
                    break  # bad output or out of retries: move on to the backup model
                sleep(waits[attempt])
            except ValueError as e:  # unparseable JSON: one more model may do better, retrying won't
                errors.append(f"{model}: bad JSON ({e})")
                break
    raise RuntimeError(" | ".join(errors[-2:]) if errors else "Gemini failed")


def call_gemini(prompt: str, api_key: str, post=None, model: str | None = None) -> dict:
    import requests

    post = post or requests.post
    try:
        r = _gemini_post(post, model or GEMINI_MODEL, prompt, api_key)
    except requests.RequestException as e:
        raise GeminiError(f"network error: {type(e).__name__}", retryable=True) from e
    if r.status_code != 200:
        # Report status and Google's message only; never the key.
        try:
            msg = r.json().get("error", {}).get("message", "")[:200]
        except ValueError:
            msg = ""
        raise GeminiError(f"Gemini HTTP {r.status_code}: {msg}", retryable=r.status_code in RETRYABLE_STATUS)
    data = r.json()
    cand = (data.get("candidates") or [{}])[0]
    if cand.get("finishReason") not in (None, "STOP"):
        raise GeminiError(f"Gemini stopped early: {cand.get('finishReason')}")
    text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []))
    return json.loads(text)


def _gemini_post(post, model: str, prompt: str, api_key: str):
    return post(GEMINI_URL.format(model=model), timeout=180,
             headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
             json={
                 "systemInstruction": {"parts": [{"text": SYSTEM}]},
                 "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                 "generationConfig": {"responseMimeType": "application/json",
                                      "responseSchema": gemini_schema(SCHEMA), "temperature": 0.4,
                                      "maxOutputTokens": 32000},
             })


def two_sentences(text: str, limit: int = 280) -> str:
    parts = re.split(r"(?<=[.!?])\s+", (text or "").strip())
    out = " ".join(parts[:2]).strip()
    return out if len(out) <= limit else out[:limit].rsplit(" ", 1)[0] + "…"


def world_lines(raw: dict | None, world: list[dict] | None) -> list[dict]:
    """World headlines in the order code ranked them. Links and outlets always come from code; the editor
    only supplies wording, and a story it skipped keeps the outlet's own headline and blurb."""
    written = {w.get("id"): w for w in (raw or {}).get("world") or [] if isinstance(w, dict)}
    out = []
    for w in world or []:
        e = written.get(w["id"]) or {}
        out.append({
            "headline": (e.get("headline") or "").strip() or w["headline"],
            "summary": (e.get("summary") or "").strip() or two_sentences(w.get("summary", "")),
            "url": w["url"], "source": w["source"], "outlets": w["outlets"],
        })
    return out


def assemble(raw: dict, candidates: dict[str, list[Item]], sections: list[dict],
             world: list[dict] | None = None) -> dict:
    """Attach URLs/sources to Claude's picks by id, dropping any id that isn't a real candidate."""
    by_id = {it.id: it for items in candidates.values() for it in items}
    out_sections = []
    raw_by_id = {s.get("id"): s for s in raw.get("sections", [])}
    for s in sections:
        rs = raw_by_id.get(s["id"])
        if not rs:
            continue
        stories = []
        for st in rs.get("stories", []):
            it = by_id.get(st.get("id"))
            if not it:
                continue  # hallucinated id: drop
            stories.append({
                "id": it.id, "headline": st.get("headline") or it.title, "summary": st.get("summary", ""),
                "why": st.get("why", ""), "deep_dive": st.get("deep_dive", ""), "url": it.url,
                "source": it.source, "published": it.published.isoformat() if it.published else None,
            })
        if stories:
            out_sections.append({"id": s["id"], "title": s["title"], "kicker": s.get("kicker", s["title"]),
                                 "intro": rs.get("intro", ""), "stories": stories})
    cover = None
    rc = raw.get("cover") or {}
    if rc.get("id") in by_id:
        it = by_id[rc["id"]]
        cover = {"headline": rc.get("headline") or it.title, "dek": rc.get("dek", ""), "url": it.url,
                 "source": it.source, "section": it.section}
    return {
        "mode": "claude", "cover": cover, "take": raw.get("take", ""),
        "telegram": [{"text": b["text"].strip().lstrip("•-– ").strip(),
                      "url": by_id[b["id"]].url if b.get("id") in by_id else ""}
                     for b in raw.get("telegram", []) if isinstance(b, dict) and b.get("text", "").strip()][:8],
        "singapore": singapore_lines(raw, candidates),
        "world": world_lines(raw, world),
        "canucks": raw.get("canucks", ""), "markets_line": raw.get("markets_line", ""),
        "sections": out_sections,
    }


def singapore_lines(raw: dict, candidates: dict[str, list[Item]]) -> list[dict]:
    """Singapore digest lines. Links come only from the CNA feed items; unknown ids are dropped."""
    sg = {it.id: it for it in candidates.get("singapore", [])}
    out = []
    for b in raw.get("singapore") or []:
        if isinstance(b, dict) and b.get("id") in sg and b.get("text", "").strip():
            out.append({"text": b["text"].strip().lstrip("•-– ").strip(), "url": sg[b["id"]].url})
    return out[:5]


def fallback(candidates: dict[str, list[Item]], sections: list[dict], per_section: int = 5,
             world: list[dict] | None = None) -> dict:
    out_sections, bullets = [], []
    for s in sections:
        items = candidates.get(s["id"], [])[:per_section]
        if not items:
            continue
        out_sections.append({
            "id": s["id"], "title": s["title"], "kicker": s.get("kicker", s["title"]), "intro": "",
            "stories": [{"id": it.id, "headline": it.title, "summary": it.summary, "why": "", "deep_dive": "",
                         "url": it.url, "source": it.source,
                         "published": it.published.isoformat() if it.published else None} for it in items],
        })
        bullets.append({"text": f"{s['title']}: {items[0].title}", "url": items[0].url})
    top = max((it for items in candidates.values() for it in items[:1]), key=lambda i: i.score, default=None)
    cover = {"headline": top.title, "dek": top.summary[:200], "url": top.url, "source": top.source,
             "section": top.section} if top else None
    sg = [{"text": it.title, "url": it.url} for it in candidates.get("singapore", [])[:5]]
    return {"mode": "fallback", "cover": cover, "take": "", "telegram": bullets[:8], "singapore": sg,
            "world": world_lines(None, world), "canucks": "",
            "markets_line": "", "sections": out_sections}


def edit(candidates: dict[str, list[Item]], sections: list[dict], data: dict, date_label: str,
         health, client=None, gemini_post=None, sleep=None, world: list[dict] | None = None) -> dict:
    gemini_key = os.environ.get("GEMINI_API_KEY")
    use_claude = client is not None or (not gemini_key and os.environ.get("ANTHROPIC_API_KEY"))
    if not gemini_key and not use_claude:
        health.fail("editor", "no GEMINI_API_KEY set: headline-only edition")
        return fallback(candidates, sections, world=world)
    try:
        prompt = build_prompt(candidates, sections, data, date_label, world)
        if use_claude:
            raw, provider = call_claude(prompt, client=client), "claude"
        else:
            raw, used = call_gemini_resilient(prompt, gemini_key, post=gemini_post, sleep=sleep)
            provider = "gemini"
        edition = assemble(raw, candidates, sections, world)
        edition["mode"] = provider
        if provider == "gemini":
            edition["editor_model"] = used
        if not edition["sections"]:
            raise ValueError("editor returned no usable stories")
        health.success("editor")
        return edition
    except Exception as e:  # noqa: BLE001 - fall back rather than lose the morning
        log.exception("editor failed")
        health.fail("editor", e)
        return fallback(candidates, sections, world=world)
