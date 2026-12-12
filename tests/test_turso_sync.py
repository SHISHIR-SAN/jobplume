"""Turso client + sync tests — no network."""
import json

from jobpipeline import criteria as criteria_mod
from jobpipeline import sync
from jobpipeline.models import Job
from jobpipeline.storage import Storage
from jobpipeline.turso import decode, encode, endpoint, parse, payload


def test_encode_decode_roundtrip():
    assert encode(None) == {"type": "null"}
    assert encode(True)["value"] == "1"
    assert encode(7) == {"type": "integer", "value": "7"}
    # libSQL v2 wants floats as JSON numbers, not strings: sending "1.5"
    # fails the whole push with `invalid type: string, expected f64`.
    assert encode(1.5) == {"type": "float", "value": 1.5}
    assert encode("x") == {"type": "text", "value": "x"}
    assert decode({"type": "integer", "value": "7"}) == 7
    assert decode({"type": "float", "value": 1.5}) == 1.5
    assert decode({"type": "null"}) is None


def test_payload_floats_serialise_as_json_numbers():
    body = payload([("SELECT ?", [20.0])])
    arg = body["requests"][0]["stmt"]["args"][0]
    assert arg["type"] == "float" and arg["value"] == 20.0
    assert isinstance(arg["value"], float)
    # Must survive the wire encoding; a string here is the production failure.
    assert '"value": 20.0' in json.dumps(body)


def test_endpoint_normalises_libsql_urls():
    assert endpoint("libsql://db.turso.io") == "https://db.turso.io/v2/pipeline"
    assert endpoint("https://db.turso.io/") == "https://db.turso.io/v2/pipeline"
    assert endpoint("https://db.turso.io/v2/pipeline") == "https://db.turso.io/v2/pipeline"


def test_payload_has_close_and_typed_args():
    body = payload([("SELECT ?", [1])])
    assert body["requests"][0]["stmt"]["args"] == [{"type": "integer", "value": "1"}]
    assert body["requests"][-1] == {"type": "close"}


def test_parse_error_raises():
    body = {"results": [{"type": "error", "error": {"message": "nope"}}]}
    try:
        parse(body, 1)
    except Exception as e:  # noqa: BLE001
        assert "nope" in str(e)
    else:
        raise AssertionError("expected TursoError")


class FakeClient:
    def __init__(self, criteria=None, jobs=None, user_jobs=None):
        self.criteria = criteria or []
        self.jobs = jobs or []
        self.user_jobs = user_jobs or []
        self.batches = []
        self.closed = False

    def batch(self, statements, chunk=80):
        self.batches.append(list(statements))
        return []

    def rows(self, sql, args=()):
        if "FROM criteria" in sql:
            return self.criteria
        if "FROM jobs" in sql:
            return self.jobs
        if "FROM user_jobs" in sql:
            return self.user_jobs
        return []

    def close(self):
        self.closed = True


def seed(tmp_path):
    storage = Storage(tmp_path / "jobs.db")
    criteria = criteria_mod.load()
    storage.set_criteria(criteria.document, version=1)
    job = Job(title="Senior QA Analyst", company="Acme", url="https://example.com/1",
              source="lever", function="qa_quality", seniority="senior")
    jid = storage.insert_job(job)
    storage.set_job_taxonomy(jid, job.seniority, job.function, None, 90, "worldwide")
    uid = storage.add_user_job(jid, score=60, tier="A", state="QUEUED")
    return storage, uid, criteria


def test_pull_mirrors_criteria_jobs_and_actions(tmp_path):
    storage, uid, criteria = seed(tmp_path)
    job = storage.conn.execute("SELECT * FROM jobs LIMIT 1").fetchone()
    remote_doc = criteria.document
    remote_doc["pay"]["lanes"]["global_remote"]["min"] = 2500

    job_row = {key: job[key] for key in job.keys()}
    job_row["title"] = "Principal QA Engineer"
    client = FakeClient(
        criteria=[{"version": 9, "document": json.dumps(remote_doc)}],
        jobs=[job_row],
        user_jobs=[{"id": uid, "user_id": 1, "job_id": job_row["id"], "state": "APPLIED",
                    "score": 60, "tier": "A", "applied_at": "2026-12-12T00:00:00+00:00",
                    "created_at": "2026-12-11T00:00:00+00:00"}],
    )
    summary = sync.pull(storage, client)
    assert summary == {"criteria": 1, "jobs": 1, "user_jobs": 1}
    stored = storage.get_criteria()
    assert stored["version"] == 9
    assert stored["document"]["pay"]["lanes"]["global_remote"]["min"] == 2500
    row = storage.conn.execute("SELECT state, applied_at FROM user_jobs WHERE id=?", (uid,)).fetchone()
    assert row["state"] == "APPLIED"
    assert row["applied_at"]
    title = storage.conn.execute("SELECT title FROM jobs WHERE id=?", (job_row["id"],)).fetchone()
    assert title["title"] == "Principal QA Engineer"
    storage.close()


def test_push_mirrors_all_tables(tmp_path):
    storage, _, _ = seed(tmp_path)
    run_id = storage.start_run(1)
    storage.finish_run(run_id, fetched=10, new_jobs=1, queued=1, tier_a=1,
                       tier_b=0, tier_c=0, delivered=0, counters_json={}, errors_json=[])
    storage.update_source_health("lever", ok=True, fetched=10)
    client = FakeClient()
    summary = sync.push(storage, client)
    assert summary["criteria"] == 1
    assert summary["jobs"] == 1
    assert summary["user_jobs"] == 1
    assert summary["runs"] == 1
    assert summary["sources"] == 1

    sql = "\n".join(statement for batch in client.batches for statement, _ in batch)
    for table in ("criteria", "jobs", "user_jobs", "run_records", "source_health"):
        assert f"INSERT INTO {table}" in sql
    assert "ON CONFLICT(id) DO UPDATE" in sql
    storage.close()


def test_upsert_excludes_conflict_column_from_updates():
    sql = sync._upsert("source_health", ["source", "status"], conflict="source")
    assert "status=excluded.status" in sql
    assert "source=excluded.source" not in sql


def _user_job_row(storage, uid):
    row = storage.conn.execute(
        f"SELECT {','.join(sync.USER_JOB_COLS)} FROM user_jobs WHERE id=?", (uid,)
    ).fetchone()
    return {key: row[key] for key in row.keys()}


def test_user_job_upsert_does_not_clobber_dashboard_actions(tmp_path):
    storage, uid, _ = seed(tmp_path)
    sql = sync._user_job_upsert()
    base = _user_job_row(storage, uid)

    # The scan pulled QUEUED, then the operator marked it APPLIED in the dashboard.
    storage.conn.execute(
        "UPDATE user_jobs SET state='APPLIED', applied_at='2026-12-12T00:00:00Z' WHERE id=?",
        (uid,),
    )
    storage.conn.execute(sql, tuple(dict(base, state="QUEUED", applied_at=None)[c]
                                    for c in sync.USER_JOB_COLS))
    row = storage.conn.execute(
        "SELECT state, applied_at FROM user_jobs WHERE id=?", (uid,)
    ).fetchone()
    assert row["state"] == "APPLIED"
    assert row["applied_at"] == "2026-12-12T00:00:00Z"

    # Delivery is a lower rank than APPLIED, so it must not undo the application
    # even though the local row now says DELIVERED.
    storage.conn.execute(sql, tuple(dict(base, state="DELIVERED",
                                         delivered_at="2026-12-12T01:00:00Z")[c]
                                    for c in sync.USER_JOB_COLS))
    row = storage.conn.execute(
        "SELECT state, delivered_at FROM user_jobs WHERE id=?", (uid,)
    ).fetchone()
    assert row["state"] == "APPLIED"
    assert row["delivered_at"] == "2026-12-12T01:00:00Z"

    # A genuine local transition (QUEUED -> DELIVERED) still wins over remote QUEUED.
    storage.conn.execute("UPDATE user_jobs SET state='QUEUED' WHERE id=?", (uid,))
    storage.conn.execute(sql, tuple(dict(base, state="DELIVERED",
                                         delivered_at="2026-12-12T02:00:00Z")[c]
                                    for c in sync.USER_JOB_COLS))
    row = storage.conn.execute(
        "SELECT state FROM user_jobs WHERE id=?", (uid,)
    ).fetchone()
    assert row["state"] == "DELIVERED"
    storage.close()
