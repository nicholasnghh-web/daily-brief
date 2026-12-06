# The Morning Edition

Nick's daily news magazine. Every morning a GitHub Action collects ~60 free sources, ranks them against
the interests in `config/interests.yaml`, has Claude edit them into a magazine-style page on GitHub Pages,
and sends a short digest to Telegram.

```
05:11 Phnom Penh  GitHub Actions starts (lands ~05:30–06:30 depending on GitHub's queue)
  collect   RSS + Google News searches + Hacker News + competitor FB posts (optional)
  rank      keyword/recency/source scoring, dedupe, drop anything published in the last 3 editions
  data      weather, BTC/ETH, FX, S&P/Nasdaq/Hang Seng/Brent, podcasts, F1/EPL/UCL/NBA/NHL, Canucks
  edit      one Claude call → cover story, Claude's take, 3–6 stories per section, Telegram bullets
  publish   archive/YYYY-MM-DD.json → static site → GitHub Pages
  notify    Telegram: take + bullets + market line + Canucks line + link
1st of month  monthly tune-up report to Telegram
```

## Sections

Charge+ & EV · Lab-Grown Diamonds · Cambodia & Singapore Business · Food & F&B · AI · Markets & Money ·
Sport · Run & Train · Off Duty. Edit `config/interests.yaml` to add sources, searches, keywords or blocked words.
No code changes needed.

## Failure handling

- Every source is isolated: a dead feed is logged in the edition's `health` and the rest carry on.
- HTTP retries with backoff on network errors, 429 and 5xx; fails fast on other 4xx.
- If Claude is unavailable (no key, API error, refusal, bad output) the edition still publishes as a
  headline-only edition, and Telegram says so.
- If Telegram fails the site still publishes. If the whole run fails, Telegram gets a ⚠️ alert.
- Stories Claude references by an id that wasn't in the candidate list are dropped (no invented links).

## Setup (one-time)

1. Repo **Settings → Pages → Source: GitHub Actions**.
2. Repo **Settings → Secrets and variables → Actions**, add:
   - `ANTHROPIC_API_KEY`: from console.anthropic.com (about $0.30 a day on the default model).
   - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`: the same bot and chat the competitor watch uses.
   - `COMPETITOR_REPO_TOKEN` (optional): a fine-grained GitHub token with read-only *Contents* access to
     `ev-competitor-watch`, so competitor posts flow into the Charge+ section.
3. **Actions → Daily edition → Run workflow** to publish the first edition.

Optional repo variables/env: `BRIEF_MODEL` (default `claude-opus-5-5`), `BRIEF_EFFORT` (default `medium`).

## Local

```
pip install -r requirements-dev.txt
python -m pytest -q                 # 50+ tests, all network mocked
python -m brief.main --no-telegram  # real run, writes site/ and archive/
```
