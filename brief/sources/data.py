"""Hard-data panels: weather, crypto, FX, indices, podcasts, sport scores. Each returns plain dicts."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import feedparser

from brief import http
from brief.sources.news import _entry_time, clean

WEATHER_CODES = {
    0: ("Clear", "☀️"), 1: ("Mostly clear", "🌤️"), 2: ("Partly cloudy", "⛅"), 3: ("Cloudy", "☁️"),
    45: ("Fog", "🌫️"), 48: ("Fog", "🌫️"), 51: ("Drizzle", "🌦️"), 53: ("Drizzle", "🌦️"), 55: ("Drizzle", "🌦️"),
    61: ("Light rain", "🌧️"), 63: ("Rain", "🌧️"), 65: ("Heavy rain", "🌧️"), 80: ("Showers", "🌦️"),
    81: ("Showers", "🌧️"), 82: ("Heavy showers", "⛈️"), 95: ("Thunderstorms", "⛈️"), 96: ("Thunderstorms", "⛈️"),
    99: ("Thunderstorms", "⛈️"),
}


def weather(places: list[dict]) -> list[dict]:
    out = []
    for p in places:
        d = http.fetch_json("https://api.open-meteo.com/v1/forecast", params={
            "latitude": p["lat"], "longitude": p["lon"], "timezone": "auto", "forecast_days": 1,
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
        })["daily"]
        code = int(d["weather_code"][0])
        label, icon = WEATHER_CODES.get(code, ("Mixed", "🌡️"))
        out.append({
            "name": p["name"], "hi": round(d["temperature_2m_max"][0]), "lo": round(d["temperature_2m_min"][0]),
            "rain": d["precipitation_probability_max"][0], "label": label, "icon": icon,
        })
    return out


def crypto(ids: list[str]) -> list[dict]:
    d = http.fetch_json("https://api.coingecko.com/api/v3/simple/price", params={
        "ids": ",".join(ids), "vs_currencies": "usd", "include_24hr_change": "true"})
    labels = {"bitcoin": "BTC", "ethereum": "ETH"}
    return [{"label": labels.get(i, i.upper()), "price": d[i]["usd"], "change": round(d[i].get("usd_24h_change") or 0, 2)}
            for i in ids if i in d]


def fx(pairs: list[str]) -> list[dict]:
    """Exchange rates for BASE/QUOTE pairs (e.g. SGD/USD = how many USD one SGD buys)."""
    d = http.fetch_json("https://open.er-api.com/v6/latest/USD")
    if d.get("result") != "success":
        raise http.FetchError(f"fx: {d.get('error-type', 'failed')}")
    rates = {**d["rates"], "USD": 1.0}
    out = []
    for pair in pairs:
        base, _, quote = pair.upper().partition("/")
        if base in rates and quote in rates:
            out.append({"label": f"{base}/{quote}", "price": rates[quote] / rates[base]})
    return out


def stooq(symbols: dict[str, str]) -> list[dict]:
    """Daily closes from stooq.com (free, delayed). Change = last close vs previous close."""
    out = []
    for sym, label in symbols.items():
        r = http.fetch("https://stooq.com/q/d/l/", params={"s": sym, "i": "d"})
        rows = [row for row in csv.DictReader(io.StringIO(r.text)) if row.get("Close") not in (None, "", "N/D")]
        if len(rows) < 2:
            raise http.FetchError(f"stooq {sym}: not enough data")
        last, prev = float(rows[-1]["Close"]), float(rows[-2]["Close"])
        out.append({"label": label, "price": last, "change": round((last / prev - 1) * 100, 2), "date": rows[-1]["Date"]})
    return out


def podcasts(feeds: list[dict]) -> list[dict]:
    out = []
    for f in feeds:
        parsed = feedparser.parse(http.fetch(f["url"]).content)
        if not parsed.entries:
            raise http.FetchError(f"podcast {f['name']}: empty feed")
        e = parsed.entries[0]
        when = _entry_time(e)
        out.append({"show": f["name"], "title": clean(e.get("title", ""), 160), "url": e.get("link", f["url"]),
                    "summary": clean(e.get("summary", ""), 240), "date": when.date().isoformat() if when else ""})
    return out


# ---------- sport (ESPN public JSON) ----------
ESPN = "https://site.api.espn.com/apis/site/v2/sports/{league}"


def _game(event: dict) -> dict:
    comp = (event.get("competitions") or [{}])[0]
    status = (event.get("status") or comp.get("status") or {}).get("type", {})
    teams = []
    for c in comp.get("competitors", []):
        team = c.get("team") or c.get("athlete") or {}
        score = c.get("score")
        if isinstance(score, dict):
            score = score.get("displayValue")
        teams.append({"name": team.get("shortDisplayName") or team.get("displayName", "?"),
                      "abbr": team.get("abbreviation", ""), "score": score, "home": c.get("homeAway") == "home",
                      "winner": bool(c.get("winner"))})
    teams.sort(key=lambda t: t["home"])  # away first, home second
    return {"name": event.get("shortName") or event.get("name", ""), "date": event.get("date", ""),
            "completed": bool(status.get("completed")), "status": status.get("shortDetail") or status.get("description", ""),
            "teams": teams}


def _parse_dt(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def scoreboard(league: str, label: str, now: datetime) -> dict:
    """Results from the last ~36h and games in the next ~24h, deduped across two date queries."""
    seen, results, upcoming = set(), [], []
    for days_back in (1, 0):
        day = (now.astimezone(ZoneInfo("America/New_York")) - timedelta(days=days_back)).strftime("%Y%m%d")
        params = None if league.startswith("racing") else {"dates": day}
        d = http.fetch_json(f"{ESPN.format(league=league)}/scoreboard", params=params)
        for ev in d.get("events", []):
            if ev.get("id") in seen:
                continue
            seen.add(ev.get("id"))
            g = _game(ev)
            when = _parse_dt(g["date"])
            if g["completed"] and (when is None or now - when < timedelta(hours=40)):
                results.append(g)
            elif not g["completed"] and (when is None or timedelta(hours=-3) < when - now < timedelta(hours=30)):
                upcoming.append(g)
        if league.startswith("racing"):
            break
    return {"label": label, "results": results[:8], "upcoming": upcoming[:6]}


def _won(game: dict, abbr: str) -> bool:
    return any(t["abbr"].upper() == abbr.upper() and t["winner"] for t in game["teams"])


def team(league: str, abbr: str, name: str, now: datetime) -> dict:
    """Last result, next game, record and last-5 form for the favourite team."""
    d = http.fetch_json(f"{ESPN.format(league=league)}/teams/{abbr.lower()}/schedule")
    games = [_game(e) for e in d.get("events", [])]
    done = [g for g in games if g["completed"]]
    upcoming = [g for g in games if not g["completed"]
                and (_parse_dt(g["date"]) or now) >= now - timedelta(hours=3)]
    record = (d.get("team") or {}).get("recordSummary", "")
    last = done[-1] if done else None
    return {
        "name": name, "record": record, "last": last,
        "last_result": ("W" if _won(last, abbr) else "L") if last else "",
        "next": upcoming[0] if upcoming else None,
        "form": "".join("W" if _won(g, abbr) else "L" for g in done[-5:]),
    }


def collect_data(cfg: dict, health, now: datetime | None = None) -> dict:
    """Run every data panel; a failing panel is recorded in health and left out."""
    now = now or datetime.now(timezone.utc)
    dc = cfg.get("data", {})
    out: dict = {"sports": []}
    jobs = {
        "weather": lambda: weather(dc.get("weather", [])),
        "crypto": lambda: crypto(dc.get("crypto", [])),
        "fx": lambda: fx(dc.get("fx_pairs", [])),
        "indices": lambda: stooq(dc.get("stooq", {})),
        "podcasts": lambda: podcasts(dc.get("podcasts", [])),
    }
    for key, job in jobs.items():
        try:
            out[key] = job()
            health.success(f"data:{key}")
        except Exception as e:  # noqa: BLE001 - one bad panel must not kill the brief
            out[key] = []
            health.fail(f"data:{key}", e)
    sp = dc.get("sports", {})
    fav = sp.get("favourite_team")
    if fav:
        try:
            out["team"] = team(fav["league"], fav["abbr"], fav["name"], now)
            health.success("data:team")
        except Exception as e:  # noqa: BLE001
            out["team"] = None
            health.fail("data:team", e)
    for sb in sp.get("scoreboards", []):
        try:
            board = scoreboard(sb["league"], sb["label"], now)
            if board["results"] or board["upcoming"]:
                out["sports"].append(board)
            health.success(f"data:{sb['label']}")
        except Exception as e:  # noqa: BLE001
            health.fail(f"data:{sb['label']}", e)
    return out
