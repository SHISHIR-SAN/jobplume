# Runtime and hosting

## Stack

| Layer | Choice | Cost | Card required |
|---|---|---|---|
| Compute | **GitHub Actions** (cron + manual dispatch) | $0 on public repo | No |
| Database | **Turso** (libSQL, SQLite-compatible) | $0 free tier | No |
| Dashboard | **Cloudflare Pages + Workers** | $0 | No |
| Auth | **Cloudflare Access** (email OTP) | $0 ≤ 50 users | No |
| Files | **GitHub Artifacts** (CSV, 30-day retention) | $0 | No |
| PDFs | Sent directly to Telegram | $0 | No |
| DNS/TLS | Cloudflare | $0 | No |
| LLM | Groq free tier → OpenRouter/Gemini fallback | $0 | No |

**Total: $0/month, no credit card, no server.**

## Why not a free VM

| Option | Result |
|---|---|
| GCP e2-micro | Free tier expired; charged ₹100; instance deleted |
| Oracle Always Free | Account rejected at provisioning |
| AWS/Azure free tier | Card required, same expiry trap |
| Fly.io / Render / Railway | Card required, or sleeps |
| Android + Termux | Viable but operationally miserable |

GitHub Actions is the only free tier that is **unconditionally free for public
repos, needs no card, and has no uptime to manage.**

## GitHub Actions constraints (and mitigations)

| Constraint | Value | Mitigation |
|---|---|---|
| Cron minimum interval | 5 minutes | We use 10–12×/day |
| Cron punctuality | best-effort, 5–30 min late | Scan window, not exact time |
| Max job duration | 6 hours | Runs take 5–10 min |
| Private-repo minutes | 2,000/month | **Public repo** = unlimited |
| Inactivity disable | after 60 days with no commits | Heartbeat commit each run |
| Concurrent runs | unlimited (but we don't want them) | `concurrency.group` + cancel-in-progress |
| Ephemeral filesystem | wiped each run | State in Turso; CSV as artifact |

## Schedule

```
cron: "0 2,4,6,8,10,12,14,16,18,20,22,0 * * *"   # every 2h → 12×/day (UTC)
```

12 runs/day is deliberate:
- Sources publish a few times a day; 12 scans ≈ every 2 hours is enough for <48h
  time-to-apply.
- 20×/day is possible for free but adds little; make it a config value, not a code
  change.

The Telegram digest is sent **once**, by the run closest to 07:30 local
(configurable), not by every scan. Other runs only queue.

## Manual scan

Two triggers, both free:
1. GitHub mobile/web → Actions → "Scan now" → Run workflow (`workflow_dispatch`)
2. Dashboard "Scan now" button → Cloudflare Worker calls
   `POST /repos/{owner}/{repo}/actions/workflows/scan.yml/dispatches` with a
   fine-grained token stored as a Worker secret.

## Environment and secrets

| Secret | Where | Purpose |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | GH Actions secret + Worker secret | send messages |
| `TELEGRAM_CHAT_ID` | GH Actions secret | target chat |
| `TURSO_URL`, `TURSO_TOKEN` | GH Actions + Worker | DB |
| `GROQ_API_KEY` (+ fallbacks) | GH Actions | scoring/tailoring |
| `GITHUB_DISPATCH_TOKEN` | Worker secret | "Scan now" button |
| `TAVILY_API_KEY` | GH Actions | batched discovery |
| `JOOBLE_API_KEY`, `FINDWORK_API_KEY` | GH Actions | keyed sources |

**Never** in the repo: resumes, criteria exports containing personal data, DB
dumps, tokens. `.gitignore` must cover `data/`, `*.db`, `config.json`, `.env`.

## Migration path to a VPS (if ever needed)

The architecture is deliberately portable. Moving to a $5 VPS later means:
- `python -m jobpipeline.run` on a systemd timer instead of a workflow
- the same Turso DB, or a local libSQL file
- the same dashboard

No code change beyond the entry point and one systemd unit.
