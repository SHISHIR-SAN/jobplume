# Cost and quota ledger

Everything here is $0. This document exists so no source is silently overrun, and
so the shared Tavily quota never collides with the other app.

## Monthly budget

| Resource | Free allowance | Our budget | Headroom |
|---|---|---|---|
| GitHub Actions (public repo) | unlimited | 12 runs/day × ~8 min ≈ 2,900 min | n/a (free) |
| Turso | 9 GB storage, ~1B row reads | < 100 MB | enormous |
| Cloudflare Pages | unlimited static + 100k Worker req/day | < 5k/day | enormous |
| Cloudflare Access | 50 users | 1 | enormous |
| Groq (LLM) | free tier RPM/RPD | 20–40 calls/day (tailoring) | moderate |
| **Jooble** | 100 req/day | **100/day**, matrixed | 0 |
| **Tavily** | 1,000/month **shared** | **250/month** | 750 for other app |
| Findwork | small monthly | 4 queries/run (~120/month) | — |
| JobSpy | none, but rate-limited | 6 queries/run, Indeed + Google in CI | — |

## Tavily budget rules

```
monthly_cap: 250
per_run_cap: 50
min_interval_hours: 72        # ~2 runs/week
cache_ttl_days: 90
on_exhausted: stop
```

Enforcement:
1. `events` row of type `tavily_call` on every call.
2. `criteria`/`runtime` row holds `tavily_used_this_month`.
3. Before a call: `if used >= cap: return []` and log a `budget_exhausted` event.
4. Query cache table: `query_hash → result_json, created_at`; skip if fresh.

**Order of discovery effort (cheapest first):**
1. seed slug pool (74k names, free)
2. slug probing (free, unlimited)
3. Tavily (250/month, residual only)

## Jooble budget rules

- Build the matrix once per day, deterministic rotation by day-of-year.
- Persist per-query yield; next day's matrix shifts weight toward queries that
  produced matches.
- Never call Jooble for a function the matrix already covered today.
- Hard stop at 100; log `budget_exhausted` rather than silently dropping.

## LLM budget rules

| Use | Model | Calls/day |
|---|---|---|
| Borderline scoring | `gpt-oss-20b` (Groq) | band-limited, ~10–30 |
| Resume tailoring | `gpt-oss-120b` | Tier A only, ≤ 20 |
| Taxonomy expansion | one-off, per new domain | ~1 per domain |
| Cover letters | on demand only | 0 by default |

Circuit breaker: a provider that returns 429/quota error is skipped for the rest
of the UTC day and recorded as a `provider_exhausted` event.

## Cost-growth triggers

| If this happens | Then |
|---|---|
| Matched volume < 100/day for 5 days | Add Workday + iCIMS connectors; raise ATS slug budget |
| Turso storage > 1 GB | Prune `jobs` older than 90 days and `events` older than 180 |
| LLM spend appears | Tighten the borderline band before buying capacity |
| Need instant scans | Move to a $5 VPS (same code) before paying for a scheduler |
