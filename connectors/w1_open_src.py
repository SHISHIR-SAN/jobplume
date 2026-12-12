"""W1 Open Remote/Tech/Niche board connectors — zero auth.

Remote.co:       remote.co/api/v1/jobs (JSON API)
SkipTheDrive:    skipthedrive.com (RSS feed)
WorkingNomads:   workingnomads.com/api (JSON API)
Wellfound:       wellfound.com (public job pages, keyword filtered)
Dice:            dice.com (public search API)
Jobgether:       jobgether.com (RSS feed)
Soto:            sotojobs.com (JSON API)
Findwork:        findwork.dev (free token via signup)
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from connectors.base import NormalizedJob, SourceConnector, keyword_soft_rank

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"}

BROWSER_HEADERS = {
    **HEADERS,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://jobgether.com/",
    "Upgrade-Insecure-Requests": "1",
}





def _dt(value):
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=None)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


def _rfc822(value: str | None):
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value.strip())
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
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


class _W1OpenConnector(SourceConnector):
    risk = "api"
    MAX_MATCHED = 50

    def fetch(self, profile) -> list[NormalizedJob]:
        try:
            raw_items = self._fetch_raw(profile)
        except Exception as e:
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


class RemoteCoConnector(_W1OpenConnector):
    """Remote.co — remote job aggregator with public JSON API."""
    name = "remoteco"
    endpoint = "https://remote.co/api/v1/jobs/"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(self.endpoint, params={"search": kw, "per_page": 50},
                                 headers=HEADERS, timeout=20)
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("jobs", []))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("position") or item.get("title")
        url = item.get("url") or item.get("apply_url")
        if not title or not url:
            return None
        company = item.get("company_name") or item.get("company") or "N/A"
        loc = item.get("location") or ""
        return NormalizedJob(
            title=title,
            company=company,
            url=url,
            source="remoteco",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=True,
            posted_at=_dt(item.get("publication_date") or item.get("created_at")),
            source_job_id=str(item.get("id", "")),
        )


class SkipTheDriveConnector(_W1OpenConnector):
    """Skip The Drive — remote job board with RSS feed."""
    name = "skipthedrive"
    endpoint = "https://www.skipthedrive.com/feed/"

    def _fetch_raw(self, profile) -> list[dict]:
        try:
            import xml.etree.ElementTree as ET
            r = requests.get(self.endpoint, headers=HEADERS, timeout=15)
            r.raise_for_status()
            root = ET.fromstring(r.content)
            items = []
            for it in root.findall(".//item"):
                d = {}
                for child in it:
                    tag = child.tag.rsplit("}", 1)[-1]
                    d[tag] = (child.text or "").strip()
                items.append(d)
            return items
        except Exception as e:
            print(f"⚠️ SkipTheDrive RSS error: {e}")
            return []

    @staticmethod
    def parse(raw: dict) -> NormalizedJob | None:
        title = raw.get("title")
        link = raw.get("link") or raw.get("guid")
        if not title or not link:
            return None
        desc = raw.get("description") or ""
        desc = re.sub(r"<[^>]+>", " ", desc)
        desc = " ".join(desc.split())[:4000]
        return NormalizedJob(
            title=title,
            company="N/A",
            url=link,
            source="skipthedrive",
            description=desc,
            location=None,
            country_code=None,
            is_remote=True,
            posted_at=_rfc822(raw.get("pubDate")),
        )


class WorkingNomadsConnector(_W1OpenConnector):
    """Working Nomads — curated remote job listings with JSON API."""
    name = "workingnomads"
    endpoint = "https://www.workingnomads.com/api/exposed_jobs.json"

    def _fetch_raw(self, profile) -> list[dict]:
        try:
            r = requests.get(self.endpoint, headers=HEADERS, timeout=20)
            r.raise_for_status()
            data = r.json()
            return data if isinstance(data, list) else data.get("jobs", [])
        except Exception:
            return []

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title") or item.get("name")
        url = item.get("url") or item.get("link") or item.get("apply_url")
        if not title:
            return None
        company = item.get("company") or item.get("company_name") or "N/A"
        desc = item.get("description") or ""
        desc = re.sub(r"<[^>]+>", " ", desc)
        desc = " ".join(desc.split())[:4000]
        return NormalizedJob(
            title=title,
            company=company,
            url=url or "",
            source="workingnomads",
            description=desc,
            location=None,
            country_code=None,
            is_remote=True,
            posted_at=_dt(item.get("created_at") or item.get("date_posted")),
            source_job_id=str(item.get("id", "")),
        )


class WellfoundConnector(_W1OpenConnector):
    """Wellfound (AngelList Talent) — startup jobs with public search."""
    name = "wellfound"
    endpoint = "https://wellfound.com/role-l/{}"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:2]:
            try:
                r = requests.get(
                    f"https://wellfound.com/gateway/jobs?q={kw}&per_page=30",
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
        url = item.get("url") or item.get("remote_url")
        if not title:
            return None
        company = item.get("company") or item.get("company_name") or "N/A"
        if isinstance(company, dict):
            company = company.get("name", "N/A")
        loc = item.get("location") or ""
        return NormalizedJob(
            title=title,
            company=company,
            url=url or "",
            source="wellfound",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=bool(item.get("remote_ok") or item.get("remote")),
            posted_at=_dt(item.get("created_at") or item.get("updated_at")),
            source_job_id=str(item.get("id", "")),
        )


class DiceConnector(_W1OpenConnector):
    """Dice — US tech job board with public search API."""
    name = "dice"
    endpoint = "https://job-search-api.dice.com/v1/search"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    self.endpoint,
                    params={"q": kw, "limit": 50, "country": "us", "language": "en"},
                    headers=HEADERS, timeout=20,
                )
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("jobs", data.get("results", [])))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("jobTitle") or item.get("title")
        url = item.get("detailUrl") or item.get("url")
        if not title:
            return None
        company = item.get("company") or item.get("companyName") or "N/A"
        if isinstance(company, dict):
            company = company.get("name", "N/A")
        loc = item.get("location") or ""
        if isinstance(loc, dict):
            loc = loc.get("name", "")
        sal = item.get("salary") or {}
        lo = sal.get("min") if isinstance(sal, dict) else None
        hi = sal.get("max") if isinstance(sal, dict) else None
        return NormalizedJob(
            title=title,
            company=company,
            url=url or "",
            source="dice",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc) or "US",
            is_remote=bool(item.get("remote")),
            salary_min=lo if isinstance(lo, int) else None,
            salary_max=hi if isinstance(hi, int) else None,
            salary_currency=sal.get("currency") if isinstance(sal, dict) else "USD",
            posted_at=_dt(item.get("datePosted") or item.get("created_at")),
            source_job_id=str(item.get("id", "")),
        )


class JobgetherConnector(_W1OpenConnector):
    """Jobgether — remote job aggregator with RSS feed."""
    name = "jobgether"
    endpoint = "https://jobgether.com/feed/"

    def _fetch_raw(self, profile) -> list[dict]:
        try:
            import xml.etree.ElementTree as ET
            r = requests.get(self.endpoint, headers=BROWSER_HEADERS, timeout=15)
            r.raise_for_status()
            root = ET.fromstring(r.content)
            items = []
            for it in root.findall(".//item"):
                d = {}
                for child in it:
                    tag = child.tag.rsplit("}", 1)[-1]
                    d[tag] = (child.text or "").strip()
                items.append(d)
            return items
        except Exception:
            return []

    @staticmethod
    def parse(raw: dict) -> NormalizedJob | None:
        title = raw.get("title")
        link = raw.get("link") or raw.get("guid")
        if not title or not link:
            return None
        desc = raw.get("description") or ""
        desc = re.sub(r"<[^>]+>", " ", desc)
        desc = " ".join(desc.split())[:4000]
        return NormalizedJob(
            title=title,
            company="N/A",
            url=link,
            source="jobgether",
            description=desc,
            location=None,
            country_code=None,
            is_remote=True,
            posted_at=_rfc822(raw.get("pubDate")),
        )


class SotoConnector(_W1OpenConnector):
    """Soto — global remote job board with JSON API."""
    name = "soto"
    endpoint = "https://sotojobs.com/api/v1/jobs/"

    def _fetch_raw(self, profile) -> list[dict]:
        try:
            r = requests.get(self.endpoint, params={"limit": 50}, headers=HEADERS, timeout=20)
            if r.status_code == 200:
                data = r.json()
                return data if isinstance(data, list) else data.get("jobs", [])
        except Exception:
            pass
        return []

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title") or item.get("name")
        url = item.get("url") or item.get("apply_url")
        if not title:
            return None
        company = item.get("company") or item.get("company_name") or "N/A"
        if isinstance(company, dict):
            company = company.get("name", "N/A")
        loc = item.get("location") or ""
        return NormalizedJob(
            title=title,
            company=company,
            url=url or "",
            source="soto",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("created_at") or item.get("date_posted")),
            source_job_id=str(item.get("id", "")),
        )
