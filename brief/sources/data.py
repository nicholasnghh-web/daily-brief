"""Hard-data panels: weather, crypto, FX, indices, podcasts, sport scores. Each returns plain dicts."""
from __future__ import annotations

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


def indices(symbols: dict[str, str]) -> list[dict]:
    """Daily closes from Yahoo Finance's public chart API. Change = last close vs previous close."""
    out = []
    for sym, label in symbols.items():
        d = http.fetch_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                            params={"range": "5d", "interval": "1d"})
        res = (d.get("chart", {}).get("result") or [None])[0]
        if not res:
            raise http.FetchError(f"indices {sym}: no data")
        closes = [c for c in res["indicators"]["quote"][0].get("close", []) if c is not None]
        if len(closes) < 2:
            raise http.FetchError(f"indices {sym}: not enough data")
        last, prev = closes[-1], closes[-2]
        out.append({"label": label, "price": last, "change": round((last / prev - 1) * 100, 2)})
    return out


def headlines(feed: dict, n: int = 5) -> dict:
    """Top n headlines from one outlet, in the outlet's own order."""
    parsed = feedparser.parse(http.fetch(feed["url"]).content)
    items = [{"title": clean(e.get("title", ""), 180), "url": e.get("link", "")}
             for e in parsed.entries if e.get("title") and e.get("link")][:n]
    if not items:
        raise http.FetchError(f"headlines {feed['name']}: empty feed")
    return {"outlet": feed["name"], "items": items}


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


# ---------- sport (TheSportsDB free API) ----------
SPORTSDB = "https://www.thesportsdb.com/api/v1/json/3"
PP = ZoneInfo("Asia/Phnom_Penh")


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _event_time(ev: dict) -> datetime | None:
    ts = ev.get("strTimestamp")
    if ts:
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    if ev.get("dateEvent"):
        try:
            return datetime.fromisoformat(f"{ev['dateEvent']}T{ev.get('strTime') or '00:00:00'}"[:19]).replace(
                tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _game(ev: dict) -> dict:
    hs, as_ = _int(ev.get("intHomeScore")), _int(ev.get("intAwayScore"))
    completed = hs is not None and as_ is not None
    when = _event_time(ev)
    teams = []
    if ev.get("strHomeTeam") and ev.get("strAwayTeam"):
        teams = [
            {"name": ev["strAwayTeam"], "abbr": ev["strAwayTeam"].split()[-1], "score": as_, "home": False,
             "winner": completed and as_ > hs},
            {"name": ev["strHomeTeam"], "abbr": ev["strHomeTeam"].split()[-1], "score": hs, "home": True,
             "winner": completed and hs > as_},
        ]
    status = "Final" if completed else (when.astimezone(PP).strftime("%a %-d %b %H:%M") + " PP" if when else "")
    name = (f"{ev['strAwayTeam']} @ {ev['strHomeTeam']}" if teams else ev.get("strEvent", ""))
    return {"name": name, "date": when.isoformat() if when else "", "completed": completed, "status": status,
            "teams": teams}


def _parse_dt(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def scoreboard(league_id: int, label: str, now: datetime) -> dict:
    """Recent results (last ~3 days) and upcoming games (next ~2 days) for a league."""
    past = http.fetch_json(f"{SPORTSDB}/eventspastleague.php", params={"id": league_id}).get("events") or []
    nxt = http.fetch_json(f"{SPORTSDB}/eventsnextleague.php", params={"id": league_id}).get("events") or []
    results, upcoming = [], []
    for ev in past:
        g, when = _game(ev), _event_time(ev)
        if when is None or now - when < timedelta(days=3):
            results.append(g)
    for ev in nxt:
        g, when = _game(ev), _event_time(ev)
        if when is None or timedelta(hours=-3) < when - now < timedelta(days=2):
            upcoming.append(g)
    results.sort(key=lambda g: g["date"], reverse=True)
    upcoming.sort(key=lambda g: g["date"])
    return {"label": label, "results": results[:8], "upcoming": upcoming[:6]}


def _won(game: dict, name: str) -> bool:
    return any(t["name"] == name and t["winner"] for t in game["teams"])


def team(name: str, now: datetime) -> dict:
    """Last result, next game and recent form for the favourite team."""
    found = http.fetch_json(f"{SPORTSDB}/searchteams.php", params={"t": name}).get("teams") or []
    if not found:
        raise http.FetchError(f"team not found: {name}")
    tid = found[0]["idTeam"]
    last = http.fetch_json(f"{SPORTSDB}/eventslast.php", params={"id": tid}).get("results") or []
    nxt = http.fetch_json(f"{SPORTSDB}/eventsnext.php", params={"id": tid}).get("events") or []
    done = sorted((_game(e) for e in last), key=lambda g: g["date"])
    done = [g for g in done if g["completed"]]
    upcoming = sorted((_game(e) for e in nxt), key=lambda g: g["date"])
    lastg = done[-1] if done else None
    return {
        "name": name, "record": "", "last": lastg,
        "last_result": ("W" if _won(lastg, name) else "L") if lastg else "",
        "next": upcoming[0] if upcoming else None,
        "form": "".join("W" if _won(g, name) else "L" for g in done[-5:]),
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
        "indices": lambda: indices(dc.get("indices", {})),
        "podcasts": lambda: podcasts(dc.get("podcasts", [])),
    }
    for key, job in jobs.items():
        try:
            out[key] = job()
            health.success(f"data:{key}")
        except Exception as e:  # noqa: BLE001 - one bad panel must not kill the brief
            out[key] = []
            health.fail(f"data:{key}", e)
    out["headlines"] = []
    for feed in dc.get("headlines", []):
        try:
            out["headlines"].append(headlines(feed))
            health.success(f"headlines:{feed['name']}")
        except Exception as e:  # noqa: BLE001
            health.fail(f"headlines:{feed['name']}", e)
    sp = dc.get("sports", {})
    fav = sp.get("favourite_team")
    if fav:
        try:
            out["team"] = team(fav["name"], now)
            health.success("data:team")
        except Exception as e:  # noqa: BLE001
            out["team"] = None
            health.fail("data:team", e)
    for sb in sp.get("scoreboards", []):
        try:
            board = scoreboard(sb["id"], sb["label"], now)
            if board["results"] or board["upcoming"]:
                out["sports"].append(board)
            health.success(f"data:{sb['label']}")
        except Exception as e:  # noqa: BLE001
            health.fail(f"data:{sb['label']}", e)
    return out
