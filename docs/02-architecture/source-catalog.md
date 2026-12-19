# Source catalog

Status legend: **live** = implemented and working · **add** = planned ·
**keyed** = needs a free key · **parked** = kept but disabled.

## Lane A — Direct ATS boards (primary volume, $0, unlimited)

| Source | Endpoint | Status | Volume |
|---|---|---|---|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true` | live | high |
| Lever | `api.lever.co/v0/postings/{slug}?mode=json` | live | high |
| Ashby | `api.ashbyhq.com/posting-api/job-board/{slug}` | live | high |
| **Workday** | `{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs` (POST) | **live** | **very high** |
| **BambooHR** | `{slug}.bamboohr.com/careers/list` + `/careers/{id}/detail` | **live** | medium |
| SmartRecruiters | `api.smartrecruiters.com/v1/companies/{slug}/postings` | add (no slug inventory) | high |
| Recruitee | `{slug}.recruitee.com/api/offers/` | add (no slug inventory) | medium |
| Teamtailor | public JSON per company | add | medium |
| Softgarden | public JSON per company | add | low |
| iCIMS | `{slug}.icims.com/jobs/search` + JSON | add | high |
| Paylocity | public board JSON (`window.pageData`) | add | high |
| Personio | `{slug}.jobs.personio.de/xml` | add (later) | low |
| Join.com | `join.com/companies/{slug}/jobs` | add (later) | low |
| Breezy | `{slug}.breezy.hr/json` | parked | low |
| Pinpoint / Homerun / GoHire | no public global API | **parked** | — |

**Slug inventory already vendored (`seeds/ats_slugs/`):**

| File | Companies |
|---|---|
| `paylocity_companies_clean.json` | 51,261 |
| `workday_companies.json` | 12,885 |
| `bamboohr_companies.json` | 11,317 |
| `icims_companies.json` | 10,109 |
| `greenhouse_companies.json` | 8,334 |
| `figshare_ats_directory.csv` | 9,936 |
| `lever_companies.json` | 4,369 |
| `ashby_companies.json` | 3,162 |

~74k of these have **no connector yet**. Licensing: the Feashliaa JSON files are
**CC BY-NC 4.0** (non-commercial only) — fine for personal use; must be
re-derived if this ever commercializes. The Figshare file is CC BY 4.0.

## Lane B — Keyless public APIs (secondary volume, $0, unlimited)

| Source | Notes |
|---|---|
| **Workable global search** | `jobs.workable.com/api/v1/jobs` — keyless, filters by country; the main free India volume lane (Gulf removed) |
| **Foundit (India)** | `foundit.in/middleware/jobsearch` — keyless XHR JSON, India-only, high volume; needs a browser UA |
| TimesJobs (disabled) | `tjapi.timesjobs.com/search/api/v1/search/jobs/list` (POST, keyless) — code kept, but off by default: keyword filter appears ignored and listings are low-signal |
| Remotive | remote-only, curated, decent salary data |
| RemoteOK | remote, high volume |
| Himalayas | remote, includes salary ranges |
| Jobicy | remote, paginated |
| **We Work Remotely** | per-category RSS with a `region` element (worldwide vs country-only) — live |
| Arbeitnow | EU-heavy, paginated |
| Landing.jobs | EU/tech |
| The Muse | large, paginated (Cloudflare 403 in CI) |
| NoFluffJobs | EU, salary mandatory |
| JobTech Sweden | Swedish public API |
| HN "Who is hiring" | via Algolia API, free, very fresh |
| Remote.co, SkipTheDrive, WorkingNomads | RSS |
| Python.org, BerlinStartupJobs | RSS |
| Wellfound, Jobgether, Soto | public/unofficial endpoints |

## Lane C — Keyed-free (budgeted)

| Source | Quota | Budget policy |
|---|---|---|
| **Jooble** | 100 req/day | query matrix: functions × 3 variants × 4 locations = 84, rotate daily, 16 reserve |
| **Findwork** | small monthly | ~50/day, remote-tech slice |
| USAJobs | free key | **disabled** (US work authorization) |

**Jooble query matrix (example):**

```
functions = [ai trainer, data annotator, quality analyst, team lead,
             customer success, operations, trust and safety]
locations = [India, Remote, Worldwide, ""]
variants  = [base, "remote", "senior"]
→ 7 × 4 = 28 base queries, rotated across variants = 84/day
```

## Lane D — Scraped aggregators (India volume + discovery)

| Board | Path | Caveat |
|---|---|---|
| LinkedIn | JobSpy | stale, duplicates ATS — use as pointer |
| Indeed | JobSpy | stale |
| Naukri | JobSpy | primary India volume |
| Glassdoor | JobSpy | stale |
| Google Jobs | JobSpy | aggregated |
| ZipRecruiter | JobSpy | US/CA only |
| Bayt | JobSpy | Gulf |
| BdJobs | JobSpy | Bangladesh |

**CI default:** JobSpy runs **Indeed + Google only** and at most six queries per
run (`JSP_JOPSPY_SITES`, `JSP_JOPSPY_MAX_QUERIES`). LinkedIn returns `429` to
GitHub's datacenter IPs and adds ~90 s of retries per query; enable it only for
local runs: `JSP_JOPSPY_SITES=linkedin,indeed,google`.

**Rule (ADR-014):** an aggregator result is resolved to the company's ATS posting
when possible; the aggregator URL is a fallback.

## Lane E — Scraper engine

For portals with no API: Shine, Instahyre, Cutshort, Hirist and
annotation platforms. **Foundit is now served by a keyless JSON endpoint** (Lane B), so it is no
longer a scrape target. TimesJobs also has a keyless endpoint but is disabled
by default (low-signal). Gulf targeting was removed by operator choice. See
`03-design/scraping-engine.md`. Extraction order: **JSON-LD → RSS → sitemap →
YAML selectors → Playwright.**

## Lane F — Discovery (not a feed)

| Mechanism | Cost | Use |
|---|---|---|
| **Slug probing** | $0, unlimited | guess `slug` from company name, probe ATS endpoints |
| **Tavily** | 250 calls/month (shared) | residual company/ATS discovery, recruiter lookup |
| ATS harvest from seen URLs | $0 | existing `harvest.py` |
| Annotation subreddits | $0, manual | one-time platform-registry research only |

## Deliberately excluded

Adzuna (paid) · JSearch (quota) · Fantastic.jobs (paid) · USAJobs (US-only) ·
Reddit/PullPush/Arctic Shift (no trust signal) · Dice · Findwork-old · any
login-walled or CAPTCHA-protected portal.

## Volume expectation

| Lane | Daily fetches | Est. matched after gates |
|---|---|---|
| ATS (40k live slugs, relevance-weighted) | 5k–10k boards | 80–200 |
| Keyless APIs | ~100 | 20–60 |
| Jooble + Findwork | 100 + 50 req | 25–80 |
| JobSpy | ~30 scrapes | 30–80 |
| Scraper engine | ~200 pages | 20–60 |
| **Total** | | **~175–480/day** |
