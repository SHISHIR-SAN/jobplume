"""Source connector framework.

Every job source implements SourceConnector.fetch(profile) -> list[NormalizedJob].
NormalizedJob is the canonical schema all sources map to, so they feed one funnel.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class NormalizedJob:
    title: str
    company: str
    url: str
    source: str                 # e.g. "linkedin", "greenhouse", "remotive"
    description: str = ""
    location: str | None = None
    country_code: str | None = None
    is_remote: bool = False
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None
    posted_at: datetime | None = None
    source_job_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def dedup_key(self) -> str:
        """Stable identity across boards (same role on multiple boards = one record)."""
        base = f"{self.title.strip().lower()}|{self.company.strip().lower()}|{self.url.split('?')[0]}"
        return re.sub(r"[^a-z0-9]", "_", base)[:191]


class SourceConnector:
    name: str = "base"
    risk: str = "api"            # "api" = official/public (low block risk); "scrape" = blockable
    regions: list[str] = field(default_factory=list)  # empty = global
    # Source lane shown to users during onboarding: boards | ats | aggregator |
    # freelance | gov. Users toggle lanes; registry filters on this.
    category: str = "boards"

    def enabled_for(self, profile) -> bool:
        """Return False to skip this source for a given user (e.g. ZipRecruiter outside US/CA)."""
        return True

    def fetch(self, profile) -> list[NormalizedJob]:
        raise NotImplementedError

    @staticmethod
    def _now() -> datetime:
        # Naive UTC for consistency with SQLite read-backs
        return datetime.now(timezone.utc).replace(tzinfo=None)


def keyword_soft_rank(items: list, kws: list[str] | None, text_of, cap: int | None = None) -> list:
    """Order items by keyword-hit count (descending), keeping ALL of them.

    Replaces the old hard `_kw_match` prefilter that dropped every non-matching
    listing before it ever reached the scoring pipeline. Consequences of the
    old behaviour: healthy APIs reported zero yield for niche keyword sets
    (tripping false rot alerts) and search-based lanes (LinkedIn) became the
    only visible source — a monoculture. Now matches surface first for the
    scorer while the general feed still flows through; relevance is decided
    downstream by scoring + geo gates, not substring matching."""
    items = list(items)
    if cap is not None:
        items = items[:cap]
    if not kws:
        return items
    kwl = [str(k).lower() for k in kws]

    def _blob(v) -> str:
        # accept either a single string or a tuple/list of fields
        return v if isinstance(v, str) else " ".join(str(x) for x in v)

    def _hits(it) -> int:
        blob = _blob(text_of(it)).lower()
        return sum(blob.count(k) for k in kwl)

    return sorted(items, key=_hits, reverse=True)


def clean_text(raw: str | None, limit: int = 20000) -> str:
    """Ingest hygiene (Phase 1): repair mojibake via ftfy, strip HTML via selectolax."""
    if not raw:
        return ""
    text = str(raw)
    try:
        from ftfy import fix_text
        text = fix_text(text)
    except ImportError:
        pass
    if "<" in text and ">" in text:
        try:
            from selectolax.parser import HTMLParser
            node = HTMLParser(text)
            for tag in node.css("script, style"):
                tag.decompose()
            body = node.body
            text = body.text(separator="\n") if body else text
        except Exception:
            text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:limit]


def norm_company(name: str | None) -> str:
    """Canonical company name via cleanco; plain lowercase fallback."""
    n = (name or "").strip()
    if not n:
        return ""
    try:
        from cleanco.clean import basename
        return basename(n).lower()
    except Exception:
        return n.lower()


class SourceError(Exception):
    """A connector failed upstream in a diagnosable way.

    Carries the evidence the alert needs: HTTP status, a sample of the body,
    and the URL that failed — so the admin gets a fix-first signal, not a
    "0 jobs" mystery.
    """

    def __init__(self, reason: str, status_code: int | None = None,
                 sample: str | None = None, url: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code
        self.sample = sample
        self.url = url

    def __str__(self) -> str:
        parts = [self.reason]
        if self.url:
            parts.append(self.url)
        if self.sample:
            parts.append(str(self.sample)[:120])
        return " | ".join(parts)


def http_json(url: str, *, params: dict | None = None, headers: dict | None = None,
              timeout: int = 20, source: str = "") -> Any:
    """GET a JSON endpoint; raise SourceError with evidence on any failure."""
    import requests as _requests
    try:
        r = _requests.get(url, params=params, headers=headers, timeout=timeout)
    except Exception as e:  # noqa: BLE001 — every failure mode is evidence
        raise SourceError(f"{source}: request failed: {e}", url=url) from e
    if r.status_code != 200:
        raise SourceError(f"{source}: HTTP {r.status_code}",
                          status_code=r.status_code,
                          sample=r.text[:300], url=url)
    try:
        return r.json()
    except Exception as e:  # noqa: BLE001
        raise SourceError(f"{source}: non-JSON body",
                          status_code=r.status_code,
                          sample=r.text[:300], url=url) from e
