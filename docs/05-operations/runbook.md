# Runbook

## Daily (2 minutes)

1. Open `https://app.jobplume.com` → **Today**.
2. Work the Tier A list: **Open apply** → apply → **Applied**.
3. If the list looks wrong, open **Runs** → latest → read the counters table.

## Weekly (10 minutes)

1. **Runs** → source health. Park sources that stay `error`/`zero` for 3+ runs.
2. **Runs** → funnel + counters. A dominant reject stage tells you which gate is
   too tight.
3. **All jobs** → triage Tier B; export CSV if you want a spreadsheet session.

## Forcing a scan

- Dashboard → **Runs** → **Scan now**
- or `gh workflow run scan.yml`
- or GitHub mobile app → Actions → scan → Run workflow

## Local run

```bash
source .venv/bin/activate
python -m jobpipeline.run --once --dry-run          # no DB writes, no send
python -m jobpipeline.run --once --send-digest      # scan and force a digest
python -m jobpipeline.run --once --sources lever,greenhouse --limit 50
```

Without `TURSO_URL`/`TURSO_TOKEN` the run uses only the local sqlite file. With
them, it pulls the remote state first and pushes the result back.

## Changing criteria

1. Dashboard → **Criteria**.
2. Adjust; watch the live preview count.
3. Save. The next run uses the new version.
4. If you make a mess: **Export JSON** before saving, then **Import JSON** to roll
   back. Every save bumps `criteria.version`.

## Rotating a key

1. Generate the new key at the provider.
2. Update the GitHub Actions secret **and** the Cloudflare Pages env var if the
   dashboard uses it.
3. Revoke the old key at the provider.
4. Run a scan; check `Runs → errors`.

## Adding a source

1. ATS with a slug list → add to `seeds/ats_slugs/` and a connector (see
   `04-implementation/connectors/`).
2. Keyless remote API → add a module under `jobpipeline/sources/` and register it
   in `sources/registry.py`.
3. Keyed API → add the key as an Actions secret and a budget entry in
   `02-architecture/cost-and-quotas.md`.

## Adding a domain or function

Dashboard → **Criteria → Taxonomy** → add terms → save. No deploy. If it is a
whole new domain, optionally run a one-off LLM expansion and review the output.

## Backups

- Turso: `turso db export <db> --output backup.sql` weekly (or rely on Turso
  point-in-time restore).
- Criteria: **Export JSON** monthly and keep it somewhere private (the repo is
  public; live criteria lives in Turso).
- Code: git.

## Incident: nothing delivered

1. `Runs` → did a run happen? If not → Actions is disabled (60-day rule) or cron
   changed. Check the workflow file.
2. Run happened, `tier_a = 0` → read the counters; the dominant reject reason tells
   you which gate is over-tight.
3. `tier_a > 0` but no Telegram → check the `delivered` column and the run log for
   Telegram errors; verify the bot token and `TELEGRAM_CHAT_ID`.
4. `delivered > 0` but you saw nothing → check the chat is not muted and that the
   message was not sent to a different chat.

## Incident: duplicate notifications

- Should be impossible (`unique(user_id, job_id)` + `state == QUEUED` selection).
- If it happens, check `delivery` selects `QUEUED` and that no row is reset to
  `QUEUED` after delivery.

## Incident: Turso unavailable

- Sync is best-effort: a pull/push failure is logged (`turso pull/push skipped`)
  and the scan still runs against the local sqlite working copy.
- Check Turso status, token expiry, and the `TURSO_URL` secret. The next run
  re-syncs; nothing is lost locally.
- If the local Actions cache is also gone, the next run re-pulls everything from
  Turso (jobs + user_jobs) before scanning.

## Incident: a source returns 0

- `Runs` → per-source row: `fetched`, `new`, `dup_rate`, `last_error`.
- `fetched=0` → network/blocking. `fetched>0, new=0` → dedupe or parsing.
- 3 consecutive runs → the alert already tells you; park or fix the selector.

## Deployment

- **Scan code**: `git push` to `main`; the next scheduled workflow uses it.
- **Dashboard**: Cloudflare Pages builds `site/` on the same push.
- First-time setup, env vars and Access: see **[deploy.md](deploy.md)**.

## Escalation order when stuck

1. `05-operations/troubleshooting.md` decision tree
2. `Runs` counters for the last 3 runs
3. `source_health` for the failing source
4. The relevant design doc (`03-design/`)
