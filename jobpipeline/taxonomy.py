"""Title taxonomy: parse a job title into seniority × function × domain.

Never enumerate titles; parse them. See docs/03-design/title-taxonomy.md.

Matching rules (deliberate, tested):
  - Seniority tokens are whole-word/phrase matches, longest token first.
  - Function stems are matched as:
        * phrases  -> substring phrase match
        * words    -> exact word match if len < 6, prefix match if len >= 6
                     (so "annotat" matches "annotation", "sales" never
                      matches "salesforce")
  - Strong titles score 1.0; stems score 0.75 in title, 0.55 in JD.
  - Anti-function phrases hard-block a function match.
  - Unparsed (function_score < 0.40) is reported, never silently dropped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config" / "taxonomy"

_PUNCT = re.compile(r"[^a-z0-9\s+#./-]")
_SPACE = re.compile(r"\s+")


def normalize(text: str | None) -> str:
    """Lowercase, strip punctuation (keep +/#/./-), collapse whitespace."""
    if not text:
        return ""
    t = str(text).lower()
    t = t.replace("&", " and ")
    t = _PUNCT.sub(" ", t)
    t = t.replace(".", " ")
    t = _SPACE.sub(" ", t)
    return t.strip()


def _words(text: str) -> list[str]:
    return normalize(text).split()


@dataclass
class ParsedTitle:
    band: str = "mid"
    function: str | None = None
    function_score: float = 0.0
    domain: str | None = None
    domain_score: float = 0.0
    matched_function_tokens: list[str] = field(default_factory=list)
    matched_domain_tokens: list[str] = field(default_factory=list)
    parsed: bool = False

    @property
    def unparsed(self) -> bool:
        return self.function_score < 0.40


def _load_yaml(path: Path) -> dict:
    if yaml is None:
        raise RuntimeError("PyYAML is required for configuration")
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _phrase_in(phrase: str, text: str) -> bool:
    """Whole-phrase containment on normalized text."""
    p = normalize(phrase)
    if not p:
        return False
    return f" {p} " in f" {text} "


def _word_hit(stem: str, text: str) -> bool:
    """Exact word for short stems, prefix for long stems; phrases by substring."""
    s = normalize(stem)
    if not s:
        return False
    if " " in s:
        return _phrase_in(s, text)
    words = text.split()
    if len(s) >= 6:
        return any(w.startswith(s) for w in words)
    return s in words


class Taxonomy:
    """Loaded vocabularies + parser."""

    def __init__(self, config_dir: Path | str | None = None):
        self.dir = Path(config_dir) if config_dir else CONFIG_DIR
        self._load()

    # ------------------------------------------------------------------ load
    def _load(self) -> None:
        sens = _load_yaml(self.dir / "seniority.yaml")
        self.bands: dict[str, dict] = sens.get("bands", {})
        self.entry_overrides: list[str] = [
            normalize(x) for x in sens.get("entry_overrides", [])
        ]
        # longest token first so "assistant manager" beats "manager"
        self.seniority_tokens: list[tuple[str, str]] = []
        for band, spec in self.bands.items():
            for tok in spec.get("tokens", []):
                self.seniority_tokens.append((normalize(tok), band))
        self.seniority_tokens.sort(key=lambda x: len(x[0]), reverse=True)

        fn = _load_yaml(self.dir / "functions.yaml")
        self.functions: dict[str, dict] = fn.get("functions", {})
        self.anti_functions: list[str] = [
            normalize(x) for x in fn.get("anti_functions", [])
        ]

        dom = _load_yaml(self.dir / "domains.yaml")
        self.domains: dict[str, dict] = dom.get("domains", {})

        self._overrides: dict[str, Any] = {
            "extra_function_stems": {},
            "extra_domain_terms": {},
            "blocked_titles": [],
        }

    def apply_overrides(self, overrides: dict | None) -> None:
        """Merge learned overrides (from criteria) into the vocabularies."""
        if not overrides:
            return
        self._overrides.update(overrides)
        for fn_key, stems in (overrides.get("extra_function_stems") or {}).items():
            if fn_key in self.functions:
                self.functions[fn_key].setdefault("stems", []).extend(stems)
        for dom_key, terms in (overrides.get("extra_domain_terms") or {}).items():
            if dom_key in self.domains:
                self.domains[dom_key].setdefault("terms", []).extend(terms)

    # ------------------------------------------------------------- seniority
    def match_band(self, text: str) -> str | None:
        t = normalize(text)
        if not t:
            return None
        # "lead generation" is a function, not a leadership level
        t = t.replace("lead generation", "leadgen").replace("lead gen", "leadgen")
        for phrase in self.entry_overrides:
            if _phrase_in(phrase, t):
                return "entry"
        # Explicit modifiers beat generic role nouns: "Junior Analyst" is entry,
        # "Senior Analyst" is senior, "Assistant Manager" is lead. Band priority
        # is fixed; within a band the longest token wins.
        for band in ("lead_manager", "senior", "entry", "mid"):
            for token, tok_band in self.seniority_tokens:
                if tok_band == band and _phrase_in(token, t):
                    return band
        return None

    # -------------------------------------------------------------- function
    def best_function(self, title: str, description: str = "") -> tuple[str | None, float, list[str]]:
        t = normalize(title)
        body = normalize(description[:4000])

        # anti-function titles never match any function
        for anti in self.anti_functions:
            if _phrase_in(anti, t):
                return None, 0.0, [anti]

        best: tuple[str | None, float, list[str]] = (None, 0.0, [])
        for key, spec in self.functions.items():
            score = 0.0
            hits: list[str] = []
            for strong in spec.get("strong_titles", []):
                if _phrase_in(strong, t):
                    if 1.0 > score:
                        score = 1.0
                        hits = [strong]
            for stem in spec.get("stems", []):
                if _word_hit(stem, t):
                    score = max(score, 0.75)
                    hits.append(stem)
                elif body and _word_hit(stem, body):
                    score = max(score, 0.55)
                    hits.append(stem)
            if score > best[1]:
                best = (key, score, hits)
        return best

    # ---------------------------------------------------------------- domain
    def best_domain(self, title: str, description: str, company: str = "") -> tuple[str | None, float, list[str]]:
        """Score a domain conservatively.

        The old scorer added +0.5 for every term found in the *body*, so a JD
        that merely mentioned "AI", "model", "product" or "cloud" was labelled
        "ai data annotation" and got a +15 boost. That is how a Financial
        Analyst ended up with `domain: ai data annotation` and outranked real
        annotation work. Title/company hits are strong; body hits are weak;
        the total is capped so generic JDs cannot accumulate a domain.
        """
        t = normalize(title)
        body = normalize(description[:2000])
        co = normalize(company)
        best: tuple[str | None, float, list[str]] = (None, 0.0, [])
        for key, spec in self.domains.items():
            score = 0.0
            hits: list[str] = []
            for term in spec.get("terms", []):
                if _word_hit(term, t):
                    score += 0.5
                    hits.append(term)
                elif body and _word_hit(term, body):
                    score += 0.08
                    hits.append(term)
            for c in spec.get("companies", []):
                if normalize(c) and _phrase_in(normalize(c), co):
                    score += 0.6
                    hits.append(c)
                    break
            score = min(score, 1.5)
            if score > best[1]:
                best = (key, round(score, 3), hits)
        # Below 0.5 means only incidental body mentions: no domain.
        if best[1] < 0.5:
            return None, 0.0, []
        return best

    # ------------------------------------------------------------------ parse
    def parse(self, title: str, company: str = "", description: str = "",
              allow_entry_override: bool = True) -> ParsedTitle:
        band = self.match_band(title)
        if not band and description:
            band = self.match_band(description[:300])
        if not band:
            band = "mid"

        fn, fn_score, fn_hits = self.best_function(title, description)
        dom, dom_score, dom_hits = self.best_domain(title, description, company)
        return ParsedTitle(
            band=band,
            function=fn,
            function_score=round(fn_score, 2),
            domain=dom,
            domain_score=dom_score,
            matched_function_tokens=fn_hits[:5],
            matched_domain_tokens=dom_hits[:5],
            parsed=fn_score >= 0.40,
        )


# ------------------------------------------------------------------ years req
_YEAR_PATTERNS = [
    # "5+ years", "5 or more years"
    re.compile(r"(\d{1,2})\s*\+?\s*(?:or\s+more\s+)?(?:years?|yrs?)", re.I),
    # "3-6 years", "3 to 6 years"
    re.compile(r"(\d{1,2})\s*(?:-|to)\s*(\d{1,2})\s*(?:years?|yrs?)", re.I),
    # "minimum 8 years"
    re.compile(r"(?:minimum|min\.?|at least)\s*(?:of\s*)?(\d{1,2})\s*(?:years?|yrs?)", re.I),
]

# ignore implausible numbers (e.g. "5 years of company history")
_PLAUSIBLE = range(0, 31)


def years_required(description: str | None) -> tuple[int, int] | None:
    """Return (min_years, max_years) parsed from a JD, or None.

    A single "5+ years" -> (5, 99). "3-6 years" -> (3, 6).
    """
    text = (description or "")[:6000]
    if not text:
        return None
    m = _YEAR_PATTERNS[1].search(text)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo in _PLAUSIBLE and hi in _PLAUSIBLE and lo <= hi:
            return lo, hi
    m = _YEAR_PATTERNS[0].search(text)
    if m:
        lo = int(m.group(1))
        if lo in _PLAUSIBLE:
            return lo, 99
    m = _YEAR_PATTERNS[2].search(text)
    if m:
        lo = int(m.group(1))
        if lo in _PLAUSIBLE:
            return lo, 99
    return None


_DEFAULT = None


def load_taxonomy(config_dir: Path | str | None = None) -> Taxonomy:
    global _DEFAULT
    if config_dir is None and _DEFAULT is not None:
        return _DEFAULT
    tax = Taxonomy(config_dir)
    if config_dir is None:
        _DEFAULT = tax
    return tax
