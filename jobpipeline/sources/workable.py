"""Workable global job search (keyless, no card).

`jobs.workable.com` exposes a public search endpoint that indexes every Workable
customer, and — unlike the per-company widget API — it filters by location and
returns real India / Gulf postings:

    GET https://jobs.workable.com/api/v1/jobs
        ?query=data+annotator&location=India&limit=20&pageToken=...

This is the first free source that reliably produces Lane B (India + MENA)
volume, so it is budgeted by query and paged by continuation token.
"""
from __future__ import annotations

from datetime import date

from jobpipeline.models import Job
from jobpipeline.pay import extract_salary
from jobpipeline.sources.ats import country_code
from jobpipeline.sources.base import (
    Source, SourceError, fetch_json, parse_dt, strip_html,
)
from jobpipeline.sources.jooble import SEARCH_PHRASES

BASE = "https://jobs.workable.com/api/v1/jobs"

# The operator can work from India or relocate to the Gulf. Rotating these
# avoids spending the whole budget on one country.
LOCATIONS = ["India", "United Arab Emirates", "Saudi Arabia", "Qatar",
             "Kuwait", "Bahrain", "Oman"]

# Currency to assume when a posting has no explicit range.
CURRENCY_BY_COUNTRY = {"IN": "INR", "AE": "AED", "SA": "SAR", "QA": "QAR",
                       "KW": "KWD", "BH": "BHD", "OM": "OMR"}

PAGE_SIZE = 20
MAX_PAGES = 3


def _term(fn: str, day: int) -> str:
    phrases = SEARCH_PHRASES.get(fn) or [fn.replace("_", " ")]
    return phrases[day % len(phrases)]


def _rounds(terms: list[tuple[str, str]], locs: list[str], budget: int) -> list[tuple[str, str]]:
    """Emit every function once per country before repeating a function."""
    out: list[tuple[str, str]] = []
    round_idx = 0
    while len(out) < budget and terms:
        loc = locs[round_idx % len(locs)]
        for fn, phrase in terms:
            if len(out) >= budget:
                break
            out.append((phrase, loc))
        round_idx += 1
    return out


def _queries(criteria, budget: int) -> list[tuple[str, str | None]]:
    """Function-complete, country-rotating query matrix.

    Every primary function is queried before any function is repeated, so a
    40-query run covers all 14 primary functions across ~2-3 countries instead
    of spending 21 queries on "data annotator". The starting country rotates by
    day, so the Gulf is reached on some runs and India on all of them.
    """
    day = date.today().toordinal()
    start = day % len(LOCATIONS)
    locs = LOCATIONS[start:] + LOCATIONS[:start]

    primary = [(fn, _term(fn, day)) for fn in criteria.primary_functions]
    aspirational = [(fn, _term(fn, day)) for fn in criteria.aspirational_functions]
    if not primary and not aspirational:
        primary = [(fn, _term(fn, day)) for fn in SEARCH_PHRASES]

    # Primary functions are the resume; give them ~75% of the budget.
    primary_budget = max(1, int(budget * 0.75)) if aspirational else budget
    out = _rounds(primary, locs, primary_budget)
    if len(out) < budget and aspirational:
        out += _rounds(aspirational, locs, budget - len(out))
    return out[:budget]


class WorkableSource(Source):
    name = "workable"
    category = "boards"
    risk = "api"

    def enabled_for(self, criteria) -> bool:
        return bool(criteria.sources.get("openapis", True))

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        if budget is None:
            budget = int(criteria.sources.get("budgets", {})
                         .get("workable_queries_per_run", 40))
        out: list[Job] = []
        seen: set[str] = set()

        for phrase, location in _queries(criteria, budget):
            token: str | None = None
            pages = 0
            while pages < MAX_PAGES:
                params: dict[str, str | int] = {"query": phrase, "limit": PAGE_SIZE}
                if location:
                    params["location"] = location
                if token:
                    params["pageToken"] = token
                try:
                    data = fetch_json(BASE, params=params, source=self.name)
                except SourceError as e:
                    self._err(f"{phrase}@{location}: {e}")
                    break
                jobs = (data or {}).get("jobs") or []
                for raw in jobs:
                    self.last_stats["fetched"] += 1
                    job = self._to_job(raw)
                    if job is None or job.dedup_key in seen:
                        continue
                    seen.add(job.dedup_key)
                    out.append(job)
                token = (data or {}).get("nextPageToken")
                pages += 1
                if not jobs or not token or len(jobs) < PAGE_SIZE:
                    break

        self.last_stats["returned"] = len(out)
        return out

    def _to_job(self, raw: dict) -> Job | None:
        title = (raw.get("title") or "").strip()
        company = (raw.get("company") or {}).get("title") or ""
        url = (raw.get("url") or "").strip()
        if not title or not company or not url:
            return None

        loc_obj = raw.get("location") or {}
        country_name = loc_obj.get("countryName") or ""
        cc = country_code(country_name) if country_name else None
        locs = raw.get("locations") or []
        location = locs[0] if locs else ", ".join(
            x for x in (loc_obj.get("city"), loc_obj.get("subregion"), country_name) if x)

        workplace = (raw.get("workplace") or "").lower()
        is_remote = workplace == "remote"
        desc = "\n".join(strip_html(raw.get(k)) for k in
                         ("description", "requirementsSection", "benefitsSection"))
        if workplace == "hybrid" and "hybrid" not in desc.lower():
            desc = "Hybrid role. " + desc

        ccy = CURRENCY_BY_COUNTRY.get(cc or "", "USD")
        base = raw.get("created") or raw.get("updated")
        return Job(
            title=title,
            company=company,
            url=url,
            source=self.name,
            source_job_id=str(raw.get("id") or ""),
            description=desc,
            location=location or None,
            country_code=cc,
            is_remote=is_remote,
            salary=extract_salary(desc, default_currency=ccy),
            posted_at=parse_dt(base),
        )
