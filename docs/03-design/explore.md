# Explore (dashboard job search)

Explore is the dashboard's **search and manual-scan surface**. It answers
"show me what exists", not "what should be pushed to Telegram". The primary
profile still owns scoring, tiers, and delivery; Explore is deliberately
separate so aspirational interests and country exploration can never pollute
the digest.

## Two modes

### Library

`GET /api/explore` searches every job already discovered by the pipeline,
including rows the primary gates **rejected**. That is the point: a role that
failed a hard gate is still useful to browse when you are exploring an
aspirational function or a different country.

Supported filters (all optional, all composable):

| Param | Meaning |
|---|---|
| `q` | Free text over title, company, location |
| `country` | ISO code or country name; repeatable/comma list; `worldwide` = unpinned remote |
| `location` | Substring of the stored location string |
| `remote` | `worldwide`, `remote`, or `onsite` |
| `function`, `domain`, `source`, `tier`, `state` | Facet filters |
| `scope` | `all` (default, includes rejected) or `tracked` (excludes rejected) |
| `sort` | `score`, `recent`, `company`, `pay`, `title` |
| `limit`, `offset` | Pagination (limit capped at 200) |

The response includes facets computed over the whole library, so you can
discover functions/countries you never configured in your primary criteria.

### Live search

`POST /api/live` fans out to keyless public boards from the Worker (avoiding
browser CORS), normalises results, applies conservative geo rules, dedupes
within the response with the same 16-char SHA-1 key as the Python pipeline, and
flags rows already stored in the library.

Sources: Workable location search, Foundit (India), Remotive, Himalayas, Jobicy,
RemoteOK. A country selection steers which adapters run: India enables Foundit;
no explicit country (or `worldwide`) enables the remote-only boards. Unknown
country strings are passed through as location text. Failures are reported
per-source in `meta.errors` and do not discard successful results.

`POST /api/track` saves one or more live results as `state = 'SAVED'`. It
recomputes the dedupe key from canonical fields (clients cannot forge it) and
never writes `QUEUED` or touches `DELIVERED`, so tracked rows cannot enter the
Telegram digest.

## Privacy contract

- Explore reads the shared job library; it does not read resumes.
- Live searches run on demand from an Access-authenticated Worker; no keys or
  personal criteria are shipped to the browser.
- Saving an Explore result is a dashboard-only action (`SAVED`). Only the
  primary criteria/run pipeline may queue or deliver jobs.
- No Gulf targeting: `worldwide` means an unpinned remote role, not a country
  pin. Country filters are explicit and opt-in.

## Tests

`site/test/explore.test.mjs` bundles the handlers with esbuild and mocks both
Turso and the public APIs. It verifies the Python-compatible dedupe key,
country/worldwide filtering, rejection visibility, remote-only live results,
and that tracking never queues a job.

```bash
cd site && node --test test/*.test.mjs && npm run build
```
