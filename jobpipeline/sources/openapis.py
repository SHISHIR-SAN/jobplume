"""Keyless public job APIs (Lane B).

All free, no key, no card. Volume is secondary to ATS but freshness is good and
many include salary ranges.
"""
from __future__ import annotations

from datetime import datetime, timezone

from jobpipeline.models import Job
from jobpipeline.pay import Salary, extract_salary
from jobpipeline.sources.ats import country_code
from jobpipeline.sources.base import (
    Source, SourceError, fetch_json, parse_dt, salary_from_fields, strip_html,
)


def _is_worldwide(text: str | None) -> bool:
    t = (text or "").lower()
    return any(x in t for x in ("worldwide", "anywhere", "global", "any location"))


def _countries_from_list(items) -> str | None:
    if not items:
        return None
    for name in items:
        code = country_code(name)
        if code:
            return code
    return None


class RemotiveSource(Source):
    name = "remotive"
    category = "boards"

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        out: list[Job] = []
        try:
            data = fetch_json("https://remotive.com/api/remote-jobs",
                              params={"limit": min(budget or 150, 200)},
                              source=self.name)
        except SourceError as e:
            self._err(str(e))
            return []
        for j in (data or {}).get("jobs", []):
            loc = j.get("candidate_required_location") or ""
            self.last_stats["fetched"] += 1
            salary = extract_salary(j.get("salary"), default_currency="USD")
            out.append(Job(
                title=j.get("title") or "",
                company=j.get("company_name") or "",
                url=j.get("url") or "",
                source=self.name,
                description=strip_html(j.get("description")),
                location=loc,
                is_remote=True,
                salary=salary,
                posted_at=parse_dt(j.get("publication_date")),
                source_job_id=str(j.get("id") or ""),
            ))
        self.last_stats["returned"] = len(out)
        return out


class HimalayasSource(Source):
    name = "himalayas"
    category = "boards"

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        out: list[Job] = []
        try:
            data = fetch_json("https://himalayas.app/jobs/api",
                              params={"limit": min(budget or 100, 100)},
                              source=self.name)
        except SourceError as e:
            self._err(str(e))
            return []
        for j in (data or {}).get("jobs", []):
            self.last_stats["fetched"] += 1
            locs = j.get("locationRestrictions") or []
            sal = salary_from_fields(j.get("minSalary"), j.get("maxSalary"),
                                     j.get("currency"), j.get("salaryPeriod"),
                                     basis="gross")
            out.append(Job(
                title=j.get("title") or "",
                company=j.get("companyName") or "",
                url=j.get("applicationLink") or j.get("guid") or "",
                source=self.name,
                description=strip_html(j.get("description")),
                location=", ".join(locs) if locs else "Worldwide",
                country_code=_countries_from_list(locs),
                is_remote=True,
                salary=sal,
                posted_at=parse_dt(j.get("pubDate")),
                source_job_id=str(j.get("guid") or ""),
            ))
        self.last_stats["returned"] = len(out)
        return out


class JobicySource(Source):
    name = "jobicy"
    category = "boards"

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        out: list[Job] = []
        try:
            data = fetch_json("https://jobicy.com/api/v2/remote-jobs",
                              params={"count": min(budget or 100, 100)},
                              source=self.name)
        except SourceError as e:
            self._err(str(e))
            return []
        for j in (data or {}).get("jobs", []):
            self.last_stats["fetched"] += 1
            geo = j.get("jobGeo") or ""
            out.append(Job(
                title=j.get("jobTitle") or "",
                company=j.get("companyName") or "",
                url=j.get("url") or "",
                source=self.name,
                description=strip_html(j.get("jobDescription") or j.get("jobExcerpt")),
                location=geo or "Worldwide",
                country_code=None if _is_worldwide(geo) else country_code(geo),
                is_remote=True,
                salary=extract_salary(j.get("jobDescription"), default_currency="USD"),
                posted_at=parse_dt(j.get("pubDate")),
                source_job_id=str(j.get("id") or ""),
            ))
        self.last_stats["returned"] = len(out)
        return out


class RemoteOKSource(Source):
    name = "remoteok"
    category = "boards"

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        try:
            data = fetch_json("https://remoteok.com/api", source=self.name, timeout=30)
        except SourceError as e:
            self._err(str(e))
            return []
        out: list[Job] = []
        for j in (data or [])[1:]:           # index 0 is the legal notice
            if not isinstance(j, dict):
                continue
            self.last_stats["fetched"] += 1
            loc = j.get("location") or ""
            sal = salary_from_fields(j.get("salary_min"), j.get("salary_max"),
                                     "USD", "year", basis="gross")
            out.append(Job(
                title=j.get("position") or "",
                company=j.get("company") or "",
                url=j.get("apply_url") or j.get("url") or "",
                source=self.name,
                description=strip_html(j.get("description")),
                location=loc or "Worldwide",
                country_code=None if _is_worldwide(loc) or not loc else country_code(loc),
                is_remote=True,
                salary=sal,
                posted_at=parse_dt(j.get("date")),
                source_job_id=str(j.get("id") or ""),
            ))
            if budget and len(out) >= budget:
                break
        self.last_stats["returned"] = len(out)
        return out


class ArbeitnowSource(Source):
    name = "arbeitnow"
    category = "boards"

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        try:
            data = fetch_json("https://www.arbeitnow.com/api/job-board-api",
                              source=self.name, timeout=30)
        except SourceError as e:
            self._err(str(e))
            return []
        out: list[Job] = []
        for j in (data or {}).get("data", []):
            self.last_stats["fetched"] += 1
            out.append(Job(
                title=j.get("title") or "",
                company=j.get("company_name") or "",
                url=j.get("url") or "",
                source=self.name,
                description=strip_html(j.get("description")),
                location=j.get("location") or "",
                is_remote=bool(j.get("remote")),
                salary=extract_salary(j.get("description"), default_currency="EUR"),
                posted_at=parse_dt(j.get("created_at")),
                source_job_id=str(j.get("slug") or ""),
            ))
            if budget and len(out) >= budget:
                break
        self.last_stats["returned"] = len(out)
        return out


OPENAPI_SOURCES = {
    "remotive": RemotiveSource,
    "himalayas": HimalayasSource,
    "jobicy": JobicySource,
    "remoteok": RemoteOKSource,
    "arbeitnow": ArbeitnowSource,
}
