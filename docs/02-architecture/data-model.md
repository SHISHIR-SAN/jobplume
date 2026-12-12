# Data model

Target schema. Existing tables are kept unless marked **NEW**; columns marked
**+** are additions to existing tables.

## `criteria` (**NEW** — replaces per-user settings)

Single row (id=1) holding the whole operating profile as JSON, plus typed columns
for anything the dashboard filters on.

| Column | Type | Notes |
|---|---|---|
| `id` | int PK | always 1 |
| `version` | int | bumped on every save; runs pin a version |
| `document` | JSON | full criteria config (see `04-implementation/config-schema.md`) |
| `updated_at` | datetime | |

Rationale: one operator, one profile. History is preserved by copying the JSON
into the run record.

## `users` (kept, minimal)

| Column | Notes |
|---|---|
| `id`, `telegram_id`, `name`, `status`, `created_at` | one row in practice |
| `settings_json` | **legacy**; superseded by `criteria` |

## `profiles` (kept)

Parsed resume: `resume_json`, `raw_text`, `skills`, `roles`, `keywords`,
`exclusions`, `countries`, `remote_ok`, `seniority`, `timezone`, `years_experience` **+**.

Additions: `resume_variants_json` **+** (A/B variants), `take_home_basis` **+**.

## `jobs` (kept)

| Column | Notes |
|---|---|
| `id`, `title`, `company`, `company_norm`, `location`, `country_code` | |
| `url`, `apply_url` **+** | `apply_url` differs after ATS resolution |
| `source`, `source_job_id`, `dedup_key` | |
| `description`, `posted_at`, `discovered_at`, `last_seen_at` **+** | |
| `salary_min`, `salary_max`, `salary_currency`, `salary_period` **+**, `salary_basis` **+** | normalized pay |
| `is_remote`, `remote_scope` **+** (`worldwide` / `country` / `region` / `unknown`) | |
| `seniority_band` **+**, `function` **+**, `domain` **+** | taxonomy output |
| `ats_type` **+**, `ats_slug` **+** | for resolution + dedupe |
| `status` (`OPEN` / `EXPIRED` / `DEAD`) **+** | liveness |
| `job_quality` **+** (0–100) | ghost/scam heuristic |
| `raw_json` | source payload |

Indexes: `(company_norm, title_norm)`, `(posted_at)`, `(ats_type, ats_slug)`,
`(dedup_key)`.

## `user_jobs` (kept)

| Column | Notes |
|---|---|
| `id`, `user_id`, `job_id` | |
| `score`, `reason`, `matched_skills`, `missing_skills` | |
| `state` | `QUEUED → DELIVERED → SAVED/APPLIED/SKIPPED/BAD → INTERVIEW/OFFER/REJECTED/EXPIRED` |
| `tier` **+** (`A`/`B`/`C`) | |
| `reject_stage` **+**, `reject_reason` **+** | explains every drop |
| `pay_verdict` **+** (`pass` / `below_min` / `above_max` / `unknown`) | |
| `delivered_at`, `applied_at`, `follow_up_1_at` **+**, `follow_up_2_at` **+** | |
| `resume_version_id` **+**, `resume_variant` **+** | |

Indexes: `(user_id, state)`, `(user_id, tier)`, `(job_id, user_id)` unique.

## `resume_versions` (kept)

`id`, `user_id`, `job_id`, `kind` (`base`/`tailored`), `variant`, `content_hash`,
`pdf_path` (local only), `created_at`. PDFs are **not** stored in the cloud for
the dashboard; they are sent to Telegram and optionally stashed in R2 later.

## `ats_companies` (kept, extended)

| Column | Notes |
|---|---|
| `source`, `slug`, `company_name`, `url` | |
| `is_live` **+**, `last_ok_at` **+**, `last_checked_at` | validation |
| `yield_30d` **+**, `match_rate_30d` **+** | relevance-weighted rotation |
| `priority` **+** (`domain`-derived) | |
| `status` (`active`/`dead`/`blocked`) | |

## `source_health` (kept, extended)

`source`, `status`, `consecutive_failures`, `last_error`, `http_status`,
`latency_ms`, **+** `fetched_24h`, **+** `stale_rate`, **+** `dup_rate`,
**+** `zero_yield_runs`.

## `platform_registry` (**NEW**)

Annotation/Task platforms (not job feeds).

| Column | Notes |
|---|---|
| `name`, `careers_url`, `apply_url`, `ats_type`, `ats_slug` | |
| `pay_model` (`hourly`/`task`/`annual`), `regions`, `test_required` | |
| `onboarding_status` (`not_started`/`applied`/`test_sent`/`approved`/`active`/`rejected`) | |
| `last_checked_at`, `notes` | |

## `run_records` (**NEW**)

One row per scan: `id`, `started_at`, `finished_at`, `criteria_version`,
`fetched`, `new`, `queued`, `tier_a`, `tier_b`, `tier_c`, `delivered`,
`counters_json` (per-source dry-run table), `errors_json`.

This is what makes "why did I get nothing" answerable after the fact.

## `events` (kept)

Append-only: `scan_run`, `source_error`, `delivered`, `applied`, `saved`,
`skipped`, `follow_up_sent`, `tavily_call`, `slug_probe`, `health_alert`.

## State machine

```
                 ┌────────── EXPIRED ◄──────────┐
                 │                              │
NEW ──gate──► QUEUED ──deliver──► DELIVERED ──┬─► APPLIED ──► INTERVIEW ──► OFFER
                 │                             ├─► SAVED  ──► APPLIED
                 └──gate fail──► (no user_job) ├─► SKIPPED
                   reject_stage/reason stored  └─► BAD
```

Rules:
- A job may only move forward; corrections are recorded as events.
- `EXPIRED` is set by the nightly sweep when `posted_at + 45d` or the URL is dead.
- `BAD` means "shown and definitively wrong" — feeds the taxonomy review queue.
