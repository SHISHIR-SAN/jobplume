"""Findwork (keyed, small monthly quota). A supplement, never a primary lane.

Docs: https://findwork.dev/api/jobs/  — ``Authorization: Token <key>``.
The source self-disables when the key is absent, so every other lane still runs.
"""
from __future__ import annotations

import os
from datetime import date

from jobpipeline.models import Job
from jobpipeline.pay import extract_salary
from jobpipeline.sources.base import Source, SourceError, fetch_json, parse_dt, strip_html
from jobpipeline.sources.jooble import SEARCH_PHRASES

# Canonical name is FINDWORK_API_KEY; accept FINDWORK_API too because early
# setups used it. Both are Actions secrets, never committed.
KEY = (os.environ.get("FINDWORK_API_KEY") or os.environ.get("FINDWORK_API") or "").strip()
API = "https://findwork.dev/api/jobs/"


class FindworkSource(Source):
    name = "findwork"
    category = "keyed"
    budget_default = 4          # ~120 requests/month; comfortably inside the free tier

    def enabled_for(self, criteria) -> bool:
        return bool(KEY) and bool(criteria.sources.get("keyed", True))

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        if not KEY:
            return []
        if not budget:
            budget = int(criteria.sources.get("budgets", {}).get(
                "findwork_per_run", self.budget_default))
        queries = self._queries(criteria)[:max(0, int(budget))]
        out: list[Job] = []
        for term, loc in queries:
            params = {"search": term, "remote": "true", "page": 1}
            if loc:
                params["location"] = loc
            try:
                data = fetch_json(
                    API, params=params,
                    headers={"Authorization": f"Token {KEY}"},
                    source=self.name, timeout=20,
                )
            except SourceError as e:
                self._err(str(e))
                continue
            for j in (data or {}).get("results", []):
                self.last_stats["fetched"] += 1
                title = str(j.get("role") or "").strip()
                company = str(j.get("company_name") or "").strip()
                url = str(j.get("url") or "").strip()
                if not (title and company and url):
                    self.last_stats["skipped"] += 1
                    continue
                out.append(Job(
                    title=title,
                    company=company,
                    url=url,
                    source=self.name,
                    source_job_id=str(j.get("id") or ""),
                    description=strip_html(j.get("text")),
                    location=str(j.get("location") or loc or "").strip(),
                    is_remote=bool(j.get("remote")),
                    salary=extract_salary(j.get("salary"), default_currency="USD"),
                    posted_at=parse_dt(j.get("date_posted")),
                ))
        self.last_stats["returned"] = len(out)
        return out

    def _queries(self, criteria) -> list[tuple[str, str]]:
        queries: list[tuple[str, str]] = []
        for fn in criteria.functions:
            for phrase in SEARCH_PHRASES.get(fn, [fn.replace("_", " ")]):
                queries.append((phrase, ""))
        day = date.today().toordinal()
        queries.sort(key=lambda q: (hash(q) + day) % 10_000)
        return queries
