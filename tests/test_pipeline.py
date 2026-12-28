import json

import pytest

from brief import main, telegram, tune
from brief.config import ConfigError, validate
from tests.conftest import FIX
from tests.test_editor import FakeClient


def run(cfg, tmp_path, now, **kw):
    return main.run(cfg, archive_dir=tmp_path / "archive", site_dir=tmp_path / "site", now=now, **kw)


def test_end_to_end_fallback_mode(fake_http, cfg, now, tmp_path):
    ed = run(cfg, tmp_path, now, send_telegram=False, competitor_csv=str(FIX / "competitors.csv"))
    assert ed["date"] == "2026-12-07" and ed["mode"] == "fallback"
    assert (tmp_path / "archive" / "2026-12-07.json").exists()
    html = (tmp_path / "site" / "index.html").read_text()
    assert "The Morning Edition" in html and "Monday 7 December 2026" in html
    ev = next(s for s in ed["sections"] if s["id"] == "ev")
    assert any("Competitor" in st["source"] for st in ev["stories"]) or ev["stories"]
    assert "competitors" not in ed["health"]["failed"]


def test_end_to_end_with_editor_and_telegram(fake_http, cfg, now, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, **k: sent.append(text))
    monkeypatch.setenv("SITE_URL", "https://example.github.io/daily-brief/")

    prompt_seen = []

    class Capture(FakeClient):
        """Answers with a valid edition built from whatever candidates the prompt lists."""
        def __init__(self):
            super().__init__(payload={})
            outer = self

            def stream(**kw):
                prompt = kw["messages"][0]["content"]
                prompt_seen.append(prompt)
                cands = prompt.split("CANDIDATES", 1)[1]
                first_id = next(l.split(" | ")[0][2:] for l in cands.splitlines() if l.startswith("- "))
                outer.payload = {"cover": {"id": first_id, "headline": "Cover", "dek": "d"}, "take": "Do X.",
                                 "telegram": ["one", "two"], "canucks": "", "markets_line": "",
                                 "sections": [{"id": "ev", "intro": "", "stories": [
                                     {"id": first_id, "headline": "H", "summary": "S", "why": "", "deep_dive": ""}]}]}
                from types import SimpleNamespace
                from tests.test_editor import FakeStream
                return FakeStream(SimpleNamespace(stop_reason="end_turn", content=[
                    SimpleNamespace(type="text", text=json.dumps(outer.payload))]))
            self.beta.messages.stream = stream

    ed = run(cfg, tmp_path, now, send_telegram=True, client=Capture())
    assert ed["mode"] == "claude" and ed["take"] == "Do X."
    assert sent and 'href="https://example.github.io/daily-brief/d/2026-12-07.html"' in sent[0]
    # every outlet in the test returns the same feed, so its stories count as world headlines
    assert ed["world"] and all(w["url"] and len(w["outlets"]) >= 3 for w in ed["world"])
    assert "🌍 <b>World headlines</b>" in sent[0]
    assert "WORLD STORIES" in prompt_seen[0]


def test_dead_sources_dont_stop_the_edition(fake_http, cfg, now, tmp_path):
    fake_http.fail = {"news.google.com", "coingecko.com", "thesportsdb.com"}
    ed = run(cfg, tmp_path, now, send_telegram=False)
    assert ed["sections"]  # RSS feeds still produced stories
    failed = ed["health"]["failed"]
    assert any(k.startswith("gnews:") for k in failed) and "data:crypto" in failed


def test_everything_down_raises(fake_http, cfg, now, tmp_path):
    fake_http.fail = {"http"}
    with pytest.raises(RuntimeError, match="no stories"):
        run(cfg, tmp_path, now, send_telegram=False)


def test_telegram_failure_still_publishes(fake_http, cfg, now, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("Telegram send failed: HTTP 400")
    monkeypatch.setattr(telegram, "send", boom)
    ed = run(cfg, tmp_path, now, send_telegram=True)
    assert (tmp_path / "site" / "index.html").exists()
    assert "telegram" in ed["health"]["failed"]


def test_stories_not_repeated_next_day(fake_http, cfg, now, tmp_path):
    first = run(cfg, tmp_path, now, send_telegram=False)
    used = {st["url"] for s in first["sections"] for st in s["stories"]}
    seen = main.recent_urls(tmp_path / "archive", "2026-12-08")
    assert used and used <= seen


def test_main_cli_reports_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    assert main.main(["--no-telegram", "--archive", str(tmp_path / "a"), "--site", str(tmp_path / "s")]) == 1


@pytest.mark.parametrize("bad", [
    {},
    {"sections": [{"id": "a", "title": "A"}]},
    {"sections": [{"id": "a", "title": "A", "sources": [{"type": "ftp"}]}]},
    {"sections": [{"id": "a", "title": "A", "sources": [{"type": "rss"}]}]},
    {"sections": [{"id": "a", "title": "A", "sources": []}, {"id": "a", "title": "B", "sources": []}]},
])
def test_config_validation(bad):
    with pytest.raises(ConfigError):
        validate(bad)


def test_real_config_is_valid(cfg):
    assert {s["id"] for s in cfg["sections"]} >= {"ev", "diamonds", "business", "food", "ai", "markets",
                                                    "sports", "fitness", "offduty"}


def test_monthly_tune_report(fake_http, cfg, now, tmp_path):
    run(cfg, tmp_path, now, send_telegram=False)
    stats = tune.month_stats(tmp_path / "archive", now)
    assert stats["editions"] == 1 and stats["fallback_days"] == 1
    report = tune.build_report(stats, "- drop Rapaport")
    assert "monthly tune-up" in report and "- drop Rapaport" in report


def test_singapore_section_filters_feed(fake_http, cfg, now, tmp_path):
    ed = run(cfg, tmp_path, now, send_telegram=False)
    sg = next(s for s in ed["sections"] if s["id"] == "singapore")
    urls = [st["url"] for st in sg["stories"]]
    assert "https://www.channelnewsasia.com/singapore/hdb-resale-prices-q4-123" in urls
    assert not any("/commentary/" in u or "old-budget" in u for u in urls)  # opinion and stale items dropped
    assert [s["id"] for s in ed["sections"]].index("singapore") < [s["id"] for s in ed["sections"]].index("markets")
    assert ed["singapore"] and all(x["url"].startswith("https://www.channelnewsasia.com/singapore/")
                                   for x in ed["singapore"])


def test_singapore_feed_down_keeps_edition(fake_http, cfg, now, tmp_path):
    fake_http.fail = {"category=10416"}
    ed = run(cfg, tmp_path, now, send_telegram=False)
    assert ed["singapore"] == [] and "Singapore (CNA)" not in telegram.build_message(ed, "https://u")


def test_no_digest_builds_site_without_telegram(fake_http, cfg, now, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, **k: sent.append(text))
    monkeypatch.setattr(main, "run", lambda cfg, **kw: sent.append(("run", kw["send_telegram"])) or
                        {"date": "2026-12-07", "sections": [], "mode": "fallback", "health": {"failed": {}}})
    assert main.main(["--no-digest", "--archive", str(tmp_path / "a"), "--site", str(tmp_path / "s")]) == 0
    assert sent == [("run", False)]


def test_no_digest_still_alerts_when_the_run_fails(cfg, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, **k: sent.append(text))
    monkeypatch.setattr(main, "run", lambda cfg, **kw: (_ for _ in ()).throw(RuntimeError("boom")))
    assert main.main(["--no-digest", "--archive", str(tmp_path / "a"), "--site", str(tmp_path / "s")]) == 1
    assert sent and "failed today" in sent[0] and "boom" in sent[0]


def test_notify_sends_the_archived_edition_with_its_own_page_link(fake_http, cfg, now, tmp_path, monkeypatch):
    run(cfg, tmp_path, now, send_telegram=False)
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, **k: sent.append(text))
    monkeypatch.setenv("SITE_URL", "https://example.github.io/daily-brief/")
    assert main.main(["--notify", "2026-12-07", "--archive", str(tmp_path / "archive")]) == 0
    assert len(sent) == 1 and "Monday 7 December 2026" in sent[0]
    assert sent[0].rstrip().endswith('<a href="https://example.github.io/daily-brief/d/2026-12-07.html">'
                                      'Read the full edition →</a>')


def test_notify_fails_cleanly_when_edition_missing(cfg, tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, **k: sent.append(text))
    assert main.main(["--notify", "2026-12-07", "--archive", str(tmp_path / "nothing")]) == 1
    assert sent == []


def test_render_only_rebuilds_site_from_archive(fake_http, cfg, now, tmp_path, monkeypatch):
    run(cfg, tmp_path, now, send_telegram=False)
    monkeypatch.setattr(telegram, "send", lambda text, **k: (_ for _ in ()).throw(AssertionError("no telegram")))
    site = tmp_path / "site2"
    assert main.main(["--render-only", "--archive", str(tmp_path / "archive"), "--site", str(site)]) == 0
    assert (site / "d" / "2026-12-07.html").exists() and "Monday 7 December 2026" in (site / "index.html").read_text()


def test_warn_sends_short_warning(cfg, monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "send", lambda text, **k: sent.append(text))
    assert main.main(["--warn", "site <down>"]) == 0
    assert sent == ["⚠️ site &lt;down&gt;"]


def test_world_failure_doesnt_stop_the_edition(fake_http, cfg, now, tmp_path, monkeypatch):
    from brief.sources import world
    monkeypatch.setattr(world, "collect", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("feeds down")))
    ed = run(cfg, tmp_path, now, send_telegram=False)
    assert ed["world"] == [] and ed["sections"] and "world" in ed["health"]["failed"]


def test_fallback_edition_still_has_world_lines(fake_http, cfg, now, tmp_path):
    ed = run(cfg, tmp_path, now, send_telegram=False)          # no editor key: headline-only mode
    assert ed["mode"] == "fallback" and ed["world"]
    html = (tmp_path / "site" / "index.html").read_text()
    assert "World headlines" in html and 'href="#world"' in html
