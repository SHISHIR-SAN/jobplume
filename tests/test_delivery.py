"""Digest delivery regression tests.

Bug: the digest header announced N matches ("top 5 matches") while Telegram
actually delivered a smaller number because some per-job sends failed. The
announcement must reflect real deliveries.
"""
from __future__ import annotations

import worker


def test_announced_count_matches_delivered(session, queued_profile, monkeypatch):
    u, p = queued_profile

    sent_headers = []
    attempts = []
    fail_after = 1  # only the first alert send succeeds

    def fake_text(chat_id, text, **kw):
        sent_headers.append(text)

    def fake_alert(chat_id, job, score, reason, pdf_path, user_job_id, job_url,
                   recency="", source="", **kw):
        attempts.append(user_job_id)
        if len(attempts) > fail_after:
            return None  # Telegram failed to deliver this one
        return f"m{len(attempts)}"

    monkeypatch.setattr(worker, "send_text", fake_text)
    monkeypatch.setattr(worker, "send_job_alert", fake_alert)

    delivered, _ = worker.deliver_digest(session, u, p)

    assert delivered == 1
    assert len(attempts) == 3
    assert sent_headers, "a digest header should be sent"
    assert "top 1 matches" in sent_headers[-1]

    states = {uj.state for uj in session.query(__import__("models", fromlist=["UserJob"]).UserJob)}
    assert "DELIVERED" in states
    assert "QUEUED" in states


def test_all_alerts_fail_sends_no_misleading_header(session, queued_profile, monkeypatch):
    u, p = queued_profile
    sent_headers = []

    def fake_text(chat_id, text, **kw):
        sent_headers.append(text)

    def fake_alert(chat_id, *a, **kw):
        return None  # Telegram failed every send

    monkeypatch.setattr(worker, "send_text", fake_text)
    monkeypatch.setattr(worker, "send_job_alert", fake_alert)

    delivered, _ = worker.deliver_digest(session, u, p)

    assert delivered == 0
    assert sent_headers == []
    states = {uj.state for uj in session.query(__import__("models", fromlist=["UserJob"]).UserJob)}
    assert states == {"QUEUED"}


def test_full_delivery_announces_exact_count(session, queued_profile, monkeypatch):
    u, p = queued_profile
    sent_headers = []

    def fake_text(chat_id, text, **kw):
        sent_headers.append(text)

    def fake_alert(chat_id, *a, **kw):
        return "m1"

    monkeypatch.setattr(worker, "send_text", fake_text)
    monkeypatch.setattr(worker, "send_job_alert", fake_alert)

    delivered, _ = worker.deliver_digest(session, u, p)

    assert delivered == 3
    assert sent_headers
    assert "top 3 matches" in sent_headers[-1]
    states = {uj.state for uj in session.query(__import__("models", fromlist=["UserJob"]).UserJob)}
    assert states == {"DELIVERED"}


import json as _json

import delivery


def test_apply_button_uses_public_base_url_gateway(session, queued_profile, monkeypatch):
    # Regression: the Telegram "Apply" button must point at the PUBLIC :443 URL
    # gateway (PUBLIC_BASE_URL), never the :8000 dev port, so Cloudflare can
    # proxy it to the /r/ affiliate redirect. The env override (JSP_PUBLIC_BASE_URL)
    # is what lets the deploy set this without touching the VM config.json.
    monkeypatch.setattr(delivery, "PUBLIC_BASE_URL", "https://api.jobplume.com")
    url = delivery._apply_button_url(123, "https://boards.example.com/job/9")
    assert url == "https://api.jobplume.com/r/123"
    assert ":8000" not in url


def test_digest_sent_event_records_delivered_count(session, queued_profile, monkeypatch):
    u, p = queued_profile
    sent_headers = []

    def fake_text(chat_id, text, **kw):
        sent_headers.append(text)

    def fake_alert(chat_id, *a, **kw):
        return "m1"

    monkeypatch.setattr(worker, "send_text", fake_text)
    monkeypatch.setattr(worker, "send_job_alert", fake_alert)

    worker.deliver_digest(session, u, p)

    import models
    ev = session.query(models.Event).filter_by(type="digest_sent").first()
    assert ev is not None
    payload = _json.loads(ev.payload)
    assert payload["delivered"] == 3


class _FakeResp:
    def __init__(self, ok, status=200, msg_id=None, desc=""):
        self.ok = ok
        self.status_code = status
        self._msg_id = msg_id
        self.content = b"{}"
        self._desc = desc

    def json(self):
        if self._msg_id is not None:
            return {"ok": True, "result": {"message_id": self._msg_id}}
        return {"ok": False, "description": self._desc}


def test_send_job_alert_falls_back_to_plain_text_when_buttons_rejected(
    session, queued_profile, monkeypatch
):
    """Regression for the header-only-digest bug: if Telegram rejects the inline
    keyboard (e.g. an unreachable Apply button URL), send_job_alert must still
    deliver the card as plain text (tier 3) instead of returning None and
    vanishing — otherwise delivered=N but zero cards reach the user."""
    import models

    # delivery.API / TELEGRAM_BOT_TOKEN are computed at import time; ensure the
    # real send_job_alert proceeds past its token guard under test.
    monkeypatch.setattr(delivery, "TELEGRAM_BOT_TOKEN", "dummy")
    monkeypatch.setattr(delivery, "API", "https://api.telegram.org/botdummy")

    calls = []

    def fake_post(url, json=None, timeout=15, **kw):
        payload = json or {}
        has_buttons = "reply_markup" in payload
        calls.append(has_buttons)
        if has_buttons:
            return _FakeResp(False, 400, desc="BUTTON_URL_INVALID")
        return _FakeResp(True, 200, msg_id=777)

    monkeypatch.setattr(delivery.requests, "post", fake_post)

    u, p = queued_profile
    uj = session.query(models.UserJob).filter_by(state="QUEUED").first()
    job = session.get(models.Job, uj.job_id)
    msg_id = delivery.send_job_alert(
        u.telegram_id, job, 80.0, "strong semantic match", None,
        uj.id, job.url, source=job.source,
    )
    assert msg_id == "777"
    assert calls[0] is True   # tier 1: markdown + buttons
    assert calls[1] is True   # tier 2: plain + buttons
    assert calls[2] is False  # tier 3: plain, no buttons -> delivered