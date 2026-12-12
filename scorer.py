"""Zero-token hybrid match scoring (Phase 1, roadmap §3.6).

Every job gets a deterministic LOCAL score — TF-IDF cosine between the profile
blob and the job text, fuzzy title↔role similarity (rapidfuzz), plus word-boundary
skill/keyword coverage. The LLM is invoked only inside the borderline band
[threshold-BAND_LO, threshold+BAND_HI] — roughly 90% fewer LLM calls than the old
score-everything flow. STATS tracks usage so /health can report the savings.
"""
from __future__ import annotations

import json
import re

from config import (GEMINI_API_KEY, GEMINI_MODEL, GROQ_API_KEY, OPENROUTER_API_KEY,
                    OPENROUTER_MODEL, SCORE_MODEL)
from connectors.base import clean_text

try:
    from rapidfuzz import fuzz
except ImportError:          # degrade to token-overlap matching
    fuzz = None
try:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import cosine_similarity
except ImportError:          # degrade to Jaccard similarity
    TfidfVectorizer = None

BAND_LO = 15                 # LLM arbitration band: [threshold-15, threshold+10]
BAND_HI = 10

STATS = {"local": 0, "llm": 0}   # worker snapshots these around each scan

# Experience hard-gate: a JD demanding more years than the candidate has is a
# mismatch no amount of keyword overlap fixes. Deterministic, zero tokens.
_YEARS_REQ_RE = re.compile(
    r"(\d{1,2})\s*(?:(?:–|-|to)\s*(\d{1,2}))?\s*\+?\s*(?:years?|yrs?)\b"
    r"(?!\s*(?:of\s+)?(?:old|age))", re.I)


def _required_years(text: str) -> int:
    """Max 'N+ years' style requirement mentioned in the posting (0 = none)."""
    vals = []
    for m in _YEARS_REQ_RE.finditer(text):
        a = int(m.group(1))
        b = m.group(2)
        vals.append(max(a, int(b)) if b else a)
    return max(vals) if vals else 0


def _candidate_years(profile) -> int:
    """Total professional years: explicit profile value, else derived from the
    earliest start date in the parsed resume (earliest start -> this year)."""
    ey = getattr(profile, "experience_years", None)
    if ey:
        return int(ey)
    resume = getattr(profile, "resume", None) or {}
    try:
        if not isinstance(resume, dict):
            return 0
        starts = []
        import datetime as _dt
        for exp in resume.get("experience", []) or []:
            d = str(exp.get("dates", "")) if isinstance(exp, dict) else ""
            ys = [int(y) for y in re.findall(r"(?:19|20)\d{2}", d)]
            if ys:
                starts.append(min(ys))
        if starts:
            return max(0, _dt.date.today().year - min(starts))
    except Exception:
        pass
    return 0


# --------------------------------------------------------------------------- #
# Local signals
# --------------------------------------------------------------------------- #
def _hits(terms: list[str] | None, text: str) -> list[str]:
    """Terms present in text with word boundaries (avoids 'ai' in 'maintain')."""
    out: list[str] = []
    for t in (terms or [])[:40]:
        t = str(t).strip()
        if len(t) < 2:
            continue
        pat = r"(?<![a-z0-9])" + re.escape(t.lower()) + r"(?![a-z0-9])"
        if re.search(pat, text):
            out.append(t)
    return out


def _title_sim(title: str, roles: list[str]) -> float:
    """Best fuzzy similarity (0-1) between the job title and target roles."""
    roles = [r for r in (roles or [])[:8] if r]
    if not roles:
        return 0.5
    best = 0.0
    for r in roles:
        if fuzz is not None:
            s = fuzz.WRatio(title, r) / 100.0
        else:
            a = set(re.findall(r"[a-z]+", title.lower()))
            b = set(re.findall(r"[a-z]+", r.lower()))
            s = len(a & b) / max(1, len(b))
        best = max(best, min(s, 1.0))
    return best


def _cosine(a: str, b: str) -> float:
    """TF-IDF cosine similarity; set-Jaccard fallback when sklearn is absent."""
    if TfidfVectorizer is not None:
        try:
            vec = TfidfVectorizer(stop_words="english", sublinear_tf=True)
            m = vec.fit_transform([a, b])
            return float(cosine_similarity(m[0], m[1])[0][0])
        except Exception:
            pass
    A = set(re.findall(r"[a-z]{2,}", a.lower()))
    B = set(re.findall(r"[a-z]{2,}", b.lower()))
    return len(A & B) / max(1, len(A | B))


def _local_score(profile, job) -> tuple[float, str, list[str], list[str]]:
    """Free, fast, explainable verdict for every single job."""
    skills = getattr(profile, "skill_list", None) or []
    kws = list(profile.kw_list or []) + list(profile.role_list or [])
    title = job.title or ""
    desc = clean_text(getattr(job, "description", ""))[:2500]
    text = f"{title} {desc}".lower()

    blob_parts: list[str] = skills + kws
    resume = profile.resume or {}
    try:
        blob_parts += [str(v) for v in resume.values() if isinstance(v, str)]
    except Exception:
        pass
    blob = " ".join(blob_parts)

    cos = _cosine(blob, f"{title} {title} {title} {desc}")
    ts = _title_sim(title, profile.role_list)

    skill_hits = _hits(skills, text)
    kw_hits = _hits(kws, text)

    s_cover = min(len(skill_hits) / max(1, min(len(skills), 8)), 1.0) if skills else 0.5
    k_cover = min(len(kw_hits) / max(1, min(len(kws), 6)), 1.0) if kws else 0.5

    # Calibration (22 Aug): titles carry the strongest signal — thin postings
    # (internships, quick applies) have 2-line descriptions where skills can't
    # hit, so role/title similarity dominates and cosine is scaled x4 since raw
    # TF-IDF between profile blob and JD runs low (~0.10-0.35) even on great fits.
    desc_clean = clean_text(job.description or "")

    # Experience hard-gate (deterministic): "7+ years" postings against a 3-year
    # profile are mismatches no title match can rescue. Cap below band+threshold
    # so they can neither auto-queue nor burn an LLM call.
    req_yrs = _required_years(f"{title} {desc_clean}"[:3000])
    have_yrs = _candidate_years(profile) if req_yrs else 0
    exp_gated = bool(req_yrs and have_yrs and req_yrs > have_yrs)
    # Severe mismatch: JD needs ≥3 more years than candidate has → hard reject
    exp_reject = bool(exp_gated and req_yrs - have_yrs >= 3)

    if len(desc_clean) < 120:
        # Hollow card (e.g. LinkedIn guest listings return no JD text).
        # Cosine/skills are meaningless here — judge on title + keywords only.
        score = round(100 * (0.80 * ts + 0.20 * k_cover))
        if exp_reject:
            score = 15
            reason = (f"Local {score:.0f}: role={int(ts * 100)} THIN-JD "
                      f"EXP-REJECT {req_yrs}yr>>{have_yrs}yr")
        elif exp_gated:
            score = min(score, 45)
            reason = (f"Local {score:.0f}: role={int(ts * 100)} THIN-JD "
                      f"EXP-GATE {req_yrs}+>{have_yrs}")
        else:
            reason = (f"Local {score:.0f}: role={int(ts * 100)} THIN-JD "
                      f"sk={len(skill_hits)}/{len(skills)} kw={len(kw_hits)}")
        matched = skill_hits + kw_hits[:3]
        missing = [s for s in skills if s not in skill_hits][:4]
        return float(max(0, min(100, score))), reason[:120], matched, missing

    score = round(100 * (
        0.50 * ts
        + 0.16 * min(cos * 4.0, 1.0)
        + 0.22 * s_cover
        + 0.12 * k_cover
    ))
    if exp_reject:
        score = 15
    elif exp_gated:
        score = min(score, 45)
    score = float(max(0, min(100, score)))

    reason = (f"Local {score:.0f}: role={int(ts * 100)} text={cos:.2f} "
              f"sk={len(skill_hits)}/{len(skills)} kw={len(kw_hits)}"
              + (f" EXP-REJECT {req_yrs}yr>>{have_yrs}yr" if exp_reject
                 else f" EXP-GATE {req_yrs}+>{have_yrs}" if exp_gated else ""))
    matched = skill_hits + kw_hits[:3]
    missing = [s for s in skills if s not in skill_hits][:4]
    return score, reason[:120], matched, missing


# --------------------------------------------------------------------------- #
# LLM refinement (borderline band only) — multi-provider fallback chain
# --------------------------------------------------------------------------- #
def _providers():
    """(name, OpenAI-compatible client, model) in priority order."""
    from openai import OpenAI

    provs = []
    if GROQ_API_KEY:
        provs.append(("groq", OpenAI(
            api_key=GROQ_API_KEY, base_url="https://api.groq.com/openai/v1",
            timeout=60.0, max_retries=2), SCORE_MODEL))
    if OPENROUTER_API_KEY:
        provs.append(("openrouter", OpenAI(
            api_key=OPENROUTER_API_KEY, base_url="https://openrouter.ai/api/v1",
            timeout=90.0, max_retries=2),
            OPENROUTER_MODEL))
    if GEMINI_API_KEY:
        provs.append(("gemini", OpenAI(
            api_key=GEMINI_API_KEY,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            timeout=90.0, max_retries=2),
            GEMINI_MODEL))
    return provs


def _extract_json(raw: str) -> dict | None:
    """Tolerant JSON finder: fenced blocks first, then outermost braces.

    Handles models that wrap answers in prose, ```json fences, or thinking text.
    """
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.S)
    candidates = [m.group(1)] if m else []
    # outermost brace span (last { to last }) — survives trailing chatter
    a, b = raw.find("{"), raw.rfind("}")
    if a != -1 and b > a:
        candidates.append(raw[a:b + 1])
    for c in candidates:
        try:
            d = json.loads(c)
            if isinstance(d, dict):
                return d
        except json.JSONDecodeError:
            continue
    return None


_DRY_PROVIDERS: set[str] = set()
_DRY_MARKERS = ("per day", "perday", "daily", "tpd", "resource_exhausted",
                "insufficient credits", "quota exceeded")


def _llm_score(profile, job) -> tuple[float, str, list[str], list[str]]:
    """Ask each provider in turn; first success wins, all-fail raises.

    Providers reporting an exhausted DAILY quota get circuit-broken for the
    rest of this process — no point paying 3 timeouts per job while dry.
    """
    role = ", ".join(profile.role_list) or (profile.skill_list[0] if profile.skill_list else "any")
    resume_blob = json.dumps(profile.resume, ensure_ascii=False)[:6000]
    job_blob = (f"Title: {job.title}\nCompany: {job.company}\n"
                f"Location: {job.location}\nDesc: {clean_text(job.description)[:1500]}")

    prompt = (
        "You are a strict technical recruiter. Given the candidate profile and the job, "
        "output ONLY JSON: {\"score\": <0-100 int>, \"reason\": \"<15 words max>\", "
        "\"matched\": [\"skill1\"], \"missing\": [\"skill2\"]}. "
        "Score on genuine fit: weigh the candidate's work EXPERIENCE (titles, companies, "
        "responsibilities) and SKILLS against the job. Be strict — only score >=70 when the "
        "role clearly matches their background; penalize mismatched seniority, domain, or "
        "location expectations. Do not inflate for keyword overlap alone. If the job has "
        "little or no description, judge on title-company fit and be conservative.\n"
        f"Candidate target role: {role}. Skills: {profile.skill_list}. "
        f"Candidate profile: {resume_blob}\nJob:\n{job_blob}"
    )

    last_err: Exception | None = None
    for name, client, model in _providers():
        if name in _DRY_PROVIDERS:
            continue
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                # generous: thinking-style models burn tokens on reasoning first
                max_tokens=1500,
                timeout=45,
            )
            raw = resp.choices[0].message.content or ""
            data = _extract_json(raw)
            if data is None:
                raise ValueError(f"{name}: no JSON in response ({raw[:60]!r})")
            score = float(max(0, min(100, int(data.get("score", 0)))))
            reason = f"[{name}] {str(data.get('reason', ''))[:105]}"
            matched = [str(x) for x in data.get("matched", [])]
            missing = [str(x) for x in data.get("missing", [])]
            return score, reason, matched, missing
        except Exception as e:
            low = str(e).lower()
            if any(mk in low for mk in _DRY_MARKERS):
                _DRY_PROVIDERS.add(name)
            last_err = e
            continue
    raise last_err or RuntimeError("no LLM provider configured")


def score_job(profile, job, threshold: int = 70) -> tuple[float, str, list[str], list[str]]:
    """Return (score 0-100, reason, matched, missing). LLM refines borderline only."""
    STATS["local"] += 1
    score, reason, matched, missing = _local_score(profile, job)

    # Hollow cards: bullseye titles already auto-queue above; mid-strength ones
    # (45..threshold) get real LLM judgment since there's no local signal anyway.
    desc_len = len(clean_text(job.description or ""))
    thin_mid = (desc_len < 120 and 45 <= score < threshold
                and _title_sim(job.title, profile.role_list) >= 0.55)

    if not _providers():
        return score, reason, matched, missing
    in_band = threshold - BAND_LO <= score <= threshold + BAND_HI
    if not (in_band or thin_mid):
        return score, reason, matched, missing      # clear accept / clear reject

    try:
        STATS["llm"] += 1
        return _llm_score(profile, job)
    except Exception as e:
        print(f"⚠️ LLM band score failed ({e}); keeping local verdict")
        return score, reason, matched, missing
