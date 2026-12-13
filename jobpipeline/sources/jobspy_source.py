"""JobSpy connector (LinkedIn / Indeed / Google).

Optional: `python-jobspy` is a heavier dependency and some sites block
datacenter IPs (Naukri returns a captcha). The source self-disables when the
package is missing, and per-site failures never fail the whole run.
"""
from __future__ import annotations

import os
from datetime import date

from jobpipeline.models import Job
from jobpipeline.pay import Salary
from jobpipeline.sources.base import Source, parse_dt

try:  # optional dependency
    from jobspy import scrape_jobs as _scrape
except Exception:  # noqa: BLE001
    _scrape = None

from jobpipeline.sources.jooble import SEARCH_PHRASES

# LinkedIn rate-limits datacenter IPs hard (HTTP 429, ~90 s of retries per
# query), which turns a 6-query run into a 30-minute one. Default to the sites
# that survive CI; opt LinkedIn back in explicitly when running locally:
#   JSP_JOPSPY_SITES=linkedin,indeed,google,naukri,glassdoor
DEFAULT_SITES = "indeed,google,naukri,glassdoor"
DEFAULT_LOCATIONS = ["India", ""]


def _sites() -> list[str]:
    raw = os.environ.get("JSP_JOPSPY_SITES", DEFAULT_SITES)
    return [s.strip().lower() for s in raw.split(",") if s.strip()]


def _locations() -> list[str]:
    """Comma-separated locations, overridable for the local residential run.

    CI cannot get past Naukri/Bayt anti-bot, but on the operator's own IP the
    same connector works. `scripts/local_scan.sh` sets this to India + the Gulf.
    """
    raw = os.environ.get("JSP_JOPSPY_LOCATIONS")
    if raw is None:
        return list(DEFAULT_LOCATIONS)
    return [s.strip() for s in raw.split(",")]


def _remote_only() -> bool:
    """Default False: include India onsite/hybrid, not just remote roles."""
    return str(os.environ.get("JSP_JOPSPY_REMOTE_ONLY", "0")).strip().lower() in (
        "1", "true", "yes")


def _results_per_query() -> int:
    try:
        return max(1, int(os.environ.get("JSP_JOPSPY_RESULTS", "15")))
    except ValueError:
        return 15

PERIOD = {"yearly": "year", "monthly": "month", "weekly": "week",
          "daily": "day", "hourly": "hour"}


def _salary(row):
    lo, hi = row.get("min_amount"), row.get("max_amount")
    try:
        lo = float(lo) if lo is not None and str(lo) != "nan" else None
        hi = float(hi) if hi is not None and str(hi) != "nan" else None
    except (TypeError, ValueError):
        return None
    if lo is None and hi is None:
        return None
    ccy = str(row.get("currency") or "").upper() or None
    if not ccy:
        ccy = "INR" if "india" in str(row.get("location") or "").lower() else "USD"
    interval = str(row.get("interval") or "yearly").lower()
    basis = "ctc" if ccy == "INR" and interval not in ("hourly", "daily") else "gross"
    return Salary(min=lo, max=hi, currency=ccy,
                  period=PERIOD.get(interval, "year"), basis=basis)


def _truthy(value) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes", "remote", "t")


class JobSpySource(Source):
    name = "jobspy"
    category = "aggregator"
    budget_default = 12
    results_per_query = 25

    def enabled_for(self, criteria) -> bool:
        return _scrape is not None and bool(criteria.sources.get("aggregators", True))

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        if _scrape is None:
            return []
        if not budget:
            budget = int(criteria.sources.get("budgets", {}).get(
                "jobspy_per_run", self.budget_default))
        # Hard cap even when stored criteria still carry the old 20-query
        # budget: each query is a full 2-site scrape, and a 429 storm is worse
        # than a smaller sample.
        try:
            cap = max(1, int(os.environ.get("JSP_JOPSPY_MAX_QUERIES", "12")))
        except ValueError:
            cap = 12
        budget = min(int(budget), cap)
        queries = self._queries(criteria)[:budget]
        out: list[Job] = []
        for term, location in queries:
            try:
                df = _scrape(
                    site_name=_sites(), search_term=term, location=location,
                    results_wanted=_results_per_query(), hours_old=72,
                    is_remote=_remote_only(), linkedin_fetch_description=False,
                    verbose=0,
                )
            except Exception as e:  # noqa: BLE001
                self._err(f"{term}@{location or 'any'}: {e}")
                continue
            for _, row in df.iterrows():
                job = self._to_job(row)
                if job is not None:
                    out.append(job)
                    self.last_stats["fetched"] += 1
        # de-duplicate within this source (same job can appear in several queries)
        seen: set[str] = set()
        unique: list[Job] = []
        for job in out:
            if job.dedup_key in seen:
                continue
            seen.add(job.dedup_key)
            unique.append(job)
        self.last_stats["returned"] = len(unique)
        return unique

    def _queries(self, criteria) -> list[tuple[str, str]]:
        queries: list[tuple[str, str]] = []
        locations = _locations()
        for fn in criteria.functions:
            for phrase in SEARCH_PHRASES.get(fn, [fn.replace("_", " ")]):
                for loc in locations:
                    queries.append((phrase, loc))
        day = date.today().toordinal()
        queries.sort(key=lambda q: (hash(q) + day) % 10_000)
        return queries

    def _to_job(self, row) -> Job | None:
        title = str(row.get("title") or "").strip()
        company = str(row.get("company") or "").strip()
        url = str(row.get("job_url_direct") or row.get("job_url") or "").strip()
        if not title or not company or not url or url == "nan":
            return None
        loc = str(row.get("location") or "").strip()
        desc = row.get("description")
        desc = "" if desc is None or str(desc) == "nan" else str(desc)[:20000]
        return Job(
            title=title, company=company, url=url,
            source=self.name,
            source_job_id=str(row.get("id") or ""),
            description=desc,
            location=loc,
            is_remote=_truthy(row.get("is_remote")),
            posted_at=parse_dt(row.get("date_posted")),
            salary=_salary(row),
        )
