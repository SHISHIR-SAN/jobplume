"""Two-way sync between the local sqlite scan DB and Turso.

The scan stays fast on local sqlite; Turso is the shared read/write surface for
the hosted dashboard. Before a scan we pull criteria and operator actions
(applied/saved/skipped/delivered). After a scan we push the refreshed rows.

Single user, last writer wins. Every push is idempotent.
"""
from __future__ import annotations

import json
import os
from typing import Any

from jobpipeline.storage import SCHEMA, Storage
from jobpipeline.turso import TursoClient, TursoError

JOB_COLS = [
    "id", "title", "company", "company_norm", "location", "country_code", "url",
    "apply_url", "source", "source_job_id", "dedup_key", "posted_at",
    "discovered_at", "last_seen_at", "salary_min", "salary_max", "salary_currency",
    "salary_period", "salary_basis", "is_remote", "remote_scope", "seniority_band",
    "function", "domain", "status", "job_quality", "ats_type", "ats_slug",
]

USER_JOB_COLS = [
    "id", "user_id", "job_id", "score", "reason", "matched_skills",
    "missing_skills", "state", "tier", "reject_stage", "reject_reason",
    "pay_verdict", "delivered_at", "applied_at", "follow_up_1_at",
    "follow_up_2_at", "resume_variant", "created_at",
]

RUN_COLS = [
    "id", "started_at", "finished_at", "criteria_version", "fetched",
    "new_jobs", "queued", "tier_a", "tier_b", "tier_c", "delivered",
    "counters_json", "errors_json",
]

SOURCE_COLS = [
    "source", "status", "consecutive_failures", "last_error", "last_ok_at",
    "fetched_24h", "zero_yield_runs",
]


def client_from_env() -> TursoClient | None:
    url = (os.environ.get("TURSO_URL") or "").strip()
    token = (os.environ.get("TURSO_TOKEN") or "").strip()
    if not url or not token:
        return None
    return TursoClient(url, token)


def _upsert(table: str, columns: list[str], conflict: str = "id") -> str:
    placeholders = ",".join("?" * len(columns))
    updates = ", ".join(f"{c}=excluded.{c}" for c in columns if c != conflict)
    return (f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders}) "
            f"ON CONFLICT({conflict}) DO UPDATE SET {updates}")


# APPLIED/SAVED/SKIPPED are operator decisions; DELIVERED is automatic. A scan
# that started before a dashboard click must not push the stale QUEUED state back
# over it, so user_jobs conflicts keep the higher-ranked state instead of blindly
# taking the local row.
_STATE_RANK = ("CASE {col} WHEN 'APPLIED' THEN 4 WHEN 'SAVED' THEN 3 "
               "WHEN 'SKIPPED' THEN 2 WHEN 'DELIVERED' THEN 1 ELSE 0 END")


def _user_job_upsert() -> str:
    placeholders = ",".join("?" * len(USER_JOB_COLS))
    updates: list[str] = []
    for c in USER_JOB_COLS:
        if c == "id":
            continue
        if c == "state":
            updates.append(
                f"state=CASE WHEN {_STATE_RANK.format(col='excluded.state')} >= "
                f"{_STATE_RANK.format(col='user_jobs.state')} "
                "THEN excluded.state ELSE user_jobs.state END")
        elif c in ("applied_at", "delivered_at", "follow_up_1_at", "follow_up_2_at"):
            updates.append(f"{c}=COALESCE(excluded.{c}, user_jobs.{c})")
        else:
            updates.append(f"{c}=excluded.{c}")
    return (f"INSERT INTO user_jobs ({','.join(USER_JOB_COLS)}) "
            f"VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET "
            f"{', '.join(updates)}")


def ensure_schema(client: TursoClient) -> None:
    statements = [part.strip() for part in SCHEMA.split(";") if part.strip()]
    client.batch([(sql, ()) for sql in statements], chunk=30)


def _page(client: TursoClient, columns: list[str], table: str,
          where: str = "", extra_args: list[Any] | None = None,
          page_size: int = 1000) -> list[dict[str, Any]]:
    """Read every row of `table`, paging by `id`.

    The old pull stopped at 20 000 jobs. Once Turso grew past that, a posting
    outside the window was rediscovered locally under a fresh autoincrement id
    and then failed to push with `UNIQUE constraint failed: jobs.dedup_key`.
    Mirroring the whole table keeps local ids aligned with the remote ones.
    """
    cols = ",".join(columns)
    out: list[dict[str, Any]] = []
    last = -1
    extra_args = extra_args or []
    while True:
        sql = (f"SELECT {cols} FROM {table} WHERE id > ?{where} "
               "ORDER BY id ASC LIMIT ?")
        rows = client.rows(sql, [last, *extra_args, page_size])
        if not rows:
            break
        out.extend(rows)
        ids = [int(r["id"]) for r in rows if r.get("id") is not None]
        if not ids:
            break
        new_last = max(ids)
        if new_last <= last:
            break
        last = new_last
        if len(rows) < page_size:
            break
    return out


def pull(storage: Storage, client: TursoClient, limit: int | None = None) -> dict[str, int]:
    """Mirror Turso into the local sqlite cache before a scan.

    A fresh GitHub Actions cache starts with an empty database, so restoring
    jobs (including rejected ones) is what keeps dedupe and ids consistent with
    the remote. The whole jobs table is mirrored; `limit` is accepted for
    backwards compatibility but is no longer used to truncate the job scan.
    """
    ensure_schema(client)
    summary = {"criteria": 0, "jobs": 0, "user_jobs": 0}

    rows = client.rows("SELECT version, document FROM criteria WHERE id = 1")
    if rows:
        try:
            document = json.loads(rows[0]["document"])
        except (TypeError, ValueError):
            document = None
        if isinstance(document, dict):
            storage.set_criteria(document, int(rows[0]["version"] or 1))
            summary["criteria"] = 1

    jobs = _page(client, JOB_COLS, "jobs")
    if jobs:
        cols = ",".join(JOB_COLS)
        placeholders = ",".join("?" * len(JOB_COLS))
        storage.conn.executemany(
            f"INSERT OR REPLACE INTO jobs ({cols}) VALUES ({placeholders})",
            [tuple(row.get(c) for c in JOB_COLS) for row in jobs],
        )
        summary["jobs"] = len(jobs)

    user_jobs = _page(client, USER_JOB_COLS, "user_jobs", " AND user_id = 1")
    if user_jobs:
        cols = ",".join(USER_JOB_COLS)
        placeholders = ",".join("?" * len(USER_JOB_COLS))
        storage.conn.executemany(
            f"INSERT OR REPLACE INTO user_jobs ({cols}) VALUES ({placeholders})",
            [tuple(row.get(c) for c in USER_JOB_COLS) for row in user_jobs],
        )
        summary["user_jobs"] = len(user_jobs)

    storage.conn.commit()
    return summary


def _rows(storage: Storage, sql: str) -> list[dict[str, Any]]:
    return [{k: r[k] for k in r.keys()} for r in storage.conn.execute(sql).fetchall()]


def _reconcile_job_ids(storage: Storage, client: TursoClient) -> int:
    """Align local job ids with Turso by `dedup_key` before pushing.

    Job ids are local autoincrement values. If Turso already holds a posting
    under a different id (rediscovered after the old 20k pull window, or from an
    overlapping run), the id-keyed upsert collides on `UNIQUE(dedup_key)`.
    Re-pointing local rows at the remote id makes the push conflict-free.

    Source ids are parked in a negative scratch space first so that a pair of
    swapped ids cannot collide mid-move.
    """
    rows = client.rows("SELECT id, dedup_key FROM jobs")
    remote = {r["dedup_key"]: int(r["id"]) for r in rows
              if r.get("dedup_key") and r.get("id") is not None}
    if not remote:
        return 0

    local = storage.conn.execute("SELECT id, dedup_key FROM jobs").fetchall()
    moves = [(int(row["id"]), remote.get(row["dedup_key"]))
             for row in local]
    moves = [(lid, rid) for lid, rid in moves if rid is not None and rid != lid]
    if not moves:
        return 0

    parked: list[tuple[int, int]] = []
    scratch = -1
    for local_id, remote_id in moves:
        storage.conn.execute("UPDATE jobs SET id=? WHERE id=?", (scratch, local_id))
        storage.conn.execute("UPDATE user_jobs SET job_id=? WHERE job_id=?",
                             (scratch, local_id))
        parked.append((scratch, remote_id))
        scratch -= 1

    for tmp_id, remote_id in parked:
        # A stale local row may already occupy the destination id; the remote
        # row is canonical, so drop the stale copy.
        storage.conn.execute("DELETE FROM user_jobs WHERE job_id=?", (remote_id,))
        storage.conn.execute("DELETE FROM jobs WHERE id=?", (remote_id,))
        storage.conn.execute("UPDATE jobs SET id=? WHERE id=?", (remote_id, tmp_id))
        storage.conn.execute("UPDATE user_jobs SET job_id=? WHERE job_id=?",
                             (remote_id, tmp_id))
    storage.conn.commit()
    return len(parked)


def _reconcile_user_job_ids(storage: Storage, client: TursoClient) -> int:
    """Align local user_jobs ids with Turso by `(user_id, job_id)`.

    `_reconcile_job_ids` re-points local rows at remote job ids, but the
    user_jobs row keeps its local id. The push is keyed on `user_jobs.id`, so
    Turso then rejects the insert on `UNIQUE(user_id, job_id)`. Mapping the
    natural key to the remote id before the push avoids that collision.
    """
    rows = client.rows("SELECT id, user_id, job_id FROM user_jobs")
    remote = {(int(r["user_id"]), int(r["job_id"])): int(r["id"]) for r in rows
              if r.get("id") is not None and r.get("job_id") is not None}
    if not remote:
        return 0

    local = storage.conn.execute(
        "SELECT id, user_id, job_id FROM user_jobs").fetchall()
    moves = []
    for row in local:
        rid = remote.get((int(row["user_id"]), int(row["job_id"])))
        if rid is not None and rid != int(row["id"]):
            moves.append((int(row["id"]), rid))
    if not moves:
        return 0

    scratch = min([-1] + [int(r["id"]) for r in local]) - 1
    parked: list[tuple[int, int]] = []
    for local_id, remote_id in moves:
        storage.conn.execute("UPDATE user_jobs SET id=? WHERE id=?",
                             (scratch, local_id))
        parked.append((scratch, remote_id))
        scratch -= 1

    for tmp_id, remote_id in parked:
        # The remote row is canonical; drop any stale local copy at the id.
        storage.conn.execute("DELETE FROM user_jobs WHERE id=?", (remote_id,))
        storage.conn.execute("UPDATE user_jobs SET id=? WHERE id=?",
                             (remote_id, tmp_id))
    storage.conn.commit()
    return len(parked)


def push(storage: Storage, client: TursoClient) -> dict[str, int]:
    """Mirror criteria, active jobs, user state, runs and health into Turso."""
    ensure_schema(client)
    _reconcile_job_ids(storage, client)
    _reconcile_user_job_ids(storage, client)
    statements: list[tuple[str, tuple]] = []
    summary = {"criteria": 0, "jobs": 0, "user_jobs": 0, "runs": 0, "sources": 0}

    stored = storage.get_criteria()
    if stored:
        statements.append((
            "INSERT INTO criteria(id, version, document, updated_at) VALUES (1,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET version=excluded.version, "
            "document=excluded.document, updated_at=excluded.updated_at",
            (int(stored["version"]), json.dumps(stored["document"], ensure_ascii=False),
             _now(storage)),
        ))
        summary["criteria"] = 1

    jobs = _rows(
        storage,
        "SELECT j.id, j.title, j.company, j.company_norm, j.location, j.country_code, "
        "j.url, j.apply_url, j.source, j.source_job_id, j.dedup_key, j.posted_at, "
        "j.discovered_at, j.last_seen_at, j.salary_min, j.salary_max, "
        "j.salary_currency, j.salary_period, j.salary_basis, j.is_remote, "
        "j.remote_scope, j.seniority_band, j.function, j.domain, j.status, "
        "j.job_quality, j.ats_type, j.ats_slug "
        "FROM jobs j JOIN user_jobs uj ON uj.job_id = j.id "
        "WHERE uj.user_id=1 AND uj.state <> 'REJECTED' "
        "GROUP BY j.id ORDER BY j.id DESC LIMIT 5000",
    )
    job_sql = _upsert("jobs", JOB_COLS)
    for row in jobs:
        statements.append((job_sql, tuple(row.get(c) for c in JOB_COLS)))
    summary["jobs"] = len(jobs)

    user_jobs = _rows(
        storage,
        "SELECT id, user_id, job_id, score, reason, matched_skills, missing_skills, "
        "state, tier, reject_stage, reject_reason, pay_verdict, delivered_at, "
        "applied_at, follow_up_1_at, follow_up_2_at, resume_variant, created_at "
        "FROM user_jobs WHERE user_id=1 AND state <> 'REJECTED' "
        "ORDER BY id DESC LIMIT 5000",
    )
    uj_sql = _user_job_upsert()
    for row in user_jobs:
        statements.append((uj_sql, tuple(row.get(c) for c in USER_JOB_COLS)))
    summary["user_jobs"] = len(user_jobs)

    runs = _rows(storage, "SELECT * FROM run_records ORDER BY id DESC LIMIT 50")
    run_sql = _upsert("run_records", RUN_COLS)
    for row in runs:
        statements.append((run_sql, tuple(row.get(c) for c in RUN_COLS)))
    summary["runs"] = len(runs)

    sources = _rows(storage, "SELECT * FROM source_health")
    src_sql = _upsert("source_health", SOURCE_COLS, conflict="source")
    for row in sources:
        statements.append((src_sql, tuple(row.get(c) for c in SOURCE_COLS)))
    summary["sources"] = len(sources)

    client.batch(statements, chunk=20)
    return summary


def _now(storage: Storage) -> str:
    row = storage.conn.execute(
        "SELECT strftime('%Y-%m-%dT%H:%M:%SZ','now')").fetchone()
    return row[0] if row else ""


def pull_from_env(storage: Storage) -> dict[str, int] | None:
    client = client_from_env()
    if client is None:
        return None
    try:
        return pull(storage, client)
    finally:
        client.close()


def push_to_env(storage: Storage) -> dict[str, int] | None:
    client = client_from_env()
    if client is None:
        return None
    try:
        return push(storage, client)
    finally:
        client.close()
