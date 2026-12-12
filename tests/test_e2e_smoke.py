"""End-to-end smoke test of the delivery boundary.

Drives worker.deliver_digest against the queued_profile fixture and asserts the
full contract at the Telegram boundary: every QUEUED job is delivered, the number
of card messages equals the digest header's announced count, and every Apply
button routes through the public /r/ gateway (never the :8000 dev port).
"""
from __future__ import annotations

import re

import delivery
import worker


class _FakeResp:
    def __init__(self, msg_id=1):
        self.ok = True
        self.status_code = 200
        self.content = b'{"ok":true}'
        self._msg_id = msg_id

    def json(self):
        return {"ok": True, "result": {"message_id": self._msg_id}}


def test_e2e_delivery_boundary(session, queued_profile, monkeypatch):
    u, p = queued_profile

    cards: list[dict] = []   # each: {"text", "apply_url"}
    headers: list[str] = []  # digest header texts (no reply_markup)

    def fake_post(url, json=None, timeout=15, **kw):
        payload = json or {}
        text = payload.get("text", "")
        markup = payload.get("reply_markup")
        if markup:
            apply_url = None
            for row in markup.get("inline_keyboard", []):
                for btn in row:
                    if btn.get("text", "").startswith("🚀 Apply"):
                        apply_url = btn.get("url", "")
            cards.append({"text": text, "apply_url": apply_url})
        else:
            headers.append(text)
        return _FakeResp()

    # Make the real delivery.send_job_alert proceed and let Telegram "accept"
    # every send (tier-1 markdown+buttons always returns ok).
    monkeypatch.setattr(delivery, "TELEGRAM_BOT_TOKEN", "dummy")
    monkeypatch.setattr(delivery, "API", "https://api.telegram.org/botdummy")
    monkeypatch.setattr(delivery, "PUBLIC_BASE_URL", "https://api.jobplume.com")
    monkeypatch.setattr(delivery.requests, "post", fake_post)

    import models
    delivered, _ = worker.deliver_digest(session, u, p)

    # (a) every QUEUED job transitioned to DELIVERED
    states = {uj.state for uj in session.query(models.UserJob)}
    assert states == {"DELIVERED"}, states

    # (b) number of card messages actually sent == header's announced count
    assert headers, "digest header should be sent"
    m = re.search(r"top (\d+) matches", headers[-1])
    assert m, f"header missing count: {headers[-1]!r}"
    announced = int(m.group(1))
    assert announced == delivered == len(cards), (announced, delivered, len(cards))

    # (c) every Apply button URL routes through the public /r/ gateway
    assert cards, "no cards were sent"
    for card in cards:
        assert card["apply_url"], f"card missing Apply button: {card['text']!r}"
        assert card["apply_url"].startswith("https://api.jobplume.com/r/"), card["apply_url"]
        assert ":8000" not in card["apply_url"], card["apply_url"]


def test_resend_recent_delivered_requeues_and_redelivers(session, queued_profile, monkeypatch):
    """/resend should recover jobs a prior digest marked DELIVERED but dropped."""
    u, p = queued_profile
    monkeypatch.setattr(delivery, "TELEGRAM_BOT_TOKEN", "dummy")
    calls = {"n": 0}

    def fake_post(url, json=None, timeout=15, **kw):
        calls["n"] += 1
        return _FakeResp(msg_id=1000 + calls["n"])

    monkeypatch.setattr(delivery.requests, "post", fake_post)

    from models import UserJob

    # Simulate a prior digest: the queued jobs are already marked DELIVERED.
    for uj in session.query(UserJob).filter_by(user_id=u.id, state="QUEUED").all():
        uj.state = "DELIVERED"
    session.commit()

    delivered_ids = [uj.id for uj in
                     session.query(UserJob).filter_by(user_id=u.id, state="DELIVERED").all()]
    assert delivered_ids, "fixture should have delivered jobs to recover"

    delivered = worker.resend_recent_delivered(session, u.id)
    assert isinstance(delivered, int)
    assert delivered >= 1, "re-send should re-deliver the recovered jobs"

    # None of the recovered jobs should be stuck QUEUED after re-delivery.
    stuck = session.query(UserJob).filter(
        UserJob.id.in_(delivered_ids), UserJob.state == "QUEUED").count()
    assert stuck == 0, "recovered jobs must be re-delivered, not left queued"

    # The cards were actually sent (delivery boundary exercised).
    assert calls["n"] >= delivered
