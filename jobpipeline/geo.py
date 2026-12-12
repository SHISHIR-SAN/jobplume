"""Geographic classification and the two-lane gate.

Lane A: worldwide remote (primary).
Lane B: India onsite/hybrid with a WFH signal (top-up).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

COUNTRY_NAMES = {
    "india": "IN", "indian": "IN", "bharat": "IN",
    "united states": "US", "usa": "US", "us": "US", "u.s.": "US", "us only": "US",
    "united states of america": "US", "great britain": "GB",
    "united kingdom": "GB", "uk": "GB", "england": "GB", "britain": "GB",
    "canada": "CA", "australia": "AU", "new zealand": "NZ",
    "germany": "DE", "france": "FR", "netherlands": "NL", "spain": "ES",
    "ireland": "IE", "poland": "PL", "portugal": "PT", "italy": "IT",
    "singapore": "SG", "japan": "JP", "south korea": "KR", "china": "CN",
    "philippines": "PH", "indonesia": "ID", "malaysia": "MY", "vietnam": "VN",
    "pakistan": "PK", "bangladesh": "BD", "sri lanka": "LK", "nepal": "NP",
    "united arab emirates": "AE", "uae": "AE", "saudi arabia": "SA",
    "south africa": "ZA", "nigeria": "NG", "kenya": "KE", "brazil": "BR",
    "mexico": "MX", "argentina": "AR", "switzerland": "CH", "sweden": "SE",
    "norway": "NO", "denmark": "DK", "finland": "FI", "belgium": "BE",
    "austria": "AT", "israel": "IL", "turkey": "TR", "egypt": "EG",
}

# Unambiguous uppercase country codes seen in location strings. Deliberately
# excludes "CA" (California vs Canada) and "IN" (India vs the word "in").
LOCATION_CODES = {
    "US": "US", "USA": "US", "U.S.": "US", "U.S.A.": "US",
    "UK": "GB", "UAE": "AE", "U.A.E.": "AE",
}

INDIA_CITIES = {
    "bengaluru", "bangalore", "mumbai", "delhi", "new delhi", "gurgaon",
    "gurugram", "noida", "hyderabad", "chennai", "pune", "kolkata",
    "ahmedabad", "jaipur", "indore", "kochi", "cochin", "coimbatore",
    "chandigarh", "lucknow", "nagpur", "trivandrum", "thiruvananthapuram",
    "mysore", "mysuru", "vadodara", "surat", "visakhapatnam", "bhubaneswar",
}

REGIONS = {
    "emea": "EMEA", "apac": "APAC", "asia pacific": "APAC", "asia": "APAC",
    "europe": "EU", "eu only": "EU", "americas": "AM", "latam": "LATAM",
    "north america": "NA", "middle east": "ME", "africa": "AF",
}

WORLDWIDE_TERMS = ("worldwide", "anywhere", "any location", "global remote",
                   "fully remote", "remote worldwide", "work from anywhere",
                   "location independent")
REMOTE_TERMS = ("remote", "work from home", "wfh", "telecommute", "distributed",
                "home based", "home-based", "virtual")
HYBRID_TERMS = ("hybrid", "flexible", "partially remote", "part remote")


@dataclass
class GeoInfo:
    scope: str                 # worldwide | region | country | unknown
    country: str | None = None
    region: str | None = None
    is_remote: bool = False
    is_hybrid: bool = False
    raw: str = ""


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower())


def _country_from_location(raw: str | None) -> str | None:
    """Country from the location field only.

    Descriptions are full of incidental country mentions ("teams in India"),
    so scanning them for country names causes dangerous false positives. The
    location string is the authoritative signal; connectors that know the country
    set `job.country_code` directly.
    """
    if not raw:
        return None
    for code, cc in LOCATION_CODES.items():
        if re.search(rf"(?<![A-Za-z]){re.escape(code)}(?![A-Za-z])", raw):
            return cc
    loc = _norm(raw)
    for name, code in COUNTRY_NAMES.items():
        if re.search(rf"\b{re.escape(name)}\b", loc):
            return code
    if any(re.search(rf"\b{re.escape(c)}\b", loc) for c in INDIA_CITIES):
        return "IN"
    return None


def classify(job) -> GeoInfo:
    """Classify a Job's geography from location, flags and description."""
    loc = _norm(job.location or "")
    title = _norm(job.title or "")
    desc = _norm((job.description or "")[:2500])
    blob = f"{loc} | {title} | {desc}"

    is_remote = bool(job.is_remote)
    if not is_remote and any(t in blob for t in REMOTE_TERMS):
        is_remote = True
    is_hybrid = any(t in blob for t in HYBRID_TERMS)

    # explicit country from the connector, else from the location field only
    country = (job.country_code or "").upper() or None
    if not country:
        country = _country_from_location(job.location)

    # regions are also location-only: a JD mentioning "Asia" must not relabel a
    # US role as APAC.
    region = None
    for term, code in REGIONS.items():
        if re.search(rf"\b{re.escape(term)}\b", loc):
            region = code
            break

    # worldwide wins over a weak region mention only if no country is pinned
    if any(t in blob for t in WORLDWIDE_TERMS) and not country:
        return GeoInfo("worldwide", None, region, True, is_hybrid, loc)

    if country:
        return GeoInfo("country", country, region, is_remote, is_hybrid, loc)
    if region:
        return GeoInfo("region", None, region, is_remote, is_hybrid, loc)
    if is_remote:
        return GeoInfo("unknown", None, None, True, is_hybrid, loc)
    return GeoInfo("unknown", None, None, False, is_hybrid, loc)


def lane_for(info: GeoInfo, criteria) -> tuple[str | None, str | None]:
    """Return (pay_lane, reject_reason). pay_lane None + reason == rejection."""
    geo = criteria.geo
    lane_a = geo.get("lane_a", {})
    lane_b = geo.get("lane_b", {})

    # Lane B: India
    if info.country == "IN":
        if not lane_b.get("enabled", True):
            return None, "geo:lane_b_disabled"
        if info.is_remote:
            return "india_remote", None
        if lane_b.get("allow_onsite") or info.is_hybrid and lane_b.get("allow_hybrid"):
            if lane_b.get("require_wfh_signal"):
                signals = [t.lower() for t in lane_b.get("wfh_terms", [])]
                blob = (info.raw or "") + " " + ("hybrid" if info.is_hybrid else "")
                if not any(s in blob for s in signals):
                    return None, "geo:wfh_signal_missing"
            return "india_onsite", None
        return None, "geo:onsite_not_allowed"

    # Lane A: worldwide / region
    if info.scope == "worldwide":
        return ("global_remote", None) if lane_a.get("enabled", True) else (None, "geo:lane_a_disabled")

    if info.scope == "region":
        allowed_region = info.region in ("APAC",) and lane_a.get("allow_region_remote")
        if allowed_region:
            return "global_remote", None
        return None, "geo:region_pinned"

    if info.scope == "country":
        return None, "geo:country_pinned"

    # unknown
    if info.is_remote:
        if lane_a.get("require_worldwide", True):
            return None, "geo:unverifiable_remote"
        return "global_remote", None
    return None, "geo:not_remote"
