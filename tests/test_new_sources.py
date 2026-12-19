"""Offline tests for the newer keyless sources (no network)."""
from datetime import date

from jobpipeline import criteria as criteria_mod
from jobpipeline.sources.bamboohr import BambooHRSource
from jobpipeline.sources.registry import source_names
from jobpipeline.sources.workable import WorkableSource, _queries, _term
from jobpipeline.sources.weworkremotely import _location, _split_title


def test_registry_includes_new_sources():
    names = source_names(criteria_mod.load())
    assert {"workable", "bamboohr", "weworkremotely", "foundit",
            "timesjobs"} <= set(names)


def test_workable_queries_cover_every_primary_function():
    crit = criteria_mod.load()
    queries = _queries(crit, 40)
    phrases = {p for p, _ in queries}
    for fn in crit.primary_functions:
        expected = _term(fn, date.today().toordinal())
        assert expected in phrases, f"{fn} missing from query matrix"
    # Both India and at least one Gulf location appear in a 40-query run.
    locs = {loc for _, loc in queries}
    assert "India" in locs
    assert locs & {"United Arab Emirates", "Saudi Arabia", "Qatar", "Kuwait",
                   "Bahrain", "Oman"}


def test_workable_maps_location_country_and_remote():
    raw = {
        "title": "AI Trainer",
        "company": {"title": "Acme AI"},
        "url": "https://jobs.workable.com/view/x/ai-trainer",
        "id": "abc",
        "location": {"city": "Dubai", "subregion": "Dubai",
                     "countryName": "United Arab Emirates"},
        "locations": ["Dubai, Dubai, United Arab Emirates"],
        "workplace": "remote",
        "description": "<p>Train models. Salary AED 12,000 per month.</p>",
        "requirementsSection": "",
        "benefitsSection": "",
        "created": "2026-12-01T00:00:00Z",
    }
    job = WorkableSource()._to_job(raw)
    assert job is not None
    assert job.country_code == "AE"
    assert job.is_remote is True
    assert "Dubai" in (job.location or "")
    assert "Train models" in job.description
    assert job.salary is not None and job.salary.currency == "AED"


def test_workable_hybrid_marks_description():
    raw = {
        "title": "Operations Executive",
        "company": {"title": "Acme"},
        "url": "https://jobs.workable.com/view/x/ops",
        "location": {"city": "Bengaluru", "countryName": "India"},
        "locations": ["Bengaluru, India"],
        "workplace": "hybrid",
        "description": "<p>Join the team.</p>",
    }
    job = WorkableSource()._to_job(raw)
    assert job is not None and job.is_remote is False
    assert "hybrid" in job.description.lower()


def test_bamboohr_parse_and_location_text():
    payload = {"result": [{
        "id": "111",
        "jobOpeningName": "Customer Support Associate",
        "location": {"city": "Chennai", "state": "Tamil Nadu"},
        "atsLocation": {"country": "India", "city": None, "state": None},
        "isRemote": False,
    }]}
    src = BambooHRSource()
    items = src._parse("acme", payload)
    assert items[0]["_location"] == "Chennai, Tamil Nadu, India"
    job = src._to_job("acme", items[0])
    assert job is not None and job.country_code == "IN"
    assert job.url == "https://acme.bamboohr.com/careers/111"


def test_wwr_title_split_and_region():
    assert _split_title("Flag Theory: Customer Onboarding") == (
        "Flag Theory", "Customer Onboarding")
    assert _split_title("No colon here") == ("We Work Remotely", "No colon here")
    assert _location("Anywhere in the World") == ("Worldwide", None)
    loc, cc = _location("USA Only")
    assert cc == "US" and loc
    loc, cc = _location("Asia Only")
    assert cc is None


def test_priority_slugs_are_merged_before_rotation():
    from jobpipeline.sources.ats import priority_slugs, with_priority

    assert "scaleai" in priority_slugs("greenhouse")
    assert any(s.startswith("centific|") for s in priority_slugs("workday"))
    out = with_priority(["a", "b", "c"], ["target"], budget=2, salt="t")
    assert out[0] == "target"
    assert len(out) == 2


def test_foundit_mapping_and_salary():
    from jobpipeline.sources.foundit import FounditSource, _queries, _salary, _url

    raw = {
        "jobId": 70254754,
        "title": "AI Trainer",
        "companyName": "Acme AI",
        "locations": "Bengaluru, India",
        "createdAt": 1797096216000,
        "applyUrl": "https://www.foundit.in/job/ai-trainer-acme-70254754",
        "minimumSalary": {"currency": "INR", "absoluteValue": 600000},
        "maximumSalary": {"currency": "INR", "absoluteValue": 900000},
        "functions": ["Data Annotation"],
        "skills": "data-annotation, rlhf",
        "exp": "2-4 Years",
    }
    job = FounditSource()._to_job(raw)
    assert job is not None
    assert job.country_code == "IN"
    assert job.is_remote is False
    assert job.posted_at is not None
    assert job.salary is not None and job.salary.currency == "INR"
    assert (job.salary.min, job.salary.max) == (600000, 900000)
    assert "Skills: data-annotation" in job.description
    # zero salary means unknown, not zero pay
    assert _salary({"minimumSalary": {"absoluteValue": 0},
                    "maximumSalary": {"absoluteValue": 0}}) is None
    # jdUrl fallback is made absolute
    assert _url({"jdUrl": "/job/x-1"}) == "https://www.foundit.in/job/x-1"


def test_foundit_queries_cover_primary_functions():
    from jobpipeline.sources.foundit import _queries as foundit_queries

    crit = criteria_mod.load()
    queries = foundit_queries(crit, 60)
    assert "India" not in queries  # locations are implicit
    assert len(queries) == len(set(queries))
    assert len(queries) >= len(crit.primary_functions)


def test_foundit_remote_detection():
    from jobpipeline.sources.foundit import FounditSource

    job = FounditSource()._to_job({
        "jobId": 1, "title": "Customer Support (Work From Home)",
        "companyName": "X", "locations": "India",
        "applyUrl": "https://x/1",
    })
    assert job is not None and job.is_remote is True


def test_timesjobs_mapping_and_salary():
    from jobpipeline.sources.timesjobs import TimesJobsSource, _salary

    raw = {
        "jobId": "81411240",
        "title": "Quality Analyst",
        "company": "Acme",
        "location": "Bengaluru",
        "jobType": "On-site",
        "jobDetailUrl": "https://www.timesjobs.com/job-detail/qa-acme-1",
        "postDate": "2026-12-11",
        "lowSalary": 400000,
        "highSalary": 800000,
        "currency": "INR",
        "skills": "Quality Assurance, SQL",
        "jobFunction": "IT Software",
        "experienceFrom": 2,
        "experienceTo": 5,
    }
    job = TimesJobsSource()._to_job(raw, country_code="IN")
    assert job is not None
    assert job.country_code == "IN"
    assert job.is_remote is False
    assert job.posted_at is not None
    assert job.salary is not None
    assert (job.salary.min, job.salary.max) == (400000, 800000)
    assert "Skills: Quality Assurance" in job.description

    # -1 means "not disclosed", not negative pay.
    assert _salary({"lowSalary": -1, "highSalary": -1}) is None
    # Only one bound present still yields a salary.
    one = _salary({"lowSalary": 600000, "highSalary": -1, "currency": "INR"})
    assert one is not None and one.min == 600000 and one.max is None


def test_timesjobs_remote_and_gulf_country():
    from jobpipeline.sources.timesjobs import TimesJobsSource

    remote = TimesJobsSource()._to_job({
        "jobId": "1", "title": "Customer Support Associate",
        "company": "X", "location": "India", "jobType": "WFH",
        "jobDetailUrl": "https://x/1",
    }, country_code="IN")
    assert remote is not None and remote.is_remote is True

    gulf = TimesJobsSource()._to_job({
        "jobId": "2", "title": "Operations Executive",
        "company": "Y", "location": "Dubai", "jobType": "On-site",
        "jobDetailUrl": "https://x/2",
    }, country_code="AE")
    assert gulf is not None
    assert gulf.country_code == "AE" and gulf.is_remote is False


def test_timesjobs_query_plan_covers_primary_and_gulf():
    from jobpipeline.sources.timesjobs import _query_plan

    crit = criteria_mod.load()
    plan = _query_plan(crit, 40)
    assert len(plan) == 40
    locations = {loc for _, loc, _ in plan}
    assert "India" in locations
    assert locations & {"Dubai", "Abu Dhabi", "Sharjah"}
    # Every primary function is searched before aspirational terms.
    phrases = {term for term, _, _ in plan}
    for fn in crit.primary_functions[:10]:
        from jobpipeline.sources.timesjobs import _term
        assert _term(fn, date.today().toordinal()) in phrases
