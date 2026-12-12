"""RSS/XML job feeds — Wave 1.5 (zero auth, standard syndication formats).

WeWorkRemotely:  category .rss feeds   (remote-first, title = "Company: Role")
Python.org:      jobs feed rss         (official PSF job board)
BerlinStartup:   /feed/                (Berlin startup scene, title = "Role // Company")
Parsed with stdlib xml.etree — no new dependencies.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from connectors.base import NormalizedJob, SourceConnector, keyword_soft_rank

HEADERS = {"User-Agent": "job-search-pipeline/1.0 (+https://github.com/SHISHIR-SAN/job-search-pipeline)"}





def _rfc822(value: str | None):
    """RFC-822 pubDate -> naive UTC datetime; None on failure."""
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value.strip())
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    except Exception:
        return None


def _strip_html(html: str) -> str:
    import re
    text = re.sub(r"<[^>]+>", " ", html or "")
    return " ".join(text.split())


def parse_rss(xml_bytes: bytes) -> list[dict]:
    """Extract item dicts from an RSS 2.0 document."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return []
    items = []
    for it in root.findall(".//item"):
        d = {}
        for child in it:
            tag = child.tag.rsplit("}", 1)[-1]
            d[tag] = (child.text or "").strip()
        items.append(d)
    return items


class _RSSConnector(SourceConnector):
    risk = "api"
    feeds: tuple[str, ...] = ()

    def enabled_for(self, profile) -> bool:
        return getattr(profile, "remote_ok", True) and bool(profile.kw_list or profile.role_list)

    def fetch(self, profile) -> list[NormalizedJob]:
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        out = []
        for url in self.feeds:
            try:
                r = requests.get(url, headers=HEADERS, timeout=15)
                r.raise_for_status()
            except Exception as e:
                print(f"⚠️ {self.name} error ({url[:48]}): {e}")
                continue
            for raw in parse_rss(r.content):
                nj = self.parse(raw)
                if nj:
                    out.append(nj)
        return keyword_soft_rank(
            out, kws, lambda j: (j.title, j.company, j.location,
                                 _strip_html(j.description)[:500]))


class WeWorkRemotelyConnector(_RSSConnector):
    name = "wwr"
    feeds = (
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
        "https://weworkremotely.com/categories/remote-product-jobs.rss",
    )

    @staticmethod
    def parse(raw: dict) -> NormalizedJob | None:
        title_full, link = raw.get("title", ""), raw.get("guid") or raw.get("link", "")
        if not title_full or not link:
            return None
        company, _, role = title_full.partition(": ")
        if not role:
            company, role = "", title_full
        region = raw.get("region", "")
        return NormalizedJob(
            title=role.strip(),
            company=company.strip() or "N/A",
            url=link,
            source="wwr",
            description=raw.get("description", ""),
            location=region or None,
            country_code=None,
            is_remote=True,
            posted_at=_rfc822(raw.get("pubDate")),
            extra={"category": raw.get("category")},
        )


class PythonOrgConnector(_RSSConnector):
    name = "pythonorg"
    feeds = ("https://www.python.org/jobs/feed/rss/",)

    @staticmethod
    def parse(raw: dict) -> NormalizedJob | None:
        title, link = raw.get("title", ""), raw.get("link", "")
        if not title or not link:
            return None
        return NormalizedJob(
            title=title,
            company="N/A",
            url=link,
            source="pythonorg",
            description=_strip_html(raw.get("description", ""))[:4000],
            location=raw.get("location") or None,
            country_code=None,
            is_remote=False,
            posted_at=_rfc822(raw.get("pubDate")),
        )


class BerlinStartupJobsConnector(_RSSConnector):
    name = "berlinstartupjobs"
    feeds = ("https://berlinstartupjobs.com/feed/",)

    @staticmethod
    def parse(raw: dict) -> NormalizedJob | None:
        title_full, link = raw.get("title", ""), raw.get("guid") or raw.get("link", "")
        if not title_full or not link:
            return None
        role, sep, company = title_full.partition(" // ")
        if not sep:
            role, company = title_full, ""
        return NormalizedJob(
            title=role.strip(),
            company=company.strip() or "N/A",
            url=link,
            source="berlinstartupjobs",
            description=_strip_html(raw.get("description", ""))[:4000],
            location="Berlin, Germany",
            country_code="DE",
            is_remote=False,
            posted_at=_rfc822(raw.get("pubDate")),
            extra={"category": raw.get("category")},
        )
