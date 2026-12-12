# Gates and scoring

Gates run **in a fixed order, cheapest first**, and every failure is recorded with
`reject_stage` + `reject_reason`. A job that fails any hard gate never reaches
scoring.

## Gate order

```
0. NORMALIZE         canonical company/title/location/url
1. RESOLVE           aggregator URL → direct ATS URL (if resolvable)
2. DEDUPE            exact hash, then fuzzy; time-windowed
3. FRESHNESS         posted_at within max_age_days (default 14)
4. LIVENESS          HEAD apply_url (cached 7d); drop 404/410
5. SCAM/QUALITY      ghost + fraud heuristics → job_quality score
6. FUNCTION          must match an allowed function family
7. SENIORITY         band must be allowed; years must overlap
8. PAY               interval overlap vs lane min/max
9. GEO               Lane A worldwide / Lane B India+WFH
10. NEGATIVE         keyword blocklist
11. SCORE            local; LLM only in borderline band
12. TIER             A / B / C
```

Rationale for this order: gates 3–5 are deterministic and cheap and eliminate the
majority of junk before expensive parsing. Gate 6 is the highest-value filter and
must precede pay (a wrong-function job at the right salary is still wrong).

---

## Gate 3 — Freshness

```yaml
freshness:
  max_age_days: 14
  max_age_days_by_source:
    linkedin: 10
    indeed: 10
    naukri: 7
    greenhouse: 30
    lever: 30
  on_missing_posted_at: deprioritize
```

- `posted_at` missing → never hard-reject; mark `freshness_unknown`.
- Compute age from `posted_at`, not `discovered_at`.
- Stale rows are re-checked, not trusted: an old `posted_at` plus a live URL is
  usually a re-post → keep but demote.

## Gate 4 — Liveness

- HEAD the `apply_url`; follow redirects; treat 2xx/3xx as alive.
- On 403/405/501, retry with GET (many hosts block HEAD).
- Cache result 7 days per URL.
- 404/410 → `status=DEAD`, drop.
- Timeout → keep, mark `liveness_unknown` (never drop on network error).

## Gate 5 — Scam / quality

Score 0–100; **drop below 40**.

| Signal | Δ |
|---|---|
| No company domain in apply URL | −25 |
| Contact is a phone number / WhatsApp / Telegram only | −30 |
| Contains `registration fee`, `pay for training`, `investment required` | −100 |
| Contains `commission only`, `unpaid`, `MLM` | −100 |
| Implausible salary (e.g. ₹50,000/day data entry) | −40 |
| Description < 300 chars | −20 |
| Staffing agency domain (list in config) | −10 |
| Posted > 45 days ago | −20 |
| Same (company, title) seen ≥ 3 times in 30 days | −25 |
| Apply URL is a known aggregator redirect | −10 |

```
job_quality = clamp(100 + sum(signals), 0, 100)
if job_quality < 40: reject(stage="quality")
```

## Gate 6 — Function (hard)

```
parsed = parse_title(title, company, description)
if parsed.function not in criteria.functions:      reject("function", parsed.function)
if parsed.function_score < 0.40:                   → review_queue (not silently dropped)
if domain.strict and parsed.domain not allowed:    reject("domain", ...)
```

## Gate 7 — Seniority (hard)

```
band = parsed.band                       # lead_manager | senior | mid | entry
if band in criteria.seniority.reject:    reject("seniority", band)

yr = years_required(jd)                  # "5+ years", "3-6 years", "minimum 8"
if yr is not None:
    if yr.min > criteria.seniority.max_years:      reject("seniority", "over-band")
    if yr.max < criteria.seniority.min_years:      reject("seniority", "under-band")
```

Primary signal is **required years** (4–12 is the sweet spot for a ~10-year
profile). Title tokens confirm but never override a clear year requirement.

**India BPO caveat:** "Senior Process Executive", "Assistant Manager" and "SME" are
mid/lead titles, not senior IC. Never map "Senior" in a BPO title to `senior`
without checking the year range.

## Gate 8 — Geo

**Geo runs before pay**, because geography selects which pay lane (and floor)
applies.

```
scope = detect_scope(job)      # worldwide | country:XX | region | unknown
if scope == worldwide:         lane_a → pass
if scope == country:IN:        lane_b (onsite/hybrid ok) → pass
if scope == country:XX and XX != IN:  reject("geo","country_pinned")
if scope == unknown and is_remote:    reject("geo","unverifiable_remote")
```

Two rules keep this honest:

- **Country detection is location-first.** A city alone is enough when it is
  unambiguous (`New York, NY`, `Washington, DC`, `Bogotá, Colombia`,
  `Toronto, ON`); the description is consulted only for an explicit eligibility
  sentence ("must be based in the US", "authorized to work in the EU").
- **"Fully remote" is not "worldwide."** It is the most common phrase in US-only
  postings. A role becomes Lane A only when the location says worldwide/anywhere,
  or the description says "work from anywhere (in the world)", "location
  independent", "remote worldwide", etc. A bare `Remote` stays
  `unverifiable_remote` and is rejected.

This is deliberately conservative: a missed global role costs one lead; an
ineligible country-pinned role costs an application and pollutes the digest.
Operators who want the broader pool can set
`geo.lane_a.require_worldwide: false` and accept unknown-scope remote roles.

Reuse and extend `worker._restricted_geo()` — it already implements the
anchor-phrase + country-extraction logic and is covered by tests.

## Gate 9 — Pay

See `pay-model.md`. Summary:

```
if salary known:
    if job_max < lane.min:            reject("pay","below_min")
    if job_min > lane.max and enforce_max: reject("pay","above_max")
    if job_min > lane.max:            tier_down()            # soft cap
else:
    apply unknown_policy            # allow | deprioritize | reject
```

## Gate 10 — Negative keywords

Hard reject on any of:

```
commission only · unpaid · registration fee · pay for training · investment required
mlm · network marketing · insurance sales · typing job · data entry (unless
annotation context) · work from home kit · fresher · intern · internship · trainee
· ₹\d{4,}/day (implausible) · whatsapp · telegram channel · dm me · no experience
required · earn from home
```

Maintained in `config/negative_keywords.yaml` — editable from the dashboard.

## Gate 11 — Scoring

Local signal (zero cost):

```
score = 100 * (
    0.35 * title_similarity            # rapidfuzz token_set vs strong_titles
  + 0.25 * skill_coverage              # word-boundary match, profile skills ↔ JD
  + 0.20 * keyword_coverage            # profile kw_list ↔ JD
  + 0.10 * domain_score                # taxonomy
  + 0.10 * recency                     # 1.0 today → 0.0 at max_age
) + domain_boost
```

LLM refinement only when `threshold-15 <= score <= threshold+10`, or when the JD
is thin (<120 chars) and the score is mid-band. Everything outside the band is
decided locally and logged as `llm_saved`.

## Gate 12 — Tier assignment

Tiers are **rank-relative per run**, not absolute score bars. Absolute bars
produced empty digests on real data because most honest postings omit salary and
write terse descriptions.

| Tier | Condition |
|---|---|
| **A** | undelivered queue ranked top `tier_a_cap` (20) **and** score ≥ `tier_a_min_score` (30) |
| **B** | next `tier_b_batch` (80) **and** score ≥ `tier_b_min_score` (18), or pay above soft max |
| **C** | everything else that passed the hard gates |

Known-passing pay and domain matches raise the score and therefore the rank, but
unknown pay is **not** an automatic demotion to C — it is deprioritised by
ranking. This keeps the daily digest populated while still preferring verified
pay. Max per digest: 20 cards; B/C remain in the dashboard/CSV.

## Reject reason vocabulary (must stay stable)

```
function · domain · seniority · pay:below_min · pay:above_max ·
geo:country_pinned · geo:unverifiable_remote · quality · freshness ·
negative:<token> · dead_url · duplicate
```

Every run reports counts per reason. If one reason dominates (>70% of drops), that
is a tuning bug, not a success.
