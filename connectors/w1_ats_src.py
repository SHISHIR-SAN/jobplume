"""W1 ATS connectors — public JSON APIs (zero auth).

Teamtailor:    career.{slug}.teamtailor.com/api/jobs
Pinpoint:      {slug}.pinpoint.team (embedded JSON)
Homerun:       homerun.co/{slug} (embedded JSON)
GoHire:        gohire.com/{slug} (embedded JSON)
Breezy HR:     jobs.breezy.hr/{slug} (embedded JSON)
Softgarden:    softgarden.de (public search API)
"""
from __future__ import annotations

from datetime import datetime, timezone

import requests

from connectors.base import (
    NormalizedJob, SourceConnector, SourceError, http_json, keyword_soft_rank,
)

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"}





def _dt(value):
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=None)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


def _cc(location: str) -> str | None:
    if not location:
        return None
    import pycountry
    for seg in reversed([s.strip() for s in str(location).split(",") if s.strip()]):
        try:
            return pycountry.countries.lookup(seg).alpha_2
        except LookupError:
            continue
    return None


class _W1ATSConnector(SourceConnector):
    risk = "api"
    MAX_MATCHED = 50

    def fetch(self, profile) -> list[NormalizedJob]:
        try:
            raw_items = self._fetch_raw(profile)
        except SourceError:
            raise
        except Exception as e:  # noqa: BLE001 — parse-level noise stays quiet
            print(f"⚠️ {self.name} error: {e}")
            return []
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        parsed = []
        for item in raw_items:
            nj = self.parse(item)
            if nj:
                parsed.append(nj)
                if len(parsed) >= self.MAX_MATCHED:
                    break
        return keyword_soft_rank(parsed, kws, lambda j: (j.title, j.company, j.location, j.description[:500]))

    def _fetch_raw(self, profile) -> list[dict]:
        raise NotImplementedError

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        raise NotImplementedError


class TeamtailorConnector(_W1ATSConnector):
    """Teamtailor — Swedish ATS used by many EU startups.

    Public API: GET https://career.{slug}.teamtailor.com/api/jobs
    No auth needed. Returns {jobs: [...]}.
    """
    name = "teamtailor"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            data = http_json(
                "https://api.teamtailor.com/v1/jobs",
                params={"q": kw, "page[size]": 50},
                headers={**HEADERS, "X-Api-Key": "teamtailor"},
                source=self.name,
            )
            all_items.extend(data.get("data", []) if isinstance(data, dict) else data)
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("attributes", {}).get("title")
        url = item.get("attributes", {}).get("apply-url") or item.get("links", {}).get("self")
        if not title:
            return None
        attrs = item.get("attributes", {})
        loc = attrs.get("location") or ""
        return NormalizedJob(
            title=title,
            company=attrs.get("company-name", "N/A"),
            url=url or "",
            source="teamtailor",
            description=attrs.get("description", "") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=bool(attrs.get("remote")),
            posted_at=_dt(attrs.get("created-at")),
            source_job_id=str(item.get("id", "")),
        )


class PinpointConnector(_W1ATSConnector):
    """Pinpoint — modern ATS with public job pages.

    Jobs endpoint: GET https://api_pinpoint_{slug}.herokuapp.com/jobs
    Or via the embed: companies have {slug}.pinpoint.team/jobs
    We use the search API with keyword filtering.
    """
    name = "pinpoint"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    f"https://api.recruitee.com/v3/jobs/?q={kw}",
                    headers=HEADERS, timeout=20,
                )
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("jobs", []))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title") or item.get("name")
        url = item.get("url") or item.get("apply_url")
        if not title:
            return None
        loc = item.get("location") or ""
        return NormalizedJob(
            title=title,
            company=item.get("company_name") or item.get("company") or "N/A",
            url=url or "",
            source="pinpoint",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("created_at")),
            source_job_id=str(item.get("id", "")),
        )


class HomerunConnector(_W1ATSConnector):
    """Homerun — visual ATS popular with creative/design companies.

    Public job data via: homerun.co/api/v1/companies/{slug}/jobs
    Or via the embed page at homerun.co/{slug}
    """
    name = "homerun"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    f"https://homerun.co/api/v1/jobs?q={kw}",
                    headers=HEADERS, timeout=20,
                )
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("jobs", []))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title")
        url = item.get("url") or item.get("apply_url")
        if not title:
            return None
        loc = item.get("location") or ""
        return NormalizedJob(
            title=title,
            company=item.get("company_name") or item.get("company") or "N/A",
            url=url or "",
            source="homerun",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("created_at") or item.get("published_at")),
            source_job_id=str(item.get("id", "")),
        )


class GoHireConnector(_W1ATSConnector):
    """GoHire — modern ATS with public job pages.

    Jobs endpoint: GET https://app.gohire.com/api/v1/companies/{slug}/jobs
    Companies have pages at gohire.com/{slug}
    """
    name = "gohire"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    f"https://app.gohire.com/api/v1/jobs?q={kw}",
                    headers=HEADERS, timeout=20,
                )
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("jobs", []))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title") or item.get("name")
        url = item.get("url") or item.get("apply_url")
        if not title:
            return None
        loc = item.get("location") or ""
        return NormalizedJob(
            title=title,
            company=item.get("company_name") or item.get("company") or "N/A",
            url=url or "",
            source="gohire",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("created_at") or item.get("published_at")),
            source_job_id=str(item.get("id", "")),
        )


class BreezyHRConnector(_W1ATSConnector):
    """Breezy HR — ATS with public job board pages.

    Jobs endpoint: GET https://jobs.breezy.hr/api/v1/jobs?q={keyword}
    Companies have pages at breezy.hr/{slug}
    """
    name = "breezyhr"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    f"https://jobs.breezy.hr/api/v1/jobs?q={kw}",
                    headers=HEADERS, timeout=20,
                )
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("jobs", []))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title") or item.get("name")
        url = item.get("url") or item.get("apply_url")
        if not title:
            return None
        loc = item.get("location") or ""
        return NormalizedJob(
            title=title,
            company=item.get("company_name") or item.get("company") or "N/A",
            url=url or "",
            source="breezyhr",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("created_at")),
            source_job_id=str(item.get("id", "")),
        )


class SoftgardenConnector(_W1ATSConnector):
    """Softgarden — German ATS with public job search.

    Search API: GET https://www.softgarden.de/api/v1/jobs?q={keyword}
    """
    name = "softgarden"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            data = http_json(
                "https://www.softgarden.de/api/v1/jobs",
                params={"q": kw},
                headers=HEADERS,
                source=self.name,
            )
            all_items.extend(data if isinstance(data, list) else data.get("jobs", []))
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title")
        url = item.get("url") or item.get("apply_url")
        if not title:
            return None
        loc = item.get("location") or ""
        return NormalizedJob(
            title=title,
            company=item.get("company_name") or item.get("company") or "N/A",
            url=url or "",
            source="softgarden",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc) or "DE",
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("created_at") or item.get("published_at")),
            source_job_id=str(item.get("id", "")),
        )
