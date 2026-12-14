# The Morning Edition

Nick's daily news magazine. Every morning a GitHub Action collects ~60 free sources, ranks them against
the interests in `config/interests.yaml`, has an AI editor (Gemini free tier) edit them into a magazine-style page on GitHub Pages,
and sends a short digest to Telegram.

```
05:11 Phnom Penh  GitHub Actions starts (lands ~05:30–06:30 depending on GitHub's queue)
  collect   RSS + Google News searches + Hacker News + competitor FB posts (optional)
  rank      keyword/recency/source scoring, dedupe, drop anything published in the last 3 editions
  data      weather, BTC/ETH, FX, S&P/Nasdaq/Hang Seng/Brent, podcasts, F1/EPL/UCL/NBA/NHL, Canucks
  edit      one Gemini call (free tier) → cover story, the take, 3–6 stories per section, Telegram bullets
  publish   archive/YYYY-MM-DD.json → static site → GitHub Pages (own job, retried once)
  notify    only after the page is live: Telegram take + bullets + markets + Canucks line + link to
            that day's page (d/YYYY-MM-DD.html). If publishing fails, Telegram gets a ⚠️ instead and
            the backup run publishes the archived edition and sends the digest.
1st of month  monthly tune-up report to Telegram
```

## Sections

Charge+ & EV · Lab-Grown Diamonds · Cambodia & Singapore Business · Food & F&B · AI · Markets & Money ·
Sport · Run & Train · Off Duty. Edit `config/interests.yaml` to add sources, searches, keywords or blocked words.
No code changes needed.

## Failure handling

- Every source is isolated: a dead feed is logged in the edition's `health` and the rest carry on.
- HTTP retries with backoff on network errors, 429 and 5xx; fails fast on other 4xx.
- If the editor is unavailable (no key, quota, API error, bad output) the edition still publishes as a
  headline-only edition, and Telegram says so.
- If Telegram fails the site still publishes. If the whole run fails, Telegram gets a ⚠️ alert.
- The digest goes out only after the Pages deploy succeeds, and links to that day's own page. If the
  deploy fails, Telegram gets a ⚠️ and backup runs re-publish the archived edition (they check whether
  today's page is live, not just whether it was built).
- To re-publish without rebuilding: **Actions → Daily edition → Run workflow**, tick *publish_only*
  (untick *telegram* if the digest already went out).
- Stories the editor references by an id that wasn't in the candidate list are dropped (no invented links).

## Setup (one-time)

1. Repo **Settings → Pages → Source: GitHub Actions**.
2. Repo **Settings → Secrets and variables → Actions**, add:
   - `GEMINI_API_KEY`: free key from aistudio.google.com/apikey (one call a day, well inside the free tier).
     Optional alternative: `ANTHROPIC_API_KEY` (paid) is used only if no Gemini key is set.
   - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`: the same bot and chat the competitor watch uses.
   - `COMPETITOR_REPO_TOKEN` (optional): a fine-grained GitHub token with read-only *Contents* access to
     `ev-competitor-watch`, so competitor posts flow into the Charge+ section.
3. **Actions → Daily edition → Run workflow** to publish the first edition.

Optional env: `GEMINI_MODEL` (default `gemini-2.5-flash`); `BRIEF_MODEL` / `BRIEF_EFFORT` for the Claude path.

## Local

```
pip install -r requirements-dev.txt
python -m pytest -q                 # 50+ tests, all network mocked
python -m brief.main --no-telegram  # real run, writes site/ and archive/
```
