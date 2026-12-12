"""Source helper tests — pure functions, no network."""
from datetime import datetime, timezone

from jobpipeline.sources.base import parse_dt, salary_from_fields, strip_html
from jobpipeline.sources.workday import _human_age, _split


def test_parse_dt_iso_and_z():
    dt = parse_dt("2026-12-07T22:50:39.168Z")
    assert dt is not None and dt.year == 2026 and dt.tzinfo is not None


def test_parse_dt_seconds_and_milliseconds():
    sec = parse_dt(1_700_000_000)
    ms = parse_dt(1_700_000_000_000)
    assert sec == ms
    assert sec is not None and sec.year == 2023


def test_parse_dt_garbage_is_none():
    assert parse_dt("not a date") is None
    assert parse_dt("") is None
    assert parse_dt(None) is None


def test_strip_html_removes_tags_and_entities():
    text = strip_html("<p>Hello&nbsp;<b>world</b></p><script>x</script>")
    assert "Hello" in text and "world" in text
    assert "<" not in text and "script" not in text


def test_salary_from_fields_india_is_ctc():
    s = salary_from_fields(120000, 180000, "INR", "month")
    assert s is not None
    assert s.currency == "INR" and s.period == "month" and s.basis == "ctc"


def test_salary_from_fields_usd_is_gross():
    s = salary_from_fields(3000, 5000, "USD", "month")
    assert s is not None and s.basis == "gross"


def test_salary_from_fields_missing_is_none():
    assert salary_from_fields(None, None, "USD", "year") is None


def test_workday_seed_split():
    assert _split("23andme|wd5|23") == ("23andme", "wd5", "23")
    assert _split("bad-seed") is None
    assert _split("a|b|") is None


def test_workday_human_age():
    now = datetime.now(timezone.utc)
    today = _human_age("Posted Today")
    assert today is not None and abs((today - now).total_seconds()) < 60

    yesterday = _human_age("Posted Yesterday")
    hours = (now - yesterday).total_seconds() / 3600 if yesterday else -1
    assert 23 <= hours <= 25

    seven = _human_age("Posted 7 Days Ago")
    days = (now - seven).total_seconds() / 86400 if seven else -1
    assert 6.9 <= days <= 7.1

    assert _human_age("nonsense") is None
