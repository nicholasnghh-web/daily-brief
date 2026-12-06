import pytest
import requests

from brief import http


class R:
    def __init__(self, code):
        self.status_code = code


def test_retries_then_succeeds(monkeypatch):
    codes = iter([503, 429, 200])
    monkeypatch.setattr(requests, "get", lambda *a, **k: R(next(codes)))
    sleeps = []
    assert http.fetch("https://x", sleep=sleeps.append).status_code == 200
    assert len(sleeps) == 2


def test_fails_fast_on_404(monkeypatch):
    calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(1) or R(404))
    with pytest.raises(http.FetchError, match="404"):
        http.fetch("https://x", sleep=lambda s: None)
    assert len(calls) == 1


def test_network_error_exhausts_retries(monkeypatch):
    def boom(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(requests, "get", boom)
    with pytest.raises(http.FetchError, match="ConnectionError"):
        http.fetch("https://x", retries=1, sleep=lambda s: None)
