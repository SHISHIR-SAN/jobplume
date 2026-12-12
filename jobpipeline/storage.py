"""Storage: stdlib sqlite3 with a schema that is libSQL/Turso-compatible.

The connection is deliberately thin so switching to Turso later is one shim:
replace `sqlite3.connect` with `libsql_client` and keep the SQL.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from jobpipeline.models import Job, now_utc

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    company_norm TEXT NOT NULL,
    location TEXT,
    country_code TEXT,
    url TEXT NOT NULL,
    apply_url TEXT,
    source TEXT NOT NULL,
    source_job_id TEXT,
    dedup_key TEXT NOT NULL UNIQUE,
    description TEXT DEFAULT '',
    posted_at TEXT,
    discovered_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    salary_min REAL,
    salary_max REAL,
    salary_currency TEXT,
    salary_period TEXT,
    salary_basis TEXT,
    is_remote INTEGER DEFAULT 0,
    remote_scope TEXT,
    seniority_band TEXT,
    function TEXT,
    domain TEXT,
    status TEXT DEFAULT 'OPEN',
    job_quality INTEGER DEFAULT 100,
    ats_type TEXT,
    ats_slug TEXT,
    raw_json TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_company ON jobs(company_norm);
CREATE INDEX IF NOT EXISTS ix_jobs_posted ON jobs(posted_at);
CREATE INDEX IF NOT EXISTS ix_jobs_fts ON jobs(function, seniority_band);

CREATE TABLE IF NOT EXISTS user_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    job_id INTEGER NOT NULL,
    score REAL DEFAULT 0,
    reason TEXT DEFAULT '',
    matched_skills TEXT DEFAULT '',
    missing_skills TEXT DEFAULT '',
    state TEXT DEFAULT 'QUEUED',
    tier TEXT,
    reject_stage TEXT,
    reject_reason TEXT,
    pay_verdict TEXT DEFAULT 'unknown',
    delivered_at TEXT,
    applied_at TEXT,
    follow_up_1_at TEXT,
    follow_up_2_at TEXT,
    resume_variant TEXT DEFAULT 'base',
    created_at TEXT NOT NULL,
    UNIQUE(user_id, job_id)
);
CREATE INDEX IF NOT EXISTS ix_uj_state ON user_jobs(user_id, state);
CREATE INDEX IF NOT EXISTS ix_uj_tier ON user_jobs(user_id, tier);

CREATE TABLE IF NOT EXISTS criteria (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    version INTEGER NOT NULL DEFAULT 1,
    document TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    criteria_version INTEGER,
    fetched INTEGER DEFAULT 0,
    new_jobs INTEGER DEFAULT 0,
    queued INTEGER DEFAULT 0,
    tier_a INTEGER DEFAULT 0,
    tier_b INTEGER DEFAULT 0,
    tier_c INTEGER DEFAULT 0,
    delivered INTEGER DEFAULT 0,
    counters_json TEXT DEFAULT '{}',
    errors_json TEXT DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    source TEXT,
    job_id INTEGER,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS source_health (
    source TEXT PRIMARY KEY,
    status TEXT DEFAULT 'ok',
    consecutive_failures INTEGER DEFAULT 0,
    last_error TEXT,
    last_ok_at TEXT,
    fetched_24h INTEGER DEFAULT 0,
    zero_yield_runs INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ats_companies (
    source TEXT NOT NULL,
    slug TEXT NOT NULL,
    company_name TEXT,
    url TEXT,
    is_live INTEGER DEFAULT 0,
    last_ok_at TEXT,
    last_checked_at TEXT,
    yield_30d INTEGER DEFAULT 0,
    match_rate_30d REAL DEFAULT 0,
    priority INTEGER DEFAULT 0,
    status TEXT DEFAULT 'unknown',
    PRIMARY KEY (source, slug)
);
"""


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _parse(dt: str | None) -> datetime | None:
    if not dt:
        return None
    try:
        return datetime.fromisoformat(dt)
    except ValueError:
        return None


class Storage:
    def __init__(self, path: str | Path = "data/jobs.db"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- jobs
    def get_job_by_key(self, key: str) -> sqlite3.Row | None:
        cur = self.conn.execute("SELECT * FROM jobs WHERE dedup_key = ?", (key,))
        return cur.fetchone()

    def fuzzy_candidates(self, company_norm: str, days: int = 45) -> list[sqlite3.Row]:
        since = _iso(now_utc() - timedelta(days=days))
        cur = self.conn.execute(
            "SELECT id, title, company_norm, location, dedup_key, url, apply_url, "
            "salary_min, salary_max FROM jobs WHERE company_norm = ? AND discovered_at >= ?",
            (company_norm, since),
        )
        return cur.fetchall()

    def insert_job(self, job: Job) -> int:
        now = _iso(now_utc())
        s = job.salary
        cur = self.conn.execute(
            """INSERT INTO jobs (
                title, company, company_norm, location, country_code, url, apply_url,
                source, source_job_id, dedup_key, description, posted_at,
                discovered_at, last_seen_at, salary_min, salary_max, salary_currency,
                salary_period, salary_basis, is_remote, remote_scope, seniority_band,
                function, domain, status, job_quality, ats_type, ats_slug, raw_json
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                job.title, job.company, job.company_norm, job.location, job.country_code,
                job.url, job.apply_url, job.source, job.source_job_id, job.dedup_key,
                job.description, _iso(job.posted_at), now, now,
                s.min if s else None, s.max if s else None,
                s.currency if s else None, s.period if s else None,
                s.basis if s else None, int(job.is_remote), job.remote_scope,
                job.seniority, job.function, job.domain, "OPEN", job.job_quality,
                job.ats_type, job.ats_slug,
                json.dumps(job.extra or {}, ensure_ascii=False)[:20000],
            ),
        )
        self.conn.commit()
        job.id = int(cur.lastrowid)
        return job.id

    def touch_job(self, job_id: int) -> None:
        self.conn.execute("UPDATE jobs SET last_seen_at = ? WHERE id = ?",
                          (_iso(now_utc()), job_id))
        self.conn.commit()

    def upgrade_job_url(self, job_id: int, url: str, apply_url: str | None = None) -> None:
        self.conn.execute(
            "UPDATE jobs SET url = ?, apply_url = COALESCE(?, apply_url) WHERE id = ?",
            (url, apply_url, job_id),
        )
        self.conn.commit()

    def set_job_taxonomy(self, job_id: int, seniority: str | None, function: str | None,
                         domain: str | None, quality: int, remote_scope: str | None) -> None:
        self.conn.execute(
            "UPDATE jobs SET seniority_band=?, function=?, domain=?, job_quality=?, "
            "remote_scope=? WHERE id=?",
            (seniority, function, domain, quality, remote_scope, job_id),
        )
        self.conn.commit()

    # ----------------------------------------------------------- user_jobs
    def has_user_job(self, job_id: int, user_id: int = 1) -> bool:
        cur = self.conn.execute(
            "SELECT 1 FROM user_jobs WHERE job_id=? AND user_id=?", (job_id, user_id))
        return cur.fetchone() is not None

    def add_user_job(self, job_id: int, *, score: float = 0, tier: str | None = None,
                     state: str = "QUEUED", pay_verdict: str = "unknown",
                     reason: str = "", matched: str = "", missing: str = "",
                     variant: str = "base", user_id: int = 1) -> int:
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO user_jobs (
                user_id, job_id, score, reason, matched_skills, missing_skills,
                state, tier, pay_verdict, resume_variant, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (user_id, job_id, score, reason, matched, missing, state, tier,
             pay_verdict, variant, _iso(now_utc())),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def mark_delivered(self, user_job_ids: Iterable[int]) -> None:
        ids = list(user_job_ids)
        if not ids:
            return
        q = ",".join("?" * len(ids))
        self.conn.execute(
            f"UPDATE user_jobs SET state='DELIVERED', delivered_at=? WHERE id IN ({q})",
            [_iso(now_utc()), *ids],
        )
        self.conn.commit()

    def set_state(self, user_job_id: int, state: str) -> None:
        extra = ""
        params: list[Any] = [state]
        if state == "APPLIED":
            extra = ", applied_at=?"
            params.append(_iso(now_utc()))
        params.append(user_job_id)
        self.conn.execute(f"UPDATE user_jobs SET state=?{extra} WHERE id=?", params)
        self.conn.commit()

    def queued(self, user_id: int = 1, tier: str | None = None,
               limit: int = 1000) -> list[sqlite3.Row]:
        sql = ("SELECT uj.*, j.title, j.company, j.location, j.url, j.apply_url, "
               "j.source, j.posted_at, j.function, j.domain, j.seniority_band, "
               "j.salary_min, j.salary_max, j.salary_currency, j.salary_period, "
               "j.salary_basis, j.job_quality, j.remote_scope "
               "FROM user_jobs uj JOIN jobs j ON j.id = uj.job_id "
               "WHERE uj.user_id=? AND uj.state='QUEUED'")
        params: list[Any] = [user_id]
        if tier:
            sql += " AND uj.tier=?"
            params.append(tier)
        sql += " ORDER BY uj.score DESC LIMIT ?"
        params.append(limit)
        return list(self.conn.execute(sql, params).fetchall())

    # ------------------------------------------------------------- criteria
    def get_criteria(self) -> dict | None:
        row = self.conn.execute("SELECT * FROM criteria WHERE id=1").fetchone()
        if not row:
            return None
        return {"version": row["version"], "document": json.loads(row["document"])}

    def set_criteria(self, document: dict, version: int | None = None) -> int:
        current = self.get_criteria()
        ver = version or ((current["version"] + 1) if current else 1)
        self.conn.execute(
            "INSERT INTO criteria(id, version, document, updated_at) VALUES (1,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET version=?, document=?, updated_at=?",
            (ver, json.dumps(document, ensure_ascii=False), _iso(now_utc()),
             ver, json.dumps(document, ensure_ascii=False), _iso(now_utc())),
        )
        self.conn.commit()
        return ver

    # --------------------------------------------------------------- runs
    def start_run(self, criteria_version: int) -> int:
        cur = self.conn.execute(
            "INSERT INTO run_records(started_at, criteria_version) VALUES (?,?)",
            (_iso(now_utc()), criteria_version),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, **fields) -> None:
        cols = ["finished_at=?"]
        vals: list[Any] = [_iso(now_utc())]
        for k, v in fields.items():
            cols.append(f"{k}=?")
            vals.append(v if not isinstance(v, (dict, list)) else json.dumps(v))
        vals.append(run_id)
        self.conn.execute(f"UPDATE run_records SET {', '.join(cols)} WHERE id=?", vals)
        self.conn.commit()

    def event(self, kind: str, source: str | None = None, job_id: int | None = None,
              detail: Any = None) -> None:
        self.conn.execute(
            "INSERT INTO events(ts, kind, source, job_id, detail) VALUES (?,?,?,?,?)",
            (_iso(now_utc()), kind, source, job_id,
             detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)),
        )
        self.conn.commit()

    def update_source_health(self, source: str, ok: bool, error: str | None = None,
                             fetched: int = 0) -> None:
        row = self.conn.execute("SELECT * FROM source_health WHERE source=?", (source,)).fetchone()
        if not row:
            self.conn.execute(
                "INSERT INTO source_health(source, status, consecutive_failures, last_error, "
                "last_ok_at, fetched_24h, zero_yield_runs) VALUES (?,?,?,?,?,?,?)",
                (source, "ok" if ok else "error", 0 if ok else 1, error,
                 _iso(now_utc()) if ok else None, fetched, 0 if fetched else 1),
            )
        else:
            fails = 0 if ok else int(row["consecutive_failures"]) + 1
            zero = 0 if fetched else int(row["zero_yield_runs"]) + 1
            status = "ok" if ok and fetched else ("rot" if zero >= 5 else "zero")
            self.conn.execute(
                "UPDATE source_health SET status=?, consecutive_failures=?, last_error=?, "
                "last_ok_at=COALESCE(?, last_ok_at), fetched_24h=?, zero_yield_runs=? "
                "WHERE source=?",
                (status, fails, error, _iso(now_utc()) if ok else None,
                 fetched, zero, source),
            )
        self.conn.commit()

    def recent_runs(self, limit: int = 10) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "SELECT * FROM run_records ORDER BY id DESC LIMIT ?", (limit,)).fetchall())

    # ------------------------------------------------------------- helpers
    def counts(self) -> dict:
        q = lambda sql: self.conn.execute(sql).fetchone()[0]
        return {
            "jobs": q("SELECT COUNT(*) FROM jobs"),
            "queued": q("SELECT COUNT(*) FROM user_jobs WHERE state='QUEUED'"),
            "delivered": q("SELECT COUNT(*) FROM user_jobs WHERE state='DELIVERED'"),
            "applied": q("SELECT COUNT(*) FROM user_jobs WHERE state='APPLIED'"),
        }
