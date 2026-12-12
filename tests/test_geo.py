"""Geo-match regression tests.

Bug: an Indonesia/India-targeting user received remote jobs pinned to Spain
(and remote jobs with no resolvable country at all). These tests lock the
desired geo behavior.
"""
from __future__ import annotations

import json

import worker
from models import Job, Profile


def make_profile(countries, remote_ok=True):
    return Profile(countries=json.dumps(list(countries)), remote_ok=remote_ok)


def make_job(location=None, cc=None, remote=False, desc="", title="Software Engineer"):
    return Job(
        title=title,
        company="Acme",
        company_norm="acme",
        dedup_key=title,
        location=location,
        country_code=cc,
        is_remote=remote,
        description=desc,
        url="https://example.com/job",
        source="test",
    )


def test_remote_job_with_no_country_signal_rejected():
    # The Spain leak: remote job whose location is just "Remote" and country is
    # unknown — nothing pins it to the user's targets, so it must be rejected.
    profile = make_profile(["ID", "IN"])
    job = make_job(
        location="Remote",
        cc=None,
        remote=True,
        desc="Senior Backend Engineer\nRemote\nJoin our Barcelona team.",
    )
    assert worker._geo_ok(profile, job) is False


def test_remote_job_pinned_to_offtarget_country_rejected():
    profile = make_profile(["ID", "IN"])
    job = make_job(location="Madrid, Spain", cc="ES", remote=True, desc="Remote")
    assert worker._geo_ok(profile, job) is False


def test_remote_job_pinned_to_target_country_accepted():
    profile = make_profile(["ID", "IN"])
    job = make_job(location="Jakarta, Indonesia", cc="ID", remote=True, desc="Remote")
    assert worker._geo_ok(profile, job) is True


def test_global_remote_job_accepted():
    profile = make_profile(["ID", "IN"])
    job = make_job(
        location="Remote",
        cc=None,
        remote=True,
        desc="Fully remote — work from anywhere in the world.",
    )
    assert worker._geo_ok(profile, job) is True


def test_remote_worldwide_with_offtarget_cc_accepted():
    profile = make_profile(["ID", "IN"])
    job = make_job(location="Remote", cc="US", remote=True, desc="Fully remote, worldwide.")
    assert worker._geo_ok(profile, job) is True


def test_nonremote_offtarget_job_rejected():
    profile = make_profile(["ID", "IN"])
    job = make_job(location="Barcelona", cc="ES", remote=False, desc="Onsite")
    assert worker._geo_ok(profile, job) is False


def test_explicit_restriction_offtarget_rejected():
    profile = make_profile(["ID", "IN"])
    job = make_job(location="Remote", cc=None, remote=True,
                   desc="Must be based in Germany. Fully remote role.")
    assert worker._geo_ok(profile, job) is False


def test_explicit_remote_location_restriction_offtarget_rejected():
    profile = make_profile(["ID", "IN"])
    job = make_job(location="Remote (US)", cc=None, remote=True, desc="Remote")
    assert worker._geo_ok(profile, job) is False