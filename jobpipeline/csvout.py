"""CSV export — a contractual output, not a debug artifact."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

COLUMNS = [
    "tier", "score", "title", "company", "location", "remote_scope", "seniority",
    "function", "domain", "pay_min", "pay_max", "pay_currency", "pay_period",
    "pay_basis", "source", "posted_at", "age_hours", "apply_url", "url", "quality",
    "pay_verdict", "reject_stage", "reject_reason",
]


def _fmt_dt(value) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def write_rows(path: str | Path, rows: list[dict]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in COLUMNS})
    return p


def run_path(outdir: str | Path = "artifacts", suffix: str = "jobs") -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M")
    return Path(outdir) / f"{suffix}-{ts}.csv"


def _age_hours(posted_at) -> float | None:
    if not posted_at:
        return None
    try:
        dt = datetime.fromisoformat(str(posted_at))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return round((datetime.now(timezone.utc) - dt).total_seconds() / 3600, 1)
    except (TypeError, ValueError):
        return None


def rows_from_queued(queued) -> list[dict]:
    out = []
    for r in queued:
        out.append({
            "tier": r["tier"],
            "score": r["score"],
            "title": r["title"],
            "company": r["company"],
            "location": r["location"],
            "remote_scope": r["remote_scope"],
            "seniority": r["seniority_band"],
            "function": r["function"],
            "domain": r["domain"],
            "pay_min": r["salary_min"],
            "pay_max": r["salary_max"],
            "pay_currency": r["salary_currency"],
            "pay_period": r["salary_period"],
            "pay_basis": r["salary_basis"],
            "source": r["source"],
            "posted_at": _fmt_dt(r["posted_at"]),
            "age_hours": _age_hours(r["posted_at"]),
            "apply_url": r["apply_url"],
            "url": r["url"],
            "quality": r["job_quality"],
            "pay_verdict": r["pay_verdict"],
        })
    return out
