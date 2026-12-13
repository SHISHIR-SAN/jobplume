"""BambooHR connector.

Public, keyless JSON on every BambooHR careers site:

    GET https://{company}.bamboohr.com/careers/list          -> openings
    GET https://{company}.bamboohr.com/careers/{id}/detail   -> description

The list endpoint is cheap; details are fetched only for titles that pass the
function prefilter. Slugs come from `seeds/ats_slugs/bamboohr_companies.json`,
rotated daily just like the other ATS lanes.
"""
from __future__ import annotations

import threading

from jobpipeline.models import Job
from jobpipeline.pay import extract_salary
from jobpipeline.sources.ats import AtsSource, country_code, rotate
from jobpipeline.sources.base import (
    SourceError, fetch_json, parse_dt, strip_html, title_prefilter,
)


class BambooHRSource(AtsSource):
    name = "bamboohr"
    slug_file = "bamboohr_companies.json"
    budget_default = 300
    per_board_jobs = 25
    detail_limit = 10
    workers = 8

    def enabled_for(self, criteria) -> bool:
        return bool(criteria.sources.get("ats", True))

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        if budget is None:
            budget = int(criteria.sources.get("budgets", {})
                         .get("bamboohr_slugs_per_run", self.budget_default))
        return super().fetch(criteria, budget=budget)

    # ATS hooks ----------------------------------------------------------
    @staticmethod
    def _location_text(job: dict) -> str | None:
        loc = job.get("location") or {}
        ats = job.get("atsLocation") or {}
        parts = [
            loc.get("city") or ats.get("city"),
            loc.get("state") or ats.get("state") or ats.get("province"),
            ats.get("country"),
        ]
        text = ", ".join(str(p) for p in parts if p)
        return text or None

    def _list_url(self, slug: str) -> str:
        return f"https://{slug}.bamboohr.com/careers/list"

    def _detail_url(self, slug: str, job_id: str) -> str | None:
        return f"https://{slug}.bamboohr.com/careers/{job_id}/detail"

    def _parse(self, slug: str, payload) -> list[dict]:
        out = []
        for j in (payload or {}).get("result") or []:
            out.append({
                "_title": j.get("jobOpeningName"),
                "_id": j.get("id"),
                "_location": self._location_text(j),
                "_country": (j.get("atsLocation") or {}).get("country") or "",
                "_remote": bool(j.get("isRemote")),
                "_company": slug,
            })
        return out

    def _to_job(self, slug: str, item: dict) -> Job | None:
        title = (item.get("_title") or "").strip()
        jid = item.get("_id")
        if not title or not jid:
            return None
        return Job(
            title=title,
            company=item.get("_company") or slug,
            url=f"https://{slug}.bamboohr.com/careers/{jid}",
            source=self.name,
            source_job_id=str(jid),
            location=item.get("_location"),
            country_code=country_code(item.get("_country")),
            is_remote=bool(item.get("_remote")),
            posted_at=parse_dt(item.get("_posted")),
            salary=item.get("_salary"),
            ats_type="bamboohr", ats_slug=slug,
        )

    def _description(self, slug: str, item: dict) -> str:
        return self._enrich(slug, item)

    # Detail-first fetch so description, country and date land on the Job.
    def _fetch_board(self, slug: str, criteria) -> list[Job]:
        data = fetch_json(self._list_url(slug), source=self.name, timeout=15)
        out: list[Job] = []
        details = 0
        for item in self._parse(slug, data)[: self.per_board_jobs * 3]:
            title = item.get("_title") or ""
            if not title:
                continue
            if not title_prefilter(criteria, title):
                with self._lock:
                    self.last_stats["skipped"] += 1
                continue
            # Enrich the item *before* building the Job, otherwise datePosted /
            # country from the detail call are silently dropped.
            if details < self.detail_limit:
                item["_desc"] = self._enrich(slug, item)
                details += 1
            job = self._to_job(slug, item)
            if job is None:
                continue
            job.description = item.get("_desc") or ""
            out.append(job)
            if len(out) >= self.per_board_jobs:
                break
        return out

    def _description(self, slug: str, item: dict) -> str:
        return self._enrich(slug, item)

    def _enrich(self, slug: str, item: dict) -> str:
        jid = item.get("_id")
        if not jid:
            return ""
        try:
            data = fetch_json(self._detail_url(slug, str(jid)), source=self.name,
                              timeout=15)
        except SourceError:
            return ""
        jo = ((data or {}).get("result") or {}).get("jobOpening") or {}
        desc = strip_html(jo.get("description"))
        ats = jo.get("atsLocation") or {}
        if ats.get("country"):
            item["_country"] = ats["country"]
        if jo.get("datePosted"):
            item["_posted"] = jo["datePosted"]
        comp = jo.get("compensation")
        if comp:
            item["_salary"] = extract_salary(str(comp), default_currency="USD")
        return desc
