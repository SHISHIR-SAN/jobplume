"""We Work Remotely RSS connector.

WWR publishes per-category RSS feeds with a `region` element, which is exactly
the signal the geo gate needs ("Anywhere in the World" vs "USA Only"). No key,
no scraping, no JS. Categories are chosen from the user's functions so the
budget tracks the criteria instead of pulling every feed.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import requests

from jobpipeline.models import Job
from jobpipeline.pay import extract_salary
from jobpipeline.sources.ats import country_code
from jobpipeline.sources.base import UA, parse_dt, strip_html

BASE = "https://weworkremotely.com/categories/{category}.rss"

# Function -> WWR category slug. Several functions share a feed; the set is
# de-duplicated below so a run fetches each feed at most once.
CATEGORY_BY_FUNCTION = {
    "customer_success": ["remote-customer-support-jobs"],
    "bpo_kpo": ["remote-customer-support-jobs"],
    "technical_support_engineering": ["remote-customer-support-jobs"],
    "inside_sales_bd": ["remote-sales-and-marketing-jobs"],
    "team_lead_management": ["remote-management-and-finance-jobs"],
    "operations_management": ["remote-management-and-finance-jobs"],
    "operations": ["remote-management-and-finance-jobs"],
    "process_excellence": ["remote-management-and-finance-jobs"],
    "ai_program_management": ["remote-management-and-finance-jobs"],
    "kyc_transactions": ["remote-management-and-finance-jobs"],
    "fraud_compliance": ["remote-management-and-finance-jobs"],
    "data_analysis": ["remote-programming-jobs"],
    "data_engineering": ["remote-programming-jobs"],
    "devops_platform_engineering": ["remote-devops-sysadmin-jobs"],
    "cloud_engineering": ["remote-devops-sysadmin-jobs"],
    "site_reliability_engineering": ["remote-devops-sysadmin-jobs"],
    "infrastructure_engineering": ["remote-devops-sysadmin-jobs"],
    "frontend_engineering": ["remote-programming-jobs"],
    "backend_engineering": ["remote-programming-jobs"],
    "full_stack_engineering": ["remote-programming-jobs"],
    "ai_training_annotation": ["remote-programming-jobs"],
    "qa_quality": ["remote-programming-jobs"],
    "trust_and_safety": ["remote-customer-support-jobs"],
    "gis_geospatial": ["remote-programming-jobs"],
}

MAX_FEEDS = 6


def _categories(criteria) -> list[str]:
    picked: list[str] = []
    for fn in criteria.functions:
        for cat in CATEGORY_BY_FUNCTION.get(fn, []):
            if cat not in picked:
                picked.append(cat)
    return picked[:MAX_FEEDS] or ["remote-customer-support-jobs"]


def _location(region: str) -> tuple[str, str | None]:
    r = (region or "").strip()
    low = r.lower()
    if any(x in low for x in ("anywhere", "worldwide", "global")):
        return "Worldwide", None
    if any(x in low for x in ("usa", "united states", "u.s.", "us only")):
        return r or "United States", "US"
    return r or "Remote", country_code(r)


def _split_title(raw: str) -> tuple[str, str]:
    """WWR titles are `Company: Role`."""
    text = (raw or "").strip()
    if ": " in text:
        company, title = text.split(": ", 1)
        if company and title:
            return company.strip(), title.strip()
    return "We Work Remotely", text


class WeWorkRemotelySource:
    name = "weworkremotely"
    category = "boards"
    risk = "rss"

    def __init__(self) -> None:
        self.last_stats = {"fetched": 0, "returned": 0, "skipped": 0}
        self.errors: list[str] = []

    def enabled_for(self, criteria) -> bool:
        return bool(criteria.sources.get("openapis", True))

    def _reset(self) -> None:
        self.last_stats = {"fetched": 0, "returned": 0, "skipped": 0}
        self.errors = []

    def _err(self, msg: str) -> None:
        self.errors.append(msg[:300])

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        out: list[Job] = []
        seen: set[str] = set()
        for cat in _categories(criteria):
            url = BASE.format(category=cat)
            try:
                r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
            except Exception as e:  # noqa: BLE001
                self._err(f"{cat}: {e}")
                continue
            if r.status_code != 200:
                self._err(f"{cat}: HTTP {r.status_code}")
                continue
            try:
                root = ET.fromstring(r.content)
            except ET.ParseError as e:
                self._err(f"{cat}: bad XML: {e}")
                continue
            channel = root.find("channel")
            if channel is None:
                continue
            for item in channel.findall("item"):
                self.last_stats["fetched"] += 1
                company, title = _split_title(item.findtext("title") or "")
                link = item.findtext("link") or ""
                if not title or not link:
                    continue
                region = item.findtext("region") or ""
                location, cc = _location(region)
                desc = strip_html(item.findtext("description"))
                job = Job(
                    title=title,
                    company=company,
                    url=link,
                    source=self.name,
                    source_job_id=item.findtext("guid") or link,
                    description=desc,
                    location=location,
                    country_code=cc,
                    is_remote=True,
                    salary=extract_salary(desc, default_currency="USD"),
                    posted_at=parse_dt(item.findtext("pubDate")),
                )
                if job.dedup_key in seen:
                    continue
                seen.add(job.dedup_key)
                out.append(job)
        self.last_stats["returned"] = len(out)
        return out
