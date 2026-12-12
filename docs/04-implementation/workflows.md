# Workflows and CI

## `scan.yml` — the only production workflow

```yaml
name: scan

on:
  schedule:
    - cron: "0 2,4,6,8,10,12,14,16,18,20,22,0 * * *"   # 12×/day UTC
  workflow_dispatch:            # manual "Scan now"

concurrency:
  group: scan
  cancel-in-progress: false     # never run two scans at once

permissions:
  contents: write               # heartbeat commit only
  actions: read

jobs:
  scan:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip

      - name: Install
        run: pip install -r requirements.txt

      - name: Restore caches
        uses: actions/cache@v4
        with:
          path: |
            .cache/fx.json
            .cache/robots
            .cache/liveness
          key: jsp-cache-${{ github.run_id }}
          restore-keys: jsp-cache-

      - name: Scan
        env:
          TURSO_URL: ${{ secrets.TURSO_URL }}
          TURSO_TOKEN: ${{ secrets.TURSO_TOKEN }}
          TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}
          TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}
          GROQ_API_KEY: ${{ secrets.GROQ_API_KEY }}
          OPENROUTER_API_KEY: ${{ secrets.OPENROUTER_API_KEY }}
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          JOOBLE_API_KEY: ${{ secrets.JOOBLE_API_KEY }}
          FINDWORK_API_KEY: ${{ secrets.FINDWORK_API_KEY }}
          TAVILY_API_KEY: ${{ secrets.TAVILY_API_KEY }}
          PUBLIC_BASE_URL: https://app.jobplume.com
        run: python -m jobpipeline.run --once

      - name: Upload artifacts
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: jobs-${{ github.run_id }}
          path: artifacts/
          retention-days: 30

      - name: Heartbeat (prevents 60-day disable)
        if: always()
        run: |
          mkdir -p .heartbeat
          date -u +%FT%TZ > .heartbeat/last-run
          git config user.name  "jobplume-bot"
          git config user.email "bot@jobplume.com"
          git add .heartbeat/last-run
          git diff --cached --quiet || git commit -m "chore: heartbeat $(date -u +%F)"
          git push
```

### Notes

- `cancel-in-progress: false` + the `concurrency` group is the run lock. If a run
  is late, the next one waits rather than overlapping.
- The heartbeat is what keeps GitHub from disabling the schedule after 60 days of
  inactivity.
- `timeout-minutes: 20` guards against a hung scraper.
- Artifacts (CSV) expire after 30 days by design.

## `test.yml` — gates merges

```yaml
name: test
on: [push, pull_request]
jobs:
  pytest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12", cache: pip }
      - run: pip install -r requirements.txt -r requirements-dev.txt
      - run: pytest -q
      - name: forbid secrets
        run: |
          ! git grep -nE '(sk-[A-Za-z0-9]{20,}|[0-9]{9,10}:AA[A-Za-z0-9_-]{30,})' -- . ':!docs'
```

## `sweep.yml` — nightly maintenance

```yaml
name: sweep
on:
  schedule:
    - cron: "30 0 * * *"
  workflow_dispatch:
jobs:
  sweep:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12", cache: pip }
      - run: pip install -r requirements.txt
      - env: { TURSO_URL: "${{ secrets.TURSO_URL }}", TURSO_TOKEN: "${{ secrets.TURSO_TOKEN }}" }
        run: python -m jobpipeline.ops.sweep
```

`sweep` does: expire old `user_jobs`, re-check liveness of `QUEUED`/`DELIVERED`,
prune `events` > 180d, prune `jobs` > 90d with no `user_jobs`, recompute
`source_health`.

## `discover.yml` — weekly discovery (Tavily budget lives here)

```yaml
name: discover
on:
  schedule:
    - cron: "0 3 * * 1"        # Mondays only
  workflow_dispatch:
jobs:
  discover:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12", cache: pip }
      - run: pip install -r requirements.txt
      - env:
          TAVILY_API_KEY: ${{ secrets.TAVILY_API_KEY }}
          TURSO_URL: ${{ secrets.TURSO_URL }}
          TURSO_TOKEN: ${{ secrets.TURSO_TOKEN }}
        run: python -m jobpipeline.discover.run --budget 50
```

Because discovery is weekly and capped, it cannot collide with the other app that
shares the Tavily key.

## Local development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
export JSP_USE_LOCAL_DB=1          # libSQL file at ./data/local.db
python -m jobpipeline.run --once --dry-run
python -m jobpipeline.run --once --send-digest
```

## Deployment

There is no deploy step. `git push` to `main` is the deployment: the next scheduled
run uses the new code.

## Environment variables

| Variable | Required | Notes |
|---|---|---|
| `TURSO_URL` / `TURSO_TOKEN` | ✅ | DB |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | ✅ | delivery |
| `GROQ_API_KEY` | ✅ | scoring/tailoring |
| `OPENROUTER_API_KEY` / `GEMINI_API_KEY` | optional | fallbacks |
| `JOOBLE_API_KEY` / `FINDWORK_API_KEY` | optional | keyed sources |
| `TAVILY_API_KEY` | optional | discovery only |
| `JSP_USE_LOCAL_DB` | dev | local libSQL file |
| `PUBLIC_BASE_URL` | optional | dashboard links |

## Secrets hygiene

- All secrets live in GitHub Actions secrets and Cloudflare Worker secrets.
- The repo contains **no** `.env`, no `config.json`, no DB, no resumes.
- CI fails the build if a token pattern is found in a tracked file.
