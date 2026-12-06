"""One place for outbound HTTP: timeouts, retries with backoff, a polite user agent."""
from __future__ import annotations

import time

import requests

UA = "Mozilla/5.0 (compatible; MorningEditionBot/1.0; personal news digest)"
TIMEOUT = 20


class FetchError(RuntimeError):
    pass


def fetch(url: str, *, params: dict | None = None, retries: int = 2, timeout: int = TIMEOUT,
          sleep=time.sleep) -> requests.Response:
    """GET a URL. Retries network errors, 429 and 5xx with backoff; fails fast on other 4xx."""
    last = ""
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=timeout)
        except requests.RequestException as e:
            last = f"{type(e).__name__}: {e}"
        else:
            if r.status_code < 400:
                return r
            last = f"HTTP {r.status_code}"
            if r.status_code != 429 and r.status_code < 500:
                break  # won't fix itself
        if attempt < retries:
            sleep(1.5 * (attempt + 1))
    raise FetchError(f"{url}: {last}")


def fetch_json(url: str, **kw):
    r = fetch(url, **kw)
    try:
        return r.json()
    except ValueError as e:
        raise FetchError(f"{url}: bad JSON ({e})") from e
