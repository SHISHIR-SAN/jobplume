"""Jooble (keyed, 100 req/day). Budgeted query matrix — never called blindly."""
from __future__ import annotations

import os
from datetime import date

from jobpipeline.models import Job
from jobpipeline.pay import extract_salary
from jobpipeline.sources.base import Source, SourceError, fetch_json, parse_dt, strip_html

KEY = (os.environ.get("JOOBLE_API_KEY") or "").strip()
PER_DAY = 100

SEARCH_PHRASES = {
    # Primary (from resume)
    "ai_training_annotation": ["data annotator", "ai trainer", "data labeling", "rlhf", "prompt engineer"],
    "qa_quality": ["quality analyst", "qa analyst", "qa engineer", "quality assurance"],
    "customer_success": ["customer success manager", "customer support", "customer success specialist"],
    "trust_and_safety": ["trust and safety analyst", "content moderator", "policy analyst"],
    "operations": ["operations manager", "operations analyst", "operations specialist"],
    "kyc_transactions": ["kyc analyst", "transaction analyst", "fraud analyst", "aml analyst"],
    "inside_sales_bd": ["business development executive", "inside sales", "sales development representative"],
    "team_lead_management": ["team lead", "technical lead", "qa lead", "annotation lead"],
    "fraud_compliance": ["fraud analyst", "compliance analyst", "risk analyst", "aml analyst"],
    "gis_geospatial": ["gis analyst", "geospatial analyst", "mapping analyst"],
    "process_excellence": ["process excellence", "process improvement", "six sigma", "continuous improvement"],
    "operations_management": ["operations manager", "service delivery manager", "business operations"],
    "ai_program_management": ["rlhf lead", "ai program manager", "model evaluation lead", "red team lead"],
    "bpo_kpo": ["process associate", "process executive", "senior process executive", "team leader bpo", "customer service associate", "customer support associate", "technical support associate", "helpdesk associate", "voice process", "non-voice", "inbound", "outbound", "collections analyst"],
    # Aspirational (learning path)
    "frontend_engineering": ["frontend engineer", "react developer", "vue developer", "angular developer", "ui engineer"],
    "backend_engineering": ["backend engineer", "python developer", "java developer", "go developer", "api engineer"],
    "full_stack_engineering": ["full stack engineer", "fullstack developer", "full stack developer"],
    "devops_platform_engineering": ["devops engineer", "platform engineer", "kubernetes engineer", "ci/cd engineer"],
    "cloud_engineering": ["cloud engineer", "aws engineer", "gcp engineer", "azure engineer", "cloud architect"],
    "site_reliability_engineering": ["site reliability engineer", "sre", "reliability engineer", "observability engineer"],
    "infrastructure_engineering": ["infrastructure engineer", "systems engineer", "linux engineer", "devops engineer"],
    "data_engineering": ["data engineer", "data pipeline engineer", "etl engineer", "analytics engineer"],
    "data_analysis": ["data analyst", "business analyst", "sql analyst", "product analyst"],
    "technical_support_engineering": ["technical support engineer", "support engineer", "l2 support", "production support"],
}
LOCATIONS = ["India", "Remote", ""]


def query_matrix(criteria) -> list[tuple[str, str]]:
    queries: list[tuple[str, str]] = []
    for fn in criteria.functions:
        for phrase in SEARCH_PHRASES.get(fn, [fn.replace("_", " ")]):
            for loc in LOCATIONS:
                queries.append((phrase, loc))
    # deterministic rotation so every run covers a different slice
    day = date.today().toordinal()
    queries.sort(key=lambda q: (hash(q) + day) % 10_000)
    return queries


class JoobleSource(Source):
    name = "jooble"
    category = "keyed"

    def enabled_for(self, criteria) -> bool:
        return bool(KEY) and bool(criteria.sources.get("keyed", True))

    def fetch(self, criteria, budget: int | None = None) -> list[Job]:
        self._reset()
        if not KEY:
            return []
        # per-run share of the 100/day budget
        per_run = max(1, int(criteria.sources.get("budgets", {}).get("jooble_per_day", PER_DAY)) // 12)
        budget = min(budget or per_run, per_run)
        out: list[Job] = []
        for phrase, loc in query_matrix(criteria)[:budget]:
            try:
                data = fetch_json(f"https://jooble.org/api/{KEY}",
                                  method="POST",
                                  data={"keywords": phrase, "location": loc, "page": "1"},
                                  source=self.name, timeout=20)
            except SourceError as e:
                self._err(str(e))
                continue
            for j in (data or {}).get("jobs", []):
                self.last_stats["fetched"] += 1
                out.append(Job(
                    title=j.get("title") or "",
                    company=j.get("company") or "",
                    url=j.get("link") or "",
                    source=self.name,
                    description=strip_html(j.get("description") or j.get("snippet")),
                    location=j.get("location") or loc,
                    is_remote="remote" in (j.get("location") or "").lower(),
                    salary=extract_salary(j.get("salary"), default_currency="INR"),
                    posted_at=parse_dt(j.get("updated")),
                    source_job_id=str(j.get("id") or ""),
                ))
        self.last_stats["returned"] = len(out)
        return out
