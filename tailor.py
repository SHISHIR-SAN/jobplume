"""Truth-locked resume tailoring.

The old tailor let the LLM freely rewrite and FABRICATE. This version:
  1. Parses the uploaded resume into a strict schema (source of truth).
  2. Asks the LLM to REORDER / SELECT / REPHRASE only — never invent companies,
     titles, dates, or metrics.
  3. Runs a truth-lock validator: every generated bullet must be a paraphrase of a
     source bullet (token overlap) and must not introduce numbers/metrics absent from
     the source. Bullets that fail are reverted to the original.
  4. Emits a validated JSON resume + a PDF (saved under data/resume_versions/).
"""
from __future__ import annotations

import json
import os
import re
import hashlib
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from xml.sax.saxutils import escape as _xml_escape

from config import GROQ_API_KEY, TAILOR_MODEL, SCORE_MODEL
from db import SessionLocal
from models import ResumeVersion

DATA_DIR = Path(os.environ.get("JSP_DATA_DIR", "data")) / "resume_versions"
DATA_DIR.mkdir(parents=True, exist_ok=True)

SCHEMA = {
    "name": "", "contact": "", "summary": "",
    "skills": [],
    "experience": [{"title": "", "company": "", "dates": "", "bullets": []}],
    "education": [], "projects": [],
}

_NUM_RE = re.compile(r"\b\d{2,}(?:\.\d+)?\s?(?:%|k|m|million|years?|yrs?|x)?\b", re.I)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z\-]{2,}")
_LINE_LOC_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{2,30},\s*[A-Za-z][A-Za-z .'\-]{2,30}$")

# Glyphs the built-in PDF fonts (Helvetica/WinAnsi) cannot render — they show up
# as black squares (■). LLM output is full of them: non-breaking hyphens, smart
# quotes, en/em dashes. Map everything to safe ASCII before rendering.
_GLYPH_MAP = {
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
    "\u2212": "-", "\u2043": "-", "\u25aa": "-", "\u25a0": "-",
    "\u2022": "-", "\u2023": "-", "\u00b7": "-",
    "\u00a0": " ", "\u2007": " ", "\u2009": " ", "\u202f": " ", "\ufeff": "",
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"',
    "\u2026": "...",
}


def _ascii_safe(text) -> str:
    return "".join(_GLYPH_MAP.get(c, c) for c in str(text))


def _sanitize_for_pdf(value):
    """Recursively make a resume dict PDF-safe: ASCII glyphs + XML-escaped
    (reportlab Paragraph parses mini-HTML, so raw '&'/'<' would garble)."""
    if isinstance(value, str):
        return _xml_escape(_ascii_safe(value))
    if isinstance(value, list):
        return [_sanitize_for_pdf(x) for x in value]
    if isinstance(value, dict):
        return {k: _sanitize_for_pdf(v) for k, v in value.items()}
    return value


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _recover_location(data: dict, raw_text: str) -> dict:
    """LLM parsers often drop the standalone 'City, Country' header line.
    Recover it from the top of the raw resume text and append to contact."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return data
    contact = data.get("contact") or ""
    for line in [l.strip() for l in raw_text.splitlines()[:12] if l.strip()]:
        if "@" in line or "http" in line.lower() or any(c.isdigit() for c in line):
            continue  # phone / email / url lines
        if _LINE_LOC_RE.match(line) and line.lower() not in contact.lower():
            data["contact"] = f"{contact}, {line}".strip(", ")
            break
    return data


_RE_PHONE = re.compile(r"(?:\+?\d[\d\s\-().]{7,}\d)")
_RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_RE_LINKEDIN = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_%\-]+", re.I)

_SKILLS_HEADING_RE = re.compile(
    r"^(?:technical\s+)?skills?(?:\s+&\s+(?:core\s+)?competenc\w*|\s+of\s+expertise)?"
    r"|^core\s+competenc\w*"
    r"|^areas?\s+of\s+expertise"
    r"|^technical\s+proficien\w*"
    r"|^technologies(?:\s+&\s+tools)?"
    r"|^tools?",
    re.I)
_SECTION_END_RE = re.compile(
    r"^(experience|work\s+experience|professional\s+experience|employment|education|projects)\b", re.I)


def _merge_skill_continuations(lines: list[str]) -> list[str]:
    """Merge wrapped skill lines in skills sections.

    When a resume PDF is extracted, long lines get split at page boundaries:
        AI & Data Annotation: RLHF, Red Teaming, Supervised
        Fine-Tuning (SFT), Chain-of-
        Thought (CoT) Prompting, Team Leadership

    Each visual line becomes a separate entry. This function merges lines
    back into complete entries using these rules:
    1. Always merge when previous line ends with comma/slash/pipe/ampersand/hyphen
       (strong continuation signal)
    2. Always merge when the current line does NOT contain a colon — because
       skill categories use 'Category: skill1, skill2' format, so a colon
       marks the start of a new category entry.
    3. Never merge when the current line contains a colon (new category)"""
    if not lines:
        return []

    merged: list[str] = []
    _CONTINUATION_CHARS = ",/|&;"
    _SENTENCE_ENDERS = ".!?"

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        prev = merged[-1] if merged else ""

        if not prev:
            merged.append(stripped)
            continue

        prev_ends_punct = prev.rstrip()[-1] in _CONTINUATION_CHARS
        prev_ends_sentence = prev.rstrip()[-1] in _SENTENCE_ENDERS
        current_has_category = ":" in stripped

        # Merge logic:
        # - Always merge if prev ends with continuation char (comma, hyphen, etc.)
        # - Always merge if current has no colon (not a new category)
        # - Don't merge if current has colon (new category like "Category: skills")
        # - Don't merge if prev ends with sentence punctuation AND current has colon
        is_continuation = prev_ends_punct or (not current_has_category)

        if is_continuation:
            clean_prev = prev.rstrip()
            while clean_prev and clean_prev[-1] in _CONTINUATION_CHARS:
                clean_prev = clean_prev[:-1]
            merged[-1] = f"{clean_prev}, {stripped}"
        else:
            merged.append(stripped)

    return merged


def _synthesize_skills_raw(raw_text: str) -> list[str]:
    """Deterministic recovery of verbatim skill groupings from raw resume text.

    Walks lines under any skills-ish heading and keeps each line intact
    (bullet markers stripped, category prefixes preserved) so tailored PDFs
    can render the author's original phrasing instead of a flattened keyword
    soup. Never invents content; returns [] when no skills section exists."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return []
    out: list[str] = []
    in_section = False
    for line in (l.strip() for l in raw_text.splitlines()):
        if not line:
            continue
        low = line.lower()
        if _SKILLS_HEADING_RE.match(low):
            in_section = True
            continue
        if in_section:
            if _SECTION_END_RE.match(low):
                break
            clean = re.sub(r"^[•●\-*‣\s]+", "", line).strip()
            if len(clean) >= 3 and not _RE_EMAIL.search(clean):
                out.append(clean)
            if len(out) >= 15:
                break
    return _merge_skill_continuations(out)


def validate_resume(data: dict, raw_text: str | None) -> tuple[dict, list[str]]:
    """Universal-field completeness gate for ANY resume source (PDF/OCR/DOCX/text).

    Parsers silently drop fields (proven: location + LinkedIn lost at onboarding),
    and every later PDF inherits the loss. This recovers email / phone / LinkedIn /
    location straight from the raw text — deterministic regexes, format-independent,
    zero training data — then reports what is still genuinely missing so the bot
    can ask instead of shipping broken PDFs forever. Never invents values.
    """
    if not isinstance(data, dict):
        return {}, ["resume"]
    contact = str(data.get("contact", "") or "")

    def _append(piece: str) -> None:
        nonlocal contact
        piece = piece.strip()
        if piece and piece.lower() not in contact.lower():
            contact = f"{contact}, {piece}".strip(", ")

    if isinstance(raw_text, str) and raw_text.strip():
        head = "\n".join(raw_text.splitlines()[:40])
        m = _RE_LINKEDIN.search(head)
        if m:
            _append(m.group(0))
        if not _RE_EMAIL.search(contact):
            m = _RE_EMAIL.search(head)
            if m:
                _append(m.group(0))
        if len(re.sub(r"\D", "", contact)) < 8:
            for m in _RE_PHONE.finditer(head):
                if len(re.sub(r"\D", "", m.group(0))) >= 10:  # rejects date ranges
                    _append(m.group(0))
                    break
        data["contact"] = contact          # sync before location recovery reads it
        data = _recover_location(data, raw_text)
        contact = str(data.get("contact", "") or "")

    data["contact"] = contact
    if not [s for s in (data.get("skills_raw") or []) if str(s).strip()]:
        synthesized = _synthesize_skills_raw(raw_text or "")
        if synthesized:
            data["skills_raw"] = synthesized
    missing: list[str] = []
    if not _RE_EMAIL.search(contact):
        missing.append("email address")
    if len(re.sub(r"\D", "", contact)) < 8:
        missing.append("phone number")
    if "linkedin.com/in/" not in contact.lower():
        missing.append("LinkedIn URL")
    if not any(
        re.search(r"[A-Za-z]{3}", p) and "@" not in p and "http" not in p.lower()
        and "linkedin" not in p.lower()
        for p in (q.strip() for q in contact.split(","))
    ):
        missing.append("location (city, country)")
    return data, missing


def _normalize_parsed(data: dict) -> dict:
    """Coerce an arbitrary parsed dict into the strict SCHEMA shape."""
    out = {
        "name": str(data.get("name", "")),
        "contact": str(data.get("contact", "")),
        "summary": str(data.get("summary", "")),
        "skills": [str(s).strip() for s in data.get("skills", []) if str(s).strip()],
        # Verbatim skill lines/groupings exactly as written in the resume
        # ("Leadership & Delivery: Pod Management, Mentoring"). Used for PDF
        # rendering so the tailored CV keeps the author's phrasing; flat
        # 'skills' above remains the matching/jd-relevance representation.
        "skills_raw": _merge_skill_continuations([str(s).strip() for s in (data.get("skills_raw") or []) if str(s).strip()]),
        "experience": [],
        "education": [str(e).strip() for e in data.get("education", []) if str(e).strip()],
        "projects": [str(p).strip() for p in data.get("projects", []) if str(p).strip()],
    }
    for exp in data.get("experience", []) or []:
        if not isinstance(exp, dict):
            continue
        out["experience"].append({
            "title": str(exp.get("title", "")),
            "company": str(exp.get("company", "")),
            "dates": str(exp.get("dates", "")),
            "bullets": [str(b).strip() for b in exp.get("bullets", []) if str(b).strip()],
        })
    if not out["experience"] and not out["skills"]:
        # last-resort: treat whole thing as summary
        out["summary"] = out["summary"] or (data.get("summary", "") if isinstance(data, dict) else "")
    return out


def parse_resume_llm(text: str):
    """Use an LLM to extract structured resume data, inferring sections by CONTENT
    rather than by literal heading text. Returns a normalized dict, or None on failure."""
    if not GROQ_API_KEY:
        return None
    try:
        from groq import Groq

        client = Groq(api_key=GROQ_API_KEY, timeout=90.0, max_retries=2)
        schema = (
            '{"name": string, "contact": string, "summary": string, '
            '"skills": [string], "skills_raw": [string], '
            '"experience": [{"title": string, "company": string, '
            '"dates": string, "bullets": [string]}], "education": [string], "projects": [string]}'
        )
        prompt = (
            "You are a robust resume parser. Extract structured information from the resume "
            "text and return STRICT JSON only (no prose, no markdown fences) matching this schema:\n"
            f"{schema}\n\n"
            "Rules:\n"
            "- Resume section headings vary enormously between resumes (e.g. 'Areas of Expertise', "
            "'Technical Proficiencies', 'Core Competencies', 'Professional Experience', "
            "'Employment History', 'What I Do'). Infer the correct field from the CONTENT, "
            "never from the exact heading text.\n"
            "- 'skills' must be individual skill keywords/phrases, never category labels "
            "(so 'Leadership & Delivery: Pod Management' becomes just 'Pod Management').\n"
            "- 'skills_raw' must contain the resume's skill lines VERBATIM — one entry per "
            "category/bullet exactly as written, keeping category prefixes like "
            "'Leadership & Delivery: Pod Management, Mentoring'. CRITICAL: When a long line "
            "wraps across multiple visual lines in the PDF (e.g. 'Supervised' on one line, "
            "'Fine-Tuning (SFT)' on the next), JOIN them into one entry. Never split a "
            "wrapped sentence into two entries. If a line doesn't start with a category "
            "prefix (word followed by colon), it is a continuation of the previous entry.\n"
            "- 'experience' MUST list every job/role with title + company + dates; "
            "'education' MUST list every degree/school. Never leave these empty if the "
            "resume contains any work history or schooling — they are the most important fields.\n"
            "- Do NOT invent details that are absent from the text.\n"
            "- Use \"\" or [] for missing fields.\n\n"
            f"RESUME TEXT:\n{text[:20000]}"
        )
        resp = client.chat.completions.create(
            model=SCORE_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=4000,
        )
        content = resp.choices[0].message.content or ""
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if not m:
            return None
        return _normalize_parsed(json.loads(m.group(0)))
    except Exception:
        return None


def parse_resume(raw) -> dict:
    """Accept a JSON dict OR plain text (from a PDF/OCR/photo). Normalise to SCHEMA.

    Strategy: JSON if possible -> LLM extraction (content-aware, generalises to any
    resume layout) -> heuristic fallback only if the LLM is unavailable/failed.
    """
    if isinstance(raw, dict):
        data = raw
    elif isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = parse_resume_llm(raw) or _parse_text_resume(raw)
        if isinstance(data, dict):
            data = _recover_location(data, raw)
    else:
        data = {}
    return _normalize_parsed(data)


def _parse_text_resume(text: str) -> dict:
    """Crude section parser: NAME/SUMMARY/SKILLS/EXPERIENCE/EDUCATION/PROJECTS."""
    data = {"skills": [], "skills_raw": [], "experience": [], "education": [], "projects": []}
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if lines:
        data["name"] = lines[0]
    current = "summary"
    buf = []
    for line in lines[1:]:
        low = line.lower()
        if low.startswith(("skills", "technical skills", "core skills")):
            current = "skills"; buf = []; continue
        if low.startswith(("experience", "work", "employment")):
            current = "experience"; buf = []; continue
        if low.startswith(("education", "academic")):
            current = "education"; buf = []; continue
        if low.startswith(("projects", "project")):
            current = "projects"; buf = []; continue
        if current == "skills":
            clean = re.sub(r"^[•●\-*‣\s]+", "", line).strip()
            # preserve the author's original grouping verbatim (category
            # prefix included) for faithful PDF rendering
            if len(clean) >= 3 and not _RE_EMAIL.search(clean):
                data["skills_raw"].append(clean)
            if ":" in clean and not clean.lower().startswith("http"):
                # "Category: skill1, skill2, ..." -> keep the part after the first colon
                clean = clean.split(":", 1)[1].strip()
            data["skills"].extend(re.split(r"[,|/]", clean))
        elif current == "experience":
            buf.append(line)
        elif current == "education":
            data["education"].append(line)
        elif current == "projects":
            data["projects"].append(line)
        else:
            buf.append(line)
    data["summary"] = " ".join(buf[:6]) if current == "summary" else ""
    data["skills"] = [s.strip() for s in data["skills"] if s.strip()]
    data["skills_raw"] = _merge_skill_continuations([s for s in data["skills_raw"] if len(s.strip()) >= 3])
    return data


def _source_fact_tokens(experience: list[dict]) -> set[str]:
    blob = " ".join(
        f"{e.get('title','')} {e.get('company','')} " + " ".join(e.get("bullets", []))
        for e in experience
    )
    return set(t.lower() for t in _WORD_RE.findall(blob))


def _truth_lock_violations(tailored: dict, base: dict) -> list[str]:
    """Return list of bullet ids that introduce unsupported facts."""
    base_tokens = _source_fact_tokens(base.get("experience", []))
    base_numbers = set(_NUM_RE.findall(json.dumps(base)))
    violations = []

    # skills: must be a subset of base skills (case-insensitive)
    base_skill_set = {s.lower() for s in base.get("skills", [])}
    for s in tailored.get("skills", []):
        if s.lower() not in base_skill_set:
            violations.append(f"skill:{s}")

    # experience bullets
    for i, exp in enumerate(tailored.get("experience", [])):
        for j, bullet in enumerate(exp.get("bullets", [])):
            words = {w.lower() for w in _WORD_RE.findall(bullet)}
            overlap = words & base_tokens
            if len(overlap) < max(2, len(words) * 0.4):
                violations.append(f"exp[{i}].bullet[{j}]:low_overlap")
                continue
            new_nums = set(_NUM_RE.findall(bullet)) - base_numbers
            if new_nums:
                violations.append(f"exp[{i}].bullet[{j}]:new_metric:{sorted(new_nums)}")
    return violations


def _summary_violations(summary: str, base: dict) -> list[str]:
    """The truth-lock ignores the summary — which is exactly how 'nearly 6 years'
    appeared when the base says 8+. Any digit token absent from the base is a
    fabrication; caller reverts the whole summary."""
    base_digits = set(re.findall(r"\d+", json.dumps(base)))
    return [f"summary:new_number:{n}"
            for n in sorted(set(re.findall(r"\d+", summary)) - base_digits)]


def _deterministic_tailor(base: dict, job) -> tuple[dict, list[str]]:
    """Zero-LLM tailoring: reorder skills and bullets by JD keyword relevance.
    Everything stays verbatim from the base resume — cannot fabricate anything,
    cannot duplicate bullets, costs zero tokens. Often beats a sloppy LLM rewrite
    at ATS because keyword order is what parsers weight first."""
    jd = f"{getattr(job, 'title', '')} {getattr(job, 'description', '') or ''}".lower()
    kw = {w.lower() for w in _WORD_RE.findall(jd)}

    def rel(text: str) -> int:
        return len(kw & {t.lower() for t in _WORD_RE.findall(text)})

    out = json.loads(json.dumps(base))  # deep copy
    out["skills"] = sorted(base.get("skills", []), key=lambda s: -rel(s))
    if base.get("skills_raw"):
        # keep every original grouping, ordered by JD relevance of its content
        out["skills_raw"] = sorted((base)["skills_raw"], key=lambda g: -rel(str(g)))
    for exp in out.get("experience", []):
        exp["bullets"] = sorted(exp.get("bullets", []), key=lambda b: -rel(b))
    if base.get("summary"):
        out["summary"] = base["summary"]
    return out, ["deterministic"]


def tailor_resume(base: dict, job, profile) -> tuple[dict, list[str]]:
    """Return (tailored_resume_dict, violations_list). Always returns a usable dict."""
    if not GROQ_API_KEY:
        return _deterministic_tailor(base, job)

    from groq import Groq
    client = Groq(api_key=GROQ_API_KEY, timeout=120.0, max_retries=2)

    prompt = (
        "You are a resume optimizer. Given the BASE RESUME and a JOB, return STRICT JSON of the "
        "same schema. Rules (CRITICAL):\n"
        "1. Do NOT invent any company, job title, school, date, metric, or years-of-experience "
        "figure. Never state an experience length that is not written in the base.\n"
        "2. Copy 'name', 'contact', 'dates', 'title' and 'company' fields VERBATIM — never alter them.\n"
        "3. Each source accomplishment may appear AT MOST ONCE in your output (verbatim or lightly "
        "rephrased). NEVER output two versions of the same accomplishment.\n"
        "4. You may REORDER skills and bullets so the most job-relevant come first, and SELECT a "
        "subset of skills — never add new skills or new bullets.\n"
        "5. Rewrite the summary to align with the job, using ONLY facts present in the base.\n"
        f"Target role keywords: {profile.kw_list or profile.role_list}\n\n"
        f"BASE RESUME:\n{json.dumps(base, ensure_ascii=False)}\n\n"
        f"JOB: {job.title} @ {job.company}\n{job.description[:1500]}\n\n"
        "OUTPUT JSON ONLY."
    )
    try:
        resp = client.chat.completions.create(
            model=TAILOR_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=3000,
            response_format={"type": "json_object"},
        )
        raw = resp.choices[0].message.content or ""
        tailored = json.loads(raw)
        tailored = parse_resume(tailored)  # normalise
    except Exception as e:
        print(f"⚠️ Tailor error: {e}")
        return _deterministic_tailor(base, job)

    violations = _truth_lock_violations(tailored, base) + \
        _summary_violations(tailored.get("summary", ""), base)
    # Revert violating bullets to base originals
    _ensure_completeness(tailored, base)
    if violations:
        base_exp = {_role_key(e): e for e in base.get("experience", [])}
        for v in violations:
            if v.startswith("exp["):
                m = re.match(r"exp\[(\d+)\]\.bullet\[(\d+)\]", v)
                if m:
                    i, j = int(m.group(1)), int(m.group(2))
                    try:
                        orig = base["experience"][i]["bullets"][j]
                        tailored["experience"][i]["bullets"][j] = orig
                    except (IndexError, KeyError):
                        pass
            elif v.startswith("summary:"):
                tailored["summary"] = base.get("summary", "")
        # drop unsupported skills
        base_skills = {s.lower() for s in base.get("skills", [])}
        tailored["skills"] = [s for s in tailored.get("skills", []) if s.lower() in base_skills]
    return tailored, violations


def _role_key(e: dict) -> str:
    return f"{e.get('company','')}|{e.get('title','')}".lower()


def _merge_bullets(base_bullets: list[str], te_bullets: list[str],
                   para_threshold: float = 0.45) -> list[str]:
    """Assignment-based bullet merge — makes duplication structurally impossible.

    Each BASE bullet gets exactly one output slot. If the LLM produced a genuine
    rewrite of it (char-ratio >= 0.45 — measured: heavy rephrasing lands ~0.5,
    unrelated sentences ~0.3), the tailored phrasing wins. Otherwise the base
    bullet passes through verbatim. Orphan tailored bullets (matching no base
    bullet) are dropped — they're merges/splits/hallucinations, and truth-lock
    already reverts the fabricated ones. Output count always equals base count.
    """
    used = [False] * len(te_bullets)
    out = []
    for bb in base_bullets:
        if not bb:
            continue
        best_i, best_r = -1, 0.0
        for i, tb in enumerate(te_bullets):
            if used[i]:
                continue
            r = _similar(bb, tb)
            if r > best_r:
                best_i, best_r = i, r
        if best_i >= 0 and best_r >= para_threshold:
            used[best_i] = True
            out.append(te_bullets[best_i])
        else:
            out.append(bb)
    return out


def _ensure_completeness(tailored: dict, base: dict) -> None:
    """Guarantee the tailored resume stays truthful and non-duplicated.

    Three hard rules the LLM keeps breaking:
      0. name/contact are copied from the base UNCONDITIONALLY — the header has
         zero tailoring value and any drift is identity loss on every PDF.
      1. dates/title/company are copied from the base UNCONDITIONALLY — tailoring
         them adds zero value and is how 'Jun 2024 - Present' became 'Oct 2025'.
      2. bullets go through _merge_bullets(): exactly one output bullet per base
         accomplishment, so the LLM can neither duplicate nor invent extras.
    """
    # --- identity header: base always wins ---
    if base.get("name"):
        tailored["name"] = base["name"]
    if base.get("contact"):
        tailored["contact"] = base["contact"]

    base_exp = {_role_key(e): e for e in base.get("experience", [])}
    tailored_exp = {_role_key(e): e for e in tailored.get("experience", [])}
    merged_exp = []
    for key, be in base_exp.items():
        te = tailored_exp.get(key)
        if te is None:
            merged_exp.append(be)  # role fully dropped -> restore verbatim
            continue
        # identity fields are never tailored — base always wins
        te["company"] = be.get("company") or te.get("company")
        te["title"] = be.get("title") or te.get("title")
        te["dates"] = be.get("dates") or te.get("dates")
        te["bullets"] = _merge_bullets(
            be.get("bullets", []) or [], list(te.get("bullets", []) or []))
        merged_exp.append(te)
    tailored["experience"] = merged_exp

    # --- education / projects: union with base (keep base lines that were dropped) ---
    for sec in ("education", "projects"):
        base_items = base.get(sec, []) or []
        tail_items = tailored.get(sec, []) or []
        for bi in base_items:
            if bi and not any(_similar(str(bi), str(ti)) >= 0.85 for ti in tail_items):
                tail_items.append(bi)
        tailored[sec] = tail_items

    # --- skills: reorder freely, but never ADD (fabrication) and never LOSE
    # a base skill — every dropped skill is an ATS keyword match thrown away.
    base_skills = {s.lower(): s for s in base.get("skills", []) if s}
    kept = [s for s in tailored.get("skills", []) if s.lower() in base_skills]
    kept_lower = {k.lower() for k in kept}
    kept.extend(orig for low, orig in base_skills.items() if low not in kept_lower)
    tailored["skills"] = kept

    # --- skills_raw: the author's verbatim groupings are NEVER shown to the
    # tailoring LLM; copy them through untouched so rendering keeps original
    # phrasing (content preservation > reordering on the LLM path).
    if base.get("skills_raw"):
        tailored["skills_raw"] = [str(g) for g in base["skills_raw"] if str(g).strip()]



def _contact_html(contact: str) -> str:
    """Turn plain-text contact line into reportlab mini-HTML with live links.

    Email gets a mailto: anchor, web/linkedin URLs get https anchors — the
    regenerated PDF then carries real /Annots URI actions (clickable in every
    viewer) instead of dead auto-detected text. Runs AFTER sanitization, so
    input is XML-escaped text; inserted hrefs contain no user-controlled
    markup beyond what escaping already neutralized."""
    c = str(contact)

    def _mail(m: re.Match) -> str:
        a = m.group(0)
        return f'<u><a href="mailto:{a}" color="blue">{a}</a></u>'

    c = _RE_EMAIL.sub(_mail, c, count=1)

    def _url(m: re.Match) -> str:
        u = m.group(0)
        href = u if u.lower().startswith("http") else "https://" + u
        return f'<u><a href="{href}" color="blue">{u}</a></u>'

    c = re.sub(r"(?:https?://|www\.)[^\s|,]+|linkedin\.com/in/[A-Za-z0-9_%\-]+",
               _url, c, flags=re.I, count=1)

    def _tel(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) < 10:
            return m.group(0)
        return f'<u><a href="tel:{digits}" color="blue">{m.group(0)}</a></u>'

    # phone numbers with 10+ digits (rejects dates like 2024-2025)
    c = re.sub(r"(?<![\w.])(?:\+?\d[\d\s\-().]{8,}\d)(?![\w.])", _tel, c, count=1)
    return c


def generate_pdf(resume: dict, user_id: int, job_id: int | None = None) -> str:
    """Render a resume dict to PDF under data/resume_versions/. Returns the path."""
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, ListFlowable, ListItem

    resume = _sanitize_for_pdf(resume)  # glyph + XML safety net
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    path = DATA_DIR / f"u{user_id}_{job_id or 'base'}_{ts}.pdf"
    doc = SimpleDocTemplate(str(path), pagesize=LETTER,
                            leftMargin=54, rightMargin=54, topMargin=54, bottomMargin=54)
    styles = getSampleStyleSheet()
    story = []
    if resume.get("name"):
        story.append(Paragraph(resume["name"], styles["Title"]))
    if resume.get("contact"):
        story.append(Paragraph(_contact_html(resume["contact"]), styles["Normal"]))
    if resume.get("summary"):
        story.append(Paragraph("<b>Summary</b>", styles["Heading2"]))
        story.append(Paragraph(resume["summary"], styles["Normal"]))
    if resume.get("skills"):
        story.append(Paragraph("<b>Skills</b>", styles["Heading2"]))
        raw_groups = [str(g) for g in (resume.get("skills_raw") or []) if str(g).strip()]
        if raw_groups:
            # render the author's original groupings verbatim, one bullet each
            story.append(ListFlowable(
                [ListItem(Paragraph(g, styles["Normal"])) for g in raw_groups],
                bulletType="bullet", start="•"))
        else:
            story.append(Paragraph(", ".join(resume["skills"]), styles["Normal"]))
    for exp in resume.get("experience", []):
        story.append(Paragraph(f"<b>{exp.get('title','')}</b> — {exp.get('company','')} "
                               f"({exp.get('dates','')})", styles["Heading3"]))
        if exp.get("bullets"):
            story.append(ListFlowable(
                [ListItem(Paragraph(b, styles["Normal"])) for b in exp["bullets"]],
                bulletType="bullet", start="•"))
    for sec, items in (("Education", resume.get("education", [])), ("Projects", resume.get("projects", []))):
        if items:
            story.append(Paragraph(f"<b>{sec}</b>", styles["Heading2"]))
            story.append(ListFlowable([ListItem(Paragraph(str(i), styles["Normal"])) for i in items],
                                      bulletType="bullet", start="•"))
    doc.build(story)
    return str(path)


def save_resume_version(user_id: int, resume: dict, job_id: int | None,
                         is_base: bool = False, session=None) -> ResumeVersion:
    own = session is None
    if own:
        session = SessionLocal()
    try:
        path = generate_pdf(resume, user_id, job_id) if not is_base else generate_pdf(resume, user_id, None)
        content = json.dumps(resume, ensure_ascii=False).encode("utf-8")
        h = hashlib.sha256(content).hexdigest()[:16]
        rv = ResumeVersion(user_id=user_id, job_id=job_id, variant_name="tailored" if not is_base else "base",
                           is_base=is_base, file_path=path, content_hash=h)
        session.add(rv)
        session.flush()
        if own:
            session.commit()
            session.refresh(rv)
        return rv
    finally:
        if own:
            session.close()
