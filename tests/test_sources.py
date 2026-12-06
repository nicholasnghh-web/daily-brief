import pytest

from brief.models import Health
from brief.sources import competitors, data, news
from tests.conftest import FIX


def test_parse_feed_cleans_html_and_skips_untitled():
    items = news.parse_feed((FIX / "rss.xml").read_bytes(), "ev", "Test", 1.5)
    assert [i.title for i in items][0] == "BYD unveils megawatt charging network in Cambodia"
    assert "<" not in items[0].summary and "1MW chargers" in items[0].summary
    assert all(i.title for i in items) and len(items) == 3
    assert items[0].weight == 1.5 and items[0].published.year == 2026


def test_parse_feed_rejects_garbage():
    with pytest.raises(ValueError):
        news.parse_feed(b"this is not xml at all <<<", "ev", "Bad")


@pytest.mark.parametrize("title,expected", [
    ("Cambodia EV imports jump - Khmer Times", ("Cambodia EV imports jump", "Khmer Times")),
    ("No publisher here", ("No publisher here", "Google News")),
    ("A - B - The Straits Times", ("A - B", "The Straits Times")),
])
def test_split_gnews_title(title, expected):
    assert news.split_gnews_title(title) == expected


def test_gnews_url_encodes_query(cfg):
    url = news.gnews_url('"Charge+" EV', cfg)
    assert "%22Charge%2B%22+EV+when%3A2d" in url and "hl=en-SG" in url


def test_fetch_gnews_sets_publisher_and_drops_echo_blurb(fake_http, cfg):
    items = news.fetch_gnews({"q": "cambodia ev", "weight": 2}, "ev", cfg)
    assert items[0].source == "Khmer Times"
    assert items[0].title == "Cambodia EV imports jump 40% in 2026"
    assert items[0].summary == ""


def test_hn_filters_by_points(fake_http):
    items = news.fetch_hn({"min_points": 80}, "ai")
    assert [i.title for i in items] == ["Anthropic releases new Claude agent toolkit"]
    assert items[0].points == 420


def test_competitor_posts(now):
    items = competitors.load_competitor_posts(FIX / "competitors.csv", now)
    assert len(items) == 1  # greeting, stale and broken rows dropped
    assert items[0].source == "Competitor · VET Charging Station"
    assert "kw: 120" in items[0].summary


def test_competitor_missing_file(now, tmp_path):
    with pytest.raises(FileNotFoundError):
        competitors.load_competitor_posts(tmp_path / "nope.csv", now)


def test_data_panels(fake_http, cfg, now):
    h = Health()
    d = data.collect_data(cfg, h, now)
    assert d["weather"][0] == {"name": "Phnom Penh", "hi": 33, "lo": 25, "rain": 40, "label": "Showers", "icon": "🌦️"}
    assert d["crypto"][0]["label"] == "BTC" and d["crypto"][0]["change"] == -1.23
    assert [w["name"] for w in d["weather"]] == ["Phnom Penh", "Singapore", "Vancouver"]
    fx = {f["label"]: f["price"] for f in d["fx"]}
    assert set(fx) == {"USD/SGD", "SGD/USD", "USD/KHR"}
    assert fx["USD/SGD"] == pytest.approx(1.3412) and fx["SGD/USD"] == pytest.approx(1 / 1.3412)
    assert d["indices"][0]["change"] == pytest.approx(1.0, abs=0.01)
    assert d["podcasts"][0]["title"] == "Why Everyone Is Buying Gold"
    assert [h["outlet"] for h in d["headlines"]] == ["Wall Street Journal", "New York Times", "CNBC", "CNA"]
    assert d["headlines"][0]["items"][0]["title"].startswith("BYD unveils") and len(d["headlines"][0]["items"]) <= 5
    t = d["team"]
    assert t["last_result"] == "L" and t["form"] == "WL"
    assert t["next"]["name"] == "Vancouver Canucks @ Seattle Kraken"
    assert t["last"]["teams"][1] == {"name": "Vancouver Canucks", "abbr": "Canucks", "score": 2, "home": True,
                                     "winner": False}
    nhl = next(b for b in d["sports"] if b["label"] == "NHL")
    assert [g["name"] for g in nhl["results"]] == ["Edmonton Oilers @ Vancouver Canucks"]  # old game dropped
    assert [g["name"] for g in nhl["upcoming"]] == ["Boston Bruins @ Toronto Maple Leafs"]  # far future dropped
    assert nhl["upcoming"][0]["status"] == "Mon 7 Dec 07:00 PP"
    assert not h.failed


def test_fx_pairs_cross_rates(fake_http):
    out = {f["label"]: f["price"] for f in data.fx(["SGD/KHR", "usd/sgd", "XXX/USD"])}
    assert out["SGD/KHR"] == pytest.approx(4015.5 / 1.3412)
    assert "USD/SGD" in out and "XXX/USD" not in out  # unknown currency skipped


def test_headline_outlet_failure_is_isolated(fake_http, cfg, now):
    fake_http.fail = {"nytimes.com"}
    h = Health()
    d = data.collect_data(cfg, h, now)
    assert "New York Times" not in [x["outlet"] for x in d["headlines"]] and len(d["headlines"]) == 3
    assert "headlines:New York Times" in h.failed


def test_data_panel_failure_is_isolated(fake_http, cfg, now):
    fake_http.fail = {"coingecko.com"}
    h = Health()
    d = data.collect_data(cfg, h, now)
    assert d["crypto"] == [] and "data:crypto" in h.failed
    assert d["weather"]  # others still fine
