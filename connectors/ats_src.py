"""Company ATS board connectors.

THE FIX for "hardcoded company lists": the company list is an *output* of search.
Boards come from three growing pools merged in the ats_companies table:
  1. url_harvest  -- slugs regex-extracted from job URLs seen anywhere
  2. curated_seed -- small hand-picked starter list (harvest.CURATED_SEEDS)
  3. seed_pool    -- vendored datasets (~60k boards, seeds/ats_slugs/, weekly ingest)
Connectors poll an LRU-rotated slice per cycle (harvest.rotate_slugs) so the whole pool
cycles over days without hammering any vendor.
"""
from __future__ import annotations

import requests

from connectors.base import NormalizedJob, SourceConnector
from db import SessionLocal
from harvest import CURATED_SEEDS
from harvest import SLUG_BUDGETS
from harvest import mark_checked as _mark_checked
from harvest import rotate_slugs as _rotate_slugs
from models import AtsCompany

HEADERS = {"User-Agent": "job-search-pipeline/1.0 (contact: maintainer@example.com)"}


def _cc(location: str) -> str | None:
    """Best-effort country code from a location string via pycountry on its segments."""
    if not location:
        return None
    import pycountry
    for seg in reversed([s.strip() for s in str(location).split(",") if s.strip()]):
        try:
            return pycountry.countries.lookup(seg).alpha_2
        except LookupError:
            continue
    return None


def rotated_slugs(source: str) -> list[str]:
    """LRU slice of active boards for `source`; falls back to curated seeds when empty."""
    with SessionLocal() as s:
        n = s.query(AtsCompany).filter_by(source=source, active=True).count()
        if not n:
            return list(CURATED_SEEDS.get(source, []))
        return _rotate_slugs(s, source, SLUG_BUDGETS.get(source, 30))


class GreenhouseConnector(SourceConnector):
    name = "greenhouse"
    risk = "api"
    category = "ats"

    def enabled_for(self, profile) -> bool:
        return True

    def fetch(self, profile) -> list[NormalizedJob]:
        slugs = rotated_slugs(self.name)
        out = []
        for slug in slugs:
            try:
                r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
                                 headers=HEADERS, timeout=15)
                if r.status_code != 200:
                    continue
                data = r.json()
            except Exception as e:
                continue
            board_name = data.get("meta", {}).get("name", slug)
            for j in data.get("jobs", []):
                title = j.get("title", "N/A")
                if not self._matches(profile, title, board_name):
                    continue
                loc = (j.get("location", {}) or {}).get("name", "") if isinstance(j.get("location"), dict) else ""
                out.append(NormalizedJob(
                    title=title,
                    company=board_name,
                    url=j.get("absolute_url", f"https://boards.greenhouse.io/{slug}/jobs/{j.get('id')}"),
                    source="greenhouse",
                    description=(j.get("content") or ""),
                    location=loc,
                    country_code=_cc(loc),
                    is_remote=("remote" in loc.lower()),
                    source_job_id=str(j.get("id", "")),
                    extra={"company_slug": slug},
                ))
        _mark_checked(self.name, slugs)
        return out

    @staticmethod
    def _matches(profile, title: str, company: str) -> bool:
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        if not kws:
            return True
        text = f"{title} {company}".lower()
        return any(k in text for k in kws)


class LeverConnector(GreenhouseConnector):
    name = "lever"
    risk = "api"

    def fetch(self, profile) -> list[NormalizedJob]:
        slugs = rotated_slugs(self.name)
        out = []
        for slug in slugs:
            try:
                r = requests.get(f"https://api.lever.co/v0/postings/{slug}?mode=json",
                                 headers=HEADERS, timeout=15)
                if r.status_code != 200:
                    continue
                jobs = r.json()
            except Exception as e:
                continue
            for j in jobs:
                title = j.get("text", "N/A")
                if not self._matches(profile, title, slug):
                    continue
                loc = j.get("categories", {}).get("location", "")
                out.append(NormalizedJob(
                    title=title,
                    company=j.get("company", slug),
                    url=j.get("hostedUrl", f"https://jobs.lever.co/{slug}/{j.get('id')}"),
                    source="lever",
                    description=(j.get("descriptionPlain") or ""),
                    location=loc,
                    country_code=_cc(loc),
                    is_remote=("remote" in loc.lower()),
                    source_job_id=str(j.get("id", "")),
                    extra={"company_slug": slug},
                ))
        _mark_checked(self.name, slugs)
        return out


class AshbyConnector(GreenhouseConnector):
    name = "ashby"
    risk = "api"

    def fetch(self, profile) -> list[NormalizedJob]:
        slugs = rotated_slugs(self.name)
        out = []
        for slug in slugs:
            try:
                r = requests.post(f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                                  headers=HEADERS, json={}, timeout=15)
                if r.status_code != 200:
                    continue
                data = r.json()
            except Exception as e:
                continue
            for j in data.get("jobs", []):
                title = j.get("title", "N/A")
                if not self._matches(profile, title, slug):
                    continue
                loc = ", ".join(j.get("location", {}).get("locationFields", []) or [])
                out.append(NormalizedJob(
                    title=title,
                    company=j.get("organization", {}).get("name", slug),
                    url=j.get("jobUrl", ""),
                    source="ashby",
                    description=(j.get("descriptionPlaintext") or ""),
                    location=loc,
                    country_code=_cc(loc),
                    is_remote=("remote" in loc.lower()),
                    source_job_id=str(j.get("id", "")),
                    extra={"company_slug": slug},
                ))
        _mark_checked(self.name, slugs)
        return out


class SmartRecruitersConnector(GreenhouseConnector):
    name = "smartrecruiters"
    risk = "api"

    def fetch(self, profile) -> list[NormalizedJob]:
        slugs = rotated_slugs(self.name)
        out = []
        for slug in slugs:
            try:
                r = requests.get(
                    f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                    headers=HEADERS, params={"limit": 50}, timeout=15)
                if r.status_code != 200:
                    continue
                data = r.json()
            except Exception as e:
                continue
            for j in data.get("content", []):
                title = j.get("name", "N/A")
                if not self._matches(profile, title, slug):
                    continue
                loc = (j.get("location", {}) or {}).get("city", "")
                out.append(NormalizedJob(
                    title=title,
                    company=j.get("company", {}).get("name", slug),
                    url=j.get("referralUrl", ""),
                    source="smartrecruiters",
                    location=loc,
                    country_code=_cc(loc),
                    is_remote=False,
                    source_job_id=str(j.get("id", "")),
                    extra={"company_slug": slug},
                ))
        _mark_checked(self.name, slugs)
        return out


class RecruiteeConnector(GreenhouseConnector):
    name = "recruitee"
    risk = "api"

    def fetch(self, profile) -> list[NormalizedJob]:
        slugs = rotated_slugs(self.name)
        out = []
        for slug in slugs:
            try:
                r = requests.get(f"https://{slug}.recruitee.com/api/offers/",
                                 headers=HEADERS, timeout=15)
                if r.status_code != 200:
                    continue
                data = r.json().get("offers", [])
            except Exception as e:
                continue
            for j in self._parse(data, slug):
                if self._matches(profile, j.title, j.company):
                    out.append(j)
        _mark_checked(self.name, slugs)
        return out

    @staticmethod
    def _parse(offers: list, slug: str) -> list[NormalizedJob]:
        out = []
        for j in offers or []:
            title = j.get("title")
            if not title:
                continue
            loc = (j.get("location") or "").strip()
            out.append(NormalizedJob(
                title=title,
                company=(j.get("company_name") or slug),
                url=(j.get("careers_url") or j.get("url") or
                     f"https://{slug}.recruitee.com/o/{j.get('id', '')}"),
                source="recruitee",
                description=(j.get("description_plain") or j.get("description") or ""),
                location=loc,
                country_code=(j.get("country_code") or _cc(loc)),
                is_remote=bool(j.get("remote")),
                salary_min=j.get("salary_from"),
                salary_max=j.get("salary_to"),
                salary_currency=j.get("salary_currency_code"),
                source_job_id=str(j.get("id", "")),
                extra={"company_slug": slug},
            ))
        return out


class BambooHRConnector(GreenhouseConnector):
    name = "bamboohr"
    risk = "api"

    def fetch(self, profile) -> list[NormalizedJob]:
        slugs = rotated_slugs(self.name)
        out = []
        for slug in slugs:
            try:
                r = requests.get(f"https://{slug}.bamboohr.com/careers/list",
                                 headers=HEADERS, timeout=15)
                if r.status_code != 200:
                    continue
                data = r.json()
            except Exception as e:
                continue
            for j in self._parse((data.get("result") or []), slug):
                if self._matches(profile, j.title, j.company):
                    out.append(j)
        _mark_checked(self.name, slugs)
        return out

    @staticmethod
    def _parse(items: list, slug: str) -> list[NormalizedJob]:
        out = []
        for j in items or []:
            title = j.get("jobOpeningName")
            jid = j.get("id")
            if not title or jid is None:
                continue
            loc = (j.get("location") or {}).get("city", "") if isinstance(j.get("location"), dict) \
                else (j.get("location") or "")
            out.append(NormalizedJob(
                title=title,
                company=slug.replace("-", " ").title(),
                url=f"https://{slug}.bamboohr.com/careers/{jid}",
                source="bamboohr",
                location=loc,
                country_code=_cc(loc),
                is_remote=bool(j.get("isRemote")),
                source_job_id=str(jid),
                extra={"company_slug": slug,
                       "department": j.get("departmentLabel"),
                       "employment_type": j.get("employmentType")},
            ))
        return out


class WorkableConnector(GreenhouseConnector):
    name = "workable"
    risk = "api"

    def fetch(self, profile) -> list[NormalizedJob]:
        slugs = rotated_slugs(self.name)
        out = []
        for slug in slugs:
            try:
                r = requests.post(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs",
                                  headers=HEADERS, json={"query": ""}, timeout=15)
                if r.status_code != 200:
                    continue
                data = r.json()
            except Exception as e:
                continue
            for j in self._parse(data.get("results", []), slug):
                if self._matches(profile, j.title, j.company):
                    out.append(j)
        _mark_checked(self.name, slugs)
        return out

    @staticmethod
    def _parse(results: list, slug: str) -> list[NormalizedJob]:
        out = []
        for j in results or []:
            title = j.get("title")
            shortcode = j.get("shortcode")
            if not title or not shortcode:
                continue
            loc_parts = [str(x) for x in (
                (j.get("location") or {}) if isinstance(j.get("location"), dict) else {}
            ).values() if x]
            loc = ", ".join(loc_parts[:3])
            out.append(NormalizedJob(
                title=title,
                company=(j.get("company_name") or slug.replace("-", " ").title()),
                url=f"https://apply.workable.com/{slug}/j/{shortcode}/",
                source="workable",
                description=(j.get("description") or j.get("description_plain") or ""),
                location=loc,
                country_code=((j.get("location") or {}).get("country") if isinstance(j.get("location"), dict) else None),
                is_remote=bool(j.get("remote")),
                posted_at=j.get("published_on") or j.get("created_at"),
                source_job_id=shortcode,
                extra={"company_slug": slug},
            ))
        return out
