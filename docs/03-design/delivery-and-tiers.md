# Delivery, tiers and outputs

## The rule

> **Send few. Store all.**

A cap on *notifications* is not a cap on *discovery*. The operator sees ~20 things
worth acting on, and every single match is still available in the dashboard and the
CSV.

## Tiers

| Tier | Gates required | Where it appears |
|---|---|---|
| **A** | all gates pass + domain matched + pay known-and-passing + score ≥ threshold | Telegram push + CSV + dashboard |
| **B** | all gates pass, domain optional, pay known-and-passing | CSV + dashboard |
| **C** | all gates pass, pay unknown (`deprioritize`) or score low-band | dashboard only |
| — | any hard gate failed | stored with `reject_stage`; dry-run report only |

Tier A is capped at **20**. If more than 20 qualify, sort by
`score × recency × pay_fit` and take the top 20; the rest become Tier B (never
discarded).

## Schedule

- **One digest per day**, sent by the run closest to `digest_time` (default 07:30
  local from `criteria.timezone`).
- All other runs are silent — they queue only.
- A manual "Send digest now" action exists in the dashboard (and `deliver_now.py`
  for local use).
- If the digest run fails, the next run after +3h sends the backlog (idempotent:
  only `QUEUED` rows).

## Telegram message format

### Header

```
🌅 *12 matches today* — 5 strong, 7 worth a look
_Last 48h · worldwide remote + India_
```

### Per job (Tier A)

```
1. *AI Trainer (RLHF)* — 92%
🏢 Scale AI · 🌍 Worldwide remote · 💰 $25–45/hr
🕒 6h ago · via greenhouse

Why you: RLHF + red teaming + multimodal annotation match.
⚠️ Gap: no Kubernetes (not in JD)

[📄 Resume] [📝 DOCX] [✍️ Blurb] [🚀 Apply] [✅ Applied]
```

### Footer

```
📊 Full list: app.jobplume.com
🧾 CSV attached · 143 total matches today
🔔 Onboarding: DataAnnotation assessment pending
```

Message rules:
- Markdown with **3-tier fallback**: `Markdown + buttons` → `plain + buttons` →
  `plain text`. Cards must never silently vanish.
- The header count must equal the number of cards actually sent (compute after
  sends, or send the header last).
- Buttons are `callback_data`-free in push-only mode where possible; where a
  callback is needed it is handled by the Worker, not a daemon.
- Apply links route directly to `apply_url`. The `/r/` affiliate gateway is
  **removed** (ADR-007).

## Apply kit (per Tier A job)

| Artifact | How | Notes |
|---|---|---|
| **Tailored PDF** | truth-locked `tailor.py` → reportlab | attached as a document |
| **DOCX** | same content, python-docx | many ATS parse DOCX more reliably |
| **Blurb** | 3 lines, LLM, cached | "why me" for the application form |
| **Keyword gap** | deterministic diff | `matched 14/19 · missing: Terraform, Kafka` |
| **Apply link** | `apply_url` | direct ATS preferred |
| **Follow-up reminders** | Day 5 and Day 10 | Telegram nudge, then stop |

## Resume variants (A/B)

- Two variants max (e.g. `annotation_ops` vs `customer_ops`).
- Assignment is deterministic per job id (hash) so it is reproducible.
- `user_jobs.resume_variant` records the assignment.
- After 50 applications, the dashboard shows response rate per variant.
- Variants differ only in **ordering, summary emphasis, and skills ordering** —
  never in facts (truth-lock).

## CSV output (contractual)

File: `artifacts/jobs-YYYY-MM-DDTHHMM.csv`, uploaded as a GitHub Actions artifact
and attached to the Telegram digest.

```csv
tier,score,title,company,location,remote_scope,seniority,function,domain,
pay_min,pay_max,pay_currency,pay_period,pay_basis,pay_annual_inr,
source,posted_at,age_hours,apply_url,url,quality,matched_skills,missing_skills,
resume_variant
```

Rules:
- One row per job per run, **Tier A and B only**.
- Stable column order — the operator's spreadsheets must not break.
- UTF-8, comma-separated, quoted fields.
- Also emit `rejects-YYYY-MM-DDTHHMM.csv` with `reject_stage,reject_reason,count`
  for diagnostics.

## Dry-run report (every run)

Printed to the Actions log **and** stored in `run_records`:

```
SOURCE          FETCHED   NEW  FUNCTION✗  GEO✗  PAY✗  SENIOR✗  QUAL✗  QUEUED
workday            3120  2210        640    310    180       95     60     925
greenhouse          412   310         88     41     22        9     14     136
lever               301   240         71     33     18        7      9     102
jooble              980   710        240    120     60       30     40     220
jobspy/linkedin      87    41         22     14      3        1      1       0
...
TOTAL              6020  4180       1180    590    310      170    140    1510

REJECTS BY REASON: function 1180 · geo 590 · pay 310 · seniority 170 · quality 140
TIERS: A=18  B=126  C=1366
DELIVERED: 18 cards + 1 CSV (2.4 MB)
```

If a run produces zero Tier A, the report must say **why**, and the Telegram
message becomes a one-liner: `0 strong matches today — top reason: function (72%)`.

## Idempotency

- `unique(user_jobs.user_id, user_jobs.job_id)`.
- Delivery only selects `state == QUEUED`.
- On success, `QUEUED → DELIVERED` with `delivered_at`.
- Re-running the same day sends nothing new.

## Failure handling

| Failure | Behaviour |
|---|---|
| Telegram send fails | retry 3× with backoff; then plain-text fallback; if still failing, leave `QUEUED` for the next run and alert |
| PDF generation fails | send the card with the base resume + a warning; never drop the job |
| Tailoring LLM fails | deterministic reorder-only fallback (already exists) |
| One source fails | log `source_error`, continue; alert only after 3 consecutive failures |
| DB unavailable | fail the run loudly; do not attempt to send a partial digest |
