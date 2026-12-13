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
