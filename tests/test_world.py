import json

from brief.models import Health
from brief.sources import world
from brief.sources.world import Entry
from tests.conftest import FIX

# The outlets' real top stories on the morning of 29 Dec 2026 (14 outlets, first 10 items each).
RAW = json.loads((FIX / "world_20261229.json").read_text(encoding="utf-8"))
PREFER = list(RAW)


def morning():
    return {o: [Entry(outlet=o, title=t, summary=s, url=u, rank=r, link_ok=ok) for t, s, u, r, ok in v]
            for o, v in RAW.items()}


def found(**kw):
    return world.find_stories(morning(), prefer=PREFER, **kw)


def test_real_morning_picks_the_stories_everyone_leads_with():
    stories = found()
    heads = " | ".join(s["headline"] for s in stories)
    assert len(stories) == 5
    for must in ("Cuba", "Hasina", "chip", "Finland"):
        assert must in heads
    assert all(len(s["outlets"]) >= 3 for s in stories)
    assert [s["id"] for s in stories] == ["w1", "w2", "w3", "w4", "w5"]


def test_one_story_told_many_ways_is_one_story():
    stories = found()
    assert sum("Cuba" in s["headline"] for s in stories) == 1
    cuba = next(s for s in stories if "Cuba" in s["headline"])
    assert len(cuba["outlets"]) >= 10 and cuba is stories[0]       # most widely carried goes first


def test_links_are_real_articles_never_google_redirects():
    for s in found():
        assert s["source"] not in ("Reuters", "AP")                   # they come via Google News
        assert s["url"].startswith("https://") and "news.google.com" not in s["url"]
        assert "utm_" not in s["url"] and "at_medium" not in s["url"]


def test_straight_report_linked_over_explainer():
    cuba = found()[0]
    assert not cuba["headline"].endswith("?") and not cuba["headline"].lower().startswith(("why", "five"))


def test_stricter_bar_means_fewer_stories():
    assert len(found(min_outlets=6)) < len(found())
    assert all(len(s["outlets"]) >= 6 for s in found(min_outlets=6))


def test_dead_link_falls_to_the_next_outlet():
    s = found(check=lambda u: "bbc.co" not in u)
    assert all(x["source"] != "BBC" for x in s) and len(s) == 5


def test_yesterdays_story_left_out_unless_it_is_still_a_top_story():
    y = ["Putin admits Russian missile crossed into Finland"]
    assert any("Finland" in s["headline"] for s in found(yesterday=y))   # still #1 at DW and Sky: kept
    by = morning()
    for items in by.values():
        for e in items:
            if "Finland" in e.title:
                e.rank += 3
    again = world.find_stories(by, prefer=PREFER, yesterday=y)
    assert not any("Finland" in s["headline"] for s in again)


def test_one_or_two_outlets_is_not_enough():
    by = {"A": [Entry("A", "Volcano erupts in Iceland town of Grindavik", "https://a/1", "", 0)],
          "B": [Entry("B", "Iceland volcano erupts near Grindavik", "https://b/1", "", 0)],
          "C": [Entry("C", "Markets steady before Fed meeting", "https://c/1", "", 0)]}
    assert world.find_stories(by, prefer=["A", "B", "C"]) == []


def test_collect_needs_three_outlets_reachable(monkeypatch):
    cfg = {"world": {"outlets": [{"name": "A", "url": "x"}, {"name": "B", "url": "y"}]}}
    monkeypatch.setattr(world, "fetch_outlet", lambda feed, top_n: (_ for _ in ()).throw(RuntimeError("down")))
    h = Health()
    assert world.collect(cfg, h) == []
    assert "world:A" in h.failed and "world" in h.failed


def test_small_helpers():
    assert world.tidy_headline("Live Updates: Trump warns Cuba") == "Trump warns Cuba"
    assert world.strip_outlet_suffix("Cuba says US strikes illegal - Reuters") == "Cuba says US strikes illegal"
    assert world.clean_url("https://x/a?at_medium=RSS&at_campaign=rss") == "https://x/a"
    assert world.clean_url("https://x/a?id=7&utm_source=t") == "https://x/a?id=7"
    assert {"us", "uk", "cuba", "russia"} <= world.tokens("U.S. and U.K. strike Cuban sites, Russian anger")
