"""Affiliate aggregator connectors — CPC publishers that PAY us for clicks.

Jooble      (#2):  POST https://jooble.org/api/{key}   — free unlimited key
Careerjet   (#4):  GET  search.api.careerjet.net/v4/query — free publisher key
Adzuna      (#1):  GET  api.adzuna.com/v1/api/jobs/{country}/search/{page}

All three are legitimate publisher/affiliate programs. Zero cost to us.
Every outbound click earns CPC revenue ($0.05–0.50/click depending on market).
Keys activate via config.json — zero code changes to enable.
"""
from __future__ import annotations

from datetime import datetime, timezone

import requests

import config
from connectors.base import NormalizedJob, SourceConnector, keyword_soft_rank

HEADERS = {"User-Agent": "job-search-pipeline/1.0 (+https://github.com/SHISHIR-SAN/job-search-pipeline)"}


def _dt(value):
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=None)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


def _salary_range(text: str) -> tuple[int | None, int | None, str | None]:
    """Best-effort extraction from salary text like '$80,000 - $100,000' or 'INR 5-8 LPA'."""
    import re
    if not text:
        return None, None, None
    nums = [int(n.replace(",", "")) for n in re.findall(r"[\d,]{3,}", text)]
    if len(nums) >= 2:
        lo, hi = min(nums), max(nums)
        if lo == hi:
            lo, hi = None, hi
    elif len(nums) == 1:
        lo, hi = None, nums[0]
    else:
        lo, hi = None, None
    cur = None
    for c in ("USD", "EUR", "GBP", "INR", "CAD", "AUD"):
        if c in text.upper():
            cur = c
            break
    if not cur:
        if "$" in text:
            cur = "USD"
        elif "€" in text:
            cur = "EUR"
        elif "£" in text:
            cur = "GBP"
    return lo, hi, cur


class JoobleConnector(SourceConnector):
    """Jooble publisher API — CPC program, free unlimited key.

    POST https://jooble.org/api/{key}
    Body: {"keywords": "...", "location": "..."}
    Returns: {totalCount, jobs: [{title, companyName, location, snippet, salary, link, source}]}

    Links route through Jooble for CPC tracking — this is how we earn revenue.
    Descriptions are truncated snippets, not full postings.
    """
    name = "jooble"
    risk = "api"
    category = "aggregator"
    TIMEOUT_S = 30

    def enabled_for(self, profile) -> bool:
        return bool(config.JOOBLE_API_KEY) and bool(profile.kw_list or profile.role_list)

    def _country_name(self, profile) -> str:
        """Jooble accepts free-text location, not ISO codes."""
        if profile.country_list:
            return profile.country_list[0]
        return ""

    def fetch(self, profile) -> list[NormalizedJob]:
        keywords = profile.kw_list or profile.role_list or []
        location = self._country_name(profile)
        kws_lower = [k.lower() for k in keywords]
        out: list[NormalizedJob] = []

        for kw in keywords[:3]:
            try:
                r = requests.post(
                    f"https://jooble.org/api/{config.JOOBLE_API_KEY}",
                    json={"keywords": kw, "location": location},
                    headers={**HEADERS, "Content-Type": "application/json"},
                    timeout=25,
                )
                if r.status_code == 401:
                    print(f"⚠️ Jooble: API key invalid or expired (401). "
                          f"Get a new key at https://jooble.org/api/")
                    break
                r.raise_for_status()
                data = r.json()
                jobs = data.get("jobs", [])
            except Exception as e:
                print(f"⚠️ Jooble error for '{kw}': {e}")
                continue

            for item in jobs:
                nj = self._parse(item)
                if nj:
                    out.append(nj)

        return keyword_soft_rank(out, kws_lower, lambda j: (j.title, j.company, j.description[:500]))

    @staticmethod
    def _parse(item: dict) -> NormalizedJob | None:
        url = item.get("link")
        title = item.get("title")
        if not url or not title:
            return None
        lo, hi, cur = _salary_range(item.get("salary") or "")
        return NormalizedJob(
            title=title,
            company=item.get("companyName", "N/A"),
            url=url,
            source="jooble",
            description=item.get("snippet") or "",
            location=item.get("location") or None,
            country_code=None,
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("datePublished")),
            source_job_id=item.get("id") or url,
            salary_min=lo,
            salary_max=hi,
            salary_currency=cur,
        )
