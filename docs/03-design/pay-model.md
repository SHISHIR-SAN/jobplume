# Pay model

## Requirements

1. India and global roles need **different floors**.
2. Both a **minimum and a maximum** must be editable — min is a hard gate, max
   filters out roles above the target band.
3. Everything must be changeable from the dashboard, never hardcoded.
4. Posted salaries are usually **CTC/gross**, while the operator thinks in
   **take-home**. The model must correct for that.
5. Many ATS postings have **no salary at all**. That must not silently reject them.

## Schema

```yaml
pay:
  compare_currency: INR          # sorting only; gates use the lane currency
  fx:
    provider: frankfurter        # free, no key
    refresh: weekly
    fallback: bundled_table
  ctc_factor: 0.75               # posted CTC → take-home estimate

  lanes:
    india_onsite:
      currency: INR
      period: month
      basis: take_home
      min: 100000
      max: 250000
      enforce_min: true
      enforce_max: false
    india_remote:
      currency: INR
      period: month
      basis: take_home
      min: 100000
      max: 300000
      enforce_min: true
      enforce_max: false
    global_remote:
      currency: USD
      period: month
      basis: take_home
      min: 2000
      max: 6000
      enforce_min: true
      enforce_max: false

  hourly:
    floor_usd: 10
    ceiling_usd: 150

  unknown_policy: deprioritize   # allow | deprioritize | reject
```

## Semantics

| Field | Behaviour |
|---|---|
| `min` | **Hard gate.** `job_max < min` → `pay:below_min`. |
| `max` | **Soft by default.** `job_min > max` → tier-down, not reject. Set `enforce_max` to hard-reject. |
| `period` | `hour` / `day` / `month` / `year`; converted to the lane's period. |
| `basis` | `take_home` / `ctc` / `gross`. Conversion via `ctc_factor`. |
| `currency` | FX-converted to `compare_currency` for sorting only. |
| `unknown_policy` | `allow` (Tier B) · `deprioritize` (Tier C) · `reject` |

## Why a max exists

A ₹60L "Director of AI Training" is at the right function and domain but two
seniority levels above target. The max cap demotes it so it doesn't consume one of
the 20 Tier A slots. It is a **ranking tool** first and a filter second.

## Comparison is interval overlap, not a point

A posting of `₹12–18 LPA` must be read as an interval.

```
job_lo, job_hi = normalize(job.salary_min, job.salary_max, job.period, job.basis)

below   = job_hi < lane.min
above   = job_lo > lane.max
passes  = not below and (not above or not lane.enforce_max)
```

Consequences:
- Floor ₹1.0L/mo, job ₹0.9–1.4L → **passes** (range reaches the floor).
- Floor ₹1.0L/mo, job ₹0.6–0.9L → **below_min**.
- Cap ₹2.5L/mo, job ₹2.6–3.2L → **above_max** → tier-down (or reject if enforced).

## Basis correction (the important detail)

Indian postings almost always quote **CTC**. Take-home is roughly 70–80% after PF,
gratuity, variable pay and tax.

```
take_home ≈ ctc × 0.75
```

So a **₹1,00,000/month take-home** target requires looking at **≈ ₹1,33,000/month
CTC** (≈ ₹16 LPA). If the code compared a take-home floor against a CTC figure
directly, it would surface ₹1L-CTC jobs paying ~₹75k in hand — exactly the failure
the operator would feel as "these jobs are useless."

Rules:
- `salary_basis` is set when parsing: explicit "CTC"/"LPA"/"gross" → `ctc`;
  "in hand"/"take home" → `take_home`; unknown → `gross`.
- When `basis == ctc` and lane basis is `take_home`, multiply by `ctc_factor`.
- `ctc_factor` is editable.

## Currency and period normalization

```
annual = amount * {hour: 2080, day: 250, month: 12, year: 1}[period]
compare = annual * fx_to(compare_currency)
```

FX from `frankfurter.app` (free, ECB data, no key), cached weekly, with a bundled
fallback table so a network failure never breaks the pipeline. INR/USD is the only
pair that matters in practice; EUR/GBP are stored for global roles.

## Salary extraction

Order of attempts:
1. **Structured** — JSON-LD `baseSalary` (most reliable) or source API fields
   (Remotive, Himalayas, NoFluffJobs).
2. **Regex on JD** — `₹?\s?(\d+(?:\.\d+)?)\s?(LPA|lakh|lakhs|k|K|per annum|p.a.|/yr|/month|per month|hr|hourly)`
   plus currency symbols (`₹ $ € £`).
3. **LLM fallback** — only for Tier A candidates with no parsed salary; one call.

Store: `salary_min`, `salary_max`, `salary_currency`, `salary_period`,
`salary_basis`, and a derived `salary_annual_compare`.

## Hourly / task work (Outlier, DataAnnotation, Mercor)

These pay per hour or per task and have no annual figure.

- Use `hourly.floor_usd` / `ceiling_usd`.
- Estimate monthly = `rate × hours_per_week × 4.33`, with `hours_per_week`
  configurable (default 40).
- Never hard-reject an hourly role for lacking an annual salary.
- Tag `pay_model: hourly` so the dashboard can separate them from annual roles.

## Dashboard controls

- Two-handle slider + numeric inputs, **per lane**.
- Basis toggle (take-home / CTC) per lane.
- Live preview: *"This range shows 143 of 512 queued. Max cap removes 27
  over-band roles. Unknown salary: 88 jobs."*
- "Reset to market defaults" button.
- Every change bumps `criteria.version` and is recorded in `events`.

## Acceptance tests

- `below_min`: floor 100k, job 60–90k → reject.
- `overlap_pass`: floor 100k, job 90–140k → pass.
- `above_max_soft`: cap 250k, job 260–320k → tier-down, not rejected.
- `above_max_hard`: same with `enforce_max: true` → reject.
- `ctc_correction`: lane take_home 100k, job CTC 120k/mo → 90k take-home →
  **below_min** (correct).
- `unknown_deprioritize`: no salary → Tier C, not rejected.
- `hourly`: $25/hr, floor $10 → pass, `pay_model=hourly`.
- `fx`: $2,000/mo USD → ≈ ₹1.75L/mo at 87.5 INR/USD.
