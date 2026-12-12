"""Test bootstrap.

Env vars must be set BEFORE importing any app module: db.py binds its engine
and data dir at import time. We point everything at a temp directory so tests
never touch the local ./data or the VM live database.
"""
from __future__ import annotations

import json
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="jsp-pytest-")
os.environ["JSP_DATA_DIR"] = _tmp
os.environ["JSP_DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"

import pytest  # noqa: E402

from db import SessionLocal, engine, init_db  # noqa: E402
from models import Base  # noqa: E402


@pytest.fixture()
def session():
    """Fresh, empty database per test."""
    init_db()
    with engine.begin() as conn:
        Base.metadata.drop_all(conn)
        Base.metadata.create_all(conn)
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def queued_profile(session):
    """An Indonesia-first user with three QUEUED, geo-ok jobs from distinct sources."""
    from models import Job, Profile, ResumeVersion, User, UserJob

    u = User(telegram_id="12345", name="Tester")
    session.add(u)
    session.flush()
    p = Profile(
        user_id=u.id,
        countries=json.dumps(["ID", "IN"]),
        remote_ok=True,
        resume_json=json.dumps(
            {"name": "Tester", "skills": ["python"], "summary": "Backend engineer"}
        ),
    )
    session.add(p)
    session.add(
        ResumeVersion(user_id=u.id, is_base=True, file_path="/tmp/base.pdf", content_hash="base")
    )
    for src in ("remotive", "remoteok", "greenhouse"):
        job = Job(
            title=f"{src} engineer",
            company=src.title(),
            company_norm=src,
            dedup_key=f"{src}-1",
            location="Jakarta, Indonesia",
            country_code="ID",
            is_remote=True,
            description="Remote",
            url=f"https://example.com/{src}/1",
            source=src,
        )
        session.add(job)
        session.flush()
        session.add(
            UserJob(
                user_id=u.id,
                job_id=job.id,
                match_score=30.0,
                score_reason="test",
                state="QUEUED",
            )
        )
    session.commit()
    return u, p