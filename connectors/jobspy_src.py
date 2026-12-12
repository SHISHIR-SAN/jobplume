"""JobSpy connector — aggregates LinkedIn, Indeed, Glassdoor, Naukri, Google, etc.

Per the roadmap: enable all region-appropriate boards; auto-disable ZipRecruiter outside
US/Canada. This replaces the old hardcoded two-board `scrape_jobs` call.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from connectors.base import NormalizedJob, SourceConnector

# Boards supported by python-jobspy 1.1.82
ALL_BOARDS = ["linkedin", "indeed", "glassdoor", "zip_recruiter", "google", "bayt", "naukri", "bdjobs"]

# Boards that are geographically restricted (do not run for ineligible countries).
REGION_RESTRICTED = {
    "zip_recruiter": ["US", "CA"],   # US/Canada only
    "bayt": ["AE", "SA", "EG", "KW", "QA", "OM", "BH", "JO", "LB", "IQ", "MA", "DZ", "TN", "YE", "PS", "SY"],
    "bdjobs": ["BD"],
}

US_STATES = {"AL","AK","AZ","AR","CA","CO","CT","DE","FL","GA","HI","ID","IL","IN","IA","KS","KY","LA","ME","MD","MA","MI","MN","MS","MO","MT","NE","NV","NH","NJ","NM","NY","NC","ND","OH","OK","OR","PA","RI","SC","SD","TN","TX","UT","VT","VA","WA","WV","WI","WY"}


def _country_code(location: str | None) -> str | None:
    if not location:
        return None
    loc = location.strip()
    # US state abbreviation => US
    m = re.match(r".*\b([A-Z]{2})\b.*", loc)
    if m and m.group(1) in US_STATES:
        return "US"
    low = loc.lower()
    for code, names in {
        "IN": ["india", "bangalore", "bengaluru", "mumbai", "delhi", "noida", "gurgaon",
               "gurugram", "hyderabad", "pune", "chennai", "kolkata", "ahmedabad",
               "jaipur", "kochi", "indore", "chandigarh"],
        "US": ["usa", "united states", "america", "new york", "san francisco",
               "seattle", "austin", "boston", "chicago"],
        "CA": ["canada", "toronto", "vancouver", "montreal"],
        "GB": ["uk", "united kingdom", "england", "london", "manchester"],
        "DE": ["germany", "berlin", "munich"], "FR": ["france", "paris"],
        "AE": ["uae", "dubai", "abu dhabi"], "AU": ["australia", "sydney", "melbourne"],
        "SG": ["singapore"], "NL": ["netherlands", "amsterdam"],
        "IE": ["ireland", "dublin"], "PL": ["poland", "warsaw"],
    }.items():
        if any(n in low for n in names):
            return code
    return None


def _country_name(c: str) -> str:
    """Map an ISO code or country name to a canonical country name (JobSpy-friendly)."""
    c = (c or "").strip()
    if not c:
        return "India"
    try:
        import pycountry
        try:
            return pycountry.countries.lookup(c).name
        except LookupError:
            return c.title()
    except ImportError:
        return c.title()


def _parse_posted(v) -> datetime | None:
    """jobspy's date_posted arrives as tz-aware datetime, pandas Timestamp, NaT, or None.
    Returns naive UTC — SQLite drops tzinfo on read-back, so we store naive everywhere."""
    try:
        if v is None or v != v:  # v != v catches both float('nan') and pandas NaT
            return None
        if not str(v).strip():
            return None
        dtv = v.to_pydatetime() if hasattr(v, "to_pydatetime") else (
            v if isinstance(v, datetime) else None)
        if isinstance(dtv, datetime):
            if dtv.tzinfo:
                dtv = dtv.astimezone(timezone.utc).replace(tzinfo=None)
            return dtv
    except Exception:
        pass
    return None


class JobSpyConnector(SourceConnector):
    name = "jobspy"
    risk = "scrape"
    category = "aggregator"
    regions = []  # determined per board

    def __init__(self, results_per_site: int = 20, hours_old: int = 72):
        self.results_per_site = results_per_site
        self.hours_old = hours_old

    def enabled_for(self, profile) -> bool:
        return bool(profile.kw_list or profile.role_list)

    def _select_boards(self, profile) -> list[str]:
        countries = [c.upper() for c in profile.country_list]
        eligible = []
        for board in ALL_BOARDS:
            restricted = REGION_RESTRICTED.get(board)
            if restricted and countries and not any(c in restricted for c in countries):
                continue
            eligible.append(board)
        # Always include remote-oriented boards when remote is wanted.
        if profile.remote_ok and "zip_recruiter" in eligible:
            # zip_recruiter still US/CA only even for remote
            pass
        return eligible

    def fetch(self, profile) -> list[NormalizedJob]:
        from jobspy import scrape_jobs

        keywords = profile.kw_list or profile.role_list
        boards = self._select_boards(profile)
        if not boards:
            return []

        out: list[NormalizedJob] = []
        location = (profile.location_text() if hasattr(profile, "location_text") else None)
        base_country = _country_name(profile.country_list[0]) if profile.country_list else "India"
        loc = location or base_country
        # Country-wide fallback tag: we searched INSIDE this country, so any result
        # whose location string we can't parse still belongs to it ("São Paulo" → BR).
        try:
            import pycountry
            _base_cc = pycountry.countries.lookup(base_country).alpha_2
        except Exception:
            _base_cc = None

        # Scrape board-by-board so a single flaky board (e.g. Naukri) can't sink the rest.
        for kw in keywords[:3]:  # cap keyword fan-out per run
            for board in boards:
                if self._board_blocked(board):
                    continue
                try:
                    df = scrape_jobs(
                        site_name=[board],
                        search_term=kw,
                        location=loc,
                        results_wanted=self.results_per_site,
                        country_indeed=base_country,
                        hours_old=self.hours_old,
                        verbose=0,
                    )
                except Exception as e:
                    self._record_board(board, "error")
                    print(f"⚠️ JobSpy board {board} error for '{kw}': {e}")
                    continue
                count = 0 if df is None else len(df)
                self._record_board(board, "ok" if count else "empty", count)
                if df is None or df.empty:
                    continue
                for _, row in df.iterrows():
                    url = str(row.get("job_url", "") or "")
                    if not url:
                        continue
                    cc = _country_code(str(row.get("location", "") or loc)) or _base_cc
                    remote = bool(row.get("is_remote", False))
                    out.append(NormalizedJob(
                        title=str(row.get("title", "N/A")),
                        company=str(row.get("company", "N/A")),
                        url=url,
                        source=board,
                        description=str(row.get("description", "")),
                        location=str(row.get("location", "") or loc),
                        country_code=cc,
                        is_remote=remote,
                        posted_at=_parse_posted(row.get("date_posted")),
                        source_job_id=str(row.get("id", "") or url),
                        extra={"raw_site": str(row.get("site", ""))},
                    ))
        # de-dupe within this batch
        seen = set()
        unique = []
        for j in out:
            k = j.dedup_key()
            if k not in seen:
                seen.add(k)
                unique.append(j)
        return unique

    def _board_blocked(self, board: str) -> bool:
        """Circuit breaker: skip a board that has been hard-failing recently."""
        try:
            from db import SessionLocal
            from models import SourceHealth

            with SessionLocal() as s:
                sh = s.get(SourceHealth, board)
                if sh and (sh.consecutive_failures or 0) >= 5 and sh.last_run_at:
                    last_seen = (sh.last_run_at.replace(tzinfo=None)
                                 if sh.last_run_at.tzinfo else sh.last_run_at)
                    age = (datetime.now(timezone.utc).replace(tzinfo=None)
                           - last_seen).total_seconds()
                    if age < 6 * 3600:
                        return True
        except Exception:
            pass
        return False

    def _record_board(self, board: str, status: str, count: int = 0) -> None:
        """Persist per-board health so we can see which portals actually yield."""
        try:
            from db import SessionLocal
            from models import SourceHealth

            with SessionLocal() as s:
                sh = s.get(SourceHealth, board)
                if not sh:
                    sh = SourceHealth(source=board, consecutive_failures=0)
                    s.add(sh)
                sh.last_run_at = datetime.now(timezone.utc).replace(tzinfo=None)
                sh.last_status = f"{status}:{count}"
                if status == "ok":
                    sh.consecutive_failures = 0
                elif status != "empty":
                    sh.consecutive_failures = (sh.consecutive_failures or 0) + 1
                s.commit()
        except Exception:
            pass
