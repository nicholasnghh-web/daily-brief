import json

import pytest

from brief import render, telegram


def edition(date="2026-12-07", **over):
    ed = {
        "date": date, "date_label": "Monday 7 December 2026", "edition_name": "The Morning Edition",
        "tagline": "t", "goatcounter": "", "generated_label": "7 Dec 06:31 +07", "mode": "claude",
        "cover": {"headline": "EV imports <surge>", "dek": "Big jump", "url": "https://a", "source": "KT", "section": "ev"},
        "take": "Watch imports & prices.", "telegram": [{"text": "EV imports up 40%", "url": "https://a?x=1&y=2"}, "BTC <100k>"],
        "canucks": "Lost again.", "markets_line": "Quiet.",
        "sections": [{"id": "markets", "title": "Business & Markets", "kicker": "Money", "intro": "",
                      "stories": [{"id": "m", "headline": "Stocks rally", "summary": "", "why": "", "deep_dive": "",
                                   "url": "https://m", "source": "CNBC", "published": None}]},
                     {"id": "sports", "title": "Sport", "kicker": "Sport", "intro": "Busy.",
                      "stories": [{"id": "1", "headline": "<script>alert(1)</script>", "summary": "s", "why": "w",
                                   "deep_dive": "d", "url": "https://s", "source": "ESPN",
                                   "published": "2026-12-06T20:00:00+00:00"}]}],
        "data": {"weather": [{"name": "Phnom Penh", "hi": 33, "lo": 25, "rain": 40, "label": "Showers", "icon": "🌦️"}],
                 "crypto": [{"label": "BTC", "price": 97123.4, "change": -1.2}], "indices": [],
                 "fx": [{"label": "USD/KHR", "price": 4015.5}, {"label": "USD/SGD", "price": 1.3412},
                        {"label": "SGD/USD", "price": 0.7456}],
                 "headlines": [{"outlet": "Wall Street Journal", "items": [{"title": "Fed holds rates", "url": "https://w"}]}],
                 "podcasts": [], "sports": [], "team": {"name": "Vancouver Canucks", "record": "10-14-3", "form": "WL",
                                                        "last": None, "last_result": "", "next": None}},
        "health": {"ok": 40, "failed": {"Rapaport": "HTTP 403"}}, "stats": {"candidates": 120, "sources_ok": 40},
    }
    ed.update(over)
    return ed


def test_build_site(tmp_path):
    arch = tmp_path / "archive"
    arch.mkdir()
    for d in ("2026-12-06", "2026-12-07"):
        (arch / f"{d}.json").write_text(json.dumps(edition(d)))
    (arch / "broken.json").write_text("{not json")
    idx = render.build_site(arch, tmp_path / "site")
    html = idx.read_text()
    assert "EV imports &lt;surge&gt;" in html            # escaped
    assert "<script>alert(1)</script>" not in html        # no injection
    assert "The take" in html and "Curated by Claude" in html
    assert "USD/KHR" in html and "board canucks" not in html
    assert "Wall Street Journal" in html and "Fed holds rates" in html
    assert (tmp_path / "site" / "d" / "2026-12-06.html").exists()
    assert "2026-12-06" in (tmp_path / "site" / "archive.html").read_text()


def test_build_site_needs_editions(tmp_path):
    (tmp_path / "a").mkdir()
    with pytest.raises(RuntimeError):
        render.build_site(tmp_path / "a", tmp_path / "s")


def test_formatters():
    assert render.fmt_price(97123.4) == "97,123"
    assert render.fmt_price(1.34123) == "1.3412"
    assert render.fmt_price(None) == "–"
    assert render.fmt_change(-1.234) == "▼ 1.2%"
    assert render.fmt_change(2) == "▲ 2.0%"


def test_telegram_message():
    msg = telegram.build_message(edition(), "https://nick.github.io/daily-brief/")
    assert '• <a href="https://a?x=1&amp;y=2">EV imports up 40%</a>' in msg
    assert "• BTC &lt;100k&gt;" in msg                      # old plain-string bullets still work
    assert "Watch imports &amp; prices." in msg
    assert "BTC 97,123 (-1.2%)" in msg
    assert "\n\n💱 <b>Exchange rates</b>\nUSD/KHR 4,016\nUSD/SGD 1.3412\nSGD/USD 0.7456\n" in msg
    assert "📈 <b>Markets</b>\nBTC 97,123 (-1.2%)" in msg
    assert "🌦️ Phnom Penh 33° / 25°" in msg
    assert msg.rstrip().endswith('Read the full edition →</a>')


def test_edition_url_points_at_the_days_own_page():
    assert telegram.edition_url("https://nick.github.io/daily-brief/", "2026-12-15") == \
        "https://nick.github.io/daily-brief/d/2026-12-15.html"
    assert telegram.edition_url("https://nick.github.io/daily-brief", "2026-12-15") == \
        "https://nick.github.io/daily-brief/d/2026-12-15.html"
    assert telegram.edition_url("", "2026-12-15") == ""


def test_telegram_message_trims_to_limit():
    msg = telegram.build_message(edition(telegram=["x" * 500] * 12), "https://u")
    assert len(msg) <= telegram.LIMIT and msg.rstrip().endswith("</a>")


def test_telegram_send(monkeypatch):
    sent = {}

    class R:
        status_code = 200

    def post(url, timeout, data):
        sent.update(url=url, data=data)
        return R()

    assert telegram.send("hi", token="T", chat_id="C", post=post)
    assert sent["data"]["parse_mode"] == "HTML" and sent["url"].endswith("/botT/sendMessage")


def test_telegram_send_error_hides_token():
    class R:
        status_code = 401

        def json(self):
            return {"description": "Unauthorized"}

    with pytest.raises(RuntimeError) as e:
        telegram.send("hi", token="SECRET123", chat_id="C", post=lambda *a, **k: R())
    assert "SECRET123" not in str(e.value) and "Unauthorized" in str(e.value)


def test_telegram_send_needs_secrets():
    with pytest.raises(RuntimeError):
        telegram.send("hi")


def test_telegram_singapore_block_sits_between_bullets_and_markets():
    ed = edition(singapore=[{"text": "HDB resale prices up 2.1% <Q4>", "url": "https://cna.sg/hdb?a=1&b=2"},
                            {"text": "no link, skipped", "url": ""}])
    msg = telegram.build_message(ed, "https://u")
    block = '🇸🇬 <b>Singapore (CNA)</b>\n• <a href="https://cna.sg/hdb?a=1&amp;b=2">HDB resale prices up 2.1% &lt;Q4&gt;</a>'
    assert block in msg and "no link" not in msg
    assert msg.index("BTC &lt;100k&gt;") < msg.index("Singapore (CNA)") < msg.index("Markets")
    assert "Singapore (CNA)" not in telegram.build_message(edition(), "https://u")  # no section when feed is down


def test_story_without_a_link_renders_plain_headline(tmp_path):
    ed = edition()
    ed["sections"][0]["stories"][0]["url"] = ""
    arch = tmp_path / "archive"
    arch.mkdir()
    (arch / "2026-12-07.json").write_text(json.dumps(ed))
    html = render.build_site(arch, tmp_path / "site").read_text()
    assert "<h3>Stocks rally</h3>" in html and 'href=""' not in html


def test_telegram_world_block_comes_first():
    ed = edition(world=[{"headline": "US strikes on Cuba <UN>", "summary": "x", "url": "https://cna/1?a=1&b=2",
                         "source": "CNA", "outlets": ["CNA", "BBC", "AP"]}])
    msg = telegram.build_message(ed, "https://u")
    assert '🌍 <b>World headlines</b>\n• <a href="https://cna/1?a=1&amp;b=2">US strikes on Cuba &lt;UN&gt;</a>' in msg
    assert msg.index("World headlines") < msg.index("EV imports up 40%")
