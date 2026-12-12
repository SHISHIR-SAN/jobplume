"""Dedupe tests: exact + fuzzy within a real time window, blocked by company."""
from datetime import datetime, timedelta, timezone

from jobpipeline.dedupe import find_duplicate, is_aggregator, locations_compatible
from jobpipeline.models import Job
from jobpipeline.pay import Salary
from jobpipeline.storage import Storage


def job(**kw):
    base = dict(title="AI Trainer", company="Scale AI",
                url="https://boards.greenhouse.io/scaleai/jobs/1",
                source="greenhouse", location="Worldwide", is_remote=True,
                posted_at=datetime.now(timezone.utc) - timedelta(hours=2),
                salary=Salary(3000, 4000, "USD", "month", "gross"))
    base.update(kw)
    return Job(**base)


def test_exact_duplicate():
    s = Storage(":memory:")
    j = job()
    s.insert_job(j)
    outcome, jid = find_duplicate(job(), s)
    assert outcome == "duplicate" and jid is not None


def test_fuzzy_title_variant_is_duplicate():
    s = Storage(":memory:")
    s.insert_job(job(title="AI Trainer (RLHF)"))
    outcome, _ = find_duplicate(job(title="AI Trainer - RLHF"), s)
    assert outcome == "duplicate"


def test_different_city_is_not_duplicate():
    s = Storage(":memory:")
    s.insert_job(job(location="Bengaluru, India"))
    outcome, _ = find_duplicate(job(location="London, United Kingdom"), s)
    assert outcome == "new"


def test_aggregator_upgrade():
    s = Storage(":memory:")
    s.insert_job(job(url="https://www.linkedin.com/jobs/view/123"))
    outcome, jid = find_duplicate(job(), s)
    assert outcome == "upgraded"
    row = s.conn.execute("SELECT url FROM jobs WHERE id=?", (jid,)).fetchone()
    assert "greenhouse" in row["url"]


def test_helpers():
    assert is_aggregator("https://www.linkedin.com/jobs/view/1")
    assert not is_aggregator("https://boards.greenhouse.io/x")
    assert locations_compatible("Remote, India", "India")
    assert not locations_compatible("Bengaluru", "Berlin")
