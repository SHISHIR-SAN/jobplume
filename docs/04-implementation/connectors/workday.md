# Connector: Workday

Priority 1 — the largest untapped volume (12,885 vendored companies).

## Endpoints

Workday tenants are hosted as:

```
https://{tenant}.wd{n}.myworkdayjobs.com/{site}
https://{tenant}.wd{n}.myworkdaysite.com/{site}     # some tenants
```

The JSON endpoint behind the career site:

```
POST https://{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
Content-Type: application/json
Accept: application/json

{"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
```

Response:

```json
{
  "total": 137,
  "jobPostings": [
    {
      "title": "AI Data Quality Analyst",
      "externalPath": "/job/Bengaluru/AI-Data-Quality-Analyst_JR-123",
      "locationsText": "2 Locations",
      "postedOn": "Posted 3 Days Ago",
      "bulletFields": ["JR-123"]
    }
  ]
}
```

Detail endpoint:

```
GET https://{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{externalPath}
```

Returns `jobPostingInfo` with `jobDescription` (HTML), `startDate`,
`location`, `additionalLocations`, `timeType`, `jobRequisitionId`.

## The hard part: `site`

`site` is not discoverable from the API. Common values:

```
External  External_Career_Site  Careers  career  jobs
Global_Careers  {Tenant}_Careers  {tenant}Careers  External_Careers
```

**Strategy:** probe a short ordered list per tenant, cache the winner in
`ats_companies.url` as `tenant|wdN|site`. A tenant only needs to be resolved once.

```python
CANDIDATE_SITES = ["External", "External_Career_Site", "Careers", "careers",
                   "jobs", "Global_Careers", "External_Careers"]
CANDIDATE_WD = ["wd1", "wd3", "wd5", "wd10", "wd12", "wd103", "wd501"]
```

Probe with `limit: 1`. A `200` with valid JSON resolves the pair. Cache negatives
for 30 days so dead tenants are not re-probed.

## Slug format in `seeds/ats_slugs/workday_companies.json`

Inspect the file first; it may contain bare tenant names or full URLs. Normalise to
`(tenant, wd, site=None)` at seed time. If a full URL is present, parse the tenant,
`wd{n}` and site directly — no probing needed.

## Connector contract

```python
class WorkdayConnector(SourceConnector):
    name = "workday"
    category = "ats"
    risk = "api"

    PAGE = 20
    MAX_PAGES = 5              # 100 postings per tenant per run
    DETAIL_LIMIT = 15          # only fetch detail for plausible matches

    def fetch(self, profile) -> list[NormalizedJob]:
        out = []
        for tenant, wd, site in rotate_slugs(profile, budget=400):
            try:
                total, postings = self._page(tenant, wd, site, 0)
                # 2. filter by title keywords BEFORE fetching details
                keep = [p for p in postings if title_is_plausible(p["title"], profile)]
                # 3. fetch detail only for `keep[:DETAIL_LIMIT]`
                ...
            except SourceError as e:
                record_failure("workday", tenant, e)
                continue
        return out
```

### Optimisation that matters

Workday details are expensive (one request per job). **Filter on the list title
first**, using the taxonomy parser, and only fetch details for titles that could
plausibly match a function. This cuts requests by ~80%.

## Mapping to `NormalizedJob`

| Workday | → |
|---|---|
| `title` | `title` |
| tenant (title-cased) | `company` |
| `externalPath` | build `url` = `https://{tenant}.wd{n}.myworkdayjobs.com/{site}{path}` |
| `locationsText` | `location` (parse country from it) |
| `postedOn` ("Posted 3 Days Ago") | `posted_at` = now − 3d |
| `jobPostingInfo.jobDescription` | `description` (strip HTML) |
| `timeType` | `extra.time_type` |

`source_job_id` = `jobRequisitionId` or the `externalPath` tail.

## Error handling

| Status | Meaning | Action |
|---|---|---|
| 200 | ok | parse |
| 404 | wrong site/tenant | try next candidate, cache negative |
| 403 | blocked / needs different host | try `myworkdaysite.com`, then park |
| 429 | rate limited | backoff 30s, skip tenant this run |
| 5xx | upstream | record failure, continue |

## Politeness

- 0.5 req/s per tenant, 4 tenants concurrent.
- 400 tenant-slugs per run (configurable), relevance-ordered.
- Cache successful site resolution forever; failures 30 days.

## Acceptance tests

- Resolves `(tenant, wd, site)` for ≥ 70% of probed tenants.
- Returns ≥ 1 posting for ≥ 60% of resolved tenants.
- Never exceeds the per-run slug budget.
- Total run time contribution < 3 minutes.
