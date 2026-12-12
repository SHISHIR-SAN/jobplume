"""Geo lane tests — the two-axis market contract.

Regression guards for real bugs: US jobs hiding behind a stray 'Asia' in the JD,
and country mentions inside descriptions overriding the location field.
"""
from jobpipeline import criteria as criteria_mod
from jobpipeline.geo import classify, lane_for
from jobpipeline.models import Job


def make(**kw):
    base = dict(title="Operations Manager", company="Acme",
                url="https://example.com/j/1", source="test",
                location="", is_remote=False, description="")
    base.update(kw)
    return Job(**base)


def test_us_city_is_country_pinned():
    info = classify(make(location="Atlanta, GA, US", is_remote=True))
    assert info.country == "US"
    assert lane_for(info, criteria_mod.load()) == (None, "geo:country_pinned")


def test_remote_us_is_country_pinned():
    info = classify(make(location="Remote, US", is_remote=True))
    assert info.country == "US"
    assert lane_for(info, criteria_mod.load())[1] == "geo:country_pinned"


def test_india_remote_is_lane_b():
    info = classify(make(location="Remote, India", is_remote=True))
    assert info.country == "IN"
    assert lane_for(info, criteria_mod.load()) == ("india_remote", None)


def test_india_onsite_without_wfh_is_rejected():
    info = classify(make(location="Bengaluru, India", is_remote=False))
    lane, reason = lane_for(info, criteria_mod.load())
    assert lane is None and reason == "geo:wfh_signal_missing"


def test_india_hybrid_passes_with_wfh():
    info = classify(make(location="Bengaluru, India", is_remote=False,
                         description="Hybrid role, 3 days in office."))
    assert lane_for(info, criteria_mod.load()) == ("india_onsite", None)


def test_worldwide_passes_lane_a():
    info = classify(make(location="Worldwide", is_remote=True))
    assert info.scope == "worldwide"
    assert lane_for(info, criteria_mod.load()) == ("global_remote", None)


def test_bare_remote_is_unverifiable():
    info = classify(make(location="Remote", is_remote=True))
    assert lane_for(info, criteria_mod.load())[1] == "geo:unverifiable_remote"


def test_india_mentioned_in_jd_does_not_reclassify_us_job():
    # location wins over a description sentence about a team in India
    info = classify(make(location="New York, NY, US", is_remote=True,
                         description="You will partner with our teams in India."))
    assert info.country == "US"


def test_asia_mentioned_in_jd_does_not_make_us_job_apac():
    info = classify(make(location="Tysons, VA, US",
                         description="We support customers across Asia."))
    assert info.region is None
    assert info.country == "US"
