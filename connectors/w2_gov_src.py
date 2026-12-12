"""W2 Government job board connectors — free public APIs.

Arbeitsagentur:   arbeitsagentur.de (Germany's federal employment agency)
Job Bank Canada:  jobbank.gc.ca (Canadian government job board)
EURES:            eures.ec.europa.eu (European job portal)
France Travail:   francetravail.fr (French government employment agency)
"""
from __future__ import annotations

from datetime import datetime, timezone

import requests

from connectors.base import NormalizedJob, SourceConnector, keyword_soft_rank

HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"}


def _dt(value):
    if value is None:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, tz=timezone.utc).replace(tzinfo=None)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except Exception:
        return None


def _cc(location: str) -> str | None:
    if not location:
        return None
    import pycountry
    for seg in reversed([s.strip() for s in str(location).split(",") if s.strip()]):
        try:
            return pycountry.countries.lookup(seg).alpha_2
        except LookupError:
            continue
    return None


class _GovConnector(SourceConnector):
    risk = "api"
    MAX_MATCHED = 50

    def fetch(self, profile) -> list[NormalizedJob]:
        try:
            raw_items = self._fetch_raw(profile)
        except Exception as e:
            print(f"⚠️ {self.name} error: {e}")
            return []
        kws = [k.lower() for k in (profile.kw_list or profile.role_list)]
        parsed = []
        for item in raw_items:
            nj = self.parse(item)
            if nj:
                parsed.append(nj)
                if len(parsed) >= self.MAX_MATCHED:
                    break
        return keyword_soft_rank(parsed, kws, lambda j: (j.title, j.company, j.location, j.description[:500]))

    def _fetch_raw(self, profile) -> list[dict]:
        raise NotImplementedError

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        raise NotImplementedError


class ArbeitsagenturConnector(_GovConnector):
    """Germany's Federal Employment Agency — public job search API.

    API: GET https://rest.arbeitsagentur.de/jobsuche/Job suche
    No auth needed, returns XML/JSON.
    """
    name = "arbeitsagentur"
    category = "gov"
    endpoint = "https://rest.arbeitsagentur.de/jobsuche/JobSuche"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    self.endpoint,
                    params={"was": kw, "umkreis": 0, "seite": 1, "angebotsTyp": "VZ"},
                    headers=HEADERS, timeout=25,
                )
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("stellenangebote", []))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("titel") or item.get("bezeichnung")
        url = item.get("url") or item.get("externUrl")
        if not title:
            return None
        company = item.get("firma") or item.get("arbeitgeber") or "N/A"
        loc = item.get("arbeitort") or item.get("standort") or ""
        if isinstance(loc, dict):
            loc = loc.get("arbeitsort", "")
        salary = item.get("verdienst") or {}
        lo = salary.get("verdienstVon") if isinstance(salary, dict) else None
        hi = salary.get("verdienstBis") if isinstance(salary, dict) else None
        return NormalizedJob(
            title=title,
            company=company,
            url=url or "",
            source="arbeitsagentur",
            description=item.get("freitext") or "",
            location=loc or None,
            country_code="DE",
            is_remote=False,
            salary_min=lo if isinstance(lo, (int, float)) else None,
            salary_max=hi if isinstance(hi, (int, float)) else None,
            salary_currency="EUR",
            posted_at=_dt(item.get("aktualisierung") or item.get("erstelltAm")),
            source_job_id=str(item.get("angebotsId", "")),
        )


class JobBankCanadaConnector(_GovConnector):
    """Canada's Job Bank — public JSON search API.

    API: GET https://www.jobbank.gc.ca/jobsearch/jobsearch?searchstring={kw}&sort=M
    Returns HTML; we parse the embedded JSON-LD.
    """
    name = "jobbank_canada"
    category = "gov"
    endpoint = "https://www.jobbank.gc.ca/jobsearch/jobsearch"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    self.endpoint,
                    params={"searchstring": kw, "sort": "M"},
                    headers=HEADERS, timeout=25,
                )
                if r.status_code == 200:
                    import json, re
                    matches = re.findall(r'<script type="application/ld\+json">(.*?)</script>', r.text, re.S)
                    for m in matches:
                        try:
                            data = json.loads(m)
                            if isinstance(data, list):
                                all_items.extend(data)
                            elif isinstance(data, dict) and data.get("@type") == "JobPosting":
                                all_items.append(data)
                        except Exception:
                            continue
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title")
        url = item.get("url") or item.get("href")
        if not title:
            return None
        org = item.get("hiringOrganization") or {}
        company = org.get("name") if isinstance(org, dict) else "N/A"
        loc_data = item.get("jobLocation") or {}
        if isinstance(loc_data, dict):
            addr = loc_data.get("address") or {}
            loc = addr.get("addressLocality") or addr.get("addressRegion") or ""
            cc = addr.get("addressCountry") or "CA"
        elif isinstance(loc_data, list) and loc_data:
            addr = loc_data[0].get("address") or {}
            loc = addr.get("addressLocality") or ""
            cc = addr.get("addressCountry") or "CA"
        else:
            loc = ""
            cc = "CA"
        return NormalizedJob(
            title=title,
            company=company,
            url=url or "",
            source="jobbank_canada",
            description=item.get("description") or "",
            location=loc or None,
            country_code=cc,
            is_remote=False,
            posted_at=_dt(item.get("datePosted")),
            source_job_id=str(item.get("identifier", {}).get("value", "") if isinstance(item.get("identifier"), dict) else ""),
        )


class EURESConnector(_GovConnector):
    """EURES — European Job Portal (EU-wide government jobs).

    API: GET https://api.eures.europa.eu/job_search (or similar)
    Public search endpoint for European Economic Area jobs.
    """
    name = "eures"
    category = "gov"
    endpoint = "https://ec.europa.eu/esf/api/v1/jobs"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    self.endpoint,
                    params={"q": kw, "pageSize": 50, "sortField": "relevance"},
                    headers=HEADERS, timeout=25,
                )
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("jobs", data.get("results", [])))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("title") or item.get("name")
        url = item.get("url") or item.get("link")
        if not title:
            return None
        company = item.get("company") or item.get("employer") or "N/A"
        if isinstance(company, dict):
            company = company.get("name", "N/A")
        loc = item.get("location") or item.get("city") or ""
        if isinstance(loc, dict):
            loc = loc.get("name", "")
        return NormalizedJob(
            title=title,
            company=company,
            url=url or "",
            source="eures",
            description=item.get("description") or "",
            location=loc or None,
            country_code=_cc(loc),
            is_remote=bool(item.get("remote")),
            posted_at=_dt(item.get("created") or item.get("datePosted")),
            source_job_id=str(item.get("id", "")),
        )


class FranceTravailConnector(_GovConnector):
    """France Travail (formerly Pôle Emploi) — French government employment API.

    API: GET https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search
    Free registration at: francetravail.fr/entreprises/recruter/les-api
    """
    name = "francetravail"
    category = "gov"
    endpoint = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"

    def _fetch_raw(self, profile) -> list[dict]:
        kws = profile.kw_list or profile.role_list or []
        all_items = []
        for kw in kws[:3]:
            try:
                r = requests.get(
                    self.endpoint,
                    params={"motsCles": kw, "range": "0-49"},
                    headers=HEADERS, timeout=25,
                )
                if r.status_code == 200:
                    data = r.json()
                    all_items.extend(data if isinstance(data, list) else data.get("resultats", []))
            except Exception:
                continue
        return all_items[:50]

    @staticmethod
    def parse(item: dict) -> NormalizedJob | None:
        title = item.get("intitule") or item.get("title")
        url = item.get("lienOffre") or item.get("url")
        if not title:
            return None
        company = item.get("entreprise") or {}
        if isinstance(company, dict):
            company = company.get("nom", "N/A")
        loc = item.get("lieuTravail") or {}
        if isinstance(loc, dict):
            loc = loc.get("libelle", "")
        return NormalizedJob(
            title=title,
            company=company if isinstance(company, str) else "N/A",
            url=url or "",
            source="francetravail",
            description=item.get("description") or "",
            location=loc or None,
            country_code="FR",
            is_remote=False,
            posted_at=_dt(item.get("dateCreation") or item.get("dateParution")),
            source_job_id=str(item.get("id", "")),
        )
