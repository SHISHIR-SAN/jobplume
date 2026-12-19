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


def test_india_onsite_is_allowed():
    # An explicit India office location is an onsite role the operator can take.
    # It must not be rejected for lacking a "remote" keyword: that bug silently
    # dropped every India office job.
    info = classify(make(location="Bengaluru, India", is_remote=False))
    lane, reason = lane_for(info, criteria_mod.load())
    assert lane == "india_onsite" and reason is None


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


# --- regression guards for the first real digest ---------------------------
# ATS feeds often ship a city + state/country and a JD that says "fully
# remote". Those must stay country-pinned, not become "worldwide".

def test_bogota_colombia_is_country_pinned():
    info = classify(make(location="Bogotá, Colombia", is_remote=True,
                         description="This is a fully remote role."))
    assert info.country == "CO"
    assert lane_for(info, criteria_mod.load())[1] == "geo:country_pinned"


def test_new_york_state_suffix_is_us_without_country_name():
    info = classify(make(location="New York, NY", is_remote=True,
                         description="Fully remote. Work from anywhere in your state."))
    assert info.country == "US"
    assert lane_for(info, criteria_mod.load())[1] == "geo:country_pinned"


def test_washington_dc_is_us():
    info = classify(make(location="Washington, DC", is_remote=True,
                         description="Remote-first team."))
    assert info.country == "US"


def test_india_city_with_in_suffix_is_not_indiana():
    info = classify(make(location="Pune, IN", is_remote=True))
    assert info.country == "IN"


def test_fully_remote_alone_is_not_worldwide():
    info = classify(make(location="Remote", is_remote=True,
                         description="This is a fully remote position."))
    assert info.scope == "unknown"
    assert lane_for(info, criteria_mod.load())[1] == "geo:unverifiable_remote"


def test_work_from_anywhere_in_world_promotes_to_worldwide():
    info = classify(make(location="Remote", is_remote=True,
                         description="You may work from anywhere in the world."))
    assert info.scope == "worldwide"
    assert lane_for(info, criteria_mod.load()) == ("global_remote", None)


def test_us_only_restriction_in_description_pins_country():
    info = classify(make(location="Remote", is_remote=True,
                         description="Must be based in the United States."))
    assert info.country == "US"
    assert lane_for(info, criteria_mod.load())[1] == "geo:country_pinned"


def test_authorized_to_work_in_us_pins_country():
    info = classify(make(location="Remote", is_remote=True,
                         description="Candidates must be authorized to work in the US."))
    assert info.country == "US"


def test_incidental_us_mention_does_not_pin():
    info = classify(make(location="Remote", is_remote=True,
                         description="We have customers in the US and Europe."))
    assert info.country is None


def test_toronto_province_suffix_is_canada():
    info = classify(make(location="Toronto, ON", is_remote=True))
    assert info.country == "CA"
    assert lane_for(info, criteria_mod.load())[1] == "geo:country_pinned"


def test_bare_remote_from_trusted_remote_board_is_allowed():
    # Remote-only boards sometimes omit country/worldwide text. Country-pinned
    # rows are already rejected above, so an unpinned remote row is usable.
    job = make(location="Remote", is_remote=True, source="weworkremotely",
               description="Customer support role, fully remote.")
    info = classify(job)
    assert lane_for(info, criteria_mod.load()) == ("global_remote", None)


def test_bare_remote_from_aggregator_stays_unverifiable():
    job = make(location="Remote", is_remote=True, source="jobspy",
               description="Customer support role, fully remote.")
    info = classify(job)
    assert lane_for(info, criteria_mod.load())[1] == "geo:unverifiable_remote"


def test_country_pinned_remote_from_trusted_board_still_rejected():
    # Trust must not override an explicit country pin (e.g. "Remote, US").
    job = make(location="Remote, US", is_remote=True, source="remotive")
    info = classify(job)
    assert lane_for(info, criteria_mod.load())[1] == "geo:country_pinned"
