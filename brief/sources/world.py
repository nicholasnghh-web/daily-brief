"""World headlines: the stories several big outlets all lead with this morning.

Everything here is plain code, no model: read each outlet's own top-stories feed, keep the first
few items (what the outlet puts near the top), group items about the same story across outlets,
and keep a story only if at least `min_outlets` different outlets have it. The editor only writes
the two plain lines for each story; the link is always a real article from one of the outlets' feeds.

Usage: python -m brief.sources.world   # prints today's matches (no site, no Telegram)
"""
from __future__ import annotations

import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import feedparser

from brief import http
from brief.sources.news import clean

log = logging.getLogger(__name__)

STOP = set("""
a an the and or but if of in on at to for from by with without into onto over under after before about
as is are was were be been being has have had do does did will would could should may might can not no
new says said say amid after against over more most than then this that these those it its his her their
they them he she we you i our your who what when where why how which while also just still up down out off
year years day days week weeks month time first last two three four five one six seven eight nine ten
live latest update updates news report reports video watch photos analysis opinion explained what's
here there all any some many much other another next back get gets make makes take takes set sets
""".split())

# Different words for the same place or people, so "Russian strikes" and "Russia attack" match.
ALIASES = {
    "russian": "russia", "russians": "russia", "moscow": "russia", "kremlin": "russia",
    "ukrainian": "ukraine", "ukrainians": "ukraine", "kyiv": "ukraine", "kiev": "ukraine",
    "israeli": "israel", "israelis": "israel", "palestinian": "palestine", "palestinians": "palestine",
    "gazans": "gaza", "chinese": "china", "beijing": "china", "american": "us", "americans": "us",
    "u.s.": "us", "usa": "us", "washington": "us", "british": "uk", "britain": "uk", "london": "uk",
    "iranian": "iran", "tehran": "iran", "indian": "india", "japanese": "japan", "tokyo": "japan",
    "korean": "korea", "seoul": "korea", "pyongyang": "korea", "french": "france", "paris": "france",
    "german": "germany", "berlin": "germany", "syrian": "syria", "lebanese": "lebanon",
    "taiwanese": "taiwan", "taipei": "taiwan", "european": "eu", "europe": "eu", "brussels": "eu",
    "cuban": "cuba", "cubans": "cuba", "havana": "cuba", "venezuelan": "venezuela", "mexican": "mexico", "canadian": "canada", "thai": "thailand",
    "cambodian": "cambodia", "vietnamese": "vietnam", "indonesian": "indonesia", "philippine": "philippines",
    "filipino": "philippines", "pakistani": "pakistan", "afghan": "afghanistan", "turkish": "turkey",
    "saudi": "saudi", "emirati": "uae", "sudanese": "sudan", "nigerian": "nigeria", "egyptian": "egypt",
    "killed": "kill", "kills": "kill", "killing": "kill", "dead": "kill", "deaths": "kill", "death": "kill",
    "strikes": "strike", "struck": "strike", "attacks": "attack", "attacked": "attack",
    "talks": "talk", "ceasefire": "truce", "truce": "truce", "elections": "election", "votes": "vote",
    "tariffs": "tariff", "quake": "earthquake", "floods": "flood", "flooding": "flood",
}

# Celebrity and sport: left out unless nearly everyone leads with it.
SOFT_WORDS = re.compile(
    r"\b(celebrit\w*|actor|actress|singer|rapper|pop star|kardashian|royal baby|oscars?|grammys?|"
    r"box office|premier league|champions league|nba|nfl|nhl|f1|formula 1|world cup|olympic\w*|"
    r"tennis|golf|cricket|football|soccer|transfer)\b", re.I)


@dataclass
class Entry:
    outlet: str
    title: str
    url: str
    summary: str
    rank: int                       # 0 = the outlet's top story
    link_ok: bool = True            # False for redirect links (e.g. Google News) we never link to
    tokens: set = field(default_factory=set)
    title_tokens: set = field(default_factory=set)


def _norm(word: str) -> str:
    w = word.lower().strip(".'’\"-")
    if re.fullmatch(r"(?:[a-z]\.){2,}[a-z]?", w + "."):
        w = w.replace(".", "")          # U.S. -> us, U.K. -> uk
    w = re.sub(r"['’]s$", "", w)
    w = ALIASES.get(w, w)
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        w = ALIASES.get(w[:-1], w[:-1])
    return w


def tokens(text: str) -> set[str]:
    out = set()
    for raw in re.findall(r"[A-Za-z][A-Za-z.'’\-]*", text or ""):
        w = _norm(raw)
        if len(w) >= 3 and w not in STOP or w in ("us", "uk", "eu", "un"):
            out.add(w)
    return out


def strip_outlet_suffix(title: str) -> str:
    """Google News titles end with ' - Reuters'; drop that."""
    return re.sub(r"\s+[-–|]\s+(Reuters|AP News|The Associated Press|Associated Press)$", "", title).strip()


def fetch_outlet(feed: dict, top_n: int) -> list[Entry]:
    parsed = feedparser.parse(http.fetch(feed["url"]).content)
    via_google = "news.google.com" in feed["url"]
    out = []
    for e in parsed.entries:
        title, link = clean(e.get("title", ""), 220), (e.get("link") or "").strip()
        if not title or not link.startswith("http"):
            continue
        if via_google:
            title = strip_outlet_suffix(title)
        summary = clean(e.get("summary", ""), 400)
        if via_google:
            summary = ""            # Google's blurb is just the headline again
        out.append(Entry(outlet=feed["name"], title=title, url=link, summary=summary, rank=len(out),
                         link_ok=not via_google))
        if len(out) >= top_n:
            break
    if not out:
        raise http.FetchError(f"world {feed['name']}: empty feed")
    return out


def similarity(a: Entry, b: Entry, idf: dict[str, float]) -> float:
    """Weighted overlap of the two items' words, rare words counting more. 0 to 1."""
    shared = a.tokens & b.tokens
    if not (a.title_tokens & b.title_tokens):
        return 0.0                  # must share at least one headline word
    w = lambda s: sum(idf.get(t, 1.0) for t in s)   # noqa: E731
    denom = min(w(a.tokens), w(b.tokens))
    return w(shared) / denom if denom else 0.0


def cluster(entries: list[Entry], threshold: float = 0.3) -> list[list[Entry]]:
    """Group items about the same story. An item joins a story if it's close to that story's first
    item, or close on average to all its items, and only one item per outlet joins each story."""
    n = len(entries) or 1
    df: dict[str, int] = {}
    for e in entries:
        for t in e.tokens:
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log(1 + n / c) for t, c in df.items()}
    stories: list[list[Entry]] = []
    for e in sorted(entries, key=lambda x: x.rank):  # top stories seed the groups
        best, best_sim = None, 0.0
        for s in stories:
            if any(m.outlet == e.outlet for m in s):
                continue
            seed = similarity(e, s[0], idf)
            mean = sum(similarity(e, m, idf) for m in s) / len(s)
            sim = max(seed, mean)
            if sim >= threshold and sim > best_sim:
                best, best_sim = s, sim
        if best is not None:
            best.append(e)
        else:
            stories.append([e])
    return merge(stories, idf)


def core(story: list[Entry]) -> set[str]:
    """Words most of a group's headlines share: what the story is about."""
    if len(story) == 1:
        return set(story[0].title_tokens)
    counts: dict[str, int] = {}
    for e in story:
        for t in e.title_tokens:
            counts[t] = counts.get(t, 0) + 1
    need = max(2, (len(story) + 1) // 2)
    return {t for t, c in counts.items() if c >= need}


def merge(stories: list[list[Entry]], idf: dict[str, float], threshold: float = 0.5) -> list[list[Entry]]:
    """Join groups that are the same story told from two angles (an outlet can carry it twice,
    e.g. a main report and an explainer, which the first pass keeps apart). Groups are compared by
    their core words, not every word, so one busy name (say, Trump) can't chain separate stories."""
    w = lambda s: sum(idf.get(t, 1.0) for t in s)   # noqa: E731
    stories = [list(s) for s in stories]
    changed = True
    while changed:
        changed = False
        cores = [core(s) for s in stories]
        for i in range(len(stories)):
            for j in range(i + 1, len(stories)):
                shared = cores[i] & cores[j]
                denom = min(w(cores[i]), w(cores[j]))
                if len(shared) >= 2 and denom and w(shared) / denom >= threshold:
                    stories[i] += stories.pop(j)
                    changed = True
                    break
            if changed:
                break
    return stories


def clean_url(url: str) -> str:
    """Drop tracking bits (utm_*, at_*) so the link is the plain article address."""
    base, _, query = url.partition("?")
    keep = [kv for kv in query.split("&") if kv and not re.match(r"(utm_|at_|cmpid|ftag|smid)", kv)]
    return base + ("?" + "&".join(keep) if keep else "")


def link_alive(url: str) -> bool:
    """True if the article answers (any status below 400). Paywalls still answer, which is fine."""
    import requests

    try:
        r = requests.get(url, timeout=15, allow_redirects=True, stream=True,
                         headers={"User-Agent": "Mozilla/5.0 (MorningEdition link check)"})
        r.close()
        return r.status_code < 400
    except requests.RequestException:
        return False


def pick_link(story: list[Entry], prefer: list[str], check=None) -> Entry | None:
    """The article to link: a real article from the preferred outlet order, never a redirect link,
    and (when a checker is given) one that actually opens."""
    order = {name: i for i, name in enumerate(prefer)}
    # A straight news report beats an explainer, a photo gallery or a live page.
    soft = lambda t: bool(re.match(r"(why|how|what|who|photos?|watch|live|replay|analysis|opinion)\b", t, re.I)  # noqa: E731
                          or t.rstrip().endswith("?")
                          or re.search(r"\b(what (we|to) know|takeaways?|explained|in pictures|reacts?)\b", t, re.I))
    for e in sorted((e for e in story if e.link_ok),
                    key=lambda e: (soft(e.title), e.rank > 3, order.get(e.outlet, len(order)), e.rank)):
        if check is None or check(e.url):
            return e
        log.warning("world: %s link didn't open, trying the next outlet: %s", e.outlet, e.url)
    return None


def tidy_headline(title: str) -> str:
    return re.sub(r"^(live( updates)?|watch|breaking)\s*[:|-]\s*", "", title, flags=re.I).strip()


def find_stories(by_outlet: dict[str, list[Entry]], *, min_outlets: int = 3, max_stories: int = 5,
                 prefer: list[str] | None = None, yesterday: list[str] | None = None,
                 threshold: float = 0.3, check=None) -> list[dict]:
    """Stories that at least `min_outlets` outlets carry near the top, most widely carried first."""
    entries = []
    for items in by_outlet.values():
        for e in items:
            e.title_tokens = tokens(e.title)
            e.tokens = e.title_tokens | tokens(e.summary[:240])
            entries.append(e)
    prefer = prefer or list(by_outlet)
    old = [tokens(h) for h in (yesterday or [])]
    found = []
    for story in cluster(entries, threshold):
        outlets = {e.outlet for e in story}
        if len(outlets) < min_outlets:
            continue
        text = " ".join(e.title for e in story)
        if SOFT_WORDS.search(text) and len(outlets) < max(min_outlets + 2, len(by_outlet) * 2 // 3):
            continue                # celebrity/sport: only if it's truly everywhere
        words = set().union(*(e.title_tokens for e in story))
        if any(len(words & o) >= max(3, len(o) * 0.6) for o in old if o):
            # Same headline words as yesterday's story: only keep it if the outlets moved it to the top.
            if min(e.rank for e in story) > 0:
                continue
        lead = pick_link(story, prefer, check)
        if not lead:
            continue
        found.append({
            "id": f"w{len(found) + 1}",
            "headline": tidy_headline(lead.title), "summary": lead.summary or next((e.summary for e in story if e.summary), ""),
            "url": clean_url(lead.url), "source": lead.outlet,
            "outlets": sorted(outlets), "best_rank": min(e.rank for e in story),
            "items": [{"outlet": e.outlet, "title": e.title, "summary": e.summary[:240], "rank": e.rank}
                      for e in sorted(story, key=lambda x: x.rank)],
        })
    found.sort(key=lambda s: (-len(s["outlets"]), s["best_rank"]))
    found = found[:max_stories]
    for i, s in enumerate(found, 1):
        s["id"] = f"w{i}"
    return found


def fetch_all(cfg: dict, health, workers: int = 8) -> dict[str, list[Entry]]:
    wc = cfg.get("world") or {}
    top_n = int(wc.get("top_n", 10))

    def run(feed):
        try:
            return feed, fetch_outlet(feed, top_n), None
        except Exception as e:  # noqa: BLE001 - one dead feed must not stop the rest
            return feed, [], e

    by_outlet: dict[str, list[Entry]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for feed, items, err in pool.map(run, wc.get("outlets") or []):
            if err is None:
                health.success(f"world:{feed['name']}")
                by_outlet[feed["name"]] = items
            else:
                health.fail(f"world:{feed['name']}", err)
    return by_outlet


def collect(cfg: dict, health, yesterday: list[str] | None = None, workers: int = 8) -> list[dict]:
    wc = cfg.get("world") or {}
    feeds = wc.get("outlets") or []
    if not feeds:
        return []
    by_outlet = fetch_all(cfg, health, workers)
    min_outlets = int(wc.get("min_outlets", 3))
    if len(by_outlet) < min_outlets:
        health.fail("world", f"only {len(by_outlet)} outlets reachable")
        return []
    return find_stories(by_outlet, min_outlets=min_outlets, max_stories=int(wc.get("max_stories", 5)),
                        prefer=[f["name"] for f in feeds], yesterday=yesterday,
                        threshold=float(wc.get("threshold", 0.3)), check=link_alive)


if __name__ == "__main__":  # dry run: python -m brief.sources.world
    import json

    from brief import config
    from brief.models import Health

    logging.basicConfig(level=logging.INFO)
    h = Health()
    cfg = config.load()
    raw = fetch_all(cfg, h)
    print("RAW " + json.dumps({o: [[e.title, e.summary, e.url, e.rank, e.link_ok] for e in v] for o, v in raw.items()},
                              ensure_ascii=False))
    stories = collect(cfg, h)
    for s in stories:
        print(f"{s['id']}  {len(s['outlets'])} outlets  {s['headline']}  [{s['source']}] {s['url']}")
        for it in s["items"]:
            print(f"      #{it['rank'] + 1} {it['outlet']}: {it['title']}")
    print(json.dumps(h.to_dict()))
