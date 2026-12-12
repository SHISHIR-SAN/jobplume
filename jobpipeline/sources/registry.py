"""Source registry: assemble the enabled lanes for a criteria document."""
from __future__ import annotations

from jobpipeline.sources.ats import ATS_SOURCES
from jobpipeline.sources.jooble import JoobleSource
from jobpipeline.sources.jobspy_source import JobSpySource
from jobpipeline.sources.openapis import OPENAPI_SOURCES
from jobpipeline.sources.workday import WorkdaySource


def build_sources(criteria, only: list[str] | None = None) -> list:
    cfg = criteria.sources
    built = []

    if cfg.get("ats", True):
        for name, cls in ATS_SOURCES.items():
            built.append(cls())
        built.append(WorkdaySource())
    if cfg.get("openapis", True):
        for name, cls in OPENAPI_SOURCES.items():
            built.append(cls())
    if cfg.get("keyed", True):
        built.append(JoobleSource())
    if cfg.get("aggregators", True):
        built.append(JobSpySource())

    disabled = set(cfg.get("disabled") or [])
    built = [s for s in built if s.name not in disabled and s.enabled_for(criteria)]
    if only:
        norm = {x.strip().lower() for x in only}
        built = [s for s in built if s.name in norm]
    return built


def source_names(criteria) -> list[str]:
    return [s.name for s in build_sources(criteria)]
