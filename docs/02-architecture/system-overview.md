# System overview

## Process model

There is **no server**. One batch job runs on a schedule, does everything, writes
state, and exits.

```
┌──────────────────────── GitHub Actions (cron, 10–12×/day) ────────────────────────┐
│                                                                                   │
│  1. acquire run lock (concurrency group in workflow)                              │
│  2. load criteria (Turso) + slug rotation state                                   │
│  3. fetch sources by lane                                                         │
│  4. normalize → canonicalize → dedupe                                             │
│  5. gates (function, seniority, pay, geo, negative/scam, freshness)               │
│  6. score (local; LLM only in borderline band)                                    │
│  7. tier assignment                                                               │
│  8. persist all jobs + user_jobs + dry-run counters                               │
│  9. tailor resume + PDF for Tier A only                                           │
│ 10. send Telegram digest (Tier A)                                                 │
│ 11. write CSV artifact (Tier A+B)                                                 │
│ 12. emit dry-run report + health alerts                                           │
│                                                                                   │
└───────────────────────────────────────────────────────────────────────────────────┘
        │                    │                        │
        ▼                    ▼                        ▼
   Turso (state)      Telegram Bot API         GitHub Artifacts
   jobs, user_jobs,   (push only)              (CSV per run, 30d)
   criteria, events
        │
        ▼
   Cloudflare Pages (dashboard) ──► Cloudflare Worker (read/write API) ──► Turso
        │
        └─ protected by Cloudflare Access (email OTP)
```

## Why batch instead of a daemon

| Need | Daemon | Batch |
|---|---|---|
| Continuous polling | ✅ | ⚠️ 10–12×/day |
| Nothing to corrupt | ❌ | ✅ |
| No crash-loop debugging | ❌ | ✅ |
| Free | ❌ | ✅ |
| Instant `/scan` | ✅ | ⚠️ dashboard button dispatches workflow |

The operator's workflow is daily, not real-time. Batch wins decisively.

## Module layout (target)

```
jobpipeline/
├── criteria.py        # load/validate criteria; defaults; migrations
├── sources/
│   ├── base.py        # SourceConnector, NormalizedJob
│   ├── registry.py    # lane assembly + budgets
│   ├── ats/           # greenhouse, lever, ashby, smartrecruiters, workable,
│   │                  # recruitee, bamboohr, teamtailor, softgarden,
│   │                  # workday, icims, paylocity
│   ├── openapis/      # remotive, remoteok, himalayas, jobicy, arbeitnow,
│   │                  # landing, muse, nofluffjobs, jobtech
│   ├── keyed/         # jooble, findwork
│   ├── aggregators/   # jobspy (linkedin, indeed, naukri, glassdoor, google)
│   └── scrapers/      # jsonld, rss, sitemap, yaml_selectors, playwright
├── pipeline/
│   ├── normalize.py   # canonical company/title/location
│   ├── resolve.py     # aggregator → ATS resolution
│   ├── dedupe.py      # hash + fuzzy, time-windowed
│   ├── taxonomy.py    # title parser, function/domain matching
│   ├── gates.py       # ordered gate stack, reject reasons
│   ├── score.py       # local + borderline LLM
│   └── tiers.py       # A/B/C assignment
├── output/
│   ├── deliver.py     # Telegram
│   ├── csv_export.py
│   └── report.py      # dry-run counters
├── resume/
│   ├── tailor.py      # truth-locked
│   └── pdf.py
├── discover/
│   ├── slugs.py       # probe + validate
│   └── tavily.py      # budgeted enrichment
└── ops/
    ├── health.py      # source rot, alerts
    └── db.py
```

`worker.py` becomes the batch entry point (`run.py`) and orchestrates the above.

## Data flow invariants

1. **A job row is immutable once created.** Re-observation updates
   `last_seen_at`, never `posted_at`.
2. **A user_job is the unit of action.** States: `QUEUED → DELIVERED → SAVED |
   APPLIED | SKIPPED | BAD → INTERVIEW | OFFER | REJECTED | EXPIRED`.
3. **Rejection is recorded, not discarded.** Every gated job gets a
   `reject_reason` so the dry-run report is explainable.
4. **Delivery is idempotent.** A job already in `DELIVERED` is never re-sent.
5. **Tailoring is lazy.** Only Tier A gets a PDF, at send time.
