"""Source framework: HTTP helpers + the Source contract."""
from __future__ import annotations

import html
import re
from datetime import datetime, timezone
from typing import Any

import requests

UA = "JobPlumeBot/1.0 (+personal job search; contact via jobplume.com)"
DEFAULT_TIMEOUT = 20


class SourceError(Exception):
    def __init__(self, reason: str, status_code: int | None = None,
                 sample: str | None = None, url: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code
        self.sample = sample
        self.url = url

    def __str__(self) -> str:
        bits = [self.reason]
        if self.url:
            bits.append(self.url)
        if self.sample:
            bits.append(str(self.sample)[:100])
        return " | ".join(bits)


def fetch_json(url: str, *, method: str = "GET", params: dict | None = None,
               data: dict | None = None, headers: dict | None = None,
               timeout: int = DEFAULT_TIMEOUT, source: str = "") -> Any:
    h = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        h.update(headers)
    try:
        r = requests.request(method, url, params=params, json=data, headers=h, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        raise SourceError(f"{source}: request failed: {e}", url=url) from e
    if r.status_code != 200:
        raise SourceError(f"{source}: HTTP {r.status_code}", status_code=r.status_code,
                          sample=r.text[:200], url=url)
    try:
        return r.json()
    except Exception as e:  # noqa: BLE001
        raise SourceError(f"{source}: non-JSON", status_code=r.status_code,
                          sample=r.text[:200], url=url) from e


def strip_html(raw: str | None, limit: int = 20000) -> str:
    if not raw:
        return ""
    text = str(raw)
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()[:limit]


def parse_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, (int, float)):
            ts = float(value)
            if ts > 1e11:          # milliseconds (Lever, some boards)
                ts /= 1000.0
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        s = str(value).strip()
        if s.isdigit():
            ts = float(s)
            if ts > 1e11:
                ts /= 1000.0
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        s = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:  # noqa: BLE001
        return None


class Source:
    name: str = "base"
    category: str = "boards"      # ats | boards | keyed | aggregator
    risk: str = "api"

    def __init__(self) -> None:
        self.last_stats: dict[str, int] = {"fetched": 0, "returned": 0, "skipped": 0}
        self.errors: list[str] = []

    def enabled_for(self, criteria) -> bool:
        return True

    def fetch(self, criteria, budget: int | None = None) -> list:
        raise NotImplementedError

    # helpers -------------------------------------------------------------
    def _reset(self) -> None:
        self.last_stats = {"fetched": 0, "returned": 0, "skipped": 0}
        self.errors = []

    def _err(self, msg: str) -> None:
        self.errors.append(msg[:300])


def title_prefilter(criteria, title: str) -> bool:
    """Cheap title-only check used to avoid fetching detail for obviously
    out-of-scope roles. Never used as the final gate."""
    from jobpipeline.taxonomy import load_taxonomy
    tax = load_taxonomy()
    parsed = tax.parse(title)
    if parsed.function is None:
        return False
    return parsed.function in criteria.functions


def salary_from_fields(lo: Any, hi: Any, ccy: str | None, period: str | None,
                       basis: str = "gross"):
    from jobpipeline.pay import Salary
    try:
        lo_f = float(lo) if lo not in (None, "") else None
        hi_f = float(hi) if hi not in (None, "") else None
    except (TypeError, ValueError):
        return None
    if lo_f is None and hi_f is None:
        return None
    c = (ccy or "USD").upper()
    b = "ctc" if (c == "INR" and basis == "gross") else basis
    return Salary(min=lo_f, max=hi_f, currency=c,
                  period=(period or "year").lower(), basis=b)
