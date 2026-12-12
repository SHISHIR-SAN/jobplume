"""Dedupe: exact hash, then company-blocked fuzzy match in a time window.

Fixes the old defect where fuzzy matching only scanned the last 600 rows:
candidates are blocked by `company_norm` and bounded by `days`, so the window is
real (45 days) and the scan is cheap regardless of table size.
"""
from __future__ import annotations

from rapidfuzz import fuzz

from jobpipeline.models import Job, norm_title

AGGREGATOR_HOSTS = ("linkedin.com", "indeed.com", "naukri.com", "glassdoor.",
                    "jooble.org", "ziprecruiter.", "bayt.com", "bdjobs.com",
                    "google.com", "foundit.in", "shine.com")


def is_aggregator(url: str | None) -> bool:
    u = (url or "").lower()
    return any(h in u for h in AGGREGATOR_HOSTS)


def locations_compatible(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return True
    an, bn = a.lower(), b.lower()
    if an == bn or an in bn or bn in an:
        return True
    return fuzz.token_set_ratio(an, bn) >= 80


def find_duplicate(job: Job, storage, days: int = 45) -> tuple[str, int | None]:
    """Return (outcome, job_id).

    outcome: "duplicate" | "upgraded" | "new"
    """
    row = storage.get_job_by_key(job.dedup_key)
    if row is not None:
        if is_aggregator(row["url"]) and not is_aggregator(job.url):
            storage.upgrade_job_url(int(row["id"]), job.url, job.apply_url)
            return "upgraded", int(row["id"])
        storage.touch_job(int(row["id"]))
        return "duplicate", int(row["id"])

    target = norm_title(job.title)
    for cand in storage.fuzzy_candidates(job.company_norm, days=days):
        if fuzz.token_set_ratio(target, norm_title(cand["title"])) >= 88:
            if not locations_compatible(job.location, cand["location"]):
                continue
            # upgrade an aggregator URL to a direct ATS URL
            if is_aggregator(cand["url"]) and not is_aggregator(job.url):
                storage.upgrade_job_url(int(cand["id"]), job.url, job.apply_url)
                return "upgraded", int(cand["id"])
            storage.touch_job(int(cand["id"]))
            return "duplicate", int(cand["id"])
    return "new", None
