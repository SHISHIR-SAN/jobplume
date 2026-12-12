"""Pay model tests — docs/03-design/pay-model.md acceptance cases."""
from jobpipeline import pay


LANE_IN = {"currency": "INR", "period": "month", "basis": "take_home",
           "min": 100000, "max": 250000, "enforce_min": True, "enforce_max": False}
LANE_GLOBAL = {"currency": "USD", "period": "month", "basis": "take_home",
               "min": 2000, "max": 6000, "enforce_min": True, "enforce_max": False}


def test_extract_lpa_range():
    s = pay.extract_salary("₹12–18 LPA")
    assert s is not None
    assert s.currency == "INR" and s.period == "year" and s.basis == "ctc"
    assert s.min == 1_200_000 and s.max == 1_800_000


def test_extract_full_indian_range():
    s = pay.extract_salary("₹12,00,000 - ₹18,00,000 per annum")
    assert s is not None
    assert s.min == 1_200_000 and s.max == 1_800_000


def test_experience_range_is_not_salary():
    assert pay.extract_salary("3-5 years of experience required") is None
    assert pay.extract_salary("5+ years") is None


def test_extract_monthly_and_hourly():
    m = pay.extract_salary("₹1,00,000 per month")
    assert m is not None and m.currency == "INR" and m.period == "month"
    assert m.min == 100_000
    h = pay.extract_salary("$25 per hour")
    assert h is not None and h.currency == "USD" and h.period == "hour"
    assert h.min == 25


def test_below_min():
    s = pay.Salary(60_000, 90_000, "INR", "month", "take_home")
    v = pay.evaluate(s, "india_onsite", LANE_IN)
    assert v.verdict == "below_min"


def test_interval_overlap_passes():
    s = pay.Salary(90_000, 140_000, "INR", "month", "take_home")
    v = pay.evaluate(s, "india_onsite", LANE_IN)
    assert v.verdict == "pass"


def test_above_max_is_soft_by_default():
    s = pay.Salary(300_000, 400_000, "INR", "month", "take_home")
    v = pay.evaluate(s, "india_onsite", LANE_IN)
    assert v.verdict == "above_max"


def test_above_max_hard_when_enforced():
    lane = dict(LANE_IN, enforce_max=True)
    s = pay.Salary(300_000, 400_000, "INR", "month", "take_home")
    v = pay.evaluate(s, "india_onsite", lane)
    assert v.verdict == "above_max"


def test_ctc_correction_makes_120k_ctc_fail_100k_take_home_floor():
    s = pay.Salary(120_000, 120_000, "INR", "month", "ctc")
    v = pay.evaluate(s, "india_onsite", LANE_IN, ctc_factor=0.75)
    assert v.verdict == "below_min"       # 120k CTC -> 90k take-home


def test_unknown_deprioritized():
    v = pay.evaluate(None, "india_onsite", LANE_IN, unknown_policy="deprioritize")
    assert v.verdict == "unknown"


def test_unknown_rejected_when_policy_says_so():
    v = pay.evaluate(None, "india_onsite", LANE_IN, unknown_policy="reject")
    assert v.verdict == "unknown"


def test_hourly_usd_passes_global_floor():
    s = pay.Salary(25, 25, "USD", "hour", "gross")
    v = pay.evaluate(s, "global_remote", LANE_GLOBAL)
    assert v.verdict == "pass"


def test_usd_monthly_floor():
    s = pay.Salary(1500, 2500, "USD", "month", "gross")
    v = pay.evaluate(s, "global_remote", LANE_GLOBAL)
    assert v.verdict == "pass"
