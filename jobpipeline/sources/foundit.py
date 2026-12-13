"""Foundit (formerly Monster India) search connector.

Foundit's own search page calls a keyless JSON endpoint:

    GET https://www.foundit.in/middleware/jobsearch
        ?query=data%20annotator&location=India&limit=20&offset=0

It answers "content negotiation failed" unless the request looks like the
site's own XHR, so we send ``Accept: application/json``,
``X-Requested-With: XMLHttpRequest`` and a foundit ``Referer``.

The portal is India-only (the ``location`` parameter is effectively ignored and
returns India roles regardless), which is exactly the volume this pipeline
needs. The list payload has no body copy, so the scoring blob is synthesised
from the returned function/skills/experience fields; salary and posting date
are real.
"""
from __future__ import annotations

import time
from datetime import date

import requests

from jobpipeline.models import Job
from jobpipeline.sources.base import parse_dt
from jobpipeline.sources.jooble import SEARCH_PHRASES

API = "https://www.foundit.in/middleware/jobsearch"
REFERER = "https://www.foundit.in/search/jobs"
RESULTS_PER_QUERY = 20
SLEEP_BETWEEN = 0.25

# Foundit answers 403 to polite bot UAs; its own XHR uses a browser string.
BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept": "application/json, text/plain, */*",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": REFERER,
}


def _term(fn: str, day: int) -> str:
    phrases = SEARCH_PHRASES.get(fn) or [fn.replace("_", " ")]
    return phrases[day % len(phrases)]


def _queries(criteria, budget: int) -> list[str]:
    """Function-complete phrase rotation, primary functions first."""
    day = date.today().toordinal()
    primary = [_term(fn, day) for fn in criteria.primary_functions]
    aspirational = [_term(fn, day) for fn in criteria.aspirational_functions]
    ordered = primary + aspirational
    if not ordered:
        ordered = [_term(fn, day) for fn in SEARCH_PHRASES]
    # Deduplicate while preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for term in ordered:
        if term not in seen:
            seen.add(term)
            out.append(term)
    return out[:max(0, int(budget))]


def _salary(job: dict):
    lo = (job.get("minimumSalary") or {}).get("absoluteValue")
    hi = (job.get("maximumSalary") or {}).get("absoluteValue")
    try:
        lo_f = float(lo) if lo else None
        hi_f = float(hi) if hi else None
    except (TypeError, ValueError):
        return None
    if not lo_f and not hi_f:
        return None
    from jobpipeline.pay import Salary
    return Salary(min=lo_f, max=hi_f, currency="INR", period="year",
                  basis="ctc", pay_model="annual")


def _url(job: dict) -> str:
    apply_url = str(job.get("applyUrl") or "").strip()
    if apply_url.startswith("http"):
        return apply_url
    jd = str(job.get("jdUrl") or "").strip()
    if jd:
        return "https://www.foundit.in" + jd
    return str(job.get("redirectUrl") or "").strip()


def _description(job: dict) -> str:
    parts = [
        str(job.get("title") or ""),
        str(job.get("companyName") or job.get("recruiterName") or ""),
        str(job.get("locations") or ""),
        " ".join(job.get("employmentTypes") or []),
        " ".join(job.get("functions") or []),
        " ".join(job.get("industries") or []),
    ]
    skills = job.get("skills")
    if skills:
        parts.append(f"Skills: {skills}")
    exp = job.get("exp")
    if exp:
        parts.append(f"Experience: {exp}")
    return "\n".join(p for p in parts if p)


class FounditSource:
    name = "foundit"
    category = "boards"
    risk = "scrape-json"
    budget_default = 40

    def __init__(self) -> None:
        self.last_stats = {"fetched": 0, "returned": 0, "skipped": 0}
        self.errors: list[str] = []

    def enabled_for(self, criteria) -> bool:
        return bool(criteria.sources.get("openapis", True))

    def _reset(self) -> None:
        self.last_stats = {"fetched": 0, "returned": 0, "skipped": 0}
        self.errors = []

    def _err(self, msg: str) -> None:
        self.errors.append(msg[:300])

    def _to_job(self, raw: dict) -> Job | None:
        title = str(raw.get("title") or "").strip()
        company = str(raw.get("companyName") or raw.get("recruiterName") or "").strip()
        url = _url(raw)
        if not (title and company and url):
            return None
        loc = str(raw.get("locations") or "India").strip()
        low = f"{loc} {title}".lower()
        return Job(
            title=title,
            company=company,
            url=url,
            source=self.name,
            source_job_id=str(raw.get("jobId") or raw.get("id") or "") or None,
            description=_description(raw),
            location=loc,
            country_code="IN",
            is_remote="remote" in low or "work from home" in low or "wfh" in low,
            salary=_salary(raw),
            posted_at=parse_dt(raw.get("createdAt")),
        )

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        if not budget:
            budget = int(criteria.sources.get("budgets", {}).get(
                "foundit_per_run", self.budget_default))
        out: list[Job] = []
        seen: set[str] = set()
        for term in _queries(criteria, budget):
            params = {"query": term, "location": "India",
                      "limit": RESULTS_PER_QUERY, "offset": 0}
            try:
                r = requests.get(API, params=params, headers=HEADERS, timeout=25)
            except Exception as e:  # noqa: BLE001
                self._err(f"{term}: {e}")
                continue
            if r.status_code != 200:
                self._err(f"{term}: HTTP {r.status_code}")
                continue
            try:
                payload = r.json()
            except Exception as e:  # noqa: BLE001
                self._err(f"{term}: bad JSON: {e}")
                continue
            response = (payload or {}).get("jobSearchResponse") or {}
            for raw in response.get("data") or []:
                self.last_stats["fetched"] += 1
                job = self._to_job(raw)
                if job is None:
                    self.last_stats["skipped"] += 1
                    continue
                if job.dedup_key in seen:
                    continue
                seen.add(job.dedup_key)
                out.append(job)
            time.sleep(SLEEP_BETWEEN)
        self.last_stats["returned"] = len(out)
        return out
