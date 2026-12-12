"""Public remote-job APIs — zero blocking risk (official, no auth).

Remotive:   remotive.com/api/remote-jobs      (free, no key; ~2 req/min)
RemoteOK:   remoteok.com/api                   (public JSON)
HN "Who is Hiring": algolia API (free, official)
"""
from __future__ import annotations

import requests

from connectors.base import NormalizedJob, SourceConnector, keyword_soft_rank

HEADERS = {"User-Agent": "job-search-pipeline/1.0 (+https://github.com/SHISHIR-SAN/job-search-pipeline)"}


def _norm_remoteok(raw: dict) -> NormalizedJob | None:
    url = raw.get("url") or raw.get("applyUrl")
    if not url:
        return None
    return NormalizedJob(
        title=raw.get("position") or raw.get("title") or "N/A",
        company=raw.get("company") or "N/A",
        url=url,
        source="remoteok",
        description=raw.get("description") or "",
        location=raw.get("location") or "Worldwide",
        is_remote=True,
        source_job_id=str(raw.get("id", "")),
        extra={"tags": raw.get("tags", [])},
    )


def _norm_remotive(raw: dict) -> NormalizedJob | None:
    url = raw.get("url")
    if not url:
        return None
    return NormalizedJob(
        title=raw.get("title") or "N/A",
        company=raw.get("company_name") or "N/A",
        url=url,
        source="remotive",
        description=raw.get("description") or "",
        location=raw.get("candidate_required_location") or "Worldwide",
        is_remote=True,
        salary_min=raw.get("salary_min"),
        salary_max=raw.get("salary_max"),
        source_job_id=str(raw.get("id", "")),
        extra={"category": raw.get("category")},
    )


class RemotiveConnector(SourceConnector):
    name = "remotive"
    risk = "api"

    def enabled_for(self, profile) -> bool:
        return profile.remote_ok and bool(profile.kw_list or profile.role_list)

    def fetch(self, profile) -> list[NormalizedJob]:
        try:
            r = requests.get("https://remotive.com/api/remote-jobs", headers=HEADERS, timeout=20)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"⚠️ Remotive error: {e}")
            return []
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        out = []
        for item in data.get("jobs", []):
            nj = _norm_remotive(item)
            if nj:
                out.append(nj)
        return keyword_soft_rank(out, kws, lambda j: (j.title, j.company))


class RemoteOKConnector(SourceConnector):
    name = "remoteok"
    risk = "api"

    def enabled_for(self, profile) -> bool:
        return profile.remote_ok and bool(profile.kw_list or profile.role_list)

    def fetch(self, profile) -> list[NormalizedJob]:
        try:
            r = requests.get("https://remoteok.com/api", headers=HEADERS, timeout=20)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"⚠️ RemoteOK error: {e}")
            return []
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        out = []
        for item in data:
            if not isinstance(item, dict) or "position" not in item:
                continue
            nj = _norm_remoteok(item)
            if nj:
                out.append(nj)
        return keyword_soft_rank(out, kws, lambda j: (j.title, j.company))


class HackerNewsConnector(SourceConnector):
    """Monthly 'Ask HN: Who is hiring?' threads via the official Algolia API.

    The monthly threads use the format "Ask HN: Who is hiring? (Month Year)".
    Previous search queries missed them because Algolia's relevance ranking
    surfaces unrelated 'Ask HN' threads. Fix: search for the exact title
    pattern and also try the most recent month directly.
    """
    name = "hackernews"
    risk = "api"
    _ALGOLIA = "http://hn.algolia.com/api/v1/search"

    def enabled_for(self, profile) -> bool:
        return profile.remote_ok and bool(profile.kw_list or profile.role_list)

    def _find_hiring_threads(self) -> list[dict]:
        """Find the most recent 'Who is hiring?' threads via multiple queries."""
        import datetime as _dt
        now = _dt.datetime.now(_dt.timezone.utc)
        threads = []
        seen_ids = set()

        # Strategy 1: Search for exact title pattern with date sorting
        # Try current month and previous month
        for months_back in range(3):
            d = now - _dt.timedelta(days=30 * months_back)
            month_name = d.strftime("%B")
            year = d.year
            query = f"Who is hiring? ({month_name} {year})"
            try:
                r = requests.get(self._ALGOLIA, params={
                    "query": query,
                    "tags": "story",
                    "hitsPerPage": 3,
                }, headers=HEADERS, timeout=15)
                if r.ok:
                    for h in r.json().get("hits", []):
                        oid = h.get("objectID")
                        if oid and oid not in seen_ids:
                            title = (h.get("title") or "").lower()
                            if "who is hiring" in title:
                                seen_ids.add(oid)
                                threads.append(h)
            except Exception:
                pass

        # Strategy 2: Broader search if strategy 1 found nothing
        if not threads:
            try:
                r = requests.get(self._ALGOLIA, params={
                    "query": "Ask HN Who is hiring",
                    "tags": "story",
                    "hitsPerPage": 10,
                    "numericFilters": [f"created_at_i>{int(now.timestamp()) - 90*86400}"],
                }, headers=HEADERS, timeout=15)
                if r.ok:
                    for h in r.json().get("hits", []):
                        oid = h.get("objectID")
                        title = (h.get("title") or "").lower()
                        if oid and oid not in seen_ids and "who is hiring" in title:
                            seen_ids.add(oid)
                            threads.append(h)
            except Exception:
                pass

        return threads

    def fetch(self, profile) -> list[NormalizedJob]:
        threads = self._find_hiring_threads()
        if not threads:
            return []

        out: list[NormalizedJob] = []
        for t in threads:
            out.append(NormalizedJob(
                title=t.get("title", "HN: Who is hiring?") or "HN: Who is hiring?",
                company="Hacker News",
                url=f"https://news.ycombinator.com/item?id={t.get('objectID')}",
                source="hackernews",
                description=t.get("story_text") or "",
                location="Worldwide",
                is_remote=True,
                source_job_id=str(t.get("objectID", "")),
            ))
        return out
