"""Database engine + session management.

Runs on SQLite (WAL) by default. To migrate to Postgres later, change DATABASE_URL
to e.g. "postgresql+psycopg://user:pass@host/db" — no model changes required.
"""
from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

# Live data directory (gitignored). On the VM this is /var/lib/job-pipeline.
DATA_DIR = Path(os.environ.get("JSP_DATA_DIR", "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "pipeline.db"
DATABASE_URL = os.environ.get("JSP_DATABASE_URL", f"sqlite:///{DB_PATH}")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, future=True)

# SQLite WAL + foreign keys for durability on the free-tier VM.
if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, _):  # pragma: no cover - sqlite only
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)


def _repair_corrupt_db() -> None:
    """Move aside a corrupt sqlite file so init_db can recreate it fresh.

    The VM DB was once corrupted (early deploys copied a live WAL db with
    `cp -p`), and a malformed file raises `sqlite3.DatabaseError` on the very
    first connect (PRAGMA journal_mode=WAL in _set_sqlite_pragma), which made
    every process crash-loop.  Call this before create_all so the engine's
    first connection lands on a clean file.
    """
    if not DB_PATH.exists():
        return
    try:
        con = sqlite3.connect(str(DB_PATH))
        con.execute("PRAGMA quick_check")
        con.close()
    except sqlite3.DatabaseError:
        ts = int(time.time())
        for suffix in ("", "-wal", "-shm", "-journal"):
            p = Path(str(DB_PATH) + suffix)
            if p.exists():
                p.rename(Path(str(p) + f".bad.{ts}"))
        print(f"[db] corrupt DB moved aside -> pipeline.db.bad.{ts}")


def init_db() -> None:
    """Create tables if missing. Safe to call on every startup."""
    _repair_corrupt_db()
    import models  # noqa: F401  (ensure models are registered)
    models.Base.metadata.create_all(engine)
    # Lightweight migrations for columns added after the first deploy.
    # create_all() won't alter existing tables, so add any missing columns.
    from sqlalchemy import inspect, text
    _new_columns = {
        "profiles": ["timezone", "raw_text"],
        "source_health": ["last_error", "http_status", "latency_ms"],
        "user_jobs": ["queued_at"],
    }
    insp = inspect(engine)
    with engine.begin() as conn:
        defaults = {"profiles.timezone": 'VARCHAR DEFAULT "UTC"', "profiles.raw_text": "TEXT",
                    "source_health.last_error": "VARCHAR",
                    "source_health.http_status": "INTEGER",
                    "source_health.latency_ms": "INTEGER",
                    "user_jobs.queued_at": "DATETIME"}
        for table, cols in _new_columns.items():
            existing = {c["name"] for c in insp.get_columns(table)}
            for col in cols:
                if col not in existing:
                    col_type = defaults.get(f"{table}.{col}", "VARCHAR")
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}"))



