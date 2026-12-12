"""Pipeline worker: the per-cycle engine.

run_all() is called by the systemd timer (every ~30 min). It:
  1. Loads active users + their profiles.
  2. Runs every enabled connector, normalises jobs, harvests ATS slugs from URLs.
  3. Dedups into jobs; creates QUEUED user_jobs for new, above-threshold matches.
  4. Drains the queue: tailors resume (truth-locked), sends Telegram alert + PDF.
  5. Expires stale records. Salary/feedback signals stored for later learning.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time

import requests
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from contextlib import contextmanager

try:
    import fcntl                     # POSIX: cross-process single-flight guard
except ImportError:                  # non-POSIX dev boxes — thread gate still applies
    fcntl = None

from config import (
    AFFILIATE_PARAMS, HEALTH_ALERT_COOLDOWN_H, HEALTH_FAIL_THRESHOLD,
    HEALTH_ROT_RUNS, ADMIN_TELEGRAM_IDS,
    SCRAPE_RESULTS_PER_SITE, SCRAPE_HOURS_OLD,
)
from connectors.base import clean_text, norm_company
from connectors.registry import get_connectors
from db import DATA_DIR, SessionLocal, init_db
from delivery import _esc, send_job_alert, send_text
from harvest import harvest_from_urls, reseed
from models import (
    Event, Job, ResumeVersion, SourceHealth, User, UserJob,
)
from scorer import STATS, score_job
from tailor import parse_resume, save_resume_version, tailor_resume, validate_resume

DEFAULT_THRESHOLD = 42
TAILOR_THRESHOLD = 42
MAX_TAILOR_PER_CYCLE = 15
DIGEST_SLOTS = (8, 12, 16, 20)   # UTC hours at which the daily digest is sent (3-4x/day)
DIGEST_SIZE = 8                   # jobs per digest (user expectation: 8-10)
MAX_PER_SOURCE = 3                # cap per source per digest so one portal never dominates
DAY_CAP_PER_SOURCE = 6            # cap per source per day so the day stays diverse
MAX_SOURCE_SHARE = 4              # one source may hold at most 4 of 8 digest slots,
                                  # even when it dominates the queue (anti-LinkedIn-wall)

# Dead/expired job indicators — jobs with these phrases in their text are closed,
# filled, or no longer accepting applications. Checked case-insensitively.
_DEAD_JOB_PATTERNS = re.compile(
    r"no longer accepting"
    r"|position (?:is )?(?:filled|closed|no longer)"
    r"|job (?:is )?(?:filled|closed|expired|no longer)"
    r"|applications?\s+(?:are\s+)?closed"
    r"|this (?:position|role|job) (?:has been |is )?(?:filled|closed)"
    r"|not (?:currently )?(?:accepting|accept)\s+(?:applications|candidat)"
    r"|we are no longer"
    r"|this posting (?:has been |is )?(?:removed|closed|expired)"
    r"|page is not working"
    r"|404\b.*not found"
    r"|this page (?:is not|isn't|cannot|can't) (?:available|found|reached|working)",
    re.I,
)
SCRAPE_MIN_INTERVAL_MIN = 120     # never re-scrape JobSpy boards more often than this
DIGEST_STALE_HOURS = 12           # send a digest if none delivered in this long
MAX_AFFILIATE_PER_DIGEST = 1      # roadmap Phase 2: affiliate listings never dominate
AFFILIATE_SOURCES = frozenset(AFFILIATE_PARAMS.keys())  # registry keys = monetized sources

SOURCE_TIMEOUT_S = 90             # default wall-clock cap per connector fetch
SCAN_LOCK_PATH = DATA_DIR / "scan.lock"


def _is_dead_job(job) -> bool:
    """Check if a job posting contains dead-job indicators (filled, closed, not accepting, 404)."""
    text = f"{job.title or ''} {job.description or ''} {job.url or ''}".lower()
    return bool(_DEAD_JOB_PATTERNS.search(text))


def _url_looks_broken(url: str) -> bool:
    """Quick heuristic: is this URL obviously broken or missing?"""
    if not url or not url.strip():
        return True
    u = url.strip().lower()
    # Missing protocol or malformed
    if not u.startswith(("http://", "https://")):
        return True
    # Known broken portal patterns
    if "page-not-found" in u or "404" in u or "/error" in u:
        return True
    return False


def _url_alive(url: str, timeout: int = 8) -> bool:
    """Lightweight HEAD check — returns True if URL responds with 2xx/3xx.

    Uses HEAD first (fast, no body); falls back to GET for servers that reject HEAD.
    Only checks the first 50 chars of the URL to avoid slow redirects.
    """
    if _url_looks_broken(url):
        return False
    try:
        r = requests.head(url.strip(), timeout=timeout, allow_redirects=True,
                          headers={"User-Agent": "Mozilla/5.0 (compatible; JobBot/1.0)"})
        if r.status_code < 400:
            return True
        # HEAD rejected — try GET (some servers block HEAD)
        if r.status_code in (403, 405, 406, 501):
            r2 = requests.get(url.strip(), timeout=timeout, allow_redirects=True,
                              headers={"User-Agent": "Mozilla/5.0 (compatible; JobBot/1.0)"},
                              stream=True)
            r2.close()
            return r2.status_code < 400
        return False
    except Exception:
        return False


class ScanBusy(RuntimeError):
    """Another scan (thread or process) is already running."""


_scan_gate = threading.Lock()


@contextmanager
def scan_lock():
    """Single-flight guard for scan cycles.

    Two layers because the pipeline runs as several processes on one small VM
    (timer-spawned worker, bot daemon, manual CLI) and a 1 GB box cannot afford
    two concurrent scrapes: a threading gate covers threads inside one process,
    an flock on <data>/scan.lock covers across processes. Non-blocking — a
    second caller skips its tick rather than queueing behind a stale run.
    """
    if not _scan_gate.acquire(blocking=False):
        raise ScanBusy("another thread is scanning")
    fh = None
    try:
        if fcntl is not None:
            fh = open(SCAN_LOCK_PATH, "w")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e:
                fh.close()
                fh = None
                raise ScanBusy(f"another process holds {SCAN_LOCK_PATH}") from e
        yield
    finally:
        if fh is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            finally:
                fh.close()
        _scan_gate.release()


def _fetch_capped(connector, profile):
    """Run connector.fetch with a hard wall-clock cap.

    A stuck source must not stall the whole 30-min tick (or pin RAM forever).
    Python can't kill a runaway thread, but requests' own read timeouts end it
    shortly after we stop waiting; the worker moves on regardless.
    """
    budget = getattr(connector, "TIMEOUT_S", SOURCE_TIMEOUT_S)
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"src-{connector.name}")
    try:
        return pool.submit(connector.fetch, profile).result(timeout=budget)
    except FuturesTimeout as e:
        raise TimeoutError(f"{connector.name} exceeded {budget}s") from e
    finally:
        pool.shutdown(wait=False)


def _target_codes(profile) -> set[str]:
    """ISO country codes the user wants (generic / global — not India-centric)."""
    aliases = {"uk": "GB", "uae": "AE"}   # pycountry can't resolve these
    codes: set[str] = set()
    for c in profile.country_list:
        cl = c.strip().lower()
        if cl in aliases:
            codes.add(aliases[cl])
            continue
        try:
            import pycountry
            try:
                codes.add(pycountry.countries.lookup(c).alpha_2)
                continue
            except LookupError:
                pass
        except ImportError:
            pass
        if len(cl) == 2:  # already an ISO-ish code
            codes.add(cl.upper())
    return codes


_ALIASES: dict[str, object] = {
    "us": "US", "usa": "US", "u.s.": "US", "united states": "US",
    "america": "US", "united states of america": "US",
    "uk": "GB", "u.k.": "GB", "britain": "GB", "great britain": "GB",
    "europe": frozenset({"AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI",
                         "FR", "DE", "GR", "HU", "IE", "IT", "LV", "LT", "LU",
                         "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE"}),
}
_CODE_IDX: dict | None = None
_STOPWORDS = frozenset({"the", "and", "of", "in", "at", "to", "for", "only",
                        "based", "must", "should", "be", "is", "are", "our",
                        "with", "anywhere", "location", "locations", "remote",
                        "candidates", "applicants", "you", "role", "this"})
_TZ_GEO = {
    "PST": {"US"}, "PDT": {"US"}, "EST": {"US"}, "EDT": {"US"},
    "HST": {"US"}, "AKST": {"US"},
    "CET": _ALIASES["europe"], "CEST": _ALIASES["europe"],
    "EET": _ALIASES["europe"], "WET": _ALIASES["europe"],
    "AEST": {"AU"}, "AEDT": {"AU"}, "NZST": {"NZ"}, "NZDT": {"NZ"},
}  # IST deliberately absent — Indian/Irish/Israel ambiguity would nuke IN targets
_ANCHORS = [re.compile(p) for p in (
    r"\bonly\b",
    r"\b(?:located|based|residing|situated)\s+in\b",
    r"\b(?:must|should|will need to)\s+be\s+(?:located|based|resident)\b",
    r"\bresidents?\s+of\b",
    r"\b(?:authorized|eligible)\s+to\s+work\s+in\b",
    r"\bright\s+to\s+work\s+in\b",
    r"\bwork\s+authorization\b",
)]
_ANCHOR_REMOTE_L = re.compile(r"\bremote\s*[(\[\-–—:]\s*", re.I)
_ANCHOR_REMOTE_R = re.compile(r"\b[A-Z][A-Za-z]{2,15}\s*[-–—]\s*remote\b")  # "US-Remote"
_TZ_RE = re.compile(r"\b(" + "|".join(_TZ_GEO) + r")\b")
_WORLDWIDE_RE = re.compile(
    r"\b(worldwide|work\s+from\s+anywhere|anywhere\s+in\s+the\s+world"
    r"|(?:^|[^a-z])anywhere(?:$|[^a-z])|globally\s*-?\s*remote"
    r"|remote\s*[-–]?\s*(?:global|worldwide|anywhere))\b", re.I)


def _code_index() -> dict:
    global _CODE_IDX
    if _CODE_IDX is None:
        idx: dict = dict(_ALIASES)
        try:
            import pycountry
            for c in pycountry.countries:
                for nm in {getattr(c, "name", ""), getattr(c, "common_name", ""),
                           getattr(c, "official_name", "")}:
                    if nm:
                        idx[nm.lower()] = c.alpha_2
        except ImportError:
            pass
        _CODE_IDX = idx
    return _CODE_IDX


def _codes_from(text: str) -> set[str]:
    """ISO codes extractable from a fragment. Tries the whole fragment, then
    separator chunks, then word n-grams (for multiword names), then TitleCase
    runs (catches glue artifacts like 'ieIreland')."""
    if not text or not text.strip():
        return set()
    idx = _code_index()
    out: set[str] = set()

    def hit(tok: str) -> None:
        v = idx.get(tok)
        if v is None:
            return
        out.update(v) if isinstance(v, (set, frozenset)) else out.add(v)

    t = text.strip().lower()
    hit(t)
    for chunk in re.split(r"[,/;&+]|\band\b|\bor\b", t):
        chunk = chunk.strip(" .'\"()[]\n")
        if not chunk or hit(chunk):
            continue
        words = re.findall(r"[a-z][a-z'’\-]*", chunk)
        ws = [w for w in words if w not in _STOPWORDS]
        for n in (3, 2, 1):
            if any(hit(" ".join(ws[i:i + n])) for i in range(len(ws) - n + 1)):
                break
    for run in re.findall(r"[A-Z][A-Za-z'’\-]+", text):
        hit(run.lower())
    return out


def _job_text(job) -> str:
    desc = (getattr(job, "description", "") or "")[:3000]
    return f"{getattr(job, 'title', '') or ''}\n{getattr(job, 'location', '') or ''}\n{desc}"


def _restricted_geo(job) -> set[str]:
    """Countries the job explicitly restricts hiring to.

    Conservative two-step design: anchor phrases scope WHERE to look, country
    extraction decides WHETHER anything restrictive was actually said. A bare
    'headquartered in San Francisco' never fires; 'Remote (US)' always does.
    Timezone codes count as soft restrictions (overlap requirements)."""
    text = _job_text(job)
    out: set[str] = set()
    windows = []
    for pat in _ANCHORS:
        windows.extend(text[max(0, m.start() - 50):min(len(text), m.end() + 50)]
                       for m in pat.finditer(text))
    for pat in (_ANCHOR_REMOTE_L, _ANCHOR_REMOTE_R):
        windows.extend(text[m.start():min(len(text), m.end() + 40)]
                       for m in pat.finditer(text))
    for w in windows:
        out |= _codes_from(w)
    for m in _TZ_RE.finditer(text):
        out |= _TZ_GEO[m.group(1)]
    return out


def _geo_ok(profile, job) -> bool:
    """Four layers, strictest first:
    1. no target countries set      -> allow everything (don't over-filter)
    2. explicit restriction markers  -> deliver only if a marker hits a target
       ("Remote (US)", "Ireland only", "must be based in Germany", CET overlap)
    3. remote claimed but board pins it to one off-target country -> reject
       (NFJ/hybrid 'remote' cards are remote *within* that country); a
       claimed-remote job with NO resolvable country and no worldwide marker
       is also rejected (can't confirm it's globally open)
    4. otherwise                     -> plain country-code match."""
    targets = _target_codes(profile)
    if not targets:
        return True
    restricted = _restricted_geo(job)
    if restricted:
        return bool(targets & restricted)
    cc = (job.country_code or "").upper()
    if job.is_remote and profile.remote_ok:
        # Any wide-open remote signal lets a job through (no country pins it).
        text = _job_text(job)
        if _WORLDWIDE_RE.search(text):
            return True
        # Country-specific remote (e.g. "Germany (Remote)", "Remote · Canada",
        # "US - Remote", "Berlin, Germany"): the board pins hiring to those
        # country(ies). If none of them is a target, don't deliver.
        loc_codes = _codes_from(job.location or "") if (job.location or "").strip() else set()
        pins = set(loc_codes)
        if cc:
            pins.add(cc)
        if pins:
            return bool(pins & targets)
        # No country signal at all on a claimed-remote job: we cannot confirm it
        # is truly worldwide, so don't let an off-geo listing through (e.g. a
        # Spain posting whose location is just "Remote").
        return False
    return cc in targets


def _zone(tzname: str) -> dt.tzinfo:
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tzname)
    except Exception:
        return dt.timezone.utc


def _utcnow() -> dt.datetime:
    """Naive UTC. SQLite DateTime columns drop tzinfo on read-back, so every
    timestamp in this app is naive-UTC — arithmetic stays consistent."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _should_send_digest(now: dt.datetime) -> bool:
    return now.hour in DIGEST_SLOTS and now.minute < 30


def _recently_scheduled(s, user_id: int, hours: int = 3) -> bool:
    """True if a SCHEDULED digest fired for this user within `hours`.

    Deliberately ignores manual/test deliveries (deliver_now, ad-hoc runs):
    a human poking the pipeline must not silently suppress the next real
    digest slot — that is exactly how the 16:00 slot went missing after a
    14:29 manual test. Only the worker's own scheduled path marks this event.
    """
    cutoff = _utcnow() - dt.timedelta(hours=hours)
    ev = (s.query(Event).filter_by(user_id=user_id, type="digest_sent")
          .order_by(Event.ts.desc()).first())
    return bool(ev and ev.ts and ev.ts.replace(tzinfo=None) >= cutoff)


def _digest_stale(s, user_id: int, now: dt.datetime) -> bool:
    last = (s.query(UserJob).filter_by(user_id=user_id, state="DELIVERED")
            .order_by(UserJob.delivered_at.desc()).first())
    if not last or not last.delivered_at:
        return True
    # Strip tz if present (legacy rows may be aware) — compare naive-to-naive
    delivered = (last.delivered_at.replace(tzinfo=None)
                 if last.delivered_at.tzinfo else last.delivered_at)
    now_n = now.replace(tzinfo=None) if now.tzinfo else now
    return (now_n - delivered).total_seconds() > DIGEST_STALE_HOURS * 3600


def _recency(job) -> str:
    ref = job.posted_at or job.discovered_at
    if not ref:
        return ""
    # Strip tz if present (legacy rows may be aware) — compare naive-to-naive
    if ref.tzinfo:
        ref = ref.replace(tzinfo=None)
    days = (_utcnow() - ref).total_seconds() / 86400
    if days < 1:
        return "posted today"
    if days < 2:
        return "posted yesterday"
    return f"posted {int(days)}d ago"


def _record_source(s, source: str, status: str, error: str | None = None,
                   count: int | None = None, status_code: int | None = None,
                   latency_ms: int | None = None) -> None:
    """Update SourceHealth + append a source_run Event (feeds rot detection/alerts)."""
    sh = s.get(SourceHealth, source)
    if not sh:
        sh = SourceHealth(source=source, consecutive_failures=0)
        s.add(sh)
    sh.last_run_at = _utcnow()
    sh.last_status = status
    sh.http_status = status_code
    sh.latency_ms = latency_ms
    if status == "ok":
        sh.consecutive_failures = 0
        sh.last_error = None
    else:
        sh.consecutive_failures = (sh.consecutive_failures or 0) + 1
        sh.last_error = (error or "")[:300]
    payload = {"source": source, "status": status}
    if count is not None:
        payload["count"] = int(count)
    if error:
        payload["error"] = (error or "")[:200]
    if status_code is not None:
        payload["http_status"] = status_code
    if latency_ms is not None:
        payload["latency_ms"] = latency_ms
    s.add(Event(type="source_run", ts=_utcnow(), payload=json.dumps(payload)))


def _rot_exempt_sources() -> frozenset[str]:
    """Sources excluded from rot detection.

    ATS lanes poll an LRU sample of boards each cycle — zero yield is sampling
    noise, not breakage. HackerNews threads carry no keyword text in the story
    body, so keyword-empty months are normal. Both must never trip the rot
    watchdog.
    """
    exempt: set[str] = {"hackernews"}
    try:
        from connectors import ats_src as m
        exempt.update(cls.name for cls in vars(m).values()
                      if isinstance(cls, type) and cls.__module__ == m.__name__
                      and getattr(cls, "category", None) == "ats")
    except Exception:  # noqa: BLE001
        pass
    return frozenset(exempt)


def _rotting_sources(s, min_runs: int) -> list[str]:
    """Sources whose last N runs all fetched 0 jobs — silent API drift/rot.
    Sampled ATS lanes excluded (see _rot_exempt_sources)."""
    events = (s.query(Event)
              .filter(Event.type == "source_run")
              .order_by(Event.ts.desc())
              .limit(600).all())
    per_source: dict[str, list[int]] = {}
    for ev in reversed(events):          # oldest -> newest
        try:
            p = json.loads(ev.payload or "{}")
        except Exception:
            continue
        if p.get("status") != "ok" or "count" not in p:
            continue                     # failures handled by SourceHealth
        per_source.setdefault(p["source"], []).append(p["count"])
    exempt = _rot_exempt_sources()
    out = []
    for src, counts in per_source.items():
        if src in exempt:
            continue
        tail = counts[-min_runs:]
        if len(tail) >= min_runs and all(c == 0 for c in tail):
            out.append(src)
    return sorted(out)


def check_source_health(s) -> dict:
    """Detect broken + rotting sources; Telegram the admin at most once per cooldown.

    This is the API-drift watchdog: connectors fail loudly (HTTP errors) or
    silently (200 with 0 jobs forever after an upstream schema change); both
    surface here instead of rotting unnoticed.
    """
    failing = (s.query(SourceHealth)
               .filter(SourceHealth.consecutive_failures >= HEALTH_FAIL_THRESHOLD,
                       SourceHealth.last_status == "error").all())
    rotting = _rotting_sources(s, HEALTH_ROT_RUNS)
    report: dict = {
        "failing": [(sh.source, sh.consecutive_failures,
                     sh.last_error or "", sh.http_status) for sh in failing],
        "rotting": rotting,
    }
    if not failing and not rotting:
        return report

    gate = (s.query(Event)
            .filter(Event.type == "source_alert",
                    Event.ts >= _utcnow() - dt.timedelta(hours=HEALTH_ALERT_COOLDOWN_H))
            .first())
    if gate:
        report["alert"] = "suppressed (cooldown)"
        return report

    admin = ADMIN_TELEGRAM_IDS[0] if ADMIN_TELEGRAM_IDS else None
    lines = []
    if failing:
        lines.append("🚨 <b>Sources failing</b> (" + str(HEALTH_FAIL_THRESHOLD) + "+ consecutive)")
        for src, n, err, sc in report["failing"][:8]:
            code = f"(HTTP {sc}) " if sc is not None else ""
            lines.append(f"• <b>{_esc(src)}</b> ×{n} {code}: {(_esc(err)[:120])}")
    if rotting:
        lines.append(f"🪦 <b>Sources returning 0 jobs</b> ({HEALTH_ROT_RUNS}+ straight runs — likely upstream change)")
        for src in rotting[:8]:
            lines.append(f"• {_esc(src)}")
    lines.append("\nFix: update connector endpoint/parser in <code>connectors/</code>, then deploy.")
    try:
        send_text(admin, "\n".join(lines))
        s.add(Event(type="source_alert", ts=_utcnow(),
                    payload=json.dumps({"sources": [f[0] for f in report["failing"]] + rotting})))
        s.commit()  # MUST persist here — an uncommitted gate event means re-alert every tick
        report["alert"] = "sent"
    except Exception as e:
        report["alert"] = f"send failed: {e}"
    return report


def run_all() -> dict:
    """Timer entry point. Single-flight: a tick landing while another scan
    (manual /scan, previous overrun tick) is running is skipped entirely."""
    try:
        with scan_lock():
            return _run_all_locked()
    except ScanBusy as e:
        print(f"⏭️ scan skipped — {e}")
        return {"skipped": True}


def _run_all_locked() -> dict:
    init_db()
    reseed()
    stats = {"users": 0, "fetched": 0, "new_jobs": 0, "delivered": 0, "tailored": 0}

    with SessionLocal() as s:
        users = s.query(User).filter_by(status="ACTIVE").all()
    stats["users"] = len(users)

    for user in users:
        try:
            n_fetched, n_new, n_delivered, n_tailored = _run_for_user(user.id)
            stats["fetched"] += n_fetched
            stats["new_jobs"] += n_new
            stats["delivered"] += n_delivered
            stats["tailored"] += n_tailored
        except Exception as e:
            print(f"⚠️ User {user.id} run failed: {e}")

    # API-drift watchdog: alert admin about failing / zero-yield sources (24h cooldown)
    try:
        with SessionLocal() as s:
            stats["health"] = check_source_health(s)
            s.commit()  # the alert Event MUST persist or the cooldown gate never fires
    except Exception as e:
        print(f"⚠️ source-health check failed: {e}")
    return stats


def _fuzzy_dup(s, nj) -> bool:
    """Near-duplicate of a job seen in the last 14 days (token-set >=85)?"""
    try:
        from rapidfuzz import fuzz, process
    except ImportError:
        return False
    target = f"{nj.title} {norm_company(nj.company)}".lower()
    cutoff = _utcnow() - dt.timedelta(days=14)
    rows = (s.query(Job.title, Job.company_norm)
            .filter(Job.discovered_at >= cutoff)
            .order_by(Job.id.desc())
            .limit(600)
            .all())
    cands = [f"{t} {c or ''}".lower() for t, c in rows]
    return process.extractOne(target, cands, scorer=fuzz.token_set_ratio,
                              score_cutoff=85) is not None


def _nightly_sweep(s, user_id: int) -> None:
    """Once per ~20h: expire stale queue rows and purge junk (DB hygiene)."""
    last = (s.query(Event).filter_by(type="nightly_sweep")
            .order_by(Event.ts.desc()).first())
    now = _utcnow()
    if last is not None and (now - last.ts) < dt.timedelta(hours=20):
        return
    s.add(Event(user_id=user_id, type="nightly_sweep", payload="{}"))

    from sqlalchemy import select
    # Expire by QUEUE age, not discovery age: a job re-queued by a backfill
    # moments ago must not be swept just because it was scraped weeks ago.
    stale_job_ids = select(Job.id).where(
        Job.discovered_at < now - dt.timedelta(days=14))
    (s.query(UserJob)
     .filter(UserJob.state == "QUEUED",
             UserJob.queued_at.isnot(None),
             UserJob.queued_at < now - dt.timedelta(days=7),
             UserJob.job_id.in_(stale_job_ids))
     .update({"state": "EXPIRED"}, synchronize_session=False))

    skip_job_ids = select(Job.id).where(
        Job.discovered_at < now - dt.timedelta(days=7))
    (s.query(UserJob)
     .filter(UserJob.state == "SKIPPED", UserJob.job_id.in_(skip_job_ids))
     .delete(synchronize_session=False))

    referenced = select(UserJob.job_id)
    (s.query(Job)
     .filter(Job.expires_at.is_not(None), Job.expires_at < now,
             ~Job.id.in_(referenced))
     .delete(synchronize_session=False))
    s.commit()


def _heal_profile(s, profile) -> None:
    """One-shot self-heal: recover identity fields (LinkedIn URL, 'City,
    Country') that older parsers dropped, using the raw resume text stored at
    upload time. Fixes damaged base resumes without asking the user to
    re-upload; every downstream tailoring inherits the repaired header."""
    if not profile.raw_text or not isinstance(profile.resume, dict):
        return
    try:
        fixed, missing = validate_resume(profile.resume, profile.raw_text)
    except Exception:
        return
    if fixed != profile.resume:
        old_c = str((profile.resume or {}).get("contact", "") or "")
        new_c = str(fixed.get("contact", "") or "")
        added = new_c[len(old_c):].lstrip(", ") if new_c.startswith(old_c) else "contact rebuilt"
        profile.resume_json = json.dumps(fixed, ensure_ascii=False)
        s.commit()
        print(f"🩹 healed profile {profile.user_id}: recovered [{added}]")


def run_for_user(user_id: int) -> tuple[int, int, int, int]:
    """Public entry (bot /scan, scripts). Takes the single-flight lock; a
    concurrent timer run makes this call a no-op instead of a second scrape."""
    try:
        with scan_lock():
            return _run_for_user(user_id)
    except ScanBusy as e:
        print(f"⏭️ user {user_id} scan skipped — {e}")
        return 0, 0, 0, 0


def _run_for_user(user_id: int) -> tuple[int, int, int, int]:
    init_db()
    with SessionLocal() as s:
        user = s.get(User, user_id)
        if not user or user.status != "ACTIVE":
            return 0, 0, 0, 0
        profile = user.profile
        if not profile or not profile.is_ready:
            return 0, 0, 0, 0
        _heal_profile(s, profile)

        threshold = int((user.settings().get("threshold") or DEFAULT_THRESHOLD))
        now = _utcnow()
        _nightly_sweep(s, user_id)

        # --- scrape gating: decouple scrape volume from delivery volume ---
        # Only hit the (blockable) boards when we haven't scraped recently OR the
        # backlog is running low. Delivery keeps draining from the persistent queue.
        queued_count = s.query(UserJob).filter_by(user_id=user_id, state="QUEUED").count()
        last = s.get(SourceHealth, "jobspy")
        do_scrape = True
        if last and last.last_run_at:
            since = (now - last.last_run_at).total_seconds() / 60
            if since < SCRAPE_MIN_INTERVAL_MIN and queued_count >= DIGEST_SIZE * 2:
                do_scrape = False

        fetched = 0
        new_job_ids: list[int] = []
        if do_scrape:
            connectors = get_connectors(profile, SCRAPE_RESULTS_PER_SITE, SCRAPE_HOURS_OLD)
            seen_urls: list[str] = []
            for c in connectors:
                t0 = time.monotonic()
                try:
                    jobs = _fetch_capped(c, profile)
                except Exception as e:  # noqa: BLE001
                    _record_source(s, c.name, "error", str(e),
                                   status_code=getattr(e, "status_code", None),
                                   latency_ms=int((time.monotonic() - t0) * 1000))
                    print(f"✗ {c.name}: {e} ({time.monotonic() - t0:.1f}s)")
                    continue
                print(f"✓ {c.name}: {len(jobs)} jobs ({time.monotonic() - t0:.1f}s)")
                _record_source(s, c.name, "ok", count=len(jobs),
                               latency_ms=int((time.monotonic() - t0) * 1000))
                fetched += len(jobs)
                seen_urls.extend(j.url for j in jobs)
                src_new: list[int] = []
                for nj in jobs:
                    try:
                        existing = s.query(Job).filter_by(dedup_key=nj.dedup_key()).first()
                        if existing or _fuzzy_dup(s, nj):
                            continue
                        job = Job(
                            dedup_key=nj.dedup_key(),
                            title=clean_text(nj.title, limit=200),
                            company=nj.company,
                            company_norm=norm_company(nj.company),
                            location=clean_text(nj.location, limit=200),
                            country_code=nj.country_code, is_remote=nj.is_remote,
                            description=clean_text(nj.description), url=nj.url, source=nj.source,
                            source_job_id=nj.source_job_id, salary_min=nj.salary_min,
                            salary_max=nj.salary_max, salary_currency=nj.salary_currency,
                            posted_at=nj.posted_at,
                            expires_at=_utcnow() + dt.timedelta(days=30),
                        )
                        s.add(job)
                        s.flush()
                        src_new.append(job.id)
                    except Exception as e:
                        # One malformed listing must not abort the whole scan.
                        print(f"⚠️ Store failed for a {c.name} job: {e}")
                        s.rollback()
                        break  # drop the rest of this source; next source starts clean
                new_job_ids.extend(src_new)
                s.commit()  # persist + release lock between sources

            # harvest ATS slugs discovered in this run's URLs
            harvest_from_urls(seen_urls)

        # --- score new jobs, queue matches (geo-gated so off-geo never delivered) ---
        _pre_local, _pre_llm = STATS["local"], STATS["llm"]
        for jid in new_job_ids:
            job = s.get(Job, jid)
            if not job:
                continue
            blob = f"{job.title} {job.company} {job.description}".lower()
            if any(ex.lower() in blob for ex in profile.exclude_list):
                continue
            # Skip dead jobs (filled, closed, "no longer accepting", 404 pages)
            if _is_dead_job(job):
                s.add(UserJob(user_id=user_id, job_id=jid, match_score=0,
                              score_reason="DEAD-JOB filtered", state="SKIPPED"))
                continue
            try:
                score, reason, matched, missing = score_job(profile, job, threshold)
            except Exception as e:
                # One bad LLM call must not abort the whole scan — leave this job
                # unrecorded so it gets retried on the next cycle.
                print(f"⚠️ score failed for job {jid}: {e}")
                continue
            geo_ok = _geo_ok(profile, job)
            if score < threshold or not geo_ok:
                # record so we never re-score / re-deliver this job
                why = reason if score < threshold else (
                    f"off-geo (cc={job.country_code or 'none'}, remote={job.is_remote}"
                    + (f", restricted={','.join(sorted(_restricted_geo(job)))}"
                       if not geo_ok else "") + ")")
                s.add(UserJob(user_id=user_id, job_id=jid, match_score=score,
                              score_reason=why, state="SKIPPED"))
                continue
            s.add(UserJob(user_id=user_id, job_id=jid, match_score=score,
                         score_reason=reason, state="QUEUED",
                         queued_at=_utcnow()))
        s.commit()

        # --- zero-token savings telemetry ---
        scored = STATS["local"] - _pre_local
        llm_calls = STATS["llm"] - _pre_llm
        if scored:
            s.add(Event(user_id=user_id, type="llm_saved",
                        payload=json.dumps({"jobs": scored, "llm_calls": llm_calls})))
            s.commit()

        # --- delivery: digest only (no per-cycle 25-spam) ---
        delivered, tailored = 0, 0
        # Digest slots are interpreted in the user's LOCAL timezone, so everyone
        # gets digests at a sensible hour wherever they are.
        local_now = now.replace(tzinfo=dt.timezone.utc).astimezone(_zone(profile.timezone or "UTC"))
        if (_should_send_digest(local_now) or _digest_stale(s, user_id, now)) \
                and not _recently_scheduled(s, user_id):
            delivered, tailored = deliver_digest(s, user, profile)
        return fetched, len(new_job_ids), delivered, tailored


def _today_delivered_by_source(s, user_id: int) -> dict[str, int]:
    """How many jobs from each source were delivered to this user since UTC midnight."""
    now = _utcnow()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = (
        s.query(Job.source, __import__("sqlalchemy").func.count())
        .join(UserJob, UserJob.job_id == Job.id)
        .filter(UserJob.user_id == user_id, UserJob.state == "DELIVERED",
                UserJob.delivered_at >= midnight)
        .group_by(Job.source).all()
    )
    return {src: c for src, c in rows}


def deliver_digest(s, user, profile) -> tuple[int, int]:
    """Send DIGEST_SIZE geo-ok matches with day-long source diversity.

    Guarantees: no single source hogs a digest (MAX_PER_SOURCE) or the whole day
    (DAY_CAP_PER_SOURCE); every available source gets at least one slot *today*
    before any source repeats. So ATS boards (greenhouse/lever/ashby) and the
    portals are all represented across the day, not piled into one digest.
    Remote jobs are included whenever the user accepts remote.
    """
    ujs = (s.query(UserJob).filter_by(user_id=user.id, state="QUEUED")
           .order_by(UserJob.match_score.desc()).all())
    cands = []
    for uj in ujs:
        job = s.get(Job, uj.job_id)
        if not job:
            uj.state = "EXPIRED"
            continue
        if not _geo_ok(profile, job):
            uj.state = "SKIPPED"
            uj.score_reason = f"off-geo (cc={job.country_code or 'none'}, remote={job.is_remote})"
            continue
        cands.append((uj, job))
    if not cands:
        return 0, 0

    per_day = _today_delivered_by_source(s, user.id)
    per_digest: dict[str, int] = {}
    chosen: list = []

    # Day caps assume a multi-source queue. When EVERY remaining candidate comes
    # from sources already at the daily cap (single-source reality), a hard cap
    # starves the user to silence — relax by the share limit instead.
    cand_sources = {job.source for _, job in cands}
    all_capped = bool(cand_sources) and all(
        per_day.get(src, 0) >= DAY_CAP_PER_SOURCE for src in cand_sources)

    def _day_ok(src: str) -> bool:
        cap = DAY_CAP_PER_SOURCE + (MAX_SOURCE_SHARE if all_capped else 0)
        return per_day.get(src, 0) < cap

    def _take(uj, job):
        nonlocal affiliate_taken
        chosen.append((uj, job))
        src = job.source
        per_digest[src] = per_digest.get(src, 0) + 1
        per_day[src] = per_day.get(src, 0) + 1
        if src in AFFILIATE_SOURCES:
            affiliate_taken += 1

    # Affiliate mix cap: at most MAX_AFFILIATE_PER_DIGEST monetized listings per
    # digest — organic matches always outrank affiliate fillers.
    affiliate_taken = 0

    def _mix_ok(src: str) -> bool:
        return not (src in AFFILIATE_SOURCES
                    and affiliate_taken >= MAX_AFFILIATE_PER_DIGEST)

    # Pass 1 — diversity: each source not yet delivered today gets its best job.
    for uj, job in cands:
        if len(chosen) >= DIGEST_SIZE:
            break
        src = job.source
        if per_day.get(src, 0) == 0 and per_digest.get(src, 0) == 0 and _mix_ok(src):
            _take(uj, job)
    # Pass 2 — fill remaining slots by score, respecting per-digest + per-day caps.
    for uj, job in cands:
        if len(chosen) >= DIGEST_SIZE:
            break
        if (uj, job) in chosen:
            continue
        src = job.source
        if per_digest.get(src, 0) >= MAX_PER_SOURCE:
            continue
        if not _day_ok(src) or not _mix_ok(src):
            continue
        _take(uj, job)
    # Pass 3 — anti-starvation. When the queue is effectively single-source
    # (e.g. 95% LinkedIn), MAX_PER_SOURCE would permanently cap digests below
    # DIGEST_SIZE. Diversity stays preferred (passes 1-2), but a half-empty
    # digest is worse than a same-source one — up to the per-digest share cap.
    for uj, job in cands:
        if len(chosen) >= DIGEST_SIZE:
            break
        if (uj, job) in chosen:
            continue
        if per_digest.get(job.source, 0) >= MAX_SOURCE_SHARE:
            continue
        if not _day_ok(job.source) or not _mix_ok(job.source):
            continue
        _take(uj, job)

    if not chosen:
        return 0, 0

    base_resume = parse_resume(profile.resume)
    base_rv = _base_version(s, user.id, base_resume)

    # Pre-filter the digest so the announced count matches what is delivered.
    # Otherwise a digest that announces e.g. "top 5 matches" but silently drops
    # broken/dead URLs mid-loop tells the user a wrong number.
    deliverable = []
    for uj, job in chosen:
        if _url_looks_broken(job.url):
            uj.state = "SKIPPED"
            uj.score_reason = (uj.score_reason or "") + " BROKEN-URL"
            continue
        _PROBLEMATIC_SOURCES = {"freelancer", "jobcy"}
        if job.source and job.source.lower() in _PROBLEMATIC_SOURCES:
            if not _url_alive(job.url):
                uj.state = "SKIPPED"
                uj.score_reason = (uj.score_reason or "") + " URL-DEAD"
                continue
        deliverable.append((uj, job))

    if not deliverable:
        s.commit()
        return 0, 0

    delivered = 0
    tailored_count = 0
    for uj, job in deliverable:
        pdf_path = base_rv.file_path
        if uj.match_score >= TAILOR_THRESHOLD and tailored_count < MAX_TAILOR_PER_CYCLE:
            tailored, _ = tailor_resume(base_resume, job, profile)
            rv = save_resume_version(user.id, tailored, job.id, is_base=False, session=s)
            pdf_path = rv.file_path
            uj.resume_version_id = rv.id
            tailored_count += 1
        rec = _recency(job)
        msg_id = send_job_alert(user.telegram_id, job, uj.match_score or 0,
                                uj.score_reason or "", pdf_path, uj.id, job.url,
                                recency=rec, source=job.source)
        if msg_id:
            uj.state = "DELIVERED"
            uj.alert_msg_id = msg_id
            uj.delivered_at = _utcnow()
            delivered += 1
            s.add(Event(user_id=user.id, type="DELIVERED",
                        payload=f'{{"job_id":{job.id},"score":{uj.match_score}}}'))
        else:
            uj.state = "QUEUED"  # retry next digest

    # Announce only after we know what Telegram truly accepted — otherwise the
    # header's count ("top N matches") can outrun the number of cards that
    # actually arrived when a per-job send fails.
    if delivered:
        send_text(user.telegram_id,
                  f"🔔 *Your job digest* — top {delivered} matches "
                  f"(mixed sources across the day, freshest first):")
        s.add(Event(user_id=user.id, type="digest_sent",
                    payload=json.dumps({"delivered": delivered,
                                        "tailored_count": tailored_count})))
    s.commit()
    return delivered, tailored_count


def resend_recent_delivered(s, user_id: int, limit: int = 8) -> int:
    """Re-queue the user's most recent DELIVERED jobs and re-deliver them.

    Recovery helper for the /resend bot command: recovers jobs a prior digest
    marked DELIVERED but failed to display (e.g. cards dropped by Telegram because
    an Apply-button URL was unreachable). Returns the number actually delivered.
    """
    from models import Profile, User, UserJob
    u = s.get(User, user_id)
    if not u:
        return 0
    profile = s.get(Profile, user_id)
    if not profile:
        return 0
    rows = (s.query(UserJob)
            .filter(UserJob.user_id == user_id, UserJob.state == "DELIVERED")
            .order_by(UserJob.delivered_at.desc())
            .limit(limit).all())
    for r in rows:
        r.state = "QUEUED"
    s.commit()
    delivered, _ = deliver_digest(s, u, profile)
    return delivered


def _base_version(s, user_id: int, base_resume: dict):
    existing = s.query(ResumeVersion).filter_by(user_id=user_id, is_base=True).first()
    if existing:
        return existing
    return save_resume_version(user_id, base_resume, None, is_base=True, session=s)


if __name__ == "__main__":
    from config import require_secrets
    require_secrets()
    print("Run stats:", run_all())
