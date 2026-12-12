# Dedupe, resolution and freshness

Three separate problems that are commonly conflated. Solve them separately, in
this order.

```
1. RESOLUTION   the same job on 4 boards → pick the canonical URL
2. DEDUPE       the same job seen again → don't create a second row
3. FRESHNESS    the job is canonical but old → demote or drop
```

---

## 1. Resolution (aggregator → direct ATS)

**Problem:** LinkedIn is polled aggressively, so a job is first seen there. The
row then carries a `linkedin.com/jobs/view/…` URL: login-walled, stale, sometimes
a ghost. The employer's Greenhouse posting is the truth.

**Rule (ADR-014): aggregators are pointers, not sources.**

### Resolution algorithm

```python
def resolve(job) -> str:
    if job.ats_type:                       # already direct
        return job.url

    # a. known company → known slug?
    slug = lookup_slug(company_norm(job.company))
    if slug:
        candidate = search_ats(slug, title=job.title, location=job.location)
        if candidate and similarity(candidate.title, job.title) >= 0.90:
            return candidate.url

    # b. fetch the aggregator page, look for the outbound apply link
    html = fetch(job.url)
    for link in extract_outbound_apply_links(html):     # greenhouse.io, lever.co,
        if is_ats_domain(link):                          # ashbyhq, workday, ...
            return link

    # c. Google-redirect / tracking unwrap
    unwrapped = unwrap_redirect(job.url)
    if unwrapped != job.url:
        return unwrapped

    return job.url        # fallback: keep the aggregator URL
```

### What "same job" means in ATS search

```python
def same_job(a, b) -> bool:
    return (
        norm_company(a.company) == norm_company(b.company)
        and fuzz.token_set_ratio(norm_title(a.title), norm_title(b.title)) >= 88
        and (not a.location or not b.location
             or fuzz.partial_ratio(a.location, b.location) >= 80)
    )
```

### Effects

- `apply_url` may differ from `url`; the digest always uses `apply_url`.
- If resolution succeeds, set `ats_type`/`ats_slug` on the row — this feeds the
  harvest loop and the rotation scoring.
- Every resolution is logged (`event: resolve`, `from`, `to`, `method`), so the
  hit rate is measurable. Target: **>60%** of aggregator jobs resolved.

---

## 2. Dedupe

### Stage 1 — exact

```
dedup_key = sha1(norm_title | norm_company | norm_location | salary_bucket)[:16]
```

Deterministic, cheap, and handles the same posting on the same board twice.

### Stage 2 — fuzzy

```python
def fuzzy_dup(nj, session) -> bool:
    target = f"{nj.title} {norm_company(nj.company)}".lower()
    since = utcnow() - timedelta(days=45)          # time-windowed, NOT row-capped
    rows = session.query(Job.title, Job.company_norm) \
                  .filter(Job.discovered_at >= since) \
                  .yield_per(500)
    for title, company in rows:
        if fuzz.token_set_ratio(target, f"{title} {company}".lower()) >= 85:
            # guard: different locations are different jobs
            if locations_compatible(nj.location, last_seen_location(...)):
                return True
    return False
```

**Bug being fixed:** the current implementation caps candidates at the last 600
rows. At 200 jobs/day that is 3 days, so everything older duplicates freely.
Use a **45-day time window** with `yield_per`, not `LIMIT 600`.

### Stage 3 — cross-board canonicalization

When a duplicate is found, do not discard blindly:

| Situation | Action |
|---|---|
| Existing row has an aggregator URL, new row has an ATS URL | **upgrade** the existing row's `url`/`apply_url`, keep the id |
| Existing row is older but richer (salary, JD) | merge fields into existing |
| Existing row is `DEAD`, new is live | resurrect (`status=OPEN`, new `posted_at`) |
| Same title/company but different city | **keep both** |

### Uniqueness constraint

`unique(user_jobs.user_id, user_jobs.job_id)` — prevents double-delivery even if
dedupe misses.

---

## 3. Freshness

```yaml
freshness:
  max_age_days: 14
  per_source:
    linkedin: 10
    indeed: 10
    naukri: 7
    glassdoor: 10
    greenhouse: 30
    lever: 30
    workday: 30
  on_missing_posted_at: deprioritize
  repost_threshold_days: 45      # same company+title seen again after this = re-post
```

Rules:
- Age = `now - posted_at`. Missing → `freshness_unknown`, never a hard reject.
- `recency` feeds the score (1.0 at 0 days → 0.0 at `max_age_days`).
- A re-post of a >45-day-old job is demoted, not rejected — sometimes it is a real
  re-open.
- The nightly sweep expires `user_jobs` where `posted_at + 45d < now` and the URL
  is dead.

---

## 4. Liveness

- HEAD `apply_url` (GET fallback on 403/405/406/501).
- Cache 7 days per URL.
- 404/410 → `DEAD`; 5xx/timeout → keep, `liveness_unknown`.
- Re-check only `QUEUED`/`DELIVERED` rows before delivery, never the whole table.

---

## 5. Observability

Per run, per source:

```
fetched  →  new  →  resolved  →  dup  →  stale  →  dead  →  quality  →  queued
```

Persisted in `run_records.counters_json` and printed in the dry-run report.

Health thresholds (alert the operator via Telegram):

| Metric | Warn |
|---|---|
| `dup_rate` > 60% | source is re-serving the same feed — reduce frequency |
| `stale_rate` > 70% | source is not fresh — lower its priority |
| `resolve_rate` < 30% | aggregator resolution is broken |
| `zero_yield_runs` ≥ 5 | source is likely dead — park it |
