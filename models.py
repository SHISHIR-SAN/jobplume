"""SQLAlchemy ORM models for the Job Search Pipeline.

Designed to run on SQLite (WAL) now and migrate to Postgres later by changing only
the engine connection string (no model changes). Avoid SQLite-only SQL constructs.
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Any

from sqlalchemy import (
    DateTime,
    Integer,
    String,
    Text,
    Boolean,
    Float,
    UniqueConstraint,
    ForeignKey,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def _now() -> dt.datetime:
    # Naive UTC — SQLite drops tzinfo on read-back; keep writes consistent
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[str] = mapped_column(String, unique=True, index=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="ACTIVE")  # ACTIVE | PAUSED
    settings_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    profile: Mapped["Profile | None"] = relationship(
        back_populates="user", uselist=False, cascade="all, delete-orphan"
    )

    def settings(self) -> dict[str, Any]:
        try:
            return json.loads(self.settings_json or "{}")
        except json.JSONDecodeError:
            return {}

    def set_settings(self, data: dict[str, Any]) -> None:
        self.settings_json = json.dumps(data, ensure_ascii=False)


class Profile(Base):
    """The single source of truth for a user's resume + job preferences."""
    __tablename__ = "profiles"

    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), primary_key=True)
    resume_json: Mapped[str] = mapped_column(Text, default="{}")
    skills: Mapped[str] = mapped_column(Text, default="[]")       # JSON array
    experience_years: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_roles: Mapped[str] = mapped_column(Text, default="[]")
    keywords: Mapped[str] = mapped_column(Text, default="[]")
    exclude_keywords: Mapped[str] = mapped_column(Text, default="[]")
    countries: Mapped[str] = mapped_column(Text, default="[]")    # ISO codes
    remote_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    seniority: Mapped[str | None] = mapped_column(String, nullable=True)
    min_salary: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extracted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    timezone: Mapped[str] = mapped_column(String, default="UTC")  # IANA tz, e.g. Asia/Kolkata
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)  # extracted resume text (recovery source)

    user: Mapped["User"] = relationship(back_populates="profile")

    @staticmethod
    def _as_list(value: str) -> list[str]:
        try:
            out = json.loads(value or "[]")
            return [str(x).strip() for x in out if str(x).strip()]
        except json.JSONDecodeError:
            return []

    @staticmethod
    def _as_dict(value: str) -> dict[str, Any]:
        try:
            return json.loads(value or "{}")
        except json.JSONDecodeError:
            return {}

    @property
    def resume(self) -> dict[str, Any]:
        return self._as_dict(self.resume_json)

    @property
    def kw_list(self) -> list[str]:
        return self._as_list(self.keywords)

    @property
    def exclude_list(self) -> list[str]:
        return self._as_list(self.exclude_keywords)

    @property
    def country_list(self) -> list[str]:
        return self._as_list(self.countries)

    @property
    def role_list(self) -> list[str]:
        return self._as_list(self.target_roles)

    @property
    def skill_list(self) -> list[str]:
        return self._as_list(self.skills)

    @property
    def is_ready(self) -> bool:
        return bool(self.confirmed_at) and bool(self.kw_list or self.role_list)


class AtsCompany(Base):
    """Discovered ATS boards. The company list is an *output* of search, not input."""
    __tablename__ = "ats_companies"
    __table_args__ = (UniqueConstraint("source", "slug", name="uq_ats_source_slug"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String, index=True)  # greenhouse|lever|ashby|smartrecruiters
    slug: Mapped[str] = mapped_column(String)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    discovered_via: Mapped[str | None] = mapped_column(String, nullable=True)
    first_seen_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    last_checked_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Job(Base):
    """Canonical, deduped job posting."""
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String, unique=True, index=True)
    title: Mapped[str] = mapped_column(Text)
    company: Mapped[str] = mapped_column(Text)
    company_norm: Mapped[str] = mapped_column(Text, index=True)
    location: Mapped[str | None] = mapped_column(Text, nullable=True)
    country_code: Mapped[str | None] = mapped_column(String, nullable=True)
    is_remote: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String, index=True)
    source_job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    salary_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salary_currency: Mapped[str | None] = mapped_column(String, nullable=True)
    posted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    discovered_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String, default="DISCOVERED")  # DISCOVERED|EXPIRED|CLOSED


class UserJob(Base):
    """Per-user job state + match score + actions (the funnel)."""
    __tablename__ = "user_jobs"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_uj_user_job"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    match_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(String, default="QUEUED", index=True)
    # QUEUED|DELIVERED|SAVED|APPLIED|SKIPPED|BAD|INTERVIEW|OFFER|REJECTED|EXPIRED
    alert_msg_id: Mapped[str | None] = mapped_column(String, nullable=True)
    resume_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivered_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    acted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    queued_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)


class ResumeVersion(Base):
    """Archived tailored resumes (provenance)."""
    __tablename__ = "resume_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    variant_name: Mapped[str | None] = mapped_column(String, nullable=True)
    is_base: Mapped[bool] = mapped_column(Boolean, default=False)
    file_path: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class Event(Base):
    """Audit / analytics log."""
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    type: Mapped[str] = mapped_column(String, index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, server_default=func.now())


class SourceHealth(Base):
    __tablename__ = "source_health"

    source: Mapped[str] = mapped_column(String, primary_key=True)
    last_run_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String, nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rate_limited_until: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
