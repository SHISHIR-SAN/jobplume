"""Connector registry — builds the per-run source list for a profile.

Region-aware lanes (per roadmap):
  - Always-on REMOTE-WORLDWIDE lane: Remotive, RemoteOK, HackerNews (zero block risk).
  - Country lane: JobSpy boards + company ATS boards filtered by the user's countries.
The worker calls get_connectors(profile) and runs each.
"""
from __future__ import annotations

from connectors.aggregator_src import JoobleConnector
from connectors.ats_src import (
    AshbyConnector,
    BambooHRConnector,
    GreenhouseConnector,
    LeverConnector,
    RecruiteeConnector,
    SmartRecruitersConnector,
    WorkableConnector,
)
from connectors.jobspy_src import JobSpyConnector
from connectors.openapis_src import (
    ArbeitnowConnector,
    HimalayasConnector,
    JobicyConnector,
    LandingJobsConnector,
    MuseConnector,
)
from connectors.remote_src import (
    HackerNewsConnector,
    RemotiveConnector,
    RemoteOKConnector,
)
from connectors.rss_src import (
    BerlinStartupJobsConnector,
    PythonOrgConnector,
    WeWorkRemotelyConnector,
)
from connectors.w1_ats_src import (
    SoftgardenConnector,
    TeamtailorConnector,
)
from connectors.w1_open_src import (
    JobgetherConnector,
    RemoteCoConnector,
    SkipTheDriveConnector,
    SotoConnector,
    WellfoundConnector,
    WorkingNomadsConnector,
)
from connectors.w2_gov_src import (
    ArbeitsagenturConnector,
    EURESConnector,
    FranceTravailConnector,
    JobBankCanadaConnector,
)
from connectors.wave2_src import (
    FreelancerConnector,
    JobTechSwedenConnector,
    NoFluffJobsConnector,
    USAJobsConnector,
)

# Source lanes users can toggle during onboarding / via /edit.
# key -> (label shown in Telegram keyboard, default-on?)
CATEGORIES: dict[str, tuple[str, bool]] = {
    "boards": ("🌍 Remote & global job boards", True),
    "ats": ("🏢 Direct employer boards", True),
    "aggregator": ("🔎 Big aggregators (LinkedIn, Indeed…)", True),
    "freelance": ("🧑‍💻 Freelance & gigs", False),
    "gov": ("🏛️ Government / public sector", False),
}
DEFAULT_CATEGORIES = tuple(k for k, (_, on) in CATEGORIES.items() if on)


def _profile_categories(profile) -> tuple[str, ...]:
    """Read the user's selected source lanes; fall back to defaults.

    settings_json lives on User; callers may hand us either the User or its
    Profile, so resolve defensively (detached instances fall back too).
    """
    try:
        holder = profile
        if not hasattr(holder, "settings"):
            holder = holder.user
        raw = (holder.settings() or {}).get("categories")
        if isinstance(raw, (list, tuple)):
            valid = [c for c in raw if c in CATEGORIES]
            if valid:
                return tuple(valid)
    except Exception:
        pass
    return DEFAULT_CATEGORIES


def get_connectors(profile, results_per_site=20, hours_old=72) -> list:
    connectors = [
        # Remote-worldwide lane (always on when remote is wanted)
        RemotiveConnector(),
        RemoteOKConnector(),
        HackerNewsConnector(),
        HimalayasConnector(),
        JobicyConnector(),
        ArbeitnowConnector(),
        LandingJobsConnector(),
        MuseConnector(),
        # W1 open remote/tech/niche boards
        RemoteCoConnector(),
        SkipTheDriveConnector(),
        WorkingNomadsConnector(),
        WellfoundConnector(),
        JobgetherConnector(),
        SotoConnector(),
        # RSS feeds (small, always fresh)
        WeWorkRemotelyConnector(),
        PythonOrgConnector(),
        BerlinStartupJobsConnector(),
        # Wave 2: remaining verified open boards + keyed-free (dormant until keys set)
        NoFluffJobsConnector(),
        JobTechSwedenConnector(),
        FreelancerConnector(),    # freelance lane (opt-in)
        USAJobsConnector(),       # dormant without config.usajobs_api_key + email; gov lane
        # Company ATS boards (region/platform agnostic; LRU-rotated slug pools)
        GreenhouseConnector(),
        LeverConnector(),
        AshbyConnector(),
        SmartRecruitersConnector(),
        RecruiteeConnector(),
        BambooHRConnector(),
        WorkableConnector(),
        # W1 ATS with public JSON APIs
        TeamtailorConnector(),
        SoftgardenConnector(),
        # W2 government job boards (public APIs)
        ArbeitsagenturConnector(),
        JobBankCanadaConnector(),
        EURESConnector(),
        FranceTravailConnector(),
        # JobSpy aggregated boards (region-gated inside the connector)
        JobSpyConnector(results_per_site=results_per_site, hours_old=hours_old),
        # Affiliate aggregators (CPC publishers — dormant without API keys)
        JoobleConnector(),
    ]
    cats = _profile_categories(profile)
    return [c for c in connectors if c.category in cats and c.enabled_for(profile)]
