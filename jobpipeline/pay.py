"""Pay normalization and the interval-overlap gate.

See docs/03-design/pay-model.md. All amounts are converted to the lane's
currency + period + basis before comparison.

Key rules:
  - min is a HARD floor: job_max < lane.min -> below_min
  - max is SOFT by default: job_min > lane.max -> above_max (tier down)
  - comparison is interval overlap, never a point
  - CTC -> take-home via ctc_factor (default 0.75)
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Bundled FX fallback (units of currency per 1 USD). Updated manually; the live
# refresh (frankfurter.app) is optional and never required for correctness.
FX_PER_USD = {
    "USD": 1.0,
    "INR": 87.5,
    "EUR": 0.92,
    "GBP": 0.79,
    "CAD": 1.36,
    "AUD": 1.52,
    "SGD": 1.34,
    "AED": 3.67,
    "SAR": 3.75,
    "QAR": 3.64,
}

HOURS_PER_MONTH = 2080 / 12   # 173.33
DAYS_PER_MONTH = 260 / 12     # 21.67

PERIODS = ("hour", "day", "month", "year")
CURRENCY_SYMBOLS = {"₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}

# CTC/gross -> take-home multipliers by currency. Only CTC is corrected;
# "gross" is treated as already comparable.
CTC_FACTOR_DEFAULT = 0.75


def to_monthly(amount: float, period: str) -> float:
    p = (period or "year").lower()
    if p in ("hour", "hourly", "hr"):
        return amount * HOURS_PER_MONTH
    if p in ("day", "daily"):
        return amount * DAYS_PER_MONTH
    if p in ("month", "monthly", "mo"):
        return amount
    return amount / 12.0


def to_annual(amount: float, period: str) -> float:
    return to_monthly(amount, period) * 12


def fx_convert(amount: float, frm: str, to: str) -> float:
    frm, to = (frm or "USD").upper(), (to or "USD").upper()
    if frm == to:
        return amount
    try:
        usd = amount / FX_PER_USD[frm]
        return usd * FX_PER_USD[to]
    except KeyError:
        return amount  # unknown currency: compare raw rather than crash


@dataclass
class Salary:
    min: float | None = None
    max: float | None = None
    currency: str = "INR"
    period: str = "year"
    basis: str = "ctc"          # ctc | gross | take_home
    pay_model: str = "annual"   # annual | hourly | task

    @property
    def known(self) -> bool:
        return self.min is not None or self.max is not None

    def to_lane(self, lane: dict, ctc_factor: float = CTC_FACTOR_DEFAULT) -> "Salary":
        """Normalize this salary into the lane's currency/period/basis terms."""
        if not self.known:
            return self
        lane_ccy = lane.get("currency", "INR")
        lane_period = lane.get("period", "month")
        lane_basis = lane.get("basis", "take_home")

        lo = self.min if self.min is not None else self.max
        hi = self.max if self.max is not None else self.min
        assert lo is not None and hi is not None

        factor = 1.0
        if self.basis == "ctc" and lane_basis == "take_home":
            factor = ctc_factor
        elif self.basis == "gross" and lane_basis == "take_home":
            factor = 0.85

        lo_conv = to_monthly(fx_convert(lo * factor, self.currency, lane_ccy), self.period)
        hi_conv = to_monthly(fx_convert(hi * factor, self.currency, lane_ccy), self.period)

        return Salary(min=lo_conv, max=hi_conv, currency=lane_ccy,
                      period=lane_period, basis=lane_basis, pay_model=self.pay_model)


@dataclass
class PayVerdict:
    verdict: str                # pass | below_min | above_max | unknown
    lane: str = ""
    job_min: float | None = None
    job_max: float | None = None
    currency: str = ""
    period: str = "month"
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.verdict == "pass"


def evaluate(salary: Salary | None, lane_name: str, lane: dict,
             ctc_factor: float = CTC_FACTOR_DEFAULT,
             unknown_policy: str = "deprioritize") -> PayVerdict:
    if salary is None or not salary.known:
        if unknown_policy == "reject":
            return PayVerdict("unknown", lane_name, detail="no salary; policy=reject")
        return PayVerdict("unknown", lane_name, detail="no salary")

    norm = salary.to_lane(lane, ctc_factor)
    lo, hi = norm.min, norm.max
    assert lo is not None and hi is not None
    floor = float(lane.get("min", 0) or 0)
    cap = float(lane.get("max", 0) or 0)
    enforce_max = bool(lane.get("enforce_max", False))

    if hi < floor:
        return PayVerdict("below_min", lane_name, lo, hi, norm.currency, norm.period,
                          detail=f"{hi:,.0f} < floor {floor:,.0f} {norm.currency}/{norm.period}")
    if cap and lo > cap:
        v = "above_max" if enforce_max else "above_max"
        return PayVerdict(v, lane_name, lo, hi, norm.currency, norm.period,
                          detail=f"{lo:,.0f} > cap {cap:,.0f} (soft={not enforce_max})")
    return PayVerdict("pass", lane_name, lo, hi, norm.currency, norm.period)


# --------------------------------------------------------------- extraction
_NUM = r"(\d{1,3}(?:[,\s]\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?)"
_UNIT = (r"(lpa|lakhs?|lacs?|k|thousand|per\s+annum|p\.?a\.?|/yr|/year|"
         r"per\s+month|/month|/mo|monthly|per\s+hour|/hr|hourly|per\s+day|/day)")
_PERIOD_WORDS = {
    "year": "year", "yr": "year", "yrs": "year", "annum": "year", "p.a": "year",
    "pa": "year", "annual": "year", "per annum": "year",
    "month": "month", "mo": "month", "monthly": "month", "pm": "month",
    "hour": "hour", "hr": "hour", "hourly": "hour",
    "day": "day", "daily": "day",
}
_CURRENCY_TOKEN = rf"(?:{re.escape('₹')}|{re.escape('$')}|{re.escape('€')}|{re.escape('£')}|"
_CURRENCY_TOKEN += r"\bINR\b|\bUSD\b|\bEUR\b|\bGBP\b|\bCAD\b|\bAUD\b|\bAED\b|\bSAR\b|\bQAR\b)"
_LPA = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(?:lpa|lakhs?|lacs?)", re.I)
_RANGE = re.compile(
    rf"(?:{_CURRENCY_TOKEN}\s*)?{_NUM}" +
    rf"\s*(?:-|–|to)\s*(?:{_CURRENCY_TOKEN}\s*)?{_NUM}" +
    rf"\s*{_UNIT}?",
    re.I,
)
_SINGLE = re.compile(
    rf"(?:{_CURRENCY_TOKEN})\s*{_NUM}\s*{_UNIT}?",
    re.I,
)
# bare number + explicit salary unit, e.g. "12 lpa", "25/hr", "2000 per month"
_SINGLE_UNIT = re.compile(rf"{_NUM}\s*{_UNIT}", re.I)


def _num(s: str) -> float:
    return float(re.sub(r"[,\s]", "", s))


def _has_currency(text: str) -> bool:
    return bool(re.search(_CURRENCY_TOKEN, text, re.I))


def _currency_of(text: str, default: str = "INR") -> str:
    for sym, code in CURRENCY_SYMBOLS.items():
        if sym in text:
            return code
    for code in ("INR", "USD", "EUR", "GBP", "CAD", "AUD", "AED", "SAR", "QAR"):
        if re.search(rf"\b{code}\b", text, re.I):
            return code
    return default


def _period_of(unit: str | None, default: str = "year") -> str:
    if not unit:
        return default
    u = unit.lower().strip()
    if u in ("lpa", "lakh", "lakhs", "lac", "lacs", "k", "thousand"):
        return "year"
    for word, period in _PERIOD_WORDS.items():
        if word in u:
            return period
    return default


def _scale(unit: str | None) -> float:
    if not unit:
        return 1.0
    u = unit.lower()
    if u in ("lpa", "lakh", "lakhs", "lac", "lacs"):
        return 100_000.0
    if u in ("k", "thousand"):
        return 1_000.0
    return 1.0


def extract_salary(text: str | None, default_currency: str = "INR",
                   default_period: str = "year") -> Salary | None:
    """Best-effort salary extraction from free text. Never raises."""
    if not text:
        return None
    blob = str(text)

    # LPA shorthand is the most common India format ("12-18 LPA")
    m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*(?:-|–|to)\s*(\d{1,3}(?:\.\d+)?)\s*lpa", blob, re.I)
    if m:
        lo, hi = float(m.group(1)), float(m.group(2))
        return Salary(lo * 100_000, hi * 100_000, "INR", "year", "ctc")

    m = _LPA.search(blob)
    if m:
        v = float(m.group(1)) * 100_000
        return Salary(v, v, "INR", "year", "ctc")

    has_ccy = _has_currency(blob)

    m = _RANGE.search(blob)
    if m and (has_ccy or m.group(3)):
        lo, hi = _num(m.group(1)), _num(m.group(2))
        unit = m.group(3)
        ccy = _currency_of(blob, default_currency)
        period = _period_of(unit, default_period)
        scale = _scale(unit)
        if lo < 100 and scale == 1.0 and period == "year":
            scale = 100_000.0 if ccy == "INR" else 1_000.0  # "12-18" -> lakh/k
        lo, hi = lo * scale, hi * scale
        basis = "take_home" if re.search(r"take.?home|in hand|net pay", blob, re.I) else "ctc"
        if ccy not in ("INR",) and basis == "ctc":
            # western postings usually quote gross, not CTC
            basis = "gross"
        return Salary(lo, hi, ccy, period, basis)

    m = _SINGLE.search(blob)
    if m:
        v = _num(m.group(1))
        unit = m.group(2)
        ccy = _currency_of(blob, default_currency)
        period = _period_of(unit, default_period)
        scale = _scale(unit)
        if v < 100 and scale == 1.0 and period == "year":
            scale = 100_000.0 if ccy == "INR" else 1_000.0
        v *= scale
        basis = "take_home" if re.search(r"take.?home|in hand|net pay", blob, re.I) else "ctc"
        if ccy not in ("INR",) and basis == "ctc":
            basis = "gross"
        return Salary(v, v, ccy, period, basis)

    # bare number + explicit unit ("12 lpa", "25/hr") — unit makes it a salary,
    # not an experience requirement.
    m = _SINGLE_UNIT.search(blob)
    if m:
        v = _num(m.group(1))
        unit = m.group(2)
        ccy = _currency_of(blob, default_currency)
        period = _period_of(unit, default_period)
        v *= _scale(unit)
        basis = "ctc" if ccy == "INR" else "gross"
        return Salary(v, v, ccy, period, basis)
    return None
