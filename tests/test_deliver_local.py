"""Delivery formatting tests — no network, no token."""
from jobpipeline import deliver


def row(**kw):
    base = {
        "title": "AI Trainer", "company": "Scale AI", "location": "Worldwide",
        "score": 61.2, "apply_url": "https://boards.greenhouse.io/x/1",
        "url": "", "reason": "function: ai training annotation",
        "source": "greenhouse", "salary_min": 3000, "salary_max": 4500,
        "salary_currency": "USD", "salary_period": "month", "posted_at": None,
        "tier": "A",
    }
    base.update(kw)
    return base


def test_card_escapes_html_and_has_apply_link():
    card = deliver.format_card(row(title="Ops <Manager> & Co"), 1)
    assert "Ops &lt;Manager&gt; &amp; Co" in card
    assert 'href="https://boards.greenhouse.io/x/1"' in card
    assert "USD 3,000–4,500/month" in card


def test_digest_header_counts_actual_cards():
    chunks = deliver.build_digest([row(), row(title="Data Annotator")], 9)
    assert len(chunks) == 1
    assert "2 strong matches" in chunks[0]
    assert "9 total matches today" in chunks[0]


def test_digest_splits_long_messages():
    rows = [row(title="Customer Success Manager " + "x" * 300) for _ in range(40)]
    chunks = deliver.build_digest(rows, total_matches=len(rows))
    assert len(chunks) > 1
    assert all(len(chunk) <= deliver.MAX_LEN + 400 for chunk in chunks)


def test_empty_digest_sends_nothing():
    assert deliver.build_digest([], 0) == []
