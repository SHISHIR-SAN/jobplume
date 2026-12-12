"""Push-only Telegram delivery. No daemon, no webhook, no callbacks.

Uses HTML parse mode (no Markdown escaping bugs), falls back to plain text, and
splits messages so a large digest never silently vanishes.
"""
from __future__ import annotations

import html
import os
from datetime import datetime, timezone
from pathlib import Path

import requests

from jobpipeline import pay as pay_mod

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
MAX_LEN = 3800


def configured() -> bool:
    return bool(TOKEN and CHAT_ID)


def _send(method: str, payload: dict, files: dict | None = None) -> bool:
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    try:
        r = requests.post(url, data=payload, files=files, timeout=30)
        if r.status_code == 200 and (r.json() or {}).get("ok"):
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def send_text(text: str, chat_id: str | None = None) -> bool:
    if not configured():
        print("[telegram] not configured; would send:\n" + text[:2000])
        return False
    cid = chat_id or CHAT_ID
    if _send("sendMessage", {"chat_id": cid, "text": text,
                             "parse_mode": "HTML", "disable_web_page_preview": "true"}):
        return True
    plain = html.unescape(text)
    return _send("sendMessage", {"chat_id": cid, "text": plain,
                                 "disable_web_page_preview": "true"})


def send_document(path: str | Path, caption: str = "") -> bool:
    if not configured() or not Path(path).exists():
        return False
    with open(path, "rb") as f:
        return _send("sendDocument", {"chat_id": CHAT_ID, "caption": caption[:1000]},
                     files={"document": (Path(path).name, f)})


def _money(row) -> str:
    lo, hi = row["salary_min"], row["salary_max"]
    if lo is None and hi is None:
        return "pay n/a"
    ccy = row["salary_currency"] or ""
    period = row["salary_period"] or "year"
    def fmt(v):
        if v is None:
            return "?"
        return f"{v:,.0f}"
    if lo is not None and hi is not None and lo != hi:
        return f"{ccy} {fmt(lo)}–{fmt(hi)}/{period}"
    return f"{ccy} {fmt(lo if lo is not None else hi)}/{period}"


def _age(row) -> str:
    posted = row["posted_at"]
    if not posted:
        return "age unknown"
    try:
        dt = datetime.fromisoformat(str(posted))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hours = (datetime.now(timezone.utc) - dt).total_seconds() / 3600
        if hours < 1:
            return "just now"
        if hours < 48:
            return f"{int(hours)}h ago"
        return f"{int(hours / 24)}d ago"
    except Exception:  # noqa: BLE001
        return "age unknown"


def format_card(row, idx: int) -> str:
    title = html.escape(row["title"] or "Untitled")
    company = html.escape(row["company"] or "")
    loc = html.escape(row["location"] or "—")
    try:
        scope = row["remote_scope"] or ""
    except (IndexError, KeyError):
        scope = ""
    scope_badge = " · 🌐 worldwide" if scope == "worldwide" else ""
    score = int(round(row["score"] or 0))
    apply_url = html.escape(row["apply_url"] or row["url"] or "")
    reason = html.escape(row["reason"] or "")
    lines = [
        f"<b>{idx}. {title}</b> — {score}",
        f"🏢 {company} · 🌍 {loc}{scope_badge} · 💰 {html.escape(_money(row))}",
        f"🕒 {_age(row)} · via {html.escape(row['source'] or '')}",
    ]
    if reason:
        lines.append(f"<i>{reason}</i>")
    if apply_url:
        lines.append(f'<a href="{apply_url}">🚀 Apply</a>')
    return "\n".join(lines)


def build_digest(rows, total_matches: int) -> list[str]:
    """Return message chunks, header count computed from actual cards."""
    if not rows:
        return []
    header = (f"🌅 <b>{len(rows)} strong match{'es' if len(rows) != 1 else ''}</b>"
              f" — {total_matches} total matches today\n")
    chunks: list[str] = []
    current = header
    for i, row in enumerate(rows, 1):
        card = format_card(row, i) + "\n\n"
        if len(current) + len(card) > MAX_LEN:
            chunks.append(current.rstrip())
            current = ""
        current += card
    if current.strip():
        chunks.append(current.rstrip())
    return chunks


def deliver(rows, total_matches: int, csv_path: str | Path | None = None) -> int:
    chunks = build_digest(rows, total_matches)
    sent = 0
    for chunk in chunks:
        if send_text(chunk):
            sent += 1
    if csv_path:
        send_document(csv_path, caption=f"CSV · {total_matches} matches")
    return sent
