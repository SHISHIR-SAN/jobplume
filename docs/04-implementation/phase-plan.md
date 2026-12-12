# Phase plan

Eight phases. Each has a **deliverable**, an **acceptance test**, and an
**unblock**. Do not start a phase before the previous acceptance test passes.

Estimates assume one operator + one agent, part-time.

---

## Phase 1 — Skeleton and CSV pipeline (2 days)

**Deliverable**
- Repo restructured to the module layout in `02-architecture/system-overview.md`
- `criteria` loaded from Turso (or a local libSQL file for development)
- Turso schema migrated; `db.py` switched to libSQL
- Sources: 3 working lanes (greenhouse, remotive, jooble) with budget caps
- Gates 3–5 + function/seniority only (pay/geo stubbed to pass)
- Outputs: `jobs-*.csv` + a Telegram message listing rows
- `run_records` + counter instrumentation

**Acceptance**
- `python -m jobpipeline.run --once` produces a CSV with ≥ 50 rows
- Re-running immediately produces **0 new** rows
- The dry-run table prints per-source counters

**Unblocks:** Phase 2.

---

## Phase 2 — Taxonomy and title parser (3 days)

**Deliverable**
- `config/taxonomy/{seniority,functions,domains}.yaml`
- ESCO/O*NET seed extraction (one-off script)
- `parse_title()` with longest-token precedence
- Review queue for unparsed titles (`parsed=False`)
- Unit tests for every case in `03-design/title-taxonomy.md`

**Acceptance**
- `"Assistant Manager – Client Success (AI Data)"` → lead_manager / customer_success / ai_data_annotation
- `"Senior Data Engineer"` → rejected at `stage=function`
- `"Customer Success Manager"` at `"Scale AI"` → domain boost applied
- Unparsed rate < 15% on a 500-job sample

**Unblocks:** Phase 3 (gates need the taxonomy).

---

## Phase 3 — Full gate stack + pay model (3 days)

**Deliverable**
- Gates 6–10 in the documented order, each recording `reject_stage`/`reject_reason`
- Dual pay model with min/max/period/basis, FX table, `ctc_factor`, interval overlap
- Geo lanes A/B (extend the existing tested `_geo_ok`)
- Scam/quality scorer
- Negative blocklist from config
- Threshold raised to 55; LLM band unchanged

**Acceptance**
- Every acceptance test in `03-design/pay-model.md` passes
- Every geo test in `tests/test_geo.py` still passes
- A 500-job sample yields < 20% false positives on manual review
- The dry-run report attributes every drop to a reason

**Unblocks:** Phase 4.

---

## Phase 4 — ATS breadth (3 days)

**Deliverable**
- Workday connector (POST cxs endpoint, pagination, tenant/site parsing)
- iCIMS and Paylocity connectors
- One-off slug validation sweep → `ats_companies.is_live`
- Relevance-weighted rotation replacing naive LRU (`yield_30d`, `match_rate_30d`,
  `priority`)
- Slug probing script (`discover/slugs.py`) — free alternative to Tavily

**Acceptance**
- ≥ 25k live slugs recorded
- A single run fetches ≥ 3,000 ATS boards within the time budget (< 8 min)
- Matched volume ≥ 100/day with the real criteria
- Workday returns > 0 jobs for ≥ 70% of probed tenants

**Unblocks:** Phase 5. **This is the volume unlock.**

---

## Phase 5 — Scraper engine (3 days)

**Deliverable**
- JSON-LD extractor (generic, no per-site config)
- RSS + sitemap layers
- YAML selector definitions for 3 India portals (Foundit, Cutshort, Shine)
- Politeness layer (robots, rate limit, ETag cache, backoff)
- Selector-drift alarm
- "Add portal" authoring helper (auto-detect → draft YAML → preview → approve)

**Acceptance**
- Adding a new portal requires only a YAML file
- Zero parsed jobs for 3 runs triggers an alert
- India portal yield ≥ 20 matched/day

**Unblocks:** Phase 6.

---

## Phase 6 — Keyed sources, resolution, Tavily (2 days)

**Deliverable**
- Jooble query-matrix scheduler with per-query yield memory
- Findwork adapter
- Aggregator → ATS resolution with `>60%` hit rate
- Tavily batched enrichment job with 250/month cap, 90-day cache, hard stop
- Platform registry (40+ platforms) + onboarding tracker data

**Acceptance**
- Jooble never exceeds 100 calls/day
- Tavily never exceeds 250 calls/month; a second run on the same day is a no-op
- Resolved jobs use direct ATS URLs in the digest

**Unblocks:** Phase 7.

---

## Phase 7 — Dashboard and Cloudflare (3 days)

**Deliverable**
- `app.jobplume.com` on Cloudflare Pages
- Cloudflare Worker API (read/write Turso)
- Cloudflare Access protection
- Screens: Today (Tier A), All jobs (filter/sort), Criteria editor, Platform
  tracker, Funnel, Run log
- "Scan now" button → workflow dispatch
- CSV download

**Acceptance**
- Login via email OTP works; anonymous access is blocked
- Criteria edit round-trips YAML and shows a live preview count
- Applying a filter shows the same count as the dry-run report
- No secret is present in the Pages bundle

**Unblocks:** Phase 8.

---

## Phase 8 — Apply kit, follow-ups, variants (3 days)

**Deliverable**
- PDF + DOCX + blurb + keyword-gap per Tier A job
- Day-5 / Day-10 follow-up nudges
- Resume variant A/B with response-rate reporting
- Funnel analytics by source and variant
- Nightly sweep (expiry, dedupe cleanup, prune)

**Acceptance**
- Every Tier A job arrives with 4 artifacts
- Follow-ups fire exactly once per job per interval
- Variant response rates are visible after 50 applications

---

## Cross-phase rules

1. **Tests before merge.** Every phase adds tests; `pytest` must pass in CI.
2. **Archive, don't delete.** Removals go to `docs/archive/` first (ADR-019).
3. **Dry-run first.** Any change to gates must be validated against a stored
   snapshot of ~1,000 jobs and the before/after counts compared.
4. **No secrets in the repo.** Enforced by `.gitignore` + a CI check.
5. **Docs move with code.** If a phase changes a documented behaviour, update the
   doc in the same commit.

## What is explicitly *not* in these phases

Billing, multi-user, Mini App, affiliate, auto-apply, cover letters for all,
postgres, kubernetes, a VPS. See `01-product/non-goals.md`.
