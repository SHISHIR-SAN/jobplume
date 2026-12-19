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
    "colombia": "CO", "chile": "CL", "peru": "PE", "uruguay": "UY",
    "ecuador": "EC", "bolivia": "BO", "paraguay": "PY", "venezuela": "VE",
    "costa rica": "CR", "panama": "PA", "guatemala": "GT",
    "dominican republic": "DO", "czech republic": "CZ", "czechia": "CZ",
    "romania": "RO", "ukraine": "UA", "hungary": "HU", "greece": "GR",
    "bulgaria": "BG", "croatia": "HR", "serbia": "RS", "estonia": "EE",
    "latvia": "LV", "lithuania": "LT", "slovakia": "SK", "slovenia": "SI",
    "taiwan": "TW", "hong kong": "HK", "thailand": "TH", "qatar": "QA",
    "kuwait": "KW", "bahrain": "BH", "oman": "OM", "jordan": "JO",
    "lebanon": "LB", "ghana": "GH", "uganda": "UG", "tanzania": "TZ",
    "morocco": "MA", "tunisia": "TN",
    # Gulf/Middle East aliases
    "emirates": "AE", "kingdom of saudi arabia": "SA", "ksa": "SA",
    "state of qatar": "QA", "state of kuwait": "KW",
    "kingdom of bahrain": "BH", "sultanate of oman": "OM",
}

# Unambiguous uppercase country codes seen in location strings. Deliberately
# excludes "CA" (California vs Canada) and "IN" (India vs the word "in").
LOCATION_CODES = {
    "US": "US", "USA": "US", "U.S.": "US", "U.S.A.": "US",
    "UK": "GB", "UAE": "AE", "U.A.E.": "AE",
}

# A two-letter US state after a comma ("New York, NY", "Washington, DC").
# This is the single biggest source of false "worldwide" matches: ATS feeds
# routinely ship a city + state and omit the country.
US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID",
    "IL", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO",
    "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR",
    "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI",
    "WY", "DC",
}

US_STATE_NAMES = (
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
    "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
    "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
    "missouri", "montana", "nebraska", "nevada", "new hampshire",
    "new jersey", "new mexico", "new york", "north carolina", "north dakota",
    "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island",
    "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont",
    "virginia", "washington", "west virginia", "wisconsin", "wyoming",
    "district of columbia",
)

# Common US/Canada cities used without a country or state suffix.
US_CITIES = {
    "new york", "brooklyn", "san francisco", "seattle", "austin", "boston",
    "chicago", "los angeles", "denver", "atlanta", "washington", "dallas",
    "houston", "miami", "philadelphia", "phoenix", "san diego", "san jose",
    "portland", "minneapolis", "detroit", "nashville", "charlotte", "raleigh",
    "baltimore", "pittsburgh", "cleveland", "columbus", "indianapolis",
    "salt lake city", "las vegas", "orlando", "tampa", "st. louis",
    "saint louis", "sacramento", "oakland", "jersey city", "arlington",
    "reston", "mclean", "bethesda", "sunnyvale", "mountain view", "palo alto",
    "menlo park", "redwood city", "cupertino", "santa clara", "irvine",
    "plano", "frisco", "boulder",
}

CA_PROVINCES = {
    "ON", "BC", "AB", "QC", "MB", "SK", "NS", "NB", "NL", "PE",
}
CA_CITIES = {"toronto", "vancouver", "montreal", "ottawa", "calgary",
             "edmonton", "winnipeg", "halifax", "quebec city"}

# US-centric location phrases that are not cities or states.
US_REGION_PHRASES = ("east coast", "west coast", "eastern time",
                     "pacific time", "eastern standard time",
                     "pacific standard time")

# City-only locations that carry a clear country, for feeds that omit it.
CITY_COUNTRIES = {
    "bogota": "CO", "bogotá": "CO", "medellin": "CO", "medellín": "CO",
    "mexico city": "MX", "sao paulo": "BR", "são paulo": "BR",
    "buenos aires": "AR", "santiago": "CL", "lima": "PE",
    "london": "GB", "paris": "FR", "berlin": "DE", "madrid": "ES",
    "amsterdam": "NL", "dublin": "IE", "singapore": "SG", "dubai": "AE",
    "tel aviv": "IL", "sydney": "AU", "melbourne": "AU", "auckland": "NZ",
    "tokyo": "JP", "seoul": "KR", "manila": "PH", "jakarta": "ID",
    "kuala lumpur": "MY", "ho chi minh": "VN", "hanoi": "VN",
    "karachi": "PK", "dhaka": "BD", "colombo": "LK", "kathmandu": "NP",
    "cairo": "EG", "lagos": "NG", "nairobi": "KE", "cape town": "ZA",
    "johannesburg": "ZA",
    # Middle East cities commonly shipped without the country
    "abu dhabi": "AE", "sharjah": "AE", "ajman": "AE", "al ain": "AE",
    "riyadh": "SA", "jeddah": "SA", "dammam": "SA", "khobar": "SA",
    "al jubail": "SA", "al hofuf": "SA", "neom": "SA",
    "doha": "QA", "kuwait city": "KW", "manama": "BH", "muscat": "OM",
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

WORLDWIDE_TERMS = ("worldwide", "world-wide", "anywhere", "any location",
                   "global remote", "remote worldwide", "work from anywhere",
                   "location independent", "globally remote", "remote - global")
REMOTE_TERMS = ("remote", "work from home", "wfh", "telecommute", "distributed",
                "home based", "home-based", "virtual")
HYBRID_TERMS = ("hybrid", "flexible", "partially remote", "part remote")

# "Fully remote" / "remote-first" are *remote*, not *worldwide*: most US
# companies use them for a role that still requires US residency. Only these
# stronger phrases in a description promote an unpinned role to worldwide.
WORLDWIDE_STRONG = ("worldwide", "world-wide", "work from anywhere",
                    "anywhere in the world", "global remote", "remote worldwide",
                    "location independent", "anywhere on earth",
                    "globally remote", "fully distributed worldwide")

_RESTRICT_COUNTRIES = (
    "united states|u\\.s\\.a\\.|u\\.s\\.|usa|us|"
    "united kingdom|u\\.k\\.|uk|england|"
    "canada|australia|germany|france|netherlands|spain|ireland|singapore|"
    "india|european union|eu"
)
_RESTRICT_MAP = {
    "united states": "US", "u.s.a.": "US", "u.s.": "US", "usa": "US", "us": "US",
    "united kingdom": "GB", "u.k.": "GB", "uk": "GB", "england": "GB",
    "canada": "CA", "australia": "AU", "germany": "DE", "france": "FR",
    "netherlands": "NL", "spain": "ES", "ireland": "IE", "singapore": "SG",
    "india": "IN", "european union": "EU", "eu": "EU",
}

# Restriction sentences only. Incidental mentions ("our teams in the US") must
# not pin a role; "must be based in the US" must.
_RESTRICT_PATTERNS = (
    re.compile(r"\b(?:must|only|required?|need(?:s)?)\s+(?:to\s+)?(?:be\s+)?"
               r"(?:based|located|resid\w*|liv\w*)\s+(?:in|within)\s+(?:the\s+)?"
               rf"({_RESTRICT_COUNTRIES})(?![A-Za-z])"),
    re.compile(r"\b(?:authorized|eligible|permitted|able)\s+to\s+work\s+in\s+"
               rf"(?:the\s+)?({_RESTRICT_COUNTRIES})(?![A-Za-z])"),
    re.compile(r"\b(?:open|available|limited)\s+(?:only\s+)?to\s+"
               r"(?:candidates|applicants|residents)\s+(?:in|from|within)\s+"
               rf"(?:the\s+)?({_RESTRICT_COUNTRIES})(?![A-Za-z])"),
    re.compile(r"\bonly\s+considering\s+(?:candidates|applicants)\s+"
               rf"(?:in|from|within)\s+(?:the\s+)?({_RESTRICT_COUNTRIES})(?![A-Za-z])"),
    re.compile(r"\bremote\s+(?:in|within|inside)\s+(?:the\s+)?"
               rf"({_RESTRICT_COUNTRIES})(?![A-Za-z])"),
    re.compile(r"\bremote\s*[-–(]\s*"
               rf"({_RESTRICT_COUNTRIES})(?![A-Za-z])"),
    re.compile(r"\b(?:this|the)\s+(?:role|position|job)\s+is\s+"
               rf"(?:based|located)\s+in\s+(?:the\s+)?({_RESTRICT_COUNTRIES})(?![A-Za-z])"),
    re.compile(r"\b(?:us|u\.s\.|usa)\s+remote\b"),
    re.compile(r"\b(?:us|u\.s\.|usa|united states)[- ]"
               r"(?:based|only|residents?|citizens?)\b"),
    re.compile(r"\b(?:must|need(?:s)?\s+to)\s+(?:be\s+)?(?:a\s+)?"
               r"(us|u\.s\.)\s+(?:citizen|resident|person)\b"),
)


@dataclass
class GeoInfo:
    scope: str                 # worldwide | region | country | unknown
    country: str | None = None
    region: str | None = None
    is_remote: bool = False
    is_hybrid: bool = False
    raw: str = ""
    source: str = ""          # connector name, for remote-only-board trust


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
    # India city/state shorthand before US state codes, so "Pune, IN" (India)
    # is not mistaken for Indiana.
    if any(re.search(rf"\b{re.escape(c)}\b", loc) for c in INDIA_CITIES):
        return "IN"
    if re.search(rf",\s*({'|'.join(sorted(US_STATE_CODES))})\b", raw, re.I):
        return "US"
    if any(re.search(rf"\b{re.escape(s)}\b", loc) for s in US_STATE_NAMES):
        return "US"
    if re.search(rf",\s*({'|'.join(sorted(CA_PROVINCES))})\b", raw, re.I):
        return "CA"
    if any(re.search(rf"\b{re.escape(p)}\b", loc) for p in US_REGION_PHRASES):
        return "US"
    if any(re.search(rf"\b{re.escape(c)}\b", loc) for c in US_CITIES):
        return "US"
    if any(re.search(rf"\b{re.escape(c)}\b", loc) for c in CA_CITIES):
        return "CA"
    for city, cc in CITY_COUNTRIES.items():
        if re.search(rf"\b{re.escape(city)}\b", loc):
            return cc
    return None


def _country_from_restriction(desc: str) -> str | None:
    """Country pinned by an explicit eligibility sentence in the description."""
    if not desc:
        return None
    for pattern in _RESTRICT_PATTERNS:
        m = pattern.search(desc)
        if not m:
            continue
        token = (m.group(1) if m.groups() else "us").strip().lower()
        return _RESTRICT_MAP.get(token, "US")
    return None


def classify(job) -> GeoInfo:
    """Classify a Job's geography from location, flags and description."""
    source = str(getattr(job, "source", "") or "").lower()
    loc = _norm(job.location or "")
    title = _norm(job.title or "")
    desc = _norm((job.description or "")[:2500])
    blob = f"{loc} | {title} | {desc}"

    is_remote = bool(job.is_remote)
    if not is_remote and any(t in blob for t in REMOTE_TERMS):
        is_remote = True
    is_hybrid = any(t in blob for t in HYBRID_TERMS)

    # explicit country from the connector, else from the location field only,
    # else from an explicit eligibility sentence in the description
    country = (job.country_code or "").upper() or None
    if not country:
        country = _country_from_location(job.location)
    if not country:
        country = _country_from_restriction(desc)

    # regions are also location-only: a JD mentioning "Asia" must not relabel a
    # US role as APAC.
    region = None
    for term, code in REGIONS.items():
        if re.search(rf"\b{re.escape(term)}\b", loc):
            region = code
            break

    # Promote to worldwide only on a strong signal. "Fully remote" in a JD is
    # not one: it routinely describes a US-only role.
    loc_worldwide = any(t in loc for t in WORLDWIDE_TERMS)
    desc_worldwide = any(t in desc for t in WORLDWIDE_STRONG)
    if (loc_worldwide or desc_worldwide) and not country:
        return GeoInfo("worldwide", None, region, True, is_hybrid, loc, source)

    if country:
        return GeoInfo("country", country, region, is_remote, is_hybrid, loc, source)
    if region:
        return GeoInfo("region", None, region, is_remote, is_hybrid, loc, source)
    if is_remote:
        return GeoInfo("unknown", None, None, True, is_hybrid, loc, source)
    return GeoInfo("unknown", None, None, False, is_hybrid, loc, source)


def lane_for(info: GeoInfo, criteria, parsed=None) -> tuple[str | None, str | None]:
    """Return (pay_lane, reject_reason). pay_lane None + reason == rejection.

    The operator is in India and only wants roles they can actually take:
      * Lane A — worldwide remote (explicitly global / work-from-anywhere)
      * Lane B — India (remote / hybrid / onsite)

    A role pinned to the US, UK, EU, Canada, Australia, Gulf, etc. is *not*
    applicable unless the posting explicitly says worldwide. This is decided from
    the location/connector country, not from a list of city names in the JD, so
    "Remote, US", "Dallas", "New York, NY" and "US only" all collapse to the same
    `geo:country_pinned` rejection. No per-city keyword whack-a-mole.
    """
    geo = criteria.geo
    lane_a = geo.get("lane_a", {})
    lane_b = geo.get("lane_b", {})

    lane_b_countries = {str(c).upper() for c in (lane_b.get("countries") or ["IN"])}

    # Lane B: configured market (India only by default; Gulf removed).
    if info.country:
        if info.country in lane_b_countries:
            if not lane_b.get("enabled", True):
                return None, "geo:lane_b_disabled"
            india = info.country == "IN"
            remote_lane = "india_remote" if india else "mena_remote"
            onsite_lane = "india_onsite" if india else "mena_onsite"
            if info.is_remote:
                return remote_lane, None
            if info.is_hybrid:
                if lane_b.get("allow_hybrid", True):
                    return onsite_lane, None
                return None, "geo:hybrid_not_allowed"
            if lane_b.get("allow_onsite", True):
                # A location like "Bengaluru, India" is an explicit onsite role.
                # Demanding a WFH signal here is what silently rejected every
                # India office job. Onsite is allowed directly.
                return onsite_lane, None
            return None, "geo:onsite_not_allowed"
        # Any other country: US/UK/EU/CA/AU/... not applicable from India.
        # There is deliberately no "relaxed" escape hatch for primary or
        # aspirational functions: "Remote, US" is US-only, not worldwide.
        return None, "geo:country_pinned"

    # Lane A: explicit worldwide/global remote.
    if info.scope == "worldwide":
        return ("global_remote", None) if lane_a.get("enabled", True) else (None, "geo:lane_a_disabled")

    # A broad region is only usable if it matches a market we can work in.
    if info.scope == "region":
        allowed = info.region in ("APAC",) and lane_a.get("allow_region_remote")
        if info.region == "ME" and lane_b.get("enabled", True):
            allowed = True
        if allowed:
            return "global_remote", None
        return None, "geo:region_pinned"

    # Bare "Remote" with no country and no worldwide phrase is usually a
    # country-pinned US role in disguise. For remote-only job boards (where
    # postings are remote by definition and country pins are already extracted),
    # accept the remaining unpinned remote roles as global-remote instead of
    # dropping them as unverifiable.
    if info.is_remote and lane_a.get("allow_unknown_remote", False):
        return "global_remote", None
    if info.is_remote:
        trusted_remote_sources = {
            "remotive", "himalayas", "jobicy", "remoteok", "weworkremotely",
        }
        if info.source in trusted_remote_sources:
            return "global_remote", None
        return None, "geo:unverifiable_remote"
    return None, "geo:not_remote"
