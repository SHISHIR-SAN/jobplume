# Scraping engine

Many portals (India boards, annotation platforms, niche career sites) have no API.
The engine exists so that **adding a portal is a YAML file, not a Python file**.

## Extraction ladder (always cheapest/most robust first)

```
1. JSON-LD          schema.org JobPosting in <script type="application/ld+json">
2. RSS / Atom       <link rel="alternate" type="application/rss+xml">
3. Sitemap          sitemap.xml → job URLs → JSON-LD on each
4. YAML selectors   per-portal CSS/XPath definition
5. Playwright       only for JS-rendered public pages
```

Stop at the first layer that yields structured results.

---

## Layer 1 — JSON-LD (highest value)

Thousands of career sites embed this for Google:

```html
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "JobPosting",
  "title": "AI Trainer",
  "datePosted": "2026-12-01",
  "validThrough": "2027-01-15",
  "hiringOrganization": {"@type": "Organization", "name": "Acme AI"},
  "jobLocationType": "TELECOMMUTE",
  "applicantLocationRequirements": {"@type": "Country", "name": "IN"},
  "baseSalary": {
    "@type": "MonetaryAmount",
    "currency": "INR",
    "value": {"@type": "QuantitativeValue", "minValue": 900000,
              "maxValue": 1400000, "unitText": "YEAR"}
  },
  "employmentType": "FULL_TIME",
  "description": "<p>...</p>"
}
</script>
```

Mapping:

| schema.org | → NormalizedJob |
|---|---|
| `title` | `title` |
| `hiringOrganization.name` | `company` |
| `datePosted` | `posted_at` |
| `validThrough` | `expires_at` |
| `jobLocationType == TELECOMMUTE` | `is_remote = True` |
| `applicantLocationRequirements` | `country_code` / `remote_scope` |
| `baseSalary` | `salary_min/max/currency/period` |
| `description` (HTML) | `description` (strip tags) |
| `url` / canonical | `url` |

**One generic parser, zero per-site code, salary + expiry included.** Always try
this first.

---

## Layer 2 — RSS / Atom

- Detect `<link rel="alternate" type="application/rss+xml" href="...">`.
- Parse `title`, `link`, `pubDate`, `description`.
- Infer company from channel title if absent.
- Works for many ATS boards and WordPress-based career pages.

---

## Layer 3 — Sitemap discovery

1. Fetch `/sitemap.xml`; follow `<sitemapindex>` one level.
2. Filter URLs by pattern: `/job/`, `/jobs/`, `/careers/`, `/position/`, `?jobId=`.
3. Fetch each, run the JSON-LD extractor.
4. Cap at `max_urls` per run (default 200) to stay polite.

Use when a career site has listings but no feed and no listing API.

---

## Layer 4 — YAML selectors

For portals that render plain HTML with no structured data.

```yaml
# config/portals/foundit.yaml
name: foundit
type: html
enabled: true
list_url: "https://www.foundit.in/srp/results?query={q}&locations={loc}&experienceRanges=4~12"
query_params: { q: from_matrix, loc: from_criteria }
selectors:
  card:    ".cardContainer"
  title:   ".title"
  company: ".companyName"
  location: ".location"
  salary:  ".salary"
  posted:  ".postedDate"
  link:    "a[href]"
  description_hint: ".jobDescription"   # optional detail fetch
pagination:
  param: start
  step: 20
  max_pages: 5
rate_limit: { rps: 0.5 }
region: IN
```

```yaml
# config/portals/cutshort.yaml
name: cutshort
type: json
enabled: true
url: "https://cutshort.io/api/v1/jobs?query={q}"
headers: { accept: application/json }
map:
  title: title
  company: company.name
  url: slug
  location: locations[0].name
  posted_at: created_at
  salary_min: salary_min
  salary_max: salary_max
rate_limit: { rps: 1 }
region: IN
```

### YAML schema (validated at load time)

| Field | Required | Notes |
|---|---|---|
| `name` | ✅ | unique, used in `source` |
| `type` | ✅ | `html` \| `json` \| `rss` \| `jsonld` |
| `enabled` | ✅ | |
| `list_url` / `url` | ✅ | supports `{q}`, `{loc}` placeholders |
| `selectors` | html only | card + at least title & link |
| `map` | json only | field → JSONPath |
| `pagination` | optional | param/step/max_pages or cursor |
| `rate_limit.rps` | ✅ | requests per second, default 0.5 |
| `region` | optional | ISO-2, used by the geo gate |
| `detail_fetch` | optional | fetch each card for full JD |

### Validation workflow

1. Paste a URL into the dashboard → "Add portal".
2. Engine auto-detects JSON-LD / RSS / sitemap and proposes a config.
3. Preview 5 parsed jobs.
4. Approve → written to `config/portals/<name>.yaml` and committed.

---

## Layer 5 — Playwright

Only when layers 1–4 fail and the page is genuinely JS-rendered.

```python
async def fetch_rendered(url, wait_selector, timeout=20_000):
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
        await page.wait_for_selector(wait_selector, timeout=timeout)
        html = await page.content()
        await browser.close()
        return html
```

Rules:
- **Public pages only.** No login, ever.
- **No CAPTCHA solving**, no stealth plugins, no proxy rotation farms.
- If a page returns a challenge → mark `blocked`, alert once, move on.
- Budget: at most 20 rendered pages per run (it is the most expensive layer).

Playwright is **not** used for LinkedIn/Indeed/Naukri listing pages — JobSpy already
covers those, and browser automation there is the fastest way to get blocked.

---

## Layer 6 — Politeness and durability

```python
class FetchPolicy:
    rps: float = 0.5                 # per domain
    max_concurrency: int = 4
    timeout_s: int = 20
    retries: int = 2
    backoff: tuple = (2, 8)          # seconds
    respect_robots: bool = True
    cache_ttl_h: int = 24
    user_agent: str = "JobPlumeBot/1.0 (+contact)"
```

- **robots.txt** fetched and cached 24h; disallowed paths are skipped, and the
  source is marked `robots_disallowed` rather than silently returning zero.
- **Conditional requests** — send `If-None-Match` / `If-Modified-Since`; a 304 costs
  nothing.
- **Backoff** on 429/403/5xx; after 3 consecutive failures, park the domain for
  the day.
- **Selector drift detection** — 3 consecutive zero-yield runs → `source_health`
  alert: "selectors likely broken".

## Selector-drift alarm

```
if source.fetched > 0 and source.parsed == 0 for 3 runs:
    alert("portal <name>: fetched N pages but parsed 0 jobs — selectors broken")
```

This is the single most important operational safeguard for a scraper fleet;
without it, scrapers fail silently forever.

## Legal/ethical boundaries (hard limits)

| Allowed | Not allowed |
|---|---|
| Public, unauthenticated pages | Login walls, paywalled content |
| `robots.txt`-permitted paths | Disallowed paths |
| Public APIs and RSS | Bypassing rate limits |
| Normal user-agent | CAPTCHA solving, fingerprint spoofing |
| Job postings only | Scraping personal data / recruiter profiles |

Violating these risks IP bans and, more importantly, is not worth doing for a
personal tool.
