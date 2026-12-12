"""ATS slug-harvesting engine.

Answer to "10,000 companies in Greenhouse/Lever/Ashby": we never list them -- we
DISCOVER them. Whenever a job URL from any source matches a known ATS pattern, we extract
the company slug and record it in ats_companies. Over time the table fills with thousands
of real hiring companies, all auto-polled. A periodic reseed top-ups from curated lists
and vendored slug pools (seeds/ats_slugs/, ~60k company boards).

Scale rule: connectors never poll the whole table. They draw an LRU-rotated slice
(see SLUG_BUDGETS / rotate_slugs) so the entire pool cycles through over days.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from db import SessionLocal
from models import AtsCompany, Event

# URL patterns -> (source, slug-extraction regex)
ATS_PATTERNS = {
    "greenhouse": re.compile(r"boards\.greenhouse\.io/([a-z0-9\-_]+)", re.I),
    "lever": re.compile(r"jobs\.lever\.co/([a-z0-9\-_]+)", re.I),
    "ashby": re.compile(r"jobs\.ashbyhq\.com/([a-z0-9\-_]+)", re.I),
    "smartrecruiters": re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/([a-z0-9\-_]+)(?:/jobs)?", re.I),
    "recruitee": re.compile(r"([a-z0-9\-_]+)\.recruitee\.com", re.I),
    "bamboohr": re.compile(r"([a-z0-9\-_]+)\.bamboohr\.com", re.I),
    "workable": re.compile(r"apply\.workable\.com(?:/:?[a-z]{2})?/([a-z0-9\-_]+)/?", re.I),
    "paylocity": re.compile(r"paylocity\.com/[Rr]ecruiting/[^/\s]*[/]?[A-Za-z]*/?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I),
    "icims": re.compile(r"(?:careers|search|jobs)\.icims\.com/(?:jobs|search)/?([a-zA-Z0-9\-_]+)", re.I),
}

# Per-cycle polling budget per source: how many boards each connector polls.
# With ~48 scrape cycles/day this rotates the whole pool roughly every N days:
# greenhouse(8.3k)/50 -> ~3.5d, lever(4.4k)/40 -> ~2.3d, bamboohr(11.3k)/25 -> ~9.5d.
SLUG_BUDGETS = {
    "greenhouse": 50,
    "lever": 40,
    "ashby": 30,
    "smartrecruiters": 30,
    "recruitee": 25,
    "bamboohr": 25,
    "workable": 20,
    "icims": 15,
    "paylocity": 10,
}


def rotate_slugs(s, source: str, budget: int) -> list[str]:
    """LRU slice of active slugs: never-checked first, then least-recently-checked."""
    rows = (s.query(AtsCompany.slug)
            .filter_by(source=source, active=True)
            .order_by(AtsCompany.last_checked_at.is_(None).desc(),
                      AtsCompany.last_checked_at.asc())
            .limit(budget)
            .all())
    return [r[0] for r in rows]


def mark_checked(source: str, slugs: list[str]) -> None:
    """Stamp last_checked_at for a polled batch (drives the rotation)."""
    if not slugs:
        return
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with SessionLocal() as s:
        (s.query(AtsCompany)
          .filter(AtsCompany.source == source, AtsCompany.slug.in_(list(set(slugs))))
          .update({"last_checked_at": now}, synchronize_session=False))
        s.commit()


def harvest_from_urls(urls: list[str]) -> int:
    """Scan a batch of job URLs, recording any ATS slugs found. Returns # new."""
    found = set()
    for url in urls:
        for source, pat in ATS_PATTERNS.items():
            m = pat.search(url or "")
            if m:
                found.add((source, m.group(1).lower()))

    added = 0
    with SessionLocal() as s:
        existing = {(c.source, c.slug) for c in s.query(AtsCompany).all()}
        for source, slug in found:
            if (source, slug) in existing:
                continue
            s.add(AtsCompany(source=source, slug=slug, discovered_via="url_harvest",
                             first_seen_at=datetime.now(timezone.utc).replace(tzinfo=None)))
            existing.add((source, slug))
            added += 1
        if added:
            s.commit()
    return added


CURATED_SEEDS = {
    "greenhouse": ["stripe", "netflix", "airbnb", "databricks", "openai", "anthropic",
                   "discord", "robinhood", "scale", "flexport", "ramp", "notion",
                   "gitlab", "shopify", "reddit", "coinbase", "lyft", "twitch", "doordash",
                   "square", "box", "datadog", "cloudera", "plaid", "brex", "wish",
                   "coursera", "thumbtack", "qualtrics", "zoom"],
    "lever": ["palantir", "ycombinator", "quora", "patreon", "artsy", "chime",
              "affirm", "benchling", "asana", "mixpanel", "foursquare", "smartrent",
              "lob", "cleo", "lattice", "ramp", "branch", "carta", "front", "intercom"],
    "ashby": ["linear", "retool", "ramp", "remote", "electric", "supabase",
              "baseten", "hex", "praxis", "ponder", "temporal", "runway", "descript",
              "cursor", "mercor", "koala", "openphone", "pulley"],
    "smartrecruiters": ["amazon", "spotify", "merck", "equinix", "atlassian", "shopify",
                         "box", "docuSign", "philips", "eqt", "veeva"],
}


def reseed() -> int:
    """Top up ats_companies: curated seeds every cycle, vendored slug pools weekly."""
    added = 0
    with SessionLocal() as s:
        existing = {(c.source, c.slug) for c in s.query(AtsCompany).all()}
        for source, slugs in CURATED_SEEDS.items():
            for slug in slugs:
                slug = slug.lower()
                if (source, slug) in existing:
                    continue
                s.add(AtsCompany(source=source, slug=slug, discovered_via="curated_seed",
                                 first_seen_at=datetime.now(timezone.utc).replace(tzinfo=None)))
                existing.add((source, slug))
                added += 1
        if added:
            s.commit()

    # Vendored pool ingest is expensive (~60k rows) -- gate to once per 7 days.
    with SessionLocal() as s:
        last = (s.query(Event)
                .filter(Event.type == "seed_pool_ingest")
                .order_by(Event.ts.desc())
                .first())
    if last:
        age = datetime.now(timezone.utc).replace(tzinfo=None) - last.ts
        if age < timedelta(days=7):
            return added

    pools = load_slug_pools()
    added_pool = 0
    with SessionLocal() as s:
        existing = {(c.source, c.slug) for c in s.query(AtsCompany).all()}
        for source, slugs in pools.items():
            for slug in slugs:
                if (source, slug) in existing:
                    continue
                s.add(AtsCompany(source=source, slug=slug, discovered_via="seed_pool",
                                 first_seen_at=datetime.now(timezone.utc).replace(tzinfo=None)))
                existing.add((source, slug))
                added_pool += 1
            # flush periodically to keep the session small
            if len(s.new) >= 5000:
                s.flush()
        s.add(Event(type="seed_pool_ingest", payload=json.dumps({"added": added_pool})))
        s.commit()
    return added + added_pool


SEED_DIR = Path(__file__).resolve().parent / "seeds" / "ats_slugs"

_PLAIN_LIST_FILES = {
    "ashby": "ashby_companies.json",
    "greenhouse": "greenhouse_companies.json",
    "lever": "lever_companies.json",
    "bamboohr": "bamboohr_companies.json",
    "icims": "icims_companies.json",
}


def load_slug_pools() -> dict[str, set[str]]:
    """Parse vendored datasets into {source -> set(slug)}. Formats vary per vendor."""
    pools: dict[str, set[str]] = {}

    def _add(source: str, raw: str) -> None:
        slug = str(raw).strip().strip("-").strip()
        if not slug:
            return
        pools.setdefault(source, set()).add(slug.lower())

    for source, fname in _PLAIN_LIST_FILES.items():
        p = SEED_DIR / fname
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text())
            if isinstance(data, list):
                for x in data:
                    if isinstance(x, str):
                        _add(source, x)
        except Exception:
            continue

    # paylocity: [{"guid": ..., "name": ..., "jobs": n}]
    p = SEED_DIR / "paylocity_companies_clean.json"
    if p.exists():
        try:
            for item in json.loads(p.read_text()):
                if isinstance(item, dict) and item.get("guid"):
                    _add("paylocity", item["guid"])
        except Exception:
            pass

    # workday: "subdomain|site|board" strings -- stored verbatim for the future
    # Workday connector to parse (CXS API needs all three parts).
    p = SEED_DIR / "workday_companies.json"
    if p.exists():
        try:
            for item in json.loads(p.read_text()):
                if isinstance(item, str) and "|" in item:
                    pools.setdefault("workday", set()).add(item.strip().lower())
        except Exception:
            pass

    # figshare directory: cross-check merge into gh/lever/ashby
    p = SEED_DIR / "figshare_ats_directory.csv"
    if p.exists():
        try:
            with open(p, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    vendor = (row.get("ats_vendor") or "").strip().lower()
                    slug = (row.get("board_slug") or "").strip()
                    if vendor in ("greenhouse", "lever", "ashby") and slug:
                        _add(vendor, slug)
        except Exception:
            pass

    return pools
