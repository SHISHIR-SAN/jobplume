# Local residential-IP scan

GitHub Actions runs from datacenter IPs, so Naukri, LinkedIn, Indeed, Glassdoor
and Bayt block or captcha it (HTTP 406/403/429). The same connectors work from a
home connection. `scripts/local_scan.sh` is the supported way to run them.

## Why

Most India and Middle East volume lives on portals that refuse datacenter
traffic. The hosted scan still covers ATS boards, Workable, BambooHR, RSS and
Jooble; the local scan adds the portal slice without paying for residential
proxies.

## Setup (once)

```bash
cp .env.local.example .env.local
$EDITOR .env.local          # TURSO_URL, TURSO_TOKEN, optional Telegram
chmod +x scripts/local_scan.sh
```

`.env.local` is git-ignored. Never commit it.

## Run

```bash
./scripts/local_scan.sh                  # scan, push to Turso
./scripts/local_scan.sh --send-digest    # scan and send Telegram now
./scripts/local_scan.sh --dry-run        # counters only, no DB writes
```

The script sets:

| Variable | Default |
|---|---|
| `JSP_JOPSPY_SITES` | `naukri,bayt,linkedin,indeed,google` |
| `JSP_JOPSPY_LOCATIONS` | `India,Dubai,United Arab Emirates,Saudi Arabia,Qatar,Kuwait,Bahrain,Oman,Abu Dhabi` |
| `JSP_JOPSPY_REMOTE_ONLY` | `0` (includes onsite/hybrid India jobs) |
| `JSP_JOPSPY_RESULTS` | `25` per query |
| `JSP_JOPSPY_MAX_QUERIES` | `24` per run |

Add open APIs to the same run if you want:

```bash
JSP_LOCAL_SOURCES=jobspy,workable,bamboohr,weworkremotely,foundit,timesjobs ./scripts/local_scan.sh
```

## What to expect

- Naukri/Bayt return India/Gulf results from a home IP; LinkedIn may still
  rate-limit if queried too hard (lower `JSP_JOPSPY_MAX_QUERIES`).
- Results are deduped against Turso, so a local run does not duplicate the
  hosted scan.
- The scan pushes to Turso, so the dashboard and the next scheduled digest see
  the new rows.

## Scheduling locally (optional)

If the hosted cron is unreliable, run the local scan from `cron`/systemd every
two hours instead:

```cron
0 */2 * * * cd /path/to/jobplume && ./scripts/local_scan.sh >> data/local-scan.log 2>&1
```

Keep `--send-digest` off in cron if the hosted workflow already sends digests,
to avoid duplicate Telegram messages.
