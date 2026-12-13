"""Local scoring (zero cost) + optional LLM refinement band."""
from __future__ import annotations

import re

from rapidfuzz import fuzz

from jobpipeline.taxonomy import normalize

SKILL_SPLIT = re.compile(r"[\n,;|/•·]+")


def _contains_word(needle: str, haystack: str) -> bool:
    n = normalize(needle)
    if not n:
        return False
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", haystack))


def skill_coverage(job_text: str, skills: list[str]) -> tuple[float, list[str], list[str]]:
    if not skills:
        return 0.0, [], []
    text = normalize(job_text)
    matched, missing = [], []
    for s in skills:
        if _contains_word(s, text):
            matched.append(s)
        else:
            missing.append(s)
    return len(matched) / max(1, len(skills)), matched, missing


def title_similarity(title: str, targets: list[str]) -> float:
    if not targets:
        return 0.0
    t = normalize(title)
    return max(fuzz.token_set_ratio(t, normalize(x)) for x in targets) / 100.0


def recency_score(age_hours: float | None, max_age_days: int) -> float:
    if age_hours is None:
        return 0.5                      # unknown age is neutral, not zero
    horizon = max(1, max_age_days) * 24
    return max(0.0, min(1.0, 1.0 - (age_hours / horizon)))


def local_score(job, criteria, parsed, now) -> tuple[float, dict]:
    """Weighted local score in [0, 100] plus the component breakdown."""
    w = criteria.scoring.get("weights", {})
    prof = criteria.profile
    skills = list(prof.get("skills") or [])
    keywords = list(prof.get("keywords") or [])
    targets = list(prof.get("titles") or [])

    ts = title_similarity(job.title, targets) if targets else 0.5
    sc, matched, missing = skill_coverage(job.blob(), skills)
    kc, _, _ = skill_coverage(job.blob(), keywords) if keywords else (0.0, [], [])
    dom = min(1.0, (parsed.domain_score or 0.0) / 1.5) if parsed.domain else 0.0
    rec = recency_score(job.age_hours(now), criteria.freshness.get("max_age_days", 14))

    score = 100.0 * (
        float(w.get("title_similarity", 0.35)) * ts
        + float(w.get("skill_coverage", 0.25)) * sc
        + float(w.get("keyword_coverage", 0.20)) * kc
        + float(w.get("domain", 0.10)) * dom
        + float(w.get("recency", 0.10)) * rec
    )
    score += criteria.boost_for(parsed.domain)

    # Primary function boost: significant boost for resume-matched functions
    if parsed.function and parsed.function in criteria.primary_functions:
        score += 25.0  # strong boost for primary functions

    # Aspirational function boost: moderate boost for learning-interest matches
    if parsed.function and parsed.function in criteria.aspirational_functions:
        score += 10.0

    # Geo diversity boost: prefer non-US for primary functions (avoid US-only flood)
    if parsed.function and parsed.function in criteria.primary_functions:
        geo = getattr(job, 'remote_scope', None)
        country = getattr(job, 'country_code', None)
        if geo == "country" and country == "US":
            score -= 15.0  # penalize US-only for primary functions

    score = max(0.0, min(100.0, score))
    return round(score, 1), {
        "title_similarity": round(ts, 3),
        "skill_coverage": round(sc, 3),
        "keyword_coverage": round(kc, 3),
        "domain": round(dom, 3),
        "recency": round(rec, 3),
        "matched_skills": matched,
        "missing_skills": missing,
    }
