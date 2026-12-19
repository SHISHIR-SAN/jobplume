"""Source registry: assemble the enabled lanes for a criteria document."""
from __future__ import annotations

import os

from jobpipeline.sources.ats import ATS_SOURCES
from jobpipeline.sources.bamboohr import BambooHRSource
from jobpipeline.sources.findwork import FindworkSource
from jobpipeline.sources.foundit import FounditSource
from jobpipeline.sources.jooble import JoobleSource
from jobpipeline.sources.jobspy_source import JobSpySource
from jobpipeline.sources.openapis import OPENAPI_SOURCES
from jobpipeline.sources.timesjobs import TimesJobsSource
from jobpipeline.sources.workable import WorkableSource
from jobpipeline.sources.workday import WorkdaySource
from jobpipeline.sources.weworkremotely import WeWorkRemotelySource


def _env_disabled() -> set[str]:
    """`JSP_DISABLE_SOURCES=jobspy,jooble` — CI kill switch, no criteria edit."""
    raw = os.environ.get("JSP_DISABLE_SOURCES", "")
    return {s.strip().lower() for s in raw.split(",") if s.strip()}


def build_sources(criteria, only: list[str] | None = None) -> list:
    cfg = criteria.sources
    built = []

    if cfg.get("ats", True):
        for name, cls in ATS_SOURCES.items():
            built.append(cls())
        built.append(WorkdaySource())
        built.append(BambooHRSource())
    if cfg.get("openapis", True):
        for name, cls in OPENAPI_SOURCES.items():
            built.append(cls())
        built.append(WorkableSource())
        built.append(WeWorkRemotelySource())
        built.append(FounditSource())
        built.append(TimesJobsSource())
    if cfg.get("keyed", True):
        built.append(JoobleSource())
        built.append(FindworkSource())
    if cfg.get("aggregators", True):
        built.append(JobSpySource())

    disabled = set(cfg.get("disabled") or []) | _env_disabled()
    built = [s for s in built if s.name not in disabled and s.enabled_for(criteria)]
    if only:
        norm = {x.strip().lower() for x in only}
        built = [s for s in built if s.name in norm]
    return built


def source_names(criteria) -> list[str]:
    return [s.name for s in build_sources(criteria)]
