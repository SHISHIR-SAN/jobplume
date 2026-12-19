"""End-to-end smoke test with a fake source — no network."""
from datetime import datetime, timedelta, timezone

import pytest

from jobpipeline import criteria as criteria_mod
from jobpipeline import run as runner
from jobpipeline.models import Job
from jobpipeline.pay import Salary
from jobpipeline.sources.base import Source
from jobpipeline.storage import Storage


class FakeSource(Source):
    name = "fake"
    category = "ats"

    def fetch(self, criteria, budget=None):
        now = datetime.now(timezone.utc)
        desc = ("AI trainer for RLHF and data annotation. Collaborate with stakeholders, "
                "document processes, evaluate model quality. 5+ years experience. "
                "Fully remote worldwide. " * 5)
        return [
            Job(title="AI Trainer", company="Scale AI",
                url="https://boards.greenhouse.io/scaleai/jobs/1", source="fake",
                location="Worldwide", is_remote=True, description=desc,
                posted_at=now - timedelta(hours=3),
                salary=Salary(3500, 5000, "USD", "month", "gross")),
            Job(title="Junior Data Annotator", company="Acme",
                url="https://boards.greenhouse.io/acme/jobs/2", source="fake",
                location="Worldwide", is_remote=True, description=desc,
                posted_at=now - timedelta(hours=3),
                salary=Salary(3000, 4000, "USD", "month", "gross")),
            Job(title="Senior Data Engineer", company="Acme",
                url="https://boards.greenhouse.io/acme/jobs/3", source="fake",
                location="Worldwide", is_remote=True, description=desc,
                posted_at=now - timedelta(hours=3),
                salary=Salary(9000, 12000, "USD", "month", "gross")),
        ]


@pytest.fixture
def crit():
    return criteria_mod.load()


def test_scan_dry_run_counts(crit, monkeypatch):
    monkeypatch.setattr(runner, "build_sources", lambda c, only=None: [FakeSource()])
    s = Storage(":memory:")
    result = runner.scan(crit, s, dry_run=True)
    row = result["counters"]["fake"]
    assert row["fetched"] == 3
    # AI Trainer (primary) + Senior Data Engineer (aspirational) both pass
    assert row["new"] == 2
    assert row["seniority"] >= 1      # junior rejected
    assert row["function"] >= 0       # data engineer now aspirational, passes gate
    assert result["tiers"].get("A", 0) + result["tiers"].get("B", 0) >= 1


def test_rerun_does_not_duplicate(crit, monkeypatch):
    monkeypatch.setattr(runner, "build_sources", lambda c, only=None: [FakeSource()])
    s = Storage(":memory:")
    runner.scan(crit, s, dry_run=False)
    first = s.counts()
    runner.scan(crit, s, dry_run=False)
    second = s.counts()
    assert second["jobs"] == first["jobs"], (first, second)


def test_csv_emitted(crit, monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "build_sources", lambda c, only=None: [FakeSource()])
    monkeypatch.setattr(runner.csvout, "run_path",
                        lambda outdir="artifacts", suffix="jobs": tmp_path / "jobs.csv")
    s = Storage(":memory:")
    result = runner.scan(crit, s, dry_run=False)
    assert result["csv"]
    content = open(result["csv"], encoding="utf-8").read()
    assert "tier,score,title" in content
    assert "AI Trainer" in content


def _queued(*triples):
    return [{"id": i, "tier": t, "function": f} for i, t, f in triples]


def test_digest_fallback_prefers_primary_and_caps_aspirational(crit):
    rows, plan = runner._digest_plan(crit, _queued(
        (1, "A", "ai_training_annotation"),
        (2, "B", "frontend_engineering"),
        (3, "B", "qa_quality"),
        (4, "B", "backend_engineering"),
    ))
    # Primary B (qa_quality) leads the fallback; aspirational roles only fill
    # leftover slots and are capped so they cannot dominate the digest.
    assert [r["id"] for r in rows] == [1, 3, 2, 4]
    assert plan["fallback_primary"] == 1
    assert plan["fallback_aspirational"] == 2
    assert "thin Tier A" in plan["reason"]


def test_digest_aspirational_cap_is_configurable(crit):
    crit.document["delivery"]["digest_fallback_aspirational_max"] = 1
    rows, plan = runner._digest_plan(crit, _queued(
        (1, "A", "ai_training_annotation"),
        (2, "B", "frontend_engineering"),
        (3, "B", "backend_engineering"),
    ))
    assert [r["id"] for r in rows] == [1, 2]
    assert plan["fallback_aspirational"] == 1


def test_digest_fallback_can_be_disabled(crit):
    crit.document["delivery"]["digest_fallback_to_b"] = False
    rows, plan = runner._digest_plan(crit, _queued(
        (1, "A", "ai_training_annotation"),
        (2, "B", "qa_quality"),
    ))
    assert [r["id"] for r in rows] == [1]
    assert plan["fallback"] == 0


def test_send_gate_reports_reason(crit, monkeypatch):
    monkeypatch.setattr(runner, "_is_digest_time", lambda c: False)
    storage = Storage(":memory:")
    send, reason = runner._send_gate(crit, storage, force=False)
    assert send is True
    assert reason == "first delivery"

    now = runner.now_utc().isoformat()
    storage.conn.execute(
        "INSERT INTO user_jobs(user_id, job_id, state, delivered_at, created_at) "
        "VALUES (1, 1, 'DELIVERED', ?, ?)", (now, now))
    storage.conn.commit()
    send, reason = runner._send_gate(crit, storage, force=False)
    assert send is False
    assert "throttled" in reason

    send, reason = runner._send_gate(crit, storage, force=True)
    assert send is True
    assert "forced" in reason
    storage.close()
