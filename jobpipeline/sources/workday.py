"""Workday connector.

Seeds are `tenant|wdN|site` (e.g. `23andme|wd5|23`). Workday exposes a JSON
CXS API per board:

    POST https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
    GET  .../job/{path}   -> jobPostingInfo (startDate, country, description)

The list call is cheap; the detail call is not. We title-prefilter first and
only fetch details for roles whose function is in the user's criteria.
"""
from __future__ import annotations

import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone

import requests

from jobpipeline.models import Job
from jobpipeline.pay import extract_salary
from jobpipeline.sources.ats import country_code, load_slugs, priority_slugs
from jobpipeline.sources.base import (
    UA, Source, SourceError, parse_dt, strip_html, title_prefilter,
)

PAGE_SIZE = 20
PAGES = 2


def _rotate(seeds: list[str], budget: int) -> list[str]:
    day = date.today().isoformat()
    ordered = sorted(seeds, key=lambda s: hashlib.sha1(f"{s}|{day}|workday".encode()).hexdigest())
    return ordered[:budget]


def _split(seed: str) -> tuple[str, str, str] | None:
    parts = seed.split("|")
    if len(parts) != 3:
        return None
    tenant, wd, site = (p.strip() for p in parts)
    if not tenant or not wd or not site:
        return None
    return tenant, wd, site


def _human_age(text: str | None) -> datetime | None:
    t = (text or "").lower()
    now = datetime.now(timezone.utc)
    if "today" in t or "just posted" in t:
        return now
    if "yesterday" in t:
        return now - timedelta(days=1)
    digits = "".join(ch for ch in t if ch.isdigit())
    if digits:
        days = int(digits)
        return now - timedelta(days=min(days, 60))
    if "30+" in t:
        return now - timedelta(days=30)
    return None


class WorkdaySource(Source):
    name = "workday"
    category = "ats"
    budget_default = 600
    detail_limit = 6
    workers = 12

    def __init__(self) -> None:
        super().__init__()
        self._seeds = [s for s in load_slugs("workday_companies.json") if _split(s)]
        self._lock = threading.Lock()

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        if not budget:
            budget = int(criteria.sources.get("budgets", {}).get(
                "workday_slugs_per_run", self.budget_default))
        budget = int(budget)
        priority = priority_slugs(self.name)
        seeds = priority + _rotate([s for s in self._seeds if s not in set(priority)],
                                   max(0, budget - len(priority)))
        jobs: list[Job] = []
        errors = 0

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = {pool.submit(self._fetch_board, seed, criteria): seed for seed in seeds}
            for fut in as_completed(futures):
                try:
                    got = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors += 1
                    self._err(f"{futures[fut]}: {e}")
                    continue
                with self._lock:
                    jobs.extend(got)
                    self.last_stats["fetched"] += len(got)

        self.last_stats["returned"] = len(jobs)
        if errors and not jobs:
            self._err(f"all {len(seeds)} Workday boards failed")
        return jobs

    # ------------------------------------------------------------------ board
    def _fetch_board(self, seed: str, criteria) -> list[Job]:
        split = _split(seed)
        if not split:
            return []
        tenant, wd, site = split
        base = f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}"
        headers = {"User-Agent": UA, "Accept": "application/json",
                   "Content-Type": "application/json"}
        postings: list[dict] = []
        for page in range(PAGES):
            try:
                r = requests.post(
                    f"{base}/jobs",
                    json={"appliedFacets": {}, "limit": PAGE_SIZE,
                          "offset": page * PAGE_SIZE, "searchText": ""},
                    headers=headers, timeout=15,
                )
            except Exception as e:  # noqa: BLE001
                if page == 0:
                    raise SourceError(f"workday list failed: {e}", url=base) from e
                break
            if r.status_code != 200:
                if page == 0:
                    raise SourceError(f"workday HTTP {r.status_code}",
                                      status_code=r.status_code,
                                      sample=r.text[:120], url=base)
                break
            try:
                data = r.json()
            except Exception as e:  # noqa: BLE001
                if page == 0:
                    raise SourceError("workday non-JSON", url=base) from e
                break
            batch = (data or {}).get("jobPostings") or []
            postings.extend(batch)
            if len(batch) < PAGE_SIZE:
                break

        out: list[Job] = []
        details = 0
        for item in postings:
            title = item.get("title") or ""
            if not title or not title_prefilter(criteria, title):
                with self._lock:
                    self.last_stats["skipped"] += 1
                continue
            job = self._detail_job(base, headers, tenant, wd, site, item) if details < self.detail_limit else self._list_job(tenant, wd, site, item)
            if job is None:
                continue
            if details < self.detail_limit:
                details += 1
            out.append(job)
        return out

    def _list_job(self, tenant: str, wd: str, site: str, item: dict) -> Job | None:
        path = item.get("externalPath") or ""
        title = item.get("title") or ""
        if not path or not title:
            return None
        url = f"https://{tenant}.{wd}.myworkdayjobs.com/{site}{path}"
        return Job(
            title=title, company=tenant.replace("-", " ").title(), url=url,
            source=self.name, source_job_id=path,
            location=item.get("locationsText"),
            posted_at=_human_age(item.get("postedOn")),
            ats_type="workday", ats_slug=f"{tenant}|{wd}|{site}",
        )

    def _detail_job(self, base: str, headers: dict, tenant: str, wd: str,
                    site: str, item: dict) -> Job | None:
        path = item.get("externalPath") or ""
        title = item.get("title") or ""
        if not path or not title:
            return None
        try:
            r = requests.get(base + path, headers=headers, timeout=20)
            if r.status_code != 200:
                return self._list_job(tenant, wd, site, item)
            info = (r.json() or {}).get("jobPostingInfo") or {}
        except Exception:  # noqa: BLE001
            return self._list_job(tenant, wd, site, item)

        desc = strip_html(info.get("jobDescription"))
        country = (info.get("country") or {}).get("descriptor")
        code = country_code(country)
        job_title = info.get("title") or title
        posted = None
        start = info.get("startDate")
        if start:
            try:
                posted = datetime.strptime(str(start)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                posted = None
        if posted is None:
            posted = parse_dt(info.get("startDate")) or _human_age(info.get("postedOn") or item.get("postedOn"))
        url = info.get("externalUrl") or f"https://{tenant}.{wd}.myworkdayjobs.com/{site}{path}"
        default_ccy = "INR" if code == "IN" else "USD"
        return Job(
            title=job_title, company=tenant.replace("-", " ").title(), url=url,
            source=self.name, source_job_id=str(info.get("id") or path),
            description=desc, location=info.get("location") or item.get("locationsText"),
            country_code=code, is_remote=("remote" in (info.get("location") or "").lower()),
            posted_at=posted,
            salary=extract_salary(desc, default_currency=default_ccy) if desc else None,
            ats_type="workday", ats_slug=f"{tenant}|{wd}|{site}",
        )
