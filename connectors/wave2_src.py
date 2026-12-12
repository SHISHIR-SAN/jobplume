"""Wave 2 sources — keyed-but-free APIs + remaining verified open boards.

Findwork      (#62): findwork.dev API          — free token via email signup
USAJobs       (#82): data.usajobs.gov search   — free key at developer.usajobs.gov
NoFluffJobs   (#69): CEE tech board            — keyless JSON
JobTech Sweden(#89): Swedish national board    — keyless JSON (jobtechdev.se)
Freelancer    (#95): freelancer.com projects   — keyless JSON (gig lane)

Keyed connectors stay dormant until their config keys exist (same zero-cost
activation pattern as the affiliate shell).
"""
from __future__ import annotations

from datetime import datetime, timezone

import ijson
import requests

import config
from connectors.base import NormalizedJob, SourceConnector, keyword_soft_rank

HEADERS = {"User-Agent": "job-search-pipeline/1.0 (+https://github.com/SHISHIR-SAN/job-search-pipeline)"}
BROWSER_UA = {"User-Agent":
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"}





def _dt(value):
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=None)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


class _Wave2Connector(SourceConnector):
    risk = "api"
    MAX_MATCHED = 100   # cap listings fed into the pipeline per cycle
                        # (matches rank first; general inventory still flows)
    TIMEOUT_S = 90      # worker-side wall-clock cap for this source's fetch

    def fetch(self, profile) -> list[NormalizedJob]:
        try:
            raw_items = self._iter_raw(profile)
        except Exception as e:
            print(f"⚠️ {self.name} error: {e}")
            return []
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        out = []
        for item in raw_items:
            nj = self.parse(item)
            if nj:
                out.append(nj)
                if len(out) >= self.MAX_MATCHED:
                    break   # abandoning a generator also closes its HTTP stream
        return keyword_soft_rank(
            out, kws, lambda j: (j.title, j.company, j.location,
                                 j.description[:500]))

    def _iter_raw(self, profile):
        """Yield raw listing dicts. Default materialises _fetch_raw (fine for
        small APIs); big-index sources override this with true streaming."""
        return iter(self._fetch_raw(profile))


class FindworkConnector(_Wave2Connector):
    """findwork.dev — free token required; dormant without FINDWORK_API_KEY.

    The API returns 401 without a valid key. If the key is set but expired,
    we log a clear message so the admin knows to refresh it.
    """
    name = "findwork"
    endpoint = "https://findwork.dev/api/jobs/?search={kw}&location=remote"

    def enabled_for(self, profile) -> bool:
        return bool(config.FINDWORK_API_KEY) and bool(profile.kw_list or profile.role_list)

    def _fetch_raw(self, profile) -> list[dict]:
        kw = (profile.kw_list or profile.role_list)[0]
        r = requests.get(self.endpoint.format(kw=kw),
                         headers={**HEADERS, "Authorization": f"Token {config.FINDWORK_API_KEY}"},
                         timeout=20)
        if r.status_code == 401:
            print(f"⚠️ Findwork: API key invalid or expired (401). "
                  f"Get a new key at https://findwork.dev/api/")
            return []
        r.raise_for_status()
        body = r.json()
        items = body.get("results") if isinstance(body, dict) else body
        return items[:100] if isinstance(items, list) else []

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        url, title = item.get("url"), item.get("role")
        if not url or not title:
            return None
        remote = bool(item.get("remote"))
        return NormalizedJob(
            title=title,
            company=item.get("company_name", "N/A"),
            url=url,
            source="findwork",
            description=item.get("text") or "",
            location="Remote" if remote else (item.get("location") or None),
            country_code=None,
            is_remote=remote,
            posted_at=_dt(item.get("date_posted")),
            source_job_id=str(item.get("id", "")),
        )


class USAJobsConnector(_Wave2Connector):
    """US federal jobs — free key+email required; dormant without them."""
    name = "usajobs"
    category = "gov"
    endpoint = "https://data.usajobs.gov/api/search"

    def enabled_for(self, profile) -> bool:
        return bool(config.USAJOBS_API_KEY and config.USAJOBS_EMAIL) \
            and bool(profile.kw_list or profile.role_list)

    def _fetch_raw(self, profile) -> list[dict]:
        kw = (profile.kw_list or profile.role_list)[0]
        r = requests.get(self.endpoint, params={"Keyword": kw, "ResultsPerPage": 50},
                         headers={**HEADERS, "User-Agent": config.USAJOBS_EMAIL,
                                  "Authorization-Key": config.USAJOBS_API_KEY},
                         timeout=25)
        r.raise_for_status()
        return ((r.json().get("SearchResult") or {}).get("SearchResultItems") or [])[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        d = item.get("MatchedObjectDescriptor") or {}
        url, title = d.get("PositionURI"), d.get("PositionTitle")
        if not url or not title:
            return None
        locs = ", ".join(str(x.get("Location", "")) for x in (d.get("PositionLocation") or []) if x)
        pay = (d.get("PositionRemuneration") or [{}])[0]
        lo, hi = pay.get("MinimumRange"), pay.get("MaximumRange")
        blob = f"{title} {locs}".lower()
        details = ((d.get("UserArea") or {}).get("Details") or {})
        return NormalizedJob(
            title=title,
            company=d.get("OrganizationName", "N/A"),
            url=url,
            source="usajobs",
            description=(details.get("JobSummary") or "")[:4000],
            location=locs or None,
            country_code="US",
            is_remote=("remote" in blob) or (str(details.get("TeleworkEligible")) == "1"),
            posted_at=_dt(d.get("PublicationStartDate")),
            source_job_id=str(d.get("Id", "")),
            salary_min=int(float(lo)) if lo else None,
            salary_max=int(float(hi)) if hi else None,
            salary_currency="USD",
            extra={"grade": details.get("JobGrade")},
        )


class NoFluffJobsConnector(_Wave2Connector):
    """No Fluff Jobs — CEE (Poland-heavy) tech board, keyless.

    The API ignores every filter param and returns the FULL ~21k-posting index
    (~166 MB JSON) in one response. We stream-parse it with ijson instead of
    r.json(): constant memory, identical per-posting match logic, and the
    connection closes as soon as MAX_MATCHED matches are found.
    """
    name = "nofluffjobs"
    endpoint = "https://nofluffjobs.com/api/posting"
    BASE = "https://nofluffjobs.com/job/"
    MAX_MATCHED = 50
    TIMEOUT_S = 240    # full-index download + parse on a small VM link

    def enabled_for(self, profile) -> bool:
        return bool(profile.kw_list or profile.role_list)

    def _iter_raw(self, profile):
        # timeout tuple: (connect, per-read). Streaming reads are chunk-wise,
        # so this bounds stall time, not total transfer; worker caps the total.
        with requests.get(self.endpoint, headers=BROWSER_UA,
                          timeout=(15, 180), stream=True) as r:
            r.raise_for_status()
            r.raw.decode_content = True          # transparent gzip decode
            for item in ijson.items(r.raw, "postings.item"):
                yield item

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        slug, title = item.get("url"), item.get("title")
        if not slug or not title:
            return None
        places = ((item.get("location") or {}).get("places")) or []
        locs = ", ".join(str(p.get("city") or (p.get("country") or {}).get("name") or "")
                         for p in places).strip(", ")
        cc = (places[0].get("country") or {}).get("code") if places else None
        sal = item.get("salary") or {}
        cur = sal.get("currency")
        lo = sal.get("from")
        hi = sal.get("to")
        fully_remote = bool((item.get("location") or {}).get("fullyRemote"))
        return NormalizedJob(
            title=title,
            company=item.get("name", "N/A"),
            url=NoFluffJobsConnector.BASE + slug,
            source="nofluffjobs",
            description="",
            location=locs or None,
            country_code=cc,
            is_remote=fully_remote or "remote" in title.lower(),
            posted_at=_dt(item.get("posted") or item.get("renewed")),
            salary_min=int(lo) if isinstance(lo, (int, float)) else None,
            salary_max=int(hi) if isinstance(hi, (int, float)) else None,
            salary_currency=cur if isinstance(cur, str) and len(cur) <= 5 else None,
            extra={"seniority": item.get("seniority"), "category": item.get("category")},
        )


class JobTechSwedenConnector(_Wave2Connector):
    """Arbetsförmedlingen JobTech — Sweden's national job index, keyless.

    The API ignores filter params and returns matches for the query. User's
    niche keywords (e.g. 'ai trainer') rarely match Swedish listings, so we
    fall back to broader terms from role_list or a generic 'remote' query.
    """
    name = "jobtech_sweden"
    endpoint = "https://jobsearch.api.jobtechdev.se/search"

    def enabled_for(self, profile) -> bool:
        return bool(profile.kw_list or profile.role_list)

    def _build_query(self, profile) -> str:
        """Build a search query that's likely to match Swedish jobs."""
        # Try each keyword individually — the first one that returns results wins
        for kw in (profile.kw_list or []):
            if len(kw) > 2:
                return kw
        for role in (profile.role_list or []):
            if len(role) > 2:
                return role
        return "remote"

    def _fetch_raw(self, profile) -> list[dict]:
        query = self._build_query(profile)
        all_hits = []
        # Try the primary query first
        try:
            r = requests.get(self.endpoint, params={"q": query, "limit": 60},
                             headers=HEADERS, timeout=20)
            r.raise_for_status()
            all_hits = (r.json().get("hits") or [])[:60]
        except Exception as e:
            print(f"⚠️ JobTech Sweden error for '{query}': {e}")
            return []

        # If primary query returned nothing, try a broader fallback
        if not all_hits:
            fallbacks = ["remote", "developer", "engineer"]
            for fb in fallbacks:
                try:
                    r = requests.get(self.endpoint, params={"q": fb, "limit": 30},
                                     headers=HEADERS, timeout=20)
                    r.raise_for_status()
                    hits = (r.json().get("hits") or [])[:30]
                    if hits:
                        all_hits = hits
                        break
                except Exception:
                    continue

        return all_hits

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        url, title = (item.get("application_details") or {}).get("url"), item.get("headline")
        if not url or not title:
            return None
        wa = item.get("workplace_address") or {}
        locs = ", ".join(x for x in (wa.get("city"), wa.get("municipality"), wa.get("region")) if x)
        employer = item.get("employer")
        company = employer.get("name", "N/A") if isinstance(employer, dict) else "N/A"
        desc = (item.get("description") or {}).get("text") or ""
        etype = (item.get("employment_type") or {}).get("label")
        return NormalizedJob(
            title=title,
            company=company,
            url=url,
            source="jobtech_sweden",
            description=desc[:4000],
            location=locs or None,
            country_code="SE",
            is_remote=bool(item.get("remote_work")),
            posted_at=_dt(item.get("publication_date")),
            source_job_id=str(item.get("id", "")),
            extra={"employment_type": etype},
        )


class FreelancerConnector(_Wave2Connector):
    """freelancer.com active projects — gig lane; budgets mapped to salaries."""
    name = "freelancer"
    category = "freelance"
    endpoint = "https://www.freelancer.com/api/projects/0.1/projects/active/"
    CURRENCY_NAMES = {1: "USD", 2: "EUR", 3: "GBP", 4: "AUD", 5: "CAD", 15: "INR",
                      24: "SGD", 27: "JPY", 36: "NZD", 39: "CHF", 40: "HKD"}

    def enabled_for(self, profile) -> bool:
        return bool(profile.kw_list or profile.role_list)

    def _fetch_raw(self, profile) -> list[dict]:
        kw = (profile.kw_list or profile.role_list)[0]
        r = requests.get(self.endpoint, params={"query": kw, "limit": 40},
                         headers=BROWSER_UA, timeout=20)
        r.raise_for_status()
        return ((r.json().get("result") or {}).get("projects") or [])[:40]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        seo, title = item.get("seo_url"), item.get("title") or item.get("name")
        if not seo or not title:
            return None
        url = seo if seo.startswith("http") else f"https://www.freelancer.com/projects/{seo.lstrip('/')}"
        b = item.get("budget") or {}
        cur = FreelancerConnector.CURRENCY_NAMES.get(b.get("currency_id"))
        return NormalizedJob(
            title=title,
            company="N/A",
            url=url,
            source="freelancer",
            description=item.get("preview_description") or "",
            location="Remote",
            country_code=None,
            is_remote=True,
            posted_at=_dt(item.get("submitdate")),
            salary_min=b.get("minimum") if isinstance(b.get("minimum"), int) else None,
            salary_max=b.get("maximum") if isinstance(b.get("maximum"), int) else None,
            salary_currency=cur,
            extra={"type": "gig/project"},
        )
