"""Export tracked applications to XLSX (used by /export and the dashboard)."""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

from db import SessionLocal
from models import Job, UserJob

EXPORT_DIR = Path(__file__).resolve().parent / "data" / "exports"
EXPORT_DIR.mkdir(parents=True, exist_ok=True)


def build_xlsx(user_id: int) -> str | None:
    with SessionLocal() as s:
        rows = (
            s.query(UserJob, Job)
            .join(Job, UserJob.job_id == Job.id)
            .filter(UserJob.user_id == user_id)
            .order_by(UserJob.id.desc())
            .all()
        )
        if not rows:
            return None
        wb = Workbook()
        ws = wb.active
        ws.title = "Applications"
        headers = ["State", "Title", "Company", "Location", "Match", "Salary",
                   "Applied At", "URL"]
        ws.append(headers)
        for uj, job in rows:
            salary = f"{job.salary_min or ''}-{job.salary_max or ''} {job.salary_currency or ''}".strip("- ")
            ws.append([
                uj.state, job.title, job.company, job.location or "",
                uj.match_score or "", salary,
                uj.acted_at.isoformat() if uj.acted_at else "",
                job.url,
            ])
        path = EXPORT_DIR / f"applications_u{user_id}.xlsx"
        wb.save(path)
        return str(path)
