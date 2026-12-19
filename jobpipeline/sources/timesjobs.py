"""TimesJobs search connector.

The TimesJobs search UI is a Next.js app backed by a keyless JSON API:

    POST https://tjapi.timesjobs.com/search/api/v1/search/jobs/list
    {"keyword": "quality analyst", "location": "India", "page": "1", "size": 30}

The site calls it from the browser with an ``Origin``/``Referer``, so those
headers are sent too. ``keyword`` (singular) is the real search field;
``keywords`` is ignored and returns the unfiltered firehose.

``location`` accepts a country ("India") or a city ("Dubai", "Abu Dhabi",
"Sharjah"), which makes TimesJobs a useful India *and* Gulf lane. Listings are
India-centric, so the connector asks India for most of its budget and the Gulf
for the remainder. The list payload has no full description, so the scoring
blob is synthesised from function/skills/experience; posting date and salary
are real (salary is an annual CTC, often omitted as -1).
"""
from __future__ import annotations

import time
from datetime import date

import requests

from jobpipeline.models import Job
from jobpipeline.pay import Salary
from jobpipeline.sources.base import parse_dt
from jobpipeline.sources.jooble import SEARCH_PHRASES

API = "https://tjapi.timesjobs.com/search/api/v1/search/jobs/list"
RESULTS_PER_QUERY = 30
SLEEP_BETWEEN = 0.25
GULF_LOCATIONS = ("Dubai", "Abu Dhabi", "Sharjah")
INDIA_SHARE = 0.75

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "Origin": "https://www.timesjobs.com",
    "Referer": "https://www.timesjobs.com/",
}

_REMOTE_TYPES = {"wfh", "remote", "work from home", "work-from-home"}


def _term(fn: str, day: int) -> str:
    phrases = SEARCH_PHRASES.get(fn) or [fn.replace("_", " ")]
    return phrases[day % len(phrases)]


def _ordered_terms(criteria, limit: int) -> list[str]:
    """Function-complete phrase rotation, primary functions first.

    Every function's first phrase is used before any function's second phrase,
    so a truncated budget still covers the whole profile. This differs from the
    one-phrase-per-function rotation in Foundit because TimesJobs accepts 30
    results per call and benefits from more phrase variety.
    """
    day = date.today().toordinal()
    fns = list(criteria.primary_functions) + list(criteria.aspirational_functions)
    if not fns:
        fns = list(SEARCH_PHRASES)
    pools = [SEARCH_PHRASES.get(fn) or [fn.replace("_", " ")] for fn in fns]
    rounds = max((len(p) for p in pools), default=0)

    ordered: list[str] = []
    for i in range(rounds):
        for phrases in pools:
            ordered.append(phrases[(day + i) % len(phrases)])

    seen: set[str] = set()
    out: list[str] = []
    for term in ordered:
        if term not in seen:
            seen.add(term)
            out.append(term)
    return out[:max(0, int(limit))]


def _query_plan(criteria, budget: int) -> list[tuple[str, str, str]]:
    """(term, location, country_code) targets, India-reserved then Gulf."""
    india_n = max(1, int(budget * INDIA_SHARE)) if budget else 0
    gulf_n = max(0, budget - india_n)
    plan = [(term, "India", "IN")
            for term in _ordered_terms(criteria, india_n)]
    plan += [(term, GULF_LOCATIONS[i % len(GULF_LOCATIONS)], "AE")
             for i, term in enumerate(_ordered_terms(criteria, gulf_n))]
    return plan[:budget]


def _salary(raw: dict) -> Salary | None:
    try:
        lo = float(raw.get("lowSalary") or 0)
        hi = float(raw.get("highSalary") or 0)
    except (TypeError, ValueError):
        return None
    if lo <= 0:
        lo = None
    if hi <= 0:
        hi = None
    if lo is None and hi is None:
        return None
    currency = str(raw.get("currency") or "INR").upper()
    if currency not in {"INR", "AED", "SAR", "QAR", "USD"}:
        return None
    return Salary(min=lo, max=hi, currency=currency, period="year",
                  basis="ctc", pay_model="annual")


def _description(raw: dict) -> str:
    parts = [str(raw.get("title") or ""), str(raw.get("company") or "")]
    if raw.get("location"):
        parts.append(str(raw["location"]))
    if raw.get("jobFunction"):
        parts.append(str(raw["jobFunction"]))
    if raw.get("jobType"):
        parts.append(str(raw["jobType"]))
    if raw.get("skills"):
        parts.append(f"Skills: {raw['skills']}")
    exp_from, exp_to = raw.get("experienceFrom"), raw.get("experienceTo")
    if exp_from is not None or exp_to is not None:
        parts.append(f"Experience: {exp_from or 0}-{exp_to or ''} years")
    return "\n".join(p for p in parts if p)


class TimesJobsSource:
    name = "timesjobs"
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

    def _to_job(self, raw: dict, country_code: str | None = None) -> Job | None:
        title = str(raw.get("title") or "").strip()
        company = str(raw.get("company") or "").strip()
        url = str(raw.get("jobDetailUrl") or "").strip()
        if not (title and company and url):
            return None
        loc = str(raw.get("location") or "").strip()
        job_type = str(raw.get("jobType") or "").strip().lower()
        low = f"{loc} {job_type}".lower()
        return Job(
            title=title,
            company=company,
            url=url,
            source=self.name,
            source_job_id=str(raw.get("jobId") or "") or None,
            description=_description(raw),
            location=loc,
            country_code=country_code,
            is_remote=(job_type in _REMOTE_TYPES
                       or any(t in low for t in ("work from home", "wfh", "remote"))),
            salary=_salary(raw),
            posted_at=parse_dt(raw.get("postDate")),
        )

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        if not budget:
            budget = int(criteria.sources.get("budgets", {}).get(
                "timesjobs_per_run", self.budget_default))
        out: list[Job] = []
        seen: set[str] = set()
        for term, location, country in _query_plan(criteria, budget):
            body = {"keyword": term, "location": location,
                    "page": "1", "size": RESULTS_PER_QUERY}
            try:
                r = requests.post(API, json=body, headers=HEADERS, timeout=25)
            except Exception as e:  # noqa: BLE001
                self._err(f"{term} @ {location}: {e}")
                continue
            if r.status_code != 200:
                self._err(f"{term} @ {location}: HTTP {r.status_code}")
                continue
            try:
                payload = r.json()
            except Exception as e:  # noqa: BLE001
                self._err(f"{term} @ {location}: bad JSON: {e}")
                continue
            for raw in (payload or {}).get("jobs") or []:
                self.last_stats["fetched"] += 1
                job = self._to_job(raw, country_code=country)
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
