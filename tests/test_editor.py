import json
from types import SimpleNamespace

import pytest

from brief import editor
from brief.models import Health, Item

SECTIONS = [{"id": "ev", "title": "Charge+ & EV", "kicker": "Charging"},
            {"id": "ai", "title": "AI", "kicker": "AI"}]


@pytest.fixture
def candidates(now):
    return {
        "ev": [Item(section="ev", title="Cambodia EV imports jump", url="https://a", source="Khmer Times",
                    published=now, score=9)],
        "ai": [Item(section="ai", title="New Claude toolkit", url="https://b", source="HN", published=now, score=5)],
    }


class FakeStream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class FakeClient:
    def __init__(self, payload=None, stop_reason="end_turn", raises=None):
        text = json.dumps(payload) if payload is not None else ""
        msg = SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=text)])
        self.calls = []

        def stream(**kw):
            self.calls.append(kw)
            if raises:
                raise raises
            return FakeStream(msg)

        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=stream))
        self.messages = SimpleNamespace(stream=stream)


def payload(candidates):
    ev, ai = candidates["ev"][0], candidates["ai"][0]
    return {
        "cover": {"id": ev.id, "headline": "EV imports surge", "dek": "Big jump."},
        "take": "Watch the import numbers.",
        "telegram": [{"text": "• EV imports up 40%", "id": ev.id}, {"text": "Claude toolkit out", "id": "made-up"}],
        "canucks": "They lost. Again.", "markets_line": "Quiet day.",
        "sections": [
            {"id": "ev", "intro": "Busy day.", "stories": [
                {"id": ev.id, "headline": "EV imports surge", "summary": "Up 40%.", "why": "More drivers.", "deep_dive": ""},
                {"id": "made-up", "headline": "Hallucinated", "summary": "x", "why": "", "deep_dive": ""}]},
            {"id": "ai", "intro": "", "stories": [
                {"id": ai.id, "headline": "Toolkit", "summary": "New agents.", "why": "", "deep_dive": "Tech bits."}]},
        ],
    }


def test_claude_edition_maps_ids_and_drops_hallucinations(candidates):
    client = FakeClient(payload(candidates))
    h = Health()
    ed = editor.edit(candidates, SECTIONS, {}, "Mon 7 Dec", h, client=client)
    assert ed["mode"] == "claude" and "editor" in h.ok
    ev = ed["sections"][0]
    assert [s["headline"] for s in ev["stories"]] == ["EV imports surge"]
    assert ev["stories"][0]["url"] == "https://a"
    assert ed["cover"]["url"] == "https://a"
    assert ed["telegram"][0] == {"text": "EV imports up 40%", "url": "https://a"}  # bullet stripped, linked
    assert ed["telegram"][1] == {"text": "Claude toolkit out", "url": ""}  # unknown id: kept, no link
    req = client.calls[0]
    assert req["model"] == editor.MODEL
    assert req["output_config"]["format"]["type"] == "json_schema"
    assert req["fallbacks"] == "default"


def test_prompt_contains_ids_and_data(candidates):
    p = editor.build_prompt(candidates, SECTIONS, {"crypto": [{"label": "BTC", "price": 1}]}, "Mon")
    assert candidates["ev"][0].id in p and "Khmer Times" in p and "BTC" in p


def test_no_api_key_gives_fallback(candidates):
    h = Health()
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", h)
    assert ed["mode"] == "fallback" and "editor" in h.failed
    assert ed["cover"]["headline"] == "Cambodia EV imports jump"
    assert ed["telegram"][0]["text"].startswith("Charge+ & EV:") and ed["telegram"][0]["url"]


@pytest.mark.parametrize("client", [
    FakeClient(stop_reason="refusal", payload={}),
    FakeClient(stop_reason="max_tokens", payload={}),
    FakeClient(raises=RuntimeError("API down")),
])
def test_editor_failures_fall_back(candidates, client):
    h = Health()
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", h, client=client)
    assert ed["mode"] == "fallback" and "editor" in h.failed


def test_bad_json_falls_back(candidates):
    client = FakeClient(payload=None)  # empty text -> json error
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", Health(), client=client)
    assert ed["mode"] == "fallback"


def test_all_ids_hallucinated_falls_back(candidates):
    bad = {"cover": {"id": "x", "headline": "", "dek": ""}, "take": "", "telegram": [], "canucks": "",
           "markets_line": "", "sections": [{"id": "ev", "intro": "", "stories": [
               {"id": "nope", "headline": "h", "summary": "", "why": "", "deep_dive": ""}]}]}
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", Health(), client=FakeClient(bad))
    assert ed["mode"] == "fallback"


def test_schema_is_strict():
    def walk(node):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
            for v in node["properties"].values():
                walk(v)
        if node.get("type") == "array":
            walk(node["items"])
    walk(editor.SCHEMA)


class GeminiResp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body or {}

    def json(self):
        return self._body


def gemini_ok(payload_dict, finish="STOP"):
    return GeminiResp(200, {"candidates": [{"finishReason": finish,
                                             "content": {"parts": [{"text": json.dumps(payload_dict)}]}}]})


def test_gemini_is_default_when_key_set(candidates, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "GKEY")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "AKEY")  # Gemini still wins
    seen = {}

    def post(url, timeout, headers, json):
        seen.update(url=url, headers=headers, body=json)
        return gemini_ok(payload(candidates))

    h = Health()
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", h, gemini_post=post)
    assert ed["mode"] == "gemini" and ed["cover"]["url"] == "https://a"
    assert "gemini-2.5-flash" in seen["url"] and seen["headers"]["x-goog-api-key"] == "GKEY"
    schema = seen["body"]["generationConfig"]["responseSchema"]
    assert schema["type"] == "OBJECT" and "additionalProperties" not in json.dumps(schema)


@pytest.mark.parametrize("resp", [
    GeminiResp(429, {"error": {"message": "quota exceeded"}}),
    GeminiResp(200, {"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]}),
    GeminiResp(200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "not json"}]}}]}),
])
def test_gemini_failures_fall_back(candidates, monkeypatch, resp):
    monkeypatch.setenv("GEMINI_API_KEY", "GKEY")
    h = Health()
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", h, gemini_post=lambda *a, **k: resp, sleep=lambda s: None)
    assert ed["mode"] == "fallback" and "editor" in h.failed
    assert "GKEY" not in h.failed["editor"]


def test_gemini_schema_conversion():
    g = editor.gemini_schema(editor.SCHEMA)
    assert g["properties"]["sections"]["items"]["properties"]["stories"]["type"] == "ARRAY"
    assert g["propertyOrdering"][0] == "cover"


def scripted_post(responses, calls):
    """A fake requests.post that returns the scripted responses in order and records which model was hit."""
    it = iter(responses)

    def post(url, timeout, headers, json):
        calls.append(url.split("/models/")[1].split(":")[0])
        return next(it)
    return post


BUSY = GeminiResp(503, {"error": {"message": "This model is currently experiencing high demand."}})


def test_gemini_busy_is_retried_with_backoff(candidates, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "GKEY")
    calls, waits = [], []
    post = scripted_post([BUSY, BUSY, gemini_ok(payload(candidates))], calls)
    h = Health()
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", h, gemini_post=post, sleep=waits.append)
    assert ed["mode"] == "gemini" and ed["editor_model"] == "gemini-2.5-flash"
    assert calls == ["gemini-2.5-flash"] * 3 and waits == [30, 60]
    assert "editor" not in h.failed


def test_gemini_backup_model_used_when_main_stays_busy(candidates, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "GKEY")
    calls, waits = [], []
    post = scripted_post([BUSY] * 4 + [gemini_ok(payload(candidates))], calls)
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", Health(), gemini_post=post, sleep=waits.append)
    assert ed["mode"] == "gemini" and ed["editor_model"] == "gemini-2.5-flash-lite"
    assert calls == ["gemini-2.5-flash"] * 4 + ["gemini-2.5-flash-lite"] and waits == [30, 60, 120]


def test_gemini_bad_output_skips_retries_and_tries_backup(candidates, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "GKEY")
    calls = []
    junk = GeminiResp(200, {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "not json"}]}}]})
    post = scripted_post([junk, gemini_ok(payload(candidates))], calls)
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", Health(), gemini_post=post, sleep=lambda s: None)
    assert ed["editor_model"] == "gemini-2.5-flash-lite" and len(calls) == 2


def test_gemini_everything_busy_falls_back_to_headlines(candidates, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "GKEY")
    calls = []
    post = scripted_post([BUSY] * 7, calls)
    h = Health()
    ed = editor.edit(candidates, SECTIONS, {}, "Mon", h, gemini_post=post, sleep=lambda s: None)
    assert ed["mode"] == "fallback" and len(calls) == 7
    assert "503" in h.failed["editor"] and "GKEY" not in h.failed["editor"]


SG_SECTIONS = SECTIONS + [{"id": "singapore", "title": "Singapore", "kicker": "CNA"}]


def test_singapore_lines_use_feed_urls_only(candidates, now):
    sg = Item(section="singapore", title="HDB resale prices up", url="https://www.channelnewsasia.com/singapore/hdb",
              source="CNA Singapore", published=now, score=6)
    candidates["singapore"] = [sg]
    raw = {"singapore": [{"text": "• HDB resale prices up 2.1%, 23rd straight rise", "id": sg.id},
                         {"text": "Made-up story", "id": "nope"},
                         {"text": "EV story is not Singapore", "id": candidates["ev"][0].id}]}
    out = editor.assemble(raw, candidates, SG_SECTIONS)["singapore"]
    assert out == [{"text": "HDB resale prices up 2.1%, 23rd straight rise", "url": sg.url}]


def test_singapore_fallback_and_missing_feed(candidates, now):
    h = Health()
    assert editor.edit(candidates, SG_SECTIONS, {}, "Mon", h)["singapore"] == []  # feed down: empty, no crash
    candidates["singapore"] = [Item(section="singapore", title="MRT disruption", url="https://cna/sg/mrt",
                                    source="CNA Singapore", published=now, score=3)]
    ed = editor.edit(candidates, SG_SECTIONS, {}, "Mon", Health())
    assert ed["singapore"] == [{"text": "MRT disruption", "url": "https://cna/sg/mrt"}]


def test_world_lines_take_wording_from_editor_and_links_from_code():
    from brief import editor
    world = [{"id": "w1", "headline": "Cuba calls UN meeting", "summary": "One. Two. Three.", "url": "https://cna/1",
              "source": "CNA", "outlets": ["CNA", "BBC", "AP"]},
             {"id": "w2", "headline": "Putin admits missile", "summary": "S.", "url": "https://bbc/2",
              "source": "BBC", "outlets": ["BBC", "DW", "Sky News"]}]
    raw = {"world": [{"id": "w1", "headline": "US strikes on Cuba draw UN emergency meeting",
                      "summary": "The US hit targets in Cuba. The UN will meet.", "url": "https://evil"},
                     {"id": "w9", "headline": "Made up", "summary": "Nope."}]}
    out = editor.world_lines(raw, world)
    assert [w["headline"] for w in out] == ["US strikes on Cuba draw UN emergency meeting", "Putin admits missile"]
    assert [w["url"] for w in out] == ["https://cna/1", "https://bbc/2"]       # never the editor's
    assert out[1]["summary"] == "S."
    assert editor.world_lines(None, world)[0]["summary"] == "One. Two."         # fallback: two sentences
    assert editor.world_lines(raw, []) == []
