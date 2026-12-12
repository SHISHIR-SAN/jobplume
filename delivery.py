"""Delivery: send job alerts + tailored PDF over Telegram via the raw Bot API.

Used by the worker (which may run as a separate systemd-timer process), so it talks
HTTP directly rather than sharing a python-telegram-bot Application object.
"""
from __future__ import annotations

import re

import requests

from config import PUBLIC_BASE_URL, TELEGRAM_BOT_TOKEN

API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}" if TELEGRAM_BOT_TOKEN else ""


def _clean_reason(reason: str) -> str:
    """Strip internal plumbing (e.g. '[groq]') from score reasons before users see them."""
    out = re.sub(r"(?:^|\s)\[[A-Za-z][A-Za-z0-9_\-]*\]\s*", " ", str(reason)).strip()
    return out or str(reason).strip()


def _kb(user_job_id: int, apply_url: str = "", miniapp_url: str = ""):
    base = f"act"
    buttons_row1 = [
        {"text": "💾 Save", "callback_data": f"{base}:save:{user_job_id}"},
        {"text": "✅ Applied", "callback_data": f"{base}:applied:{user_job_id}"},
        {"text": "👎 Not for me", "callback_data": f"{base}:skip:{user_job_id}"},
    ]
    buttons_row2 = []
    if apply_url:
        buttons_row2.append({"text": "🚀 Apply ↗", "url": apply_url})
    if miniapp_url:
        buttons_row2.append({"text": "📱 Dashboard", "web_app": {"url": miniapp_url}})
    kb = {"inline_keyboard": [buttons_row1]}
    if buttons_row2:
        kb["inline_keyboard"].append(buttons_row2)
    return kb


def _apply_button_url(user_job_id: int, job_url: str) -> str:
    """Route through the /r/ gateway when the web app is publicly reachable:
    clicks get logged as Events and affiliate params can be appended. Without
    a public base URL, link straight to the posting (keyless fallback).
    Returns empty string if no valid URL — caller must handle this."""
    if PUBLIC_BASE_URL:
        return f"{PUBLIC_BASE_URL}/r/{user_job_id}"
    if job_url and job_url.strip():
        return job_url.strip()
    return ""


def send_job_alert(chat_id: str, job, score: float, reason: str, pdf_path: str | None,
                   user_job_id: int, job_url: str, recency: str = "", source: str = "") -> str | None:
    if not TELEGRAM_BOT_TOKEN:
        return None
    apply_url = _apply_button_url(user_job_id, job_url)
    # Telegram Mini Apps require HTTPS — only add Dashboard button when available
    miniapp_url = f"{PUBLIC_BASE_URL}/app" if PUBLIC_BASE_URL and PUBLIC_BASE_URL.startswith("https://") else ""
    kb = _kb(user_job_id, apply_url=apply_url, miniapp_url=miniapp_url)
    src = source or getattr(job, "source", "") or ""
    text = (
        f"🔎 *{_esc(job.title)}*\n"
        f"🏢 {_esc(job.company)}  •  📍 {_esc(job.location or 'N/A')}\n"
        f"🌐 {_esc(src)}\n"
        f"🤖 Match: *{score:.0f}/100* — {_esc(_clean_reason(reason))}\n"
        + (f"📅 {_esc(recency)}\n" if recency else "")
        + (f"💰 {job.salary_min}–{job.salary_max} {job.salary_currency}\n" if job.salary_min else "")
    )
    msg_id = None
    try:
        # Tier 1: Markdown + inline-keyboard buttons (Apply / Dashboard).
        r = requests.post(f"{API}/sendMessage", json={
            "chat_id": chat_id, "text": text, "parse_mode": "Markdown",
            "reply_markup": kb,
        }, timeout=15)
        if r.ok:
            msg_id = r.json().get("result", {}).get("message_id")
        else:
            desc = r.json().get("description", "") if r.content else ""
            print(f"⚠️ Telegram sendMessage (md+buttons) {r.status_code}: {desc}")
            # Tier 2: plain text + buttons (Markdown parse failure).
            r2 = requests.post(f"{API}/sendMessage", json={
                "chat_id": chat_id, "text": text.replace("*", ""),
                "reply_markup": kb,
            }, timeout=15)
            if r2.ok:
                msg_id = r2.json().get("result", {}).get("message_id")
            else:
                desc2 = r2.json().get("description", "") if r2.content else ""
                print(f"⚠️ Telegram sendMessage (plain+buttons) {r2.status_code}: {desc2}")
                # Tier 3: plain text, NO buttons — guarantees the card text still
                # reaches the user even if an inline-keyboard button URL is being
                # silently rejected by Telegram (the header-only-digest failure mode).
                r3 = requests.post(f"{API}/sendMessage", json={
                    "chat_id": chat_id, "text": text.replace("*", ""),
                }, timeout=15)
                if r3.ok:
                    msg_id = r3.json().get("result", {}).get("message_id")
                else:
                    desc3 = r3.json().get("description", "") if r3.content else ""
                    print(f"⚠️ Telegram sendMessage (plain) {r3.status_code}: {desc3}")
    except Exception as e:
        print(f"⚠️ Telegram sendMessage error: {e}")
        return None

    # Only send PDF if the text message was delivered successfully
    if msg_id and pdf_path:
        try:
            with open(pdf_path, "rb") as f:
                requests.post(f"{API}/sendDocument", data={
                    "chat_id": chat_id, "caption": "Tailored resume (truth-locked)"
                }, files={"document": f}, timeout=30)
        except Exception as e:
            print(f"⚠️ Telegram sendDocument error: {e}")
            # Don't fail the whole alert — text was delivered, PDF is nice-to-have

    return str(msg_id) if msg_id else None


def send_text(chat_id: str, text: str) -> None:
    if not TELEGRAM_BOT_TOKEN:
        return
    try:
        r = requests.post(f"{API}/sendMessage", json={"chat_id": chat_id, "text": text,
                                                   "parse_mode": "Markdown"}, timeout=15)
        if not r.ok:
            # Markdown failed — retry as plain text
            requests.post(f"{API}/sendMessage", json={"chat_id": chat_id,
                                                      "text": text.replace("*", "")}, timeout=15)
    except Exception as e:
        print(f"⚠️ Telegram text error: {e}")


def _esc(s: str) -> str:
    return (str(s).replace("*", "\\*").replace("_", "\\_").replace("`", "\\`")
            .replace("[", "\\[").replace("]", "\\]"))
