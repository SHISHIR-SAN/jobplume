"""Direct ATS connectors: Greenhouse, Lever, Ashby.

These are the volume lane. Slugs come from `seeds/ats_slugs/`; each run takes a
deterministic rotation slice so every company is covered over time without
fetching all 15k boards every run.

Optimisation that matters: the list endpoint is cheap, the detail endpoint is
expensive. We parse the title first and only fetch details for titles whose
function is in the user's criteria.
"""
from __future__ import annotations

import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

from jobpipeline.models import Job
from jobpipeline.pay import Salary, extract_salary
from jobpipeline.sources.base import (
    Source, SourceError, fetch_json, parse_dt, salary_from_fields, strip_html,
    title_prefilter,
)

SEEDS = Path(__file__).resolve().parent.parent.parent / "seeds" / "ats_slugs"


def load_slugs(filename: str) -> list[str]:
    p = SEEDS / filename
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    if isinstance(data, dict):
        data = list(data.keys())
    out = []
    for x in data:
        if isinstance(x, str):
            out.append(x.strip())
        elif isinstance(x, dict):
            for k in ("slug", "tenant", "company", "name", "identifier"):
                if x.get(k):
                    out.append(str(x[k]).strip())
                    break
    return [s for s in out if s]


def rotate(slugs: list[str], budget: int, salt: str = "") -> list[str]:
    """Deterministic daily rotation: every slug eventually gets a turn."""
    day = date.today().isoformat()
    ordered = sorted(slugs, key=lambda s: hashlib.sha1(f"{s}|{day}|{salt}".encode()).hexdigest())
    return ordered[:budget]


def priority_slugs(source: str) -> list[str]:
    """Employers that must be scanned every run (annotation/BPO/fintech).

    The daily rotation covers ~400 of 8k boards, so a target employer could go
    days without a turn. These are merged ahead of the rotation.
    """
    p = SEEDS / "priority.json"
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    values = data.get(source) if isinstance(data, dict) else None
    return [str(v).strip() for v in (values or []) if str(v).strip()]


def with_priority(slugs: list[str], priority: list[str], budget: int,
                  salt: str = "") -> list[str]:
    """Prepend priority slugs, then fill the remaining budget by rotation."""
    seen = set(priority)
    filler = [s for s in slugs if s not in seen]
    return priority + rotate(filler, max(0, budget - len(priority)), salt=salt)


class AtsSource(Source):
    category = "ats"
    slug_file = ""
    per_board_jobs = 40
    detail_limit = 8
    workers = 8
    budget_default = 200

    def __init__(self) -> None:
        super().__init__()
        self._slugs = load_slugs(self.slug_file)
        self._lock = threading.Lock()

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        budget = int(budget or self.budget_default)
        slugs = with_priority(self._slugs, priority_slugs(self.name), budget,
                              salt=self.name)
        jobs: list[Job] = []
        errors = 0

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = {pool.submit(self._fetch_board, slug, criteria): slug for slug in slugs}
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
            self._err(f"all {len(slugs)} boards failed")
        return jobs

    # subclass hooks ------------------------------------------------------
    def _list_url(self, slug: str) -> str:
        raise NotImplementedError

    def _detail_url(self, slug: str, job_id: str) -> str | None:
        return None

    def _parse(self, slug: str, payload) -> list[dict]:
        raise NotImplementedError

    def _to_job(self, slug: str, item: dict) -> Job | None:
        raise NotImplementedError

    def _description(self, slug: str, item: dict) -> str:
        return ""

    # generic flow --------------------------------------------------------
    def _fetch_board(self, slug: str, criteria) -> list[Job]:
        data = fetch_json(self._list_url(slug), source=self.name, timeout=15)
        items = self._parse(slug, data)
        out: list[Job] = []
        details = 0
        for item in items[: self.per_board_jobs * 3]:
            title = item.get("_title") or ""
            if not title:
                continue
            if not title_prefilter(criteria, title):
                with self._lock:
                    self.last_stats["skipped"] += 1
                continue
            job = self._to_job(slug, item)
            if job is None:
                continue
            if details < self.detail_limit and not job.description:
                desc = self._description(slug, item)
                if desc:
                    job.description = desc
                    details += 1
            out.append(job)
            if len(out) >= self.per_board_jobs:
                break
        return out


# ---------------------------------------------------------------- Greenhouse
class GreenhouseSource(AtsSource):
    name = "greenhouse"
    slug_file = "greenhouse_companies.json"
    budget_default = 400

    def _list_url(self, slug: str) -> str:
        return f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"

    def _detail_url(self, slug: str, job_id: str) -> str | None:
        return f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}"

    def _parse(self, slug: str, payload) -> list[dict]:
        out = []
        for j in (payload or {}).get("jobs", []):
            out.append({
                "_title": j.get("title"),
                "_id": j.get("id"),
                "_url": j.get("absolute_url"),
                "_location": (j.get("location") or {}).get("name"),
                "_updated": j.get("updated_at") or j.get("first_published"),
                "_company": j.get("company_name") or slug,
            })
        return out

    def _to_job(self, slug: str, item: dict) -> Job | None:
        title = item.get("_title")
        if not title:
            return None
        job = Job(
            title=title,
            company=item.get("_company") or slug,
            url=item.get("_url") or "",
            source=self.name,
            source_job_id=str(item.get("_id") or ""),
            location=item.get("_location"),
            posted_at=parse_dt(item.get("_updated")),
            ats_type="greenhouse", ats_slug=slug,
        )
        if not job.url:
            return None
        return job

    def _description(self, slug: str, item: dict) -> str:
        jid = item.get("_id")
        if not jid:
            return ""
        try:
            data = fetch_json(self._detail_url(slug, str(jid)), source=self.name, timeout=15)
        except SourceError:
            return ""
        item["_detail"] = data
        return strip_html(data.get("content"))


# ---------------------------------------------------------------------- Lever
class LeverSource(AtsSource):
    name = "lever"
    slug_file = "lever_companies.json"
    budget_default = 300

    def _list_url(self, slug: str) -> str:
        return f"https://api.lever.co/v0/postings/{slug}?mode=json"

    def _parse(self, slug: str, payload) -> list[dict]:
        out = []
        for j in payload or []:
            cats = j.get("categories") or {}
            out.append({
                "_title": j.get("text"),
                "_id": j.get("id"),
                "_url": j.get("hostedUrl"),
                "_location": cats.get("location"),
                "_updated": j.get("createdAt"),
                "_company": slug,
                "_desc": j.get("descriptionPlain") or "",
                "_extra": j.get("additionalPlain") or "",
                "_salary": j.get("salaryRange"),
            })
        return out

    def _to_job(self, slug: str, item: dict) -> Job | None:
        title = item.get("_title")
        url = item.get("_url")
        if not title or not url:
            return None
        desc = (item.get("_desc") or "") + "\n" + (item.get("_extra") or "")
        sal = None
        sr = item.get("_salary") or {}
        if isinstance(sr, dict) and (sr.get("min") or sr.get("max")):
            sal = salary_from_fields(sr.get("min"), sr.get("max"),
                                     sr.get("currency"), "year", basis="gross")
        if sal is None:
            sal = extract_salary(desc)
        return Job(
            title=title, company=slug.replace("-", " ").title(), url=url,
            source=self.name, source_job_id=str(item.get("_id") or ""),
            description=desc[:20000], location=item.get("_location"),
            posted_at=parse_dt(item.get("_updated")), salary=sal,
            ats_type="lever", ats_slug=slug,
        )

    def _description(self, slug: str, item: dict) -> str:
        return ((item.get("_desc") or "") + "\n" + (item.get("_extra") or ""))[:20000]


# ---------------------------------------------------------------------- Ashby
class AshbySource(AtsSource):
    name = "ashby"
    slug_file = "ashby_companies.json"
    budget_default = 300

    def _list_url(self, slug: str) -> str:
        return (f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
                "?includeCompensation=true")

    def _parse(self, slug: str, payload) -> list[dict]:
        out = []
        for j in (payload or {}).get("jobs", []):
            if j.get("isListed") is False:
                continue
            out.append({
                "_title": j.get("title"),
                "_id": j.get("id"),
                "_url": j.get("jobUrl") or j.get("applyUrl"),
                "_location": j.get("location"),
                "_updated": j.get("publishedAt"),
                "_company": slug,
                "_desc": j.get("descriptionPlain") or j.get("descriptionHtml") or "",
                "_remote": j.get("isRemote"),
                "_comp": j.get("compensation") or {},
                "_addr": ((j.get("address") or {}).get("postalAddress") or {}),
            })
        return out

    def _to_job(self, slug: str, item: dict) -> Job | None:
        title = item.get("_title")
        url = item.get("_url")
        if not title or not url:
            return None
        desc = strip_html(item.get("_desc"))
        comp = item.get("_comp") or {}
        summary = comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary") or ""
        sal = extract_salary(summary, default_currency="USD", default_period="year") if summary else extract_salary(desc)
        country = (item.get("_addr") or {}).get("addressCountry")
        return Job(
            title=title, company=slug.replace("-", " ").title(), url=url,
            source=self.name, source_job_id=str(item.get("_id") or ""),
            description=desc, location=item.get("_location"),
            country_code=country_code(country),
            is_remote=bool(item.get("_remote")),
            posted_at=parse_dt(item.get("_updated")), salary=sal,
            ats_type="ashby", ats_slug=slug,
        )

    def _description(self, slug: str, item: dict) -> str:
        return strip_html(item.get("_desc"))


def country_code(name: str | None) -> str | None:
    if not name:
        return None
    from jobpipeline.geo import COUNTRY_NAMES
    n = str(name).strip().lower()
    if len(n) == 2:
        return n.upper()
    return COUNTRY_NAMES.get(n)


ATS_SOURCES = {
    "greenhouse": GreenhouseSource,
    "lever": LeverSource,
    "ashby": AshbySource,
}
