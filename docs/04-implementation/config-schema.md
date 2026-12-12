# Criteria schema (the contract)

One document defines the entire operating profile. It is stored in
`criteria.document` (Turso) and is editable in the dashboard. YAML is only the
import/export format.

```yaml
version: 3
updated_at: "2026-12-12T00:00:00Z"

operator:
  name: "Alex Morgan"          # replace with your own name
  timezone: "Asia/Kolkata"
  digest_time: "07:30"
  years_experience: 10

# ── WHAT ────────────────────────────────────────────────────────────────
functions:                      # hard gate; at least one must match
  - ai_training_annotation
  - qa_quality
  - customer_success
  - trust_and_safety
  - operations
  - kyc_transactions
  - inside_sales_bd

domains:                        # score boost; strict=true makes it a gate
  ai_data_annotation: { boost: 15, strict: false }
  fintech_banking:    { boost: 8,  strict: false }
  tech_saas:          { boost: 5,  strict: false }
  bpo_services:       { boost: 3,  strict: false }

seniority:
  allow:  [lead_manager, senior, mid]
  reject: [entry]
  primary: [lead_manager, senior]
  min_years: 4
  max_years: 12

# ── WHERE ───────────────────────────────────────────────────────────────
geo:
  lane_a:                       # primary: worldwide remote
    enabled: true
    require_worldwide: true
    allow_region_remote: true   # e.g. "EMEA remote" if India is in EMEA coverage
  lane_b:                       # top-up: India onsite/hybrid with strong WFH signal
    enabled: true
    countries: [IN]
    allow_onsite: true
    allow_hybrid: true
    require_wfh_signal: true
    wfh_terms: [remote, work from home, wfh, hybrid, flexible, distributed]

# ── HOW MUCH ────────────────────────────────────────────────────────────
pay:
  compare_currency: INR
  ctc_factor: 0.75
  unknown_policy: deprioritize
  lanes:
    india_onsite:  { currency: INR, period: month, basis: take_home,
                     min: 100000, max: 250000, enforce_min: true, enforce_max: false }
    india_remote:  { currency: INR, period: month, basis: take_home,
                     min: 100000, max: 300000, enforce_min: true, enforce_max: false }
    global_remote: { currency: USD, period: month, basis: take_home,
                     min: 2000,   max: 6000,   enforce_min: true, enforce_max: false }
  hourly: { floor_usd: 10, ceiling_usd: 150, assumed_hours_week: 40 }

# ── QUALITY ─────────────────────────────────────────────────────────────
freshness:
  max_age_days: 14
  per_source: { linkedin: 10, indeed: 10, naukri: 7, greenhouse: 30, lever: 30 }
  on_missing_posted_at: deprioritize

quality:
  min_score: 40
  block_agencies: true
  agency_domains: [randstad, adecco, manpower, recooty, ...]

negative_keywords:
  - commission only
  - unpaid
  - registration fee
  - pay for training
  - fresher
  - intern
  - trainee
  - whatsapp
  - telegram channel
  - dm me
  - data entry
  - typing job
  - insurance sales

# ── SCORING ─────────────────────────────────────────────────────────────
scoring:
  threshold: 55                  # raised from 42; see ADR-010
  llm_band: [-15, +10]
  weights:
    title_similarity: 0.35
    skill_coverage: 0.25
    keyword_coverage: 0.20
    domain: 0.10
    recency: 0.10

# ── SOURCES ─────────────────────────────────────────────────────────────
sources:
  ats: true
  openapis: true
  keyed: true
  aggregators: true
  scrapers: true
  platform_registry: true

  budgets:
    jooble_per_day: 100
    workday_slugs_per_run: 400
    ats_slugs_per_run: 600
    jobspy_per_run: 30
    scraper_pages_per_run: 200

  disabled: []                   # e.g. [freelancer, gov]

# ── OUTPUT ──────────────────────────────────────────────────────────────
delivery:
  telegram: true
  csv: true
  tier_a_cap: 20
  follow_up_days: [5, 10]
  resume_variants: [annotation_ops, customer_ops]

# ── TAXONOMY OVERRIDES (learned) ────────────────────────────────────────
taxonomy_overrides:
  extra_function_stems: {}       # function -> [stems] added from the review queue
  extra_domain_terms: {}         # domain -> [terms]
  blocked_titles: []             # exact titles the operator marked BAD
```

## Validation rules

- Every `functions` key must exist in `config/taxonomy/functions.yaml`.
- Every `domains` key must exist in `config/taxonomy/domains.yaml`.
- `min < max` per lane; `enforce_min`/`enforce_max` booleans.
- `threshold` in `[0, 100]`; `llm_band` ordered `[lo, hi]`.
- `digest_time` valid `HH:MM`; `timezone` a valid IANA name.
- `tier_a_cap` in `[5, 40]`.
- Unknown keys → error (typos must not silently do nothing).

## Versioning

- Every save increments `version`.
- Each `run_records` row stores `criteria_version`.
- Changing criteria never rewrites historical `user_jobs` — tiers are recomputed
  only for `QUEUED` rows on the next run.

## Import / export

- Dashboard: `Export YAML` (download), `Import YAML` (validate → preview diff →
  apply).
- The repo contains `config/criteria.example.yaml` with **no personal data**.
  The live document lives only in Turso.
