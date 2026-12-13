"""Gate stack tests — ordered gates + reject reasons + tiers."""
from datetime import datetime, timedelta, timezone

import pytest

from jobpipeline import criteria as criteria_mod
from jobpipeline.gates import evaluate
from jobpipeline.models import Job
from jobpipeline.pay import Salary
from jobpipeline.taxonomy import Taxonomy


@pytest.fixture(scope="module")
def crit():
    return criteria_mod.load()


@pytest.fixture(scope="module")
def tax():
    return Taxonomy()


def make_job(**kw):
    now = datetime.now(timezone.utc)
    base = dict(
        title="AI Trainer",
        company="Scale AI",
        url="https://boards.greenhouse.io/scaleai/jobs/123",
        source="greenhouse",
        location="Worldwide",
        is_remote=True,
        description=("We are hiring an AI trainer to work on RLHF, data annotation, "
                     "model evaluation and red teaming. 5+ years of experience in "
                     "quality operations, annotation or customer success is a plus. "
                     "You will collaborate with stakeholders and document processes. "
                     "This is a fully remote worldwide role with flexible hours. " * 3),
        posted_at=now - timedelta(hours=6),
        salary=Salary(3000, 4500, "USD", "month", "gross"),
    )
    base.update(kw)
    return Job(**base)


def test_ai_trainer_passes_and_is_tier_a(crit, tax):
    out = evaluate(make_job(), crit, tax)
    assert out.accepted, (out.stage, out.reason)
    assert out.parsed.function == "ai_training_annotation"
    assert out.tier in ("A", "B")


def test_junior_rejected_at_seniority(crit, tax):
    out = evaluate(make_job(title="Junior Data Annotator"), crit, tax)
    assert not out.accepted
    assert out.stage == "seniority"


def test_under_years_rejected_at_seniority(crit, tax):
    desc = make_job().description + " 1-2 years of experience required."
    out = evaluate(make_job(description=desc), crit, tax)
    assert not out.accepted and out.stage == "seniority"
    assert out.reason == "under_band_years"


def test_non_target_function_rejected(crit, tax):
    # data_engineering is now aspirational (learning interest), so it passes gate with boost.
    # Use a truly out-of-scope function: data scientist (in anti_functions).
    out = evaluate(make_job(title="Senior Data Scientist"), crit, tax)
    assert not out.accepted and out.stage == "function"


def test_country_pinned_remote_rejected(crit, tax):
    out = evaluate(make_job(location="United States", is_remote=True), crit, tax)
    assert not out.accepted and out.stage == "geo"
    assert out.reason == "geo:country_pinned"


def test_unverifiable_remote_rejected(crit, tax):
    bare = ("We are hiring an AI trainer to work on RLHF, data annotation and model "
            "evaluation. You will collaborate with stakeholders and document processes. "
            "This role is remote. " * 6)
    out = evaluate(make_job(location="Remote", is_remote=True, description=bare),
                   crit, tax)
    assert not out.accepted and out.stage == "geo"
    assert out.reason == "geo:unverifiable_remote"


def test_india_remote_passes(crit, tax):
    out = evaluate(make_job(location="Remote, India", is_remote=True,
                            salary=Salary(140000, 180000, "INR", "month", "ctc")),
                   crit, tax)
    assert out.accepted, (out.stage, out.reason)
    assert out.lane == "india_remote"


def test_pay_below_min_rejected(crit, tax):
    out = evaluate(make_job(salary=Salary(60000, 90000, "INR", "month", "take_home")),
                   crit, tax)
    assert not out.accepted and out.stage == "pay"
    assert out.reason == "below_min"


def test_negative_keyword_rejected(crit, tax):
    # "commission only" is both a scam signal and a negative keyword; either
    # rejection is correct, as long as it never reaches the queue.
    out = evaluate(make_job(description=make_job().description + " commission only"),
                   crit, tax)
    assert not out.accepted and out.stage in ("negative", "quality")


def test_stale_job_rejected(crit, tax):
    # hard_max_age_days is now 60; use 70 days to trigger rejection
    old = datetime.now(timezone.utc) - timedelta(days=70)
    out = evaluate(make_job(posted_at=old), crit, tax)
    assert not out.accepted and out.stage == "freshness"


def test_scam_quality_rejected(crit, tax):
    out = evaluate(make_job(description="Registration fee required. " * 20), crit, tax)
    assert not out.accepted and out.stage in ("quality", "negative")
