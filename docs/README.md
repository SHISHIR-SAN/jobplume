# JobPlume — Documentation

> **Start here.** This tree is the single source of truth for what JobPlume is,
> how it is built, and why every decision was made. If code and docs disagree,
> the code is wrong unless a newer ADR says otherwise.

## Current state (2026-12)

JobPlume is a **single-user, personal job-search engine** that discovers jobs from
company ATS boards, keyless job APIs, keyed-free aggregators and a configurable
scraper engine; filters them through a taxonomy-driven gate stack; ranks them;
and pushes a small apply-ready digest to Telegram (PDF + DOCX + blurb + apply
link). Everything else is stored and browsable in a hosted dashboard.

It is **not** a SaaS. There is no billing, no multi-tenant auth, no Mini App,
no affiliate program, and no auto-apply.

## Map

| Folder | Read this when… |
|---|---|
| `01-product/` | You need to know what the product is and what it refuses to be |
| `02-architecture/` | You need the system shape, runtime, data model, or source list |
| `03-design/` | You are implementing a specific subsystem (taxonomy, gates, pay, scraping) |
| `04-implementation/` | You are writing code, config, or workflows |
| `05-operations/` | Something broke, or you need to run/force/debug a scan |

## The five-minute version

```
SOURCES ─► NORMALIZE ─► DEDUPE ─► GATES ─► SCORE ─► TIER ─► OUTPUTS
                                                  │
                            ┌─────────────────────┼─────────────────────┐
                            │                     │                     │
                       Telegram Tier A      CSV Tier A+B        Dashboard (all)
```

- **Sources:** ATS-first. ~30 connectors today, target ~40 after Workday/iCIMS/Paylocity.
- **Gates:** function → seniority → pay → geo → negative/scam → freshness.
- **Output:** max ~20 pushed to Telegram; 100–300+/day visible in dashboard/CSV.
- **Hosting:** GitHub Actions (public repo) + Turso + Cloudflare Pages. **No VM.**

## Key documents

- [`DECISIONS.md`](DECISIONS.md) — every architectural decision, numbered. Read before proposing changes.
- [`02-architecture/system-overview.md`](02-architecture/system-overview.md) — the diagram in full.
- [`03-design/gates-and-scoring.md`](03-design/gates-and-scoring.md) — exact gate order and reject reasons.
- [`03-design/pay-model.md`](03-design/pay-model.md) — the min/max/currency/basis model.
- [`03-design/explore.md`](03-design/explore.md) — dashboard library + live search and why they cannot affect Telegram.
- [`04-implementation/credentials.md`](04-implementation/credentials.md) — where keys live; adding APIs and LLM providers; rotation.
- [`04-implementation/phase-plan.md`](04-implementation/phase-plan.md) — what gets built, in what order.
- [`05-operations/troubleshooting.md`](05-operations/troubleshooting.md) — "I got no jobs" decision tree.
