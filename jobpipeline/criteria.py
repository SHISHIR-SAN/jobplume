"""Criteria loading, defaults and validation.

The live criteria document normally lives in Turso; locally it is a YAML file.
`config/criteria.example.yaml` is the schema reference with no personal data.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "config" / "criteria.example.yaml"

DEFAULTS: dict[str, Any] = {
    "operator": {"timezone": "Asia/Kolkata", "digest_time": "07:30",
                 "years_experience": 10, "name": ""},
    "functions": ["ai_training_annotation", "qa_quality", "customer_success",
                  "trust_and_safety", "operations", "kyc_transactions",
                  "inside_sales_bd"],
    "domains": {"ai_data_annotation": {"boost": 15, "strict": False}},
    "seniority": {"allow": ["lead_manager", "senior", "mid"], "reject": ["entry"],
                  "primary": ["lead_manager", "senior"], "min_years": 4, "max_years": 12},
    "geo": {
        "lane_a": {"enabled": True, "require_worldwide": True,
                   "allow_region_remote": True, "allow_unknown_remote": False},
        "lane_b": {"enabled": True,
                   "countries": ["IN"],
                   "allow_onsite": True, "allow_hybrid": True,
                   # Deprecated: onsite roles no longer need a WFH signal.
                   "require_wfh_signal": False,
                   "wfh_terms": ["remote", "work from home", "wfh", "hybrid",
                                 "flexible", "distributed"]},
    },
    "pay": {
        "compare_currency": "INR", "ctc_factor": 0.75,
        "unknown_policy": "deprioritize",
        "lanes": {
            "india_onsite": {"currency": "INR", "period": "month", "basis": "take_home",
                             "min": 100000, "max": 250000, "enforce_min": True,
                             "enforce_max": False},
            "india_remote": {"currency": "INR", "period": "month", "basis": "take_home",
                             "min": 100000, "max": 300000, "enforce_min": True,
                             "enforce_max": False},
            "mena_onsite": {"currency": "AED", "period": "month", "basis": "take_home",
                            "min": 4000, "max": 30000, "enforce_min": False,
                            "enforce_max": False},
            "mena_remote": {"currency": "AED", "period": "month", "basis": "take_home",
                            "min": 4000, "max": 40000, "enforce_min": False,
                            "enforce_max": False},
            "global_remote": {"currency": "USD", "period": "month", "basis": "take_home",
                              "min": 2000, "max": 6000, "enforce_min": True,
                              "enforce_max": False},
        },
        "hourly": {"floor_usd": 10, "ceiling_usd": 150, "assumed_hours_week": 40},
    },
    "freshness": {"max_age_days": 14, "hard_max_age_days": 14,
                  "per_source": {}, "on_missing_posted_at": "deprioritize"},
    "quality": {"min_score": 40, "block_agencies": True, "agency_domains": []},
    "negative_keywords": [],
    "scoring": {"threshold": 45, "llm_band": [-15, 10],
                "weights": {"title_similarity": 0.35, "skill_coverage": 0.25,
                            "keyword_coverage": 0.20, "domain": 0.10, "recency": 0.10}},
    "sources": {"ats": True, "openapis": True, "keyed": True, "aggregators": True,
                "scrapers": True, "platform_registry": True,
                "budgets": {"jooble_per_day": 100, "workday_slugs_per_run": 400,
                            "ats_slugs_per_run": 600, "jobspy_per_run": 6,
                            "findwork_per_run": 4, "foundit_per_run": 40,
                            "timesjobs_per_run": 40,
                            "scraper_pages_per_run": 200},
                "disabled": []},
    "delivery": {"telegram": True, "csv": True, "tier_a_cap": 20,
                 "tier_b_batch": 80, "tier_a_min_score": 30, "tier_b_min_score": 18,
                 "digest_fallback_to_b": True, "digest_fallback_min": 5,
                 "digest_fallback_aspirational_max": 5,
                 "follow_up_days": [5, 10], "resume_variants": ["base"]},
    "taxonomy_overrides": {"extra_function_stems": {}, "extra_domain_terms": {},
                           "blocked_titles": []},
    # personal skill/keyword profile (normally derived from the resume)
    "profile": {"skills": [], "keywords": [], "titles": []},
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Criteria:
    document: dict
    version: int = 1
    path: Path | None = None

    # convenience accessors ------------------------------------------------
    @property
    def functions(self) -> list[str]:
        """All functions (primary + aspirational) for backward compatibility."""
        f = self.document.get("functions", {})
        if isinstance(f, list):
            return list(f)  # legacy flat list
        primary = list(f.get("primary", []))
        aspirational = list(f.get("aspirational", []))
        return primary + aspirational

    @property
    def primary_functions(self) -> list[str]:
        """Functions that are hard gates (from resume)."""
        f = self.document.get("functions", {})
        if isinstance(f, list):
            return list(f)  # legacy: all are primary
        return list(f.get("primary", []))

    @property
    def aspirational_functions(self) -> list[str]:
        """Functions that give score boost only (learning interests)."""
        f = self.document.get("functions", {})
        if isinstance(f, list):
            return []
        return list(f.get("aspirational", []))

    @property
    def domains(self) -> dict:
        return dict(self.document["domains"])

    @property
    def seniority(self) -> dict:
        return self.document["seniority"]

    @property
    def geo(self) -> dict:
        return self.document["geo"]

    @property
    def pay(self) -> dict:
        return self.document["pay"]

    @property
    def freshness(self) -> dict:
        return self.document["freshness"]

    @property
    def quality(self) -> dict:
        return self.document["quality"]

    @property
    def scoring(self) -> dict:
        return self.document["scoring"]

    @property
    def sources(self) -> dict:
        return self.document["sources"]

    @property
    def delivery(self) -> dict:
        return self.document["delivery"]

    @property
    def profile(self) -> dict:
        return self.document["profile"]

    @property
    def negatives(self) -> list[str]:
        return list(self.document.get("negative_keywords") or [])

    def boost_for(self, domain: str | None) -> float:
        if not domain:
            return 0.0
        spec = self.domains.get(domain) or {}
        return float(spec.get("boost", 0) or 0)

    def domain_strict(self, domain: str | None) -> bool:
        if not domain:
            return False
        return bool((self.domains.get(domain) or {}).get("strict", False))


def load_document(raw: dict | None, version: int = 1) -> Criteria:
    """Build a validated Criteria from a stored document.

    The live document comes from Turso and may predate newly added defaults,
    so it is always deep-merged with DEFAULTS before validation.
    """
    doc_raw = dict(raw or {})
    if "document" in doc_raw and isinstance(doc_raw["document"], dict):
        doc_raw = doc_raw["document"]
    if not doc_raw.get("negative_keywords"):
        doc_raw["negative_keywords"] = load_negatives()
    doc = _deep_merge(DEFAULTS, doc_raw)
    crit = Criteria(document=doc, version=int(version or 1))
    validate(crit)
    return crit


def load(path: str | Path | None = None) -> Criteria:
    p = Path(path) if path else DEFAULT_PATH
    with open(p, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if "document" in raw and isinstance(raw["document"], dict):
        raw = raw["document"]
    crit = load_document(raw, int(raw.get("version", 1) or 1))
    crit.path = p
    return crit


def load_negatives(path: str | Path | None = None) -> list[str]:
    p = Path(path) if path else ROOT / "config" / "negative_keywords.yaml"
    if not p.exists():
        return []
    with open(p, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return list(data.get("negative_keywords") or [])


def validate(c: Criteria) -> None:
    d = c.document
    if not d.get("functions"):
        raise ValueError("criteria.functions must not be empty")
    for key in ("seniority", "geo", "pay", "freshness", "quality", "scoring",
                "sources", "delivery"):
        if key not in d:
            raise ValueError(f"criteria missing '{key}'")
    p = d["pay"]
    for lane_name, lane in (p.get("lanes") or {}).items():
        if lane.get("min") is None or lane.get("max") is None:
            raise ValueError(f"pay lane {lane_name}: min and max are required")
        if float(lane["min"]) >= float(lane["max"]):
            raise ValueError(f"pay lane {lane_name}: min must be < max")
    thr = float(d["scoring"].get("threshold", 45))
    if not 0 <= thr <= 100:
        raise ValueError("scoring.threshold must be in [0, 100]")
    cap = int(d["delivery"].get("tier_a_cap", 20))
    if not 5 <= cap <= 40:
        raise ValueError("delivery.tier_a_cap must be in [5, 40]")


def save(c: Criteria, path: str | Path | None = None) -> Path:
    p = Path(path) if path else (c.path or DEFAULT_PATH)
    with open(p, "w", encoding="utf-8") as f:
        yaml.safe_dump(c.document, f, sort_keys=False, allow_unicode=True)
    return p
