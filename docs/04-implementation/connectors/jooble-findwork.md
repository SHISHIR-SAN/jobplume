# Connectors: Jooble and Findwork

Both are free, keyed, and rate-limited. Both must be **budgeted**, never called
opportunistically.

---

## Jooble

Free publisher key (CPC program). **100 requests/day.**

### Request

```
POST https://jooble.org/api/{key}
Content-Type: application/json

{"keywords": "data annotator", "location": "India", "page": "1"}
```

### Response

```json
{
  "totalCount": 4123,
  "jobs": [
    {
      "id": 1234567,
      "title": "AI Data Annotator",
      "location": "Remote, India",
      "snippet": "…",
      "salary": "₹4,00,000 - ₹7,00,000 a year",
      "source": "foundit",
      "type": "Full-time",
      "link": "https://jooble.org/desc/1234567",
      "company": "Acme",
      "updated": "2026-12-11T09:14:00.0000000",
      "description": "full html (sometimes)"
    }
  ]
}
```

### Important caveats

1. **Links are Jooble redirects** (`jooble.org/desc/{id}`), not employer URLs.
   Run them through the resolution step (ADR-014). If resolution fails, the Jooble
   link is acceptable — it forwards to the original posting.
2. `snippet` is often truncated. If `description` is absent, fetch the detail page
   only for Tier A candidates.
3. `salary` is free text — parse with the salary extractor.

### Budget controller

```python
class JoobleBudget:
    PER_DAY = 100

    def matrix(self, criteria, day_of_year) -> list[Query]:
        base = []
        for fn in criteria.functions:
            for loc in ["India", "Remote", "Worldwide", ""]:
                base.append(Query(fn.search_phrase, loc))
        # rotate variants across days so every combo is covered weekly
        base = rotate(base, day_of_year)
        return base[: self.PER_DAY]

    def record(self, query, yielded):        # persist per-query yield
        ...
```

Rules:
- Deterministic rotation by day-of-year — reproducible, no randomness.
- Persist `yield` per query; next day sort by `yield_30d` descending before
  rotation, so productive queries get more turns.
- Hard stop at 100; log `budget_exhausted` with the remaining matrix.

### Query-matrix example

```
7 functions × 4 locations = 28 queries
× 3 variants (base, "remote", "senior") = 84
+ 16 reserved for the highest-yield queries
= 100/day
```

---

## Findwork

Free key from `findwork.dev`. Small monthly quota — treat it as a supplement.

### Request

```
GET https://findwork.dev/api/jobs/?search={q}&location={loc}&remote=true&page=1
Authorization: Token {FINDWORK_API_KEY}
```

### Response

```json
{
  "count": 214,
  "next": "...",
  "results": [
    {
      "id": 9001,
      "role": "AI Trainer",
      "company_name": "Acme",
      "company_num_employees": "50",
      "employment_type": "Full Time",
      "location": "Remote",
      "remote": true,
      "logo": "...",
      "url": "https://findwork.dev/...",
      "text": "…",
      "date_posted": "2026-12-10T…",
      "keywords": ["python", "nlp"],
      "source": "findwork"
    }
  ]
}
```

### Mapping

| Findwork | → |
|---|---|
| `role` | `title` |
| `company_name` | `company` |
| `url` | `url` (resolve to ATS if possible) |
| `remote` / `location` | `is_remote`, `location` |
| `date_posted` | `posted_at` |
| `text` | `description` |
| `keywords` | `extra.keywords` (cheap skill signal) |

### Budget

```yaml
findwork:
  per_day: 50
  per_run: 10
  queries: [ai trainer, data annotator, quality analyst, customer success,
            operations analyst]
```

---

## Shared rules

1. **Never call a keyed source without a budget check** in front of it.
2. **Always record the call** (`events: source_call`, `source`, `query`,
   `yield`) — this is how the budget controller learns.
3. **Never retry a 4xx** on a keyed source — a 401/403 means the key is wrong or
   exhausted; alert once and disable until the next day.
4. **Fail soft**: if the key is missing, `enabled_for()` returns False and the
   source silently drops out of the registry (already the existing pattern).

## Acceptance tests

- Jooble never exceeds 100 calls/day across 12 runs (verified by summing events).
- The same query is not repeated in one day.
- Findwork never exceeds its per-run and per-day caps.
- A missing key disables the source without raising.
- Both sources' jobs flow through the normal gates and tiers.
