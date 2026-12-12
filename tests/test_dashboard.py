"""Dashboard snapshot tests — shape, privacy, counts."""
from datetime import datetime, timezone

from jobpipeline import criteria as criteria_mod
from jobpipeline.dashboard import build_snapshot, write_snapshot
from jobpipeline.models import Job
from jobpipeline.pay import Salary
from jobpipeline.storage import Storage


def seed(tmp_path):
    storage = Storage(tmp_path / "jobs.db")
    criteria = criteria_mod.load()
    storage.set_criteria(criteria.document, version=3)
    job = Job(
        title="Senior Operations Manager",
        company="Acme Labs",
        url="https://example.com/j/1",
        source="greenhouse",
        description="PRIVATE DESCRIPTION should not leak into the snapshot",
        location="Remote, India",
        is_remote=True,
        salary=Salary(min=120000, max=180000, currency="INR",
                      period="month", basis="take_home"),
        posted_at=datetime(2026, 12, 11, tzinfo=timezone.utc),
        function="operations",
        domain="tech_saas",
        seniority="lead_manager",
    )
    job_id = storage.insert_job(job)
    storage.set_job_taxonomy(job_id, job.seniority, job.function, job.domain,
                             90, "country")
    storage.add_user_job(job_id, score=71.5, tier="A", state="QUEUED",
                         reason="function: operations",
                         matched="sla, excel", missing="sql")
    return storage


def test_snapshot_has_jobs_counts_and_criteria(tmp_path):
    storage = seed(tmp_path)
    snap = build_snapshot(storage, limit=10)
    storage.close()

    assert snap["criteria"]["version"] == 3
    assert snap["counts"]["strong"] == 1
    assert snap["counts"]["total"] == 1
    assert snap["job_total"] == 1
    job = snap["jobs"][0]
    assert job["title"] == "Senior Operations Manager"
    assert job["tier"] == "A"
    assert job["salary_min"] == 120000
    assert job["salary_currency"] == "INR"
    assert job["apply_url"]


def test_snapshot_never_ships_descriptions(tmp_path):
    storage = seed(tmp_path)
    snap = build_snapshot(storage)
    storage.close()
    blob = str(snap)
    assert "description" not in snap["jobs"][0]
    assert "PRIVATE DESCRIPTION" not in blob


def test_snapshot_excludes_rejected_jobs(tmp_path):
    storage = seed(tmp_path)
    rejected = Job(title="Junior Intern", company="Nope", url="https://example.com/j/2",
                   source="lever")
    jid = storage.insert_job(rejected)
    storage.add_user_job(jid, state="REJECTED", reason="seniority: entry")
    snap = build_snapshot(storage)
    storage.close()
    assert all(j["title"] != "Junior Intern" for j in snap["jobs"])
    assert snap["counts"]["total"] == 1


def test_write_snapshot_creates_parent_dirs(tmp_path):
    storage = seed(tmp_path)
    snap = build_snapshot(storage)
    storage.close()
    out = write_snapshot(snap, tmp_path / "nested" / "snapshot.json")
    assert out.exists()
    assert out.read_text(encoding="utf-8").startswith("{")
