from brief.sources import world
from brief.sources.world import Entry


def E(outlet, title, rank, summary="", link_ok=True):
    slug = outlet.lower().replace(" ", "")
    return Entry(outlet=outlet, title=title, url=f"https://{slug}.example/{rank}?utm_source=rss&id=7",
                 summary=summary, rank=rank, link_ok=link_ok)


# Real headlines from 29 Dec 2026, plus filler so word weights look like a real morning.
def morning():
    rows = [
        ("BBC", "Ousted PM Sheikh Hasina vows to try again after failed attempt to return to Bangladesh", 0),
        ("Sky News", "Ousted PM vows to try again after failed attempt to return to Bangladesh", 1),
        ("AP", "Bangladesh bars former Prime Minister Sheikh Hasina's return as deadly violence erupts", 3),
        ("Al Jazeera", "What difficulties does Sheikh Hasina pose for Bangladesh and India?", 5),
        ("BBC", "Trump says he will not sign bill that puts tight limits on AI chip exports", 1),
        ("Sky News", "Trump refuses to sign AI chip export bill - as he calls Taiwan part of China", 2),
        ("Bloomberg", "Trump to Let China Chip Curbs Become Law, Risking Trade Ties", 2),
        ("CNBC", "Trump says he will let export control bill become law without his signature", 5),
        ("DW", "Putin 'apologizes' to Finland for Russian missile incursion", 0),
        ("Sky News", "Putin admits Russian missile crossed into Finland", 0),
        ("CNA", "Russia's Putin admits Finland missile incursion, blames technical fault", 2),
        ("New York Times", "Live Updates: Trump Claims U.S. Faced 'Direct' Threat While Warning Cuba's Leaders", 0),
        ("CNBC", "Trump says Cuba posed 'direct threat to our homeland' after US strikes", 1),
        ("AP", "Here's what to know about the US military strikes on Cuba", 0),
        ("CNA", "Cuba calls for emergency meeting of UN Security Council after US strikes", 0),
        ("AP", "Cuba's president says US strikes on Cuba violate international law", 2),
        # one outlet only: must not appear
        ("BBC", "Storm Gerrit brings flooding to northern England", 4),
        ("Al Jazeera", "Sudan army retakes key town from RSF", 1),
        # two outlets only: must not appear
        ("DW", "Germany's coalition agrees budget deal", 3),
        ("France 24", "German coalition reaches budget agreement", 4),
        # sport everywhere-ish but only 3 outlets: left out
        ("BBC", "Premier League: Arsenal beat Chelsea to go top", 6),
        ("Sky News", "Arsenal beat Chelsea in Premier League thriller", 7),
        ("CNBC", "Arsenal top Premier League after Chelsea win", 8),
    ]
    by = {}
    for o, t, r in rows:
        by.setdefault(o, []).append(E(o, t, r, link_ok=o != "AP"))
    return by


PREFER = ["BBC", "Al Jazeera", "CNA", "DW", "France 24", "Sky News", "New York Times", "Bloomberg", "CNBC", "AP"]


def test_only_stories_three_outlets_lead_with():
    found = world.find_stories(morning(), min_outlets=3, max_stories=5, prefer=PREFER)
    heads = [s["headline"] for s in found]
    assert len(found) == 4
    assert any("Hasina" in h for h in heads) and any("chip" in h for h in heads)
    assert any("Finland" in h for h in heads) and any("Cuba" in h for h in heads)
    assert not any("Gerrit" in h or "Sudan" in h or "budget" in h or "Arsenal" in h for h in heads)


def test_same_story_from_two_angles_is_one_story():
    found = world.find_stories(morning(), prefer=PREFER)
    cuba = [s for s in found if "Cuba" in s["headline"]]
    assert len(cuba) == 1 and set(cuba[0]["outlets"]) == {"New York Times", "CNBC", "AP", "CNA"}


def test_link_is_a_real_article_from_the_first_free_outlet():
    found = world.find_stories(morning(), prefer=PREFER)
    cuba = next(s for s in found if "Cuba" in s["headline"])
    assert cuba["source"] == "CNA"                           # CNA before NYT; AP (via Google) never linked
    assert cuba["url"] == "https://cna.example/0?id=7"       # tracking removed, real params kept
    assert all(s["source"] != "AP" for s in found)


def test_most_widely_carried_first_and_capped():
    found = world.find_stories(morning(), prefer=PREFER, max_stories=2)
    assert len(found) == 2 and [s["id"] for s in found] == ["w1", "w2"]
    assert len(found[0]["outlets"]) >= len(found[1]["outlets"])


def test_dead_link_falls_to_next_outlet():
    found = world.find_stories(morning(), prefer=PREFER, check=lambda u: "bbc" not in u)
    hasina = next(s for s in found if "Hasina" in s["headline"])
    assert hasina["source"] == "Al Jazeera"


def test_yesterdays_story_skipped_unless_it_leads():
    y = ["Putin admits Russian missile crossed into Finland airspace"]
    found = world.find_stories(morning(), prefer=PREFER, yesterday=y)
    assert any("Finland" in s["headline"] for s in found)    # still a top story (rank 0): kept
    by = morning()
    for items in by.values():
        for e in items:
            if "Finland" in e.title:
                e.rank += 3
    found = world.find_stories(by, prefer=PREFER, yesterday=y)
    assert not any("Finland" in s["headline"] for s in found)


def test_live_prefix_dropped():
    assert world.tidy_headline("Live Updates: Trump warns Cuba") == "Trump warns Cuba"
    assert world.tidy_headline("LIVE: Quake hits Japan") == "Quake hits Japan"


def test_strip_google_suffix():
    assert world.strip_outlet_suffix("Cuba says US strikes illegal - Reuters") == "Cuba says US strikes illegal"
