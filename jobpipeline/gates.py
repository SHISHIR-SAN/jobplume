"""The ordered gate stack.

Every rejection carries a stable `reject_stage` + `reject_reason`, so the dry-run
report can explain every dropped job. See docs/03-design/gates-and-scoring.md.

Order (cheap + deterministic first):
  freshness -> quality -> function -> seniority -> geo -> pay -> negative -> score
Geo runs before pay because the pay lane is chosen by geography.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from jobpipeline import geo as geo_mod
from jobpipeline import pay as pay_mod
from jobpipeline.models import Job
from jobpipeline.score import local_score
from jobpipeline.taxonomy import ParsedTitle, years_required

SCAM_HARD = (
    "registration fee", "pay for training", "pay to apply", "investment required",
    "commission only", "unpaid", "mlm", "network marketing", "whatsapp",
    "telegram channel", "dm me", "no experience required", "earn from home",
    "work from home kit", "typing job",
)
AGENCY_HINTS = ("staffing", "recruitment agency", "placement consultancy",
                "manpower", "randstad", "adecco")


@dataclass
class GateOutcome:
    accepted: bool
    stage: str = "pass"           # pass or the rejecting stage
    reason: str = ""
    parsed: ParsedTitle | None = None
    pay: pay_mod.PayVerdict | None = None
    geo: geo_mod.GeoInfo | None = None
    lane: str | None = None
    score: float = 0.0
    tier: str | None = None
    quality: int = 100
    breakdown: dict = field(default_factory=dict)
    years: tuple[int, int] | None = None


def _quality(job: Job, criteria) -> tuple[int, str]:
    text = f"{job.title} {job.description}".lower()
    url = (job.apply_url or job.url or "").lower()
    score = 100
    for token in SCAM_HARD:
        if token in text:
            score -= 100
            break
    if criteria.quality.get("block_agencies"):
        if any(h in url or h in text for h in AGENCY_HINTS):
            score -= 10
    if len(job.description or "") < 300:
        score -= 20
    age = job.age_hours()
    if age is not None and age > 45 * 24:
        score -= 20
    return max(0, min(100, score)), ""


def _negative_hit(job: Job, negatives: list[str]) -> str | None:
    text = f"{job.title}\n{job.description}".lower()
    for tok in negatives:
        if not tok:
            continue
        if re.search(rf"(?<![a-z0-9]){re.escape(tok.lower())}(?![a-z0-9])", text):
            return tok
    return None


def evaluate(job: Job, criteria, taxonomy, now: datetime | None = None,
             check_liveness: bool = False) -> GateOutcome:
    now = now or datetime.now(timezone.utc)

    parsed = taxonomy.parse(job.title, job.company, job.description)
    job.seniority = parsed.band
    job.function = parsed.function
    job.domain = parsed.domain

    # 3. freshness -------------------------------------------------------
    max_age = int(criteria.freshness.get("max_age_days", 14))
    per_source = criteria.freshness.get("per_source") or {}
    max_age = int(per_source.get(job.source, max_age))
    # A per-source window can be generous (ATS feeds list evergreen roles), but
    # never let it exceed the hard ceiling. Applying to stale-but-open postings
    # wastes applications.
    hard_max = int(criteria.freshness.get("hard_max_age_days", max_age))
    max_age = min(max_age, hard_max)
    age = job.age_hours(now)
    if age is not None and age > max_age * 24:
        return GateOutcome(False, "freshness", f"older_than_{max_age}d", parsed=parsed)
    missing_posted = job.posted_at is None
    if missing_posted and criteria.freshness.get("on_missing_posted_at") == "reject":
        return GateOutcome(False, "freshness", "missing_posted_at", parsed=parsed)

    # 5. quality ---------------------------------------------------------
    quality, _ = _quality(job, criteria)
    job.job_quality = quality
    if quality < int(criteria.quality.get("min_score", 40)):
        return GateOutcome(False, "quality", f"score_{quality}", parsed=parsed, quality=quality)

    # 6. function --------------------------------------------------------
    if not parsed.function:
        return GateOutcome(False, "function", "no_function_match", parsed=parsed, quality=quality)
    if parsed.function_score < 0.40:
        return GateOutcome(False, "function", "unparsed", parsed=parsed, quality=quality)
    # A JD that merely mentions "operations"/"quality" must not turn a Financial
    # Analyst or PR Manager into a target function. Only a title hit (0.75/1.0)
    # is allowed through the hard gate; body-only matches (0.55) go to review.
    if parsed.function_score < 0.70:
        return GateOutcome(False, "function", "body_only_match", parsed=parsed, quality=quality)

    # Primary functions = hard gate (must match)
    primary_fns = criteria.primary_functions
    if parsed.function not in primary_fns:
        # Aspirational functions = score boost only, no hard reject
        aspirational_fns = criteria.aspirational_functions
        if parsed.function not in aspirational_fns:
            return GateOutcome(False, "function", parsed.function, parsed=parsed, quality=quality)
        # Aspirational match: allow through but mark for scoring boost
        # (handled in scoring via domain_boost equivalent)
    if parsed.domain and criteria.domain_strict(parsed.domain) and parsed.domain not in criteria.domains:
        return GateOutcome(False, "domain", parsed.domain, parsed=parsed, quality=quality)

    # 7. seniority -------------------------------------------------------
    sen = criteria.seniority
    if parsed.band in (sen.get("reject") or []):
        return GateOutcome(False, "seniority", parsed.band, parsed=parsed, quality=quality)
    if parsed.band not in (sen.get("allow") or []):
        return GateOutcome(False, "seniority", f"{parsed.band}_not_allowed", parsed=parsed, quality=quality)
    yrs = years_required(job.description)
    if yrs:
        lo, hi = yrs
        max_years = int(sen.get("max_years", 12))
        min_years = int(sen.get("min_years", 4))
        if lo > max_years:
            return GateOutcome(False, "seniority", "over_band_years", parsed=parsed,
                               quality=quality, years=yrs)
        if hi < min_years:
            return GateOutcome(False, "seniority", "under_band_years", parsed=parsed,
                               quality=quality, years=yrs)

    # 9. geo (needed before pay: it selects the lane) --------------------
    info = geo_mod.classify(job)
    lane, geo_reason = geo_mod.lane_for(info, criteria, parsed)
    if geo_reason:
        return GateOutcome(False, "geo", geo_reason, parsed=parsed, geo=info,
                           quality=quality, years=yrs)

    # 8. pay -------------------------------------------------------------
    pay_cfg = criteria.pay
    lane_cfg = (pay_cfg.get("lanes") or {}).get(lane or "global_remote", {})
    unknown_policy = pay_cfg.get("unknown_policy", "deprioritize")

    verdict = pay_mod.evaluate(
        job.salary, lane or "global_remote", lane_cfg,
        ctc_factor=float(pay_cfg.get("ctc_factor", 0.75)),
        unknown_policy=unknown_policy,
    )
    if verdict.verdict == "below_min":
        return GateOutcome(False, "pay", "below_min", parsed=parsed, pay=verdict,
                           geo=info, lane=lane, quality=quality, years=yrs)
    if verdict.verdict == "above_max" and lane_cfg.get("enforce_max"):
        return GateOutcome(False, "pay", "above_max", parsed=parsed, pay=verdict,
                           geo=info, lane=lane, quality=quality, years=yrs)
    if verdict.verdict == "unknown" and unknown_policy == "reject":
        return GateOutcome(False, "pay", "unknown", parsed=parsed, pay=verdict,
                           geo=info, lane=lane, quality=quality, years=yrs)

    # 10. negative keywords ---------------------------------------------
    hit = _negative_hit(job, list(criteria.negatives))
    if hit:
        return GateOutcome(False, "negative", hit, parsed=parsed, pay=verdict,
                           geo=info, lane=lane, quality=quality, years=yrs)

    # 11. score ----------------------------------------------------------
    score, breakdown = local_score(job, criteria, parsed, now)

    # 12. tier -----------------------------------------------------------
    tier = _assign_tier(verdict, parsed, criteria, score, missing_posted)
    return GateOutcome(True, "pass", "", parsed=parsed, pay=verdict, geo=info,
                       lane=lane, score=score, tier=tier, quality=quality,
                       breakdown=breakdown, years=yrs)


def _assign_tier(verdict, parsed, criteria, score: float, missing_posted: bool) -> str:
    threshold = float(criteria.scoring.get("threshold", 45))

    if missing_posted:
        score -= 5

    if verdict.verdict == "above_max":
        # Above the soft ceiling: still real, but never top-tier.
        return "B" if score >= threshold - 12 else "C"

    # Unknown pay is deprioritised by the score/ranking, not disqualified from
    # Tier A — most honest postings never publish a number, and the whole point
    # is to surface strong matches. Known-pass roles still rank above them.
    if score >= threshold:
        return "A"
    if score >= threshold - 12:
        return "B"
    return "C"


def expire_check(posted_at: datetime | None, now: datetime | None = None,
                 days: int = 45) -> bool:
    if not posted_at:
        return False
    n = now or datetime.now(timezone.utc)
    p = posted_at if posted_at.tzinfo else posted_at.replace(tzinfo=timezone.utc)
    return (n - p) > timedelta(days=days)
