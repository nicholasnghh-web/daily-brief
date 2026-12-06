from datetime import timedelta

from brief import score
from brief.models import Item

SECTION = {"id": "ev", "max_age_hours": 48, "max_candidates": 3,
           "keywords": {"high": ["cambodia", "charging"], "normal": ["china"]}}


def item(title, hours_ago, now, url=None, weight=1.0, summary=""):
    return Item(section="ev", title=title, url=url or f"https://x/{title}", source="T",
                published=now - timedelta(hours=hours_ago), weight=weight, summary=summary)


def test_relevant_and_fresh_ranks_higher(now):
    a = item("Cambodia charging hub opens", 2, now)
    b = item("Generic car story", 2, now)
    c = item("Cambodia charging hub opens", 40, now, url="https://x/old")
    ranked = score.rank_section([b, c, a], SECTION, now, [])
    assert ranked[0] is a
    assert a.score > b.score


def test_stale_blocked_seen_dropped(now):
    stale = item("Cambodia charging", 100, now)
    bad = item("Luxury yacht charging", 1, now)
    seen = item("Cambodia charging seen", 1, now, url="https://seen")
    ok = item("China charging", 1, now)
    out = score.rank_section([stale, bad, seen, ok], SECTION, now, ["luxury yacht"], {"https://seen"})
    assert out == [ok]


def test_dedupe_keeps_best_copy(now):
    weak = item("BYD unveils megawatt charging network in Cambodia", 1, now, url="https://a")
    strong = item("BYD unveils megawatt charging network in Cambodia today", 1, now, url="https://b", weight=2)
    out = score.rank_section([weak, strong], SECTION, now, [])
    assert out == [strong]


def test_max_candidates_respected(now):
    topics = ["Tesla cuts prices", "Vietnam grid upgrade", "Charger maker IPO", "Fleet operator deal",
              "Battery recycling plant", "Bus electrification tender", "Solar canopy pilot", "Tariff review",
              "Scooter swap startup", "Highway corridor plan"]
    items = [item(t, 1, now) for t in topics]
    assert len(score.rank_section(items, SECTION, now, [])) == 3


def test_undated_kept_and_future_dropped(now):
    undated = Item(section="ev", title="Undated charging", url="https://u", source="T")
    future = item("From the future", -24, now)
    out = score.rank_section([undated, future], SECTION, now, [])
    assert out == [undated]


def test_keyword_score_caps():
    it = Item(section="ev", title="cambodia charging " * 10, url="u", source="s")
    assert score.keyword_score(it, {"high": ["cambodia", "charging", "a", "b", "c", "d"]}) <= 14


def test_similar_needs_real_overlap():
    assert score.similar("BYD unveils megawatt charging network in Cambodia",
                         "BYD unveils megawatt charging network in Cambodia today")
    assert not score.similar("Canucks lose to Oilers", "Canucks beat Flames")
    assert not score.similar("", "anything")
