"""Open JSON job-board APIs — Wave 1 expansion (zero auth, official endpoints).

Himalayas:   himalayas.app/jobs/api          (remote-first aggregator)
Jobicy:      jobicy.com/api/v2/remote-jobs   (remote jobs)
Arbeitnow:   arbeitnow.com/api               (EU-focused job board)
Landing.jobs: landing.jobs/api/v1/jobs       (tech jobs, EU-heavy)
All keyword-filtered like the remote lane; enabled when user wants remote roles.
"""
from __future__ import annotations

import requests

from connectors.base import NormalizedJob, SourceConnector, keyword_soft_rank

HEADERS = {"User-Agent": "job-search-pipeline/1.0 (+https://github.com/SHISHIR-SAN/job-search-pipeline)"}





def _dt(value):
    """Best-effort ISO/unix -> naive UTC datetime; None on failure."""
    from datetime import datetime, timezone
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=None)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


class _OpenAPIConnector(SourceConnector):
    risk = "api"
    endpoint = ""
    method = "GET"

    def enabled_for(self, profile) -> bool:
        return getattr(profile, "remote_ok", True) and bool(profile.kw_list or profile.role_list)

    def fetch(self, profile) -> list[NormalizedJob]:
        try:
            if self.method == "POST":
                r = requests.post(self.endpoint, headers=HEADERS, json=self.body(profile), timeout=20)
            else:
                r = requests.get(self.endpoint, headers=HEADERS, timeout=20)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"⚠️ {self.name} error: {e}")
            return []
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        parsed = []
        for item in data.get(self.list_key(), []) if isinstance(data, dict) else data[:200]:
            nj = self.parse(item)
            if nj:
                parsed.append(nj)
        return keyword_soft_rank(
            parsed, kws, lambda j: (j.title, j.company, j.location, j.description[:500]))

    @staticmethod
    def list_key() -> str:
        return "jobs"

    def body(self, profile):  # pragma: no cover - POST override only
        return {}

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:  # pragma: no cover - overridden
        raise NotImplementedError


class HimalayasConnector(_OpenAPIConnector):
    name = "himalayas"
    endpoint = "https://himalayas.app/jobs/api?limit=100"

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        url = item.get("applicationLink") or item.get("guid")
        title = item.get("title")
        if not url or not title:
            return None
        locs = item.get("locationRestrictions") or []
        loc = ", ".join(str(x) for x in locs[:3]) or "Remote"
        cur = item.get("currency")
        smin, smax = item.get("minSalary"), item.get("maxSalary")
        return NormalizedJob(
            title=title,
            company=item.get("companyName") or "N/A",
            url=url,
            source="himalayas",
            description=item.get("excerpt") or "",
            location=loc,
            country_code=_cc(loc),
            is_remote=True,
            salary_min=int(smin) if isinstance(smin, (int, float)) and cur else None,
            salary_max=int(smax) if isinstance(smax, (int, float)) and cur else None,
            salary_currency=cur,
            posted_at=_dt(item.get("pubDate")),
            source_job_id=str(item.get("guid") or url),
            extra={"employment_type": item.get("employmentType"),
                   "categories": (item.get("categories") or [])[:5]},
        )


def _cc(location: str) -> str | None:
    if not location or location == "Remote":
        return None
    import pycountry
    for seg in reversed([s.strip() for s in str(location).split(",") if s.strip()]):
        try:
            return pycountry.countries.lookup(seg).alpha_2
        except LookupError:
            continue
    return None


class JobicyConnector(_OpenAPIConnector):
    name = "jobicy"
    endpoint = "https://jobicy.com/api/v2/remote-jobs?count=50"

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        url = item.get("url")
        title = item.get("jobTitle")
        if not url or not title:
            return None
        geo = item.get("jobGeo") or "Worldwide"
        cc = {"USA": "US", "Worldwide": None, "EU": None}.get(geo)
        return NormalizedJob(
            title=title,
            company=item.get("companyName") or "N/A",
            url=url,
            source="jobicy",
            description=(item.get("jobExcerpt") or ""),
            location=geo,
            country_code=cc,
            is_remote=True,
            posted_at=_dt(item.get("pubDate")),
            source_job_id=str(item.get("id", "")),
            extra={"industry": item.get("jobIndustry"), "level": item.get("jobLevel")},
        )


class ArbeitnowConnector(_OpenAPIConnector):
    name = "arbeitnow"
    endpoint = "https://www.arbeitnow.com/api/job-board-api"

    @staticmethod
    def list_key() -> str:
        return "data"

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        url = item.get("url")
        title = item.get("title")
        if not url or not title:
            return None
        return NormalizedJob(
            title=title,
            company=item.get("company_name") or "N/A",
            url=url,
            source="arbeitnow",
            description=item.get("description") or "",
            location=item.get("location"),
            country_code="DE" if (item.get("location") and "germany" in str(item.get("location")).lower()) else None,
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("created_at")),
            source_job_id=str(item.get("slug") or url),
            extra={"tags": (item.get("tags") or [])[:8]},
        )


class LandingJobsConnector(_OpenAPIConnector):
    name = "landingjobs"
    endpoint = "https://landing.jobs/api/v1/jobs?page=1&perPage=50"

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        url = item.get("url")
        title = item.get("title")
        if not url or not title:
            return None
        locs = ", ".join(
            str(x) if not isinstance(x, dict) else ", ".join(str(v) for v in x.values() if v)
            for x in (item.get("locations") or []))
        cur = item.get("currency_code")
        lo, hi = item.get("gross_salary_low"), item.get("gross_salary_high")
        return NormalizedJob(
            title=title,
            company=str(item.get("company") or {}).get("name", "N/A") if isinstance(item.get("company"), dict) else "N/A",
            url=url,
            source="landingjobs",
            description=(item.get("role_description") or "")[:4000],
            location=locs or None,
            country_code=_cc(locs),
            is_remote=bool(item.get("remote")),
            salary_min=lo if isinstance(lo, int) and cur else None,
            salary_max=hi if isinstance(hi, int) and cur else None,
            salary_currency=cur,
            posted_at=_dt(item.get("published_at")),
            source_job_id=str(item.get("id", "")),
            extra={"tags": (item.get("tags") or [])[:8], "type": item.get("type")},
        )


class MuseConnector(_OpenAPIConnector):
    """The Muse public API — ~400k indexed jobs across all industries.

    Requires a browser-like User-Agent (plain UA gets 403). Server-side
    filters are ignored by the API, so we sweep pages 1-3 per cycle
    (~60 items, ~15-20% tech-match rate measured live).
    """
    name = "themuse"
    endpoint = "https://www.themuse.com/api/public/jobs?page={page}"
    PAGES = range(1, 4)

    def fetch(self, profile) -> list[NormalizedJob]:
        out = []
        for page in self.PAGES:
            try:
                r = requests.get(self.endpoint.format(page=page),
                    headers={"User-Agent":
                        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"},
                    timeout=20)
                r.raise_for_status()
                data = r.json()
            except Exception as e:
                print(f"⚠️ {self.name} error (p{page}): {e}")
                continue
            for item in data.get("results", []):
                nj = self.parse(item)
                if nj:
                    out.append(nj)
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        return keyword_soft_rank(
            out, kws, lambda j: (j.title, j.company, j.location, j.description[:500]))

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("name")
        url = (item.get("refs") or {}).get("landing_page", "")
        if not title or not url:
            return None
        locs = ", ".join(str(x.get("name", "")) for x in (item.get("locations") or []) if x)
        levels = ", ".join(str(x.get("name", "")) for x in (item.get("levels") or []) if x)
        blob = f"{locs} {title}".lower()
        return NormalizedJob(
            title=title,
            company=(item.get("company") or {}).get("name", "N/A"),
            url=url,
            source="themuse",
            description=item.get("contents") or "",
            location=locs or None,
            country_code=_cc(locs),
            is_remote="remote" in blob,
            posted_at=_dt(item.get("publication_date")),
            source_job_id=str(item.get("id", "")),
            extra={"levels": levels, "categories": [c.get("name") for c in (item.get("categories") or [])][:5]},
        )
