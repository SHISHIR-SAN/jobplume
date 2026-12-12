"""Canonical job model used by the new pipeline."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from jobpipeline.pay import Salary


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def norm_company(name: str | None) -> str:
    """Canonical company key for dedupe (suffix-stripping, alnum only)."""
    n = (name or "").lower().strip()
    n = re.sub(r"\b(inc|llc|ltd|limited|pvt|private|corp|corporation|co|gmbh|"
               r"technologies|technology|solutions|services|group|labs)\b", " ", n)
    n = re.sub(r"[^a-z0-9]+", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def norm_title(title: str | None) -> str:
    t = (title or "").lower()
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"\[[^\]]*\]", " ", t)
    t = re.sub(r"[^a-z0-9+#./ -]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def dedup_key(title: str, company: str, location: str | None = None,
              salary_bucket: str | None = None) -> str:
    base = "|".join([
        norm_title(title), norm_company(company),
        (location or "").lower().strip(), salary_bucket or "",
    ])
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


@dataclass
class Job:
    title: str
    company: str
    url: str
    source: str
    description: str = ""
    location: str | None = None
    country_code: str | None = None
    is_remote: bool = False
    remote_scope: str | None = None      # worldwide | country | region | unknown
    salary: Salary | None = None
    posted_at: datetime | None = None
    source_job_id: str | None = None
    apply_url: str | None = None
    ats_type: str | None = None
    ats_slug: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    # set by the pipeline
    id: int | None = None
    company_norm: str = ""
    dedup_key: str = ""
    seniority: str | None = None
    function: str | None = None
    domain: str | None = None
    job_quality: int = 100
    discoverer: str = ""

    def __post_init__(self) -> None:
        self.company_norm = self.company_norm or norm_company(self.company)
        self.dedup_key = self.dedup_key or dedup_key(self.title, self.company, self.location)
        if not self.apply_url:
            self.apply_url = self.url

    def age_hours(self, now: datetime | None = None) -> float | None:
        if not self.posted_at:
            return None
        n = now or now_utc()
        p = self.posted_at
        if p.tzinfo is None:
            p = p.replace(tzinfo=timezone.utc)
        return max(0.0, (n - p).total_seconds() / 3600.0)

    def blob(self) -> str:
        return f"{self.title}\n{self.company}\n{self.location or ''}\n{self.description}"


@dataclass
class UserJob:
    job: Job
    score: float = 0.0
    tier: str | None = None
    state: str = "QUEUED"
    reject_stage: str | None = None
    reject_reason: str | None = None
    pay_verdict: str = "unknown"
    reason: str = ""
    matched_skills: str = ""
    missing_skills: str = ""
    resume_variant: str = "base"
