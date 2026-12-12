"""Dashboard snapshot export.

The hosted dashboard talks to Turso through Cloudflare Pages Functions. This
module produces the exact same JSON shape for two jobs:

1. local preview (`python -m jobpipeline.dashboard --db data/jobs.db`)
2. the static demo snapshot committed under `site/public/demo/snapshot.json`

Deliberately excludes job descriptions: the dashboard list does not render them,
and shipping megabytes of JD text to a browser is wasteful.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jobpipeline import criteria as criteria_mod
from jobpipeline.storage import Storage

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "site" / "public" / "demo" / "snapshot.json"

JOB_SQL = """
SELECT
    uj.id            AS user_job_id,
    uj.job_id        AS job_id,
    uj.score         AS score,
    uj.tier          AS tier,
    uj.state         AS state,
    uj.reason        AS reason,
    uj.matched_skills AS matched_skills,
    uj.missing_skills AS missing_skills,
    uj.pay_verdict   AS pay_verdict,
    uj.resume_variant AS resume_variant,
    uj.delivered_at  AS delivered_at,
    uj.applied_at    AS applied_at,
    uj.created_at    AS created_at,
    j.title, j.company, j.location, j.country_code, j.url, j.apply_url,
    j.source, j.posted_at, j.discovered_at, j.function, j.domain,
    j.seniority_band, j.salary_min, j.salary_max, j.salary_currency,
    j.salary_period, j.salary_basis, j.is_remote, j.remote_scope, j.job_quality
FROM user_jobs uj
JOIN jobs j ON j.id = uj.job_id
WHERE uj.user_id = ? AND uj.state <> 'REJECTED'
ORDER BY uj.score DESC, uj.id DESC
LIMIT ?
"""

ACTIVE_STATES = ("QUEUED", "DELIVERED", "SAVED", "APPLIED", "SKIPPED")


def _iso_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _dict(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys()}


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    placeholders = ",".join("?" * len(ACTIVE_STATES))
    rows = conn.execute(
        f"SELECT state, tier, COUNT(*) AS c FROM user_jobs "
        f"WHERE user_id=1 AND state IN ({placeholders}) GROUP BY state, tier",
        ACTIVE_STATES,
    ).fetchall()
    by_state = {s: 0 for s in ACTIVE_STATES}
    by_tier = {t: 0 for t in ("A", "B", "C")}
    for r in rows:
        by_state[r["state"]] = by_state.get(r["state"], 0) + int(r["c"])
        if r["state"] == "QUEUED" and r["tier"] in by_tier:
            by_tier[r["tier"]] += int(r["c"])
    return {
        "strong": by_tier["A"],
        "tier_a": by_tier["A"],
        "tier_b": by_tier["B"],
        "tier_c": by_tier["C"],
        "total": sum(by_state.values()),
        "queued": by_state["QUEUED"],
        "delivered": by_state["DELIVERED"],
        "applied": by_state["APPLIED"],
        "saved": by_state["SAVED"],
        "skipped": by_state["SKIPPED"],
    }


def _stats(conn: sqlite3.Connection) -> dict[str, Any]:
    placeholders = ",".join("?" * len(ACTIVE_STATES))
    by_source = [
        {"source": r["source"] or "unknown", "count": int(r["c"])}
        for r in conn.execute(
            f"SELECT j.source, COUNT(*) AS c FROM user_jobs uj "
            f"JOIN jobs j ON j.id = uj.job_id "
            f"WHERE uj.user_id=1 AND uj.state IN ({placeholders}) "
            f"GROUP BY j.source ORDER BY c DESC",
            ACTIVE_STATES,
        ).fetchall()
    ]
    by_function = [
        {"function": r["function"] or "unparsed", "count": int(r["c"])}
        for r in conn.execute(
            f"SELECT j.function, COUNT(*) AS c FROM user_jobs uj "
            f"JOIN jobs j ON j.id = uj.job_id "
            f"WHERE uj.user_id=1 AND uj.state IN ({placeholders}) "
            f"GROUP BY j.function ORDER BY c DESC",
            ACTIVE_STATES,
        ).fetchall()
    ]
    funnel = [
        {"stage": "queued", "count": int(conn.execute(
            "SELECT COUNT(*) FROM user_jobs WHERE user_id=1 AND state='QUEUED'").fetchone()[0])},
        {"stage": "delivered", "count": int(conn.execute(
            "SELECT COUNT(*) FROM user_jobs WHERE user_id=1 AND state='DELIVERED'").fetchone()[0])},
        {"stage": "applied", "count": int(conn.execute(
            "SELECT COUNT(*) FROM user_jobs WHERE user_id=1 AND state='APPLIED'").fetchone()[0])},
    ]
    return {"by_source": by_source, "by_function": by_function, "funnel": funnel}


def _runs(conn: sqlite3.Connection, limit: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM run_records ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    out = []
    for r in rows:
        d = _dict(r)
        for field in ("counters_json", "errors_json"):
            try:
                d[field] = json.loads(d.get(field) or "null")
            except (TypeError, ValueError):
                pass
        out.append(d)
    return out


def _source_health(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM source_health ORDER BY status DESC, source ASC"
    ).fetchall()
    return [_dict(r) for r in rows]


def build_snapshot(storage: Storage, criteria=None, *, limit: int = 400,
                   runs: int = 10) -> dict[str, Any]:
    """Build the browser payload from a local sqlite database."""
    conn = storage.conn
    if criteria is None:
        stored = storage.get_criteria()
        if stored and stored.get("document"):
            criteria = criteria_mod.load_document(
                stored["document"], int(stored.get("version") or 1))
        else:
            criteria = criteria_mod.load()

    rows = conn.execute(JOB_SQL, (1, int(limit))).fetchall()
    total_jobs = int(conn.execute(
        "SELECT COUNT(*) FROM user_jobs WHERE user_id=1 AND state <> 'REJECTED'"
    ).fetchone()[0])

    return {
        "generated_at": _iso_now(),
        "demo": False,
        "criteria": {"version": int(criteria.version), "document": criteria.document},
        "counts": _counts(conn),
        "jobs": [_dict(r) for r in rows],
        "job_total": total_jobs,
        "stats": _stats(conn),
        "runs": _runs(conn, int(runs)),
        "sources": _source_health(conn),
    }


def write_snapshot(snapshot: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="jobpipeline.dashboard")
    ap.add_argument("--db", default="data/jobs.db")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--criteria", default="")
    ap.add_argument("--limit", type=int, default=400)
    ap.add_argument("--runs", type=int, default=10)
    args = ap.parse_args(argv)

    storage = Storage(args.db)
    criteria = criteria_mod.load(args.criteria or None)
    try:
        snap = build_snapshot(storage, criteria, limit=args.limit, runs=args.runs)
    finally:
        storage.close()
    path = write_snapshot(snap, args.out)
    print(f"snapshot: {path} · {len(snap['jobs'])} jobs · "
          f"{snap['counts']['strong']} strong · {snap['counts']['total']} total")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
