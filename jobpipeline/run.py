"""Batch entry point.

    python -m jobpipeline.run --once                 # full scan, digest if due
    python -m jobpipeline.run --once --dry-run       # counters only, no DB/send
    python -m jobpipeline.run --once --send-digest   # force a digest now
    python -m jobpipeline.run --sources greenhouse,lever --limit 5
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from jobpipeline import criteria as criteria_mod
from jobpipeline import csvout, deliver, report, sync
from jobpipeline.dedupe import find_duplicate
from jobpipeline.gates import evaluate
from jobpipeline.models import now_utc
from jobpipeline.pay import extract_salary
from jobpipeline.sources.registry import build_sources
from jobpipeline.storage import Storage
from jobpipeline.taxonomy import load_taxonomy

ROOT = Path(__file__).resolve().parent.parent


# --------------------------------------------------------------------- helpers
def _is_digest_time(criteria) -> bool:
    tz_name = criteria.document.get("operator", {}).get("timezone", "Asia/Kolkata")
    digest_at = criteria.document.get("operator", {}).get("digest_time", "07:30")
    try:
        tz = ZoneInfo(tz_name)
    except Exception:  # noqa: BLE001
        tz = timezone.utc
    now = datetime.now(tz)
    try:
        hh, mm = [int(x) for x in str(digest_at).split(":")]
    except Exception:  # noqa: BLE001
        hh, mm = 7, 30
    target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    return abs((now - target).total_seconds()) <= 45 * 60


def _last_delivery_hours(storage) -> float | None:
    row = storage.conn.execute(
        "SELECT MAX(delivered_at) AS last FROM user_jobs WHERE delivered_at IS NOT NULL"
    ).fetchone()
    if not row or not row["last"]:
        return None
    try:
        last = datetime.fromisoformat(row["last"])
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - last).total_seconds() / 3600
    except Exception:  # noqa: BLE001
        return None


def _send_gate(criteria, storage, force: bool) -> tuple[bool, str]:
    """Return (send?, reason) so every run can explain its delivery decision."""
    if force:
        return True, "forced by --send-digest"
    if os.environ.get("JSP_ALWAYS_SEND") == "1":
        return True, "forced by JSP_ALWAYS_SEND"
    if _is_digest_time(criteria):
        return True, "digest_time"
    last = _last_delivery_hours(storage)
    if last is None:
        return True, "first delivery"
    if last >= 20:
        return True, f"stale backlog ({last:.1f}h since last delivery)"
    return False, f"throttled ({last:.1f}h since last delivery)"


def should_send(criteria, storage, force: bool) -> bool:
    return _send_gate(criteria, storage, force)[0]


def _stage_bucket(outcome) -> str:
    if outcome.stage == "function" and outcome.reason == "unparsed":
        return "unparsed"
    return outcome.stage


def _salary_for(job):
    if job.salary is None and job.description:
        job.salary = extract_salary(job.description)
    return job.salary


def _variant(criteria, job) -> str:
    variants = criteria.delivery.get("resume_variants") or ["base"]
    if len(variants) == 1:
        return variants[0]
    return variants[int(job.dedup_key[:8], 16) % len(variants)]


# ------------------------------------------------------------------------ scan
def _rank_tiers(scores: list[float], cap_a: int, cap_b: int,
                min_a: float = 30.0, min_b: float = 18.0) -> list[str]:
    """Rank-relative tiers with a floor.

    Best N undelivered matches become A — but only if they clear `min_a`.
    Everything else falls to B/C rather than polluting the digest.
    """
    labels = ["C"] * len(scores)
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    for rank, idx in enumerate(order):
        score = scores[idx]
        if rank < cap_a and score >= min_a:
            labels[idx] = "A"
        elif rank < cap_a + cap_b and score >= min_b:
            labels[idx] = "B"
    return labels


def _retier(storage, criteria) -> None:
    """Re-rank all undelivered queued rows so every digest has its best matches.

    Absolute score thresholds fail on honest postings (little salary data, terse
    descriptions). Ranking within the real candidate pool is what the operator
    actually needs: 'give me today's best applications', not 'give me whatever
    clears an arbitrary bar'.
    """
    cap_a = int(criteria.delivery.get("tier_a_cap", 20))
    cap_b = int(criteria.delivery.get("tier_b_batch", 80))
    min_a = float(criteria.delivery.get("tier_a_min_score", 30))
    min_b = float(criteria.delivery.get("tier_b_min_score", 18))
    rows = storage.conn.execute(
        "SELECT id, score FROM user_jobs WHERE user_id=1 AND state='QUEUED' "
        "ORDER BY score DESC, id DESC"
    ).fetchall()
    for rank, r in enumerate(rows):
        score = float(r["score"] or 0)
        if rank < cap_a and score >= min_a:
            tier = "A"
        elif rank < cap_a + cap_b and score >= min_b:
            tier = "B"
        else:
            tier = "C"
        storage.conn.execute("UPDATE user_jobs SET tier=? WHERE id=?", (tier, r["id"]))
    storage.conn.commit()


def _digest_plan(criteria, queued: list) -> tuple[list, dict]:
    """Choose digest rows and record why, including the thin-queue fallback.

    Tier A is always the primary source. The fallback only fills leftover
    slots, prefers resume-matched (primary) functions, and caps aspirational
    roles so learning interests cannot take over the digest.
    """
    cap = int(criteria.delivery.get("tier_a_cap", 20))
    min_a = int(criteria.delivery.get("digest_fallback_min", 5))
    fallback = bool(criteria.delivery.get("digest_fallback_to_b", True))

    rows = [r for r in queued if r["tier"] == "A"][:cap]
    chosen = {int(r["id"]) for r in rows}
    plan = {
        "cap": cap,
        "tier_a": len(rows),
        "fallback": 0,
        "fallback_primary": 0,
        "fallback_aspirational": 0,
        "reason": "tier_a",
    }

    if fallback and len(rows) < min_a:
        primary = []
        aspirational = []
        primary_fns = set(criteria.primary_functions)
        aspirational_fns = set(criteria.aspirational_functions)
        for row in queued:
            if int(row["id"]) in chosen or row["tier"] != "B":
                continue
            fn = row["function"]
            if fn in primary_fns:
                primary.append(row)
            elif fn in aspirational_fns:
                aspirational.append(row)

        for row in primary[:cap - len(rows)]:
            rows.append(row)
            chosen.add(int(row["id"]))
            plan["fallback_primary"] += 1

        aspirational_cap = min(
            int(criteria.delivery.get("digest_fallback_aspirational_max", 5)),
            cap - len(rows),
        )
        for row in aspirational[:max(0, aspirational_cap)]:
            rows.append(row)
            chosen.add(int(row["id"]))
            plan["fallback_aspirational"] += 1

        plan["fallback"] = plan["fallback_primary"] + plan["fallback_aspirational"]
        if plan["fallback"]:
            plan["reason"] = f"thin Tier A ({plan['tier_a']}) + {plan['fallback']} Tier B"

    plan["count"] = len(rows)
    return rows, plan


def scan(criteria, storage, *, only=None, limit=None, dry_run=False,
         check_live=False, force_send=False) -> dict:
    taxonomy = load_taxonomy()
    taxonomy.apply_overrides(criteria.document.get("taxonomy_overrides"))
    run_id = storage.start_run(criteria.version)

    counters: dict[str, dict[str, int]] = {}
    all_errors: list[dict] = []
    accepted_scores: list[float] = []
    cap_a = int(criteria.delivery.get("tier_a_cap", 20))
    cap_b = int(criteria.delivery.get("tier_b_batch", 80))
    sources = build_sources(criteria, only=only)

    for src in sources:
        row = {k: 0 for k in report.STAGES}
        counters[src.name] = row
        started = time.time()
        try:
            jobs = src.fetch(criteria, budget=limit)
        except Exception as e:  # noqa: BLE001
            all_errors.append({"source": src.name, "error": str(e)[:300]})
            storage.update_source_health(src.name, ok=False, error=str(e)[:300])
            storage.event("source_error", source=src.name, detail=str(e)[:300])
            continue

        row["fetched"] = len(jobs)
        new_count = 0
        for job in jobs:
            if not job.title or not job.company or not job.url:
                continue
            _salary_for(job)
            outcome_kind, existing_id = find_duplicate(job, storage)
            if outcome_kind in ("duplicate", "upgraded"):
                row["duplicate"] += 1
                continue

            outcome = evaluate(job, criteria, taxonomy, now=now_utc(),
                               check_liveness=check_live)
            if not outcome.accepted:
                row[_stage_bucket(outcome)] += 1
                if not dry_run:
                    jid = storage.insert_job(job)
                    storage.set_job_taxonomy(jid, job.seniority, job.function,
                                             job.domain, job.job_quality,
                                             outcome.geo.scope if outcome.geo else None)
                    storage.add_user_job(
                        jid, state="REJECTED", pay_verdict=outcome.pay.verdict if outcome.pay else "unknown",
                        reason=outcome.reason, variant=_variant(criteria, job),
                    )
                    storage.conn.execute(
                        "UPDATE user_jobs SET reject_stage=?, reject_reason=? "
                        "WHERE job_id=? AND user_id=1",
                        (outcome.stage, outcome.reason, jid))
                    storage.conn.commit()
                continue

            row["new"] += 1
            row["queued"] += 1
            new_count += 1
            accepted_scores.append(outcome.score)
            if dry_run:
                continue
            jid = storage.insert_job(job)
            storage.set_job_taxonomy(jid, job.seniority, job.function, job.domain,
                                     job.job_quality,
                                     outcome.geo.scope if outcome.geo else None)
            breakdown = outcome.breakdown or {}
            reason = _why(outcome, job, criteria)
            storage.add_user_job(
                jid, score=outcome.score, tier=outcome.tier, state="QUEUED",
                pay_verdict=outcome.pay.verdict if outcome.pay else "unknown",
                reason=reason,
                matched=", ".join(breakdown.get("matched_skills", [])[:8]),
                missing=", ".join(breakdown.get("missing_skills", [])[:8]),
                variant=_variant(criteria, job),
            )

        storage.update_source_health(src.name, ok=True, fetched=len(jobs))
        if src.errors:
            all_errors.extend({"source": src.name, "error": e} for e in src.errors[:5])
        storage.event("source_run", source=src.name,
                      detail={"fetched": len(jobs), "new": new_count,
                              "seconds": round(time.time() - started, 1)})

    # ----------------------------------------------------------- tiers + output
    if dry_run:
        tiers: dict[str, int] = {}
        for label in _rank_tiers(accepted_scores, cap_a, cap_b,
                                 float(criteria.delivery.get("tier_a_min_score", 30)),
                                 float(criteria.delivery.get("tier_b_min_score", 18))):
            tiers[label] = tiers.get(label, 0) + 1
    else:
        _retier(storage, criteria)
        tier_rows = storage.conn.execute(
            "SELECT tier, COUNT(*) c FROM user_jobs WHERE user_id=1 AND state='QUEUED' "
            "GROUP BY tier"
        ).fetchall()
        tiers = {r["tier"] or "?": r["c"] for r in tier_rows}

    queued = storage.queued(tier=None, limit=5000)
    ab_rows = [r for r in queued if r["tier"] in ("A", "B")]

    csv_path = ""
    if ab_rows:
        path = csvout.run_path(suffix="dryrun" if dry_run else "jobs")
        csvout.write_rows(path, csvout.rows_from_queued(ab_rows))
        csv_path = str(path)

    if dry_run:
        # No rows are written in dry-run mode, so estimate from the tier tally.
        cap = int(criteria.delivery.get("tier_a_cap", 20))
        digest_rows = []
        digest_plan = {
            "cap": cap,
            "tier_a": tiers.get("A", 0),
            "fallback": 0,
            "fallback_primary": 0,
            "fallback_aspirational": 0,
            "count": min(cap, tiers.get("A", 0) + tiers.get("B", 0)),
            "reason": "dry run estimate",
        }
        send, gate_reason = True, "dry run (delivery simulated)"
        delivered = 0
    else:
        digest_rows, digest_plan = _digest_plan(criteria, queued)
        send, gate_reason = _send_gate(criteria, storage, force=force_send)
        delivered = 0
        if send and digest_rows:
            delivered = deliver.deliver(digest_rows, total_matches=len(queued),
                                        csv_path=csv_path or None)
            if delivered:
                storage.mark_delivered([int(r["id"]) for r in digest_rows])

    queue_total = sum(tiers.values()) if dry_run else len(queued)
    digest_line = (
        f"DIGEST: send={'yes' if send else 'no'} ({gate_reason}) · "
        f"queue={queue_total} A={digest_plan['tier_a']} B={tiers.get('B', 0)} · "
        f"selected={digest_plan['count']}/{digest_plan['cap']} · "
        f"reason={digest_plan['reason']}"
    )
    print(digest_line)
    if send and not dry_run and not digest_rows:
        print("DIGEST: nothing selected — check tier floors and the primary function gate")

    result_digest = {**digest_plan, "send": send, "gate": gate_reason,
                     "delivered": delivered, "line": digest_line}

    text = report.print_report(counters, tiers, delivered=delivered, csv_path=csv_path)
    if all_errors:
        print("ERRORS:")
        for e in all_errors[:10]:
            print(f"  {e['source']}: {e['error']}")

    if not dry_run:
        storage.finish_run(
            run_id, fetched=sum(c["fetched"] for c in counters.values()),
            new_jobs=sum(c["new"] for c in counters.values()),
            queued=sum(c["queued"] for c in counters.values()),
            tier_a=tiers.get("A", 0), tier_b=tiers.get("B", 0), tier_c=tiers.get("C", 0),
            delivered=delivered, counters_json=counters,
            errors_json=all_errors,
        )
    return {"counters": counters, "tiers": tiers, "delivered": delivered,
            "csv": csv_path, "report": text, "errors": all_errors,
            "digest": result_digest, "run_id": run_id}


def _why(outcome, job, criteria) -> str:
    bits = []
    if outcome.parsed and outcome.parsed.function:
        bits.append(f"function: {outcome.parsed.function.replace('_', ' ')}")
    if outcome.parsed and outcome.parsed.domain:
        bits.append(f"domain: {outcome.parsed.domain.replace('_', ' ')}")
    if outcome.lane:
        bits.append(outcome.lane.replace("_", " "))
    if outcome.pay and outcome.pay.verdict == "pass":
        bits.append("pay passes")
    return " · ".join(bits)


# ------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="jobpipeline.run")
    ap.add_argument("--once", action="store_true", help="run a single scan and exit")
    ap.add_argument("--dry-run", action="store_true", help="no DB writes, no send")
    ap.add_argument("--send-digest", action="store_true", help="force a digest now")
    ap.add_argument("--sources", default="", help="comma-separated source names")
    ap.add_argument("--limit", type=int, default=0, help="per-source budget for this run")
    ap.add_argument("--db", default=os.environ.get("JSP_DB", "data/jobs.db"))
    ap.add_argument("--criteria", default=os.environ.get("JSP_CRITERIA", ""))
    ap.add_argument("--check-live", action="store_true", help="HEAD-check apply URLs")
    ap.add_argument("--seed-criteria", action="store_true", help="write criteria YAML into the DB")
    ap.add_argument("--force-criteria-from-file", action="store_true",
                    help="ignore Turso criteria, use file criteria and push to Turso")
    args = ap.parse_args(argv)

    criteria = criteria_mod.load(args.criteria or None)
    only = [s for s in args.sources.split(",") if s.strip()] or None
    limit = args.limit or None

    if args.dry_run:
        storage = Storage(":memory:")
    else:
        storage = Storage(args.db)
        if args.seed_criteria:
            storage.set_criteria(criteria.document, version=criteria.version)
        elif args.force_criteria_from_file:
            # Overwrite Turso with file criteria, but still mirror remote jobs
            # and user_jobs first: a fresh CI DB must reuse Turso ids or the
            # push collides on jobs.dedup_key / user_jobs(user_id, job_id).
            try:
                pulled = sync.pull_from_env(storage)
                if pulled:
                    print(f"turso pull: criteria={pulled['criteria']} "
                          f"jobs={pulled['jobs']} user_jobs={pulled['user_jobs']}")
            except Exception as e:  # noqa: BLE001
                print(f"turso pull skipped: {str(e)[:300]}")
            # Forced criteria win over whatever the pull just restored.
            storage.set_criteria(criteria.document, version=criteria.version)
            print("forced criteria from file (will push to Turso)")
        else:
            try:
                pulled = sync.pull_from_env(storage)
                if pulled:
                    print(f"turso pull: criteria={pulled['criteria']} "
                          f"jobs={pulled['jobs']} user_jobs={pulled['user_jobs']}")
            except Exception as e:  # noqa: BLE001
                print(f"turso pull skipped: {str(e)[:300]}")

            stored = storage.get_criteria()
            if stored and stored.get("document"):
                # Dashboard edits win over the file once the DB has a document.
                criteria = criteria_mod.load_document(
                    stored["document"], int(stored.get("version") or 1))
            elif stored is None:
                storage.set_criteria(criteria.document, version=criteria.version)

    started = time.time()
    result = scan(criteria, storage, only=only, limit=limit,
                  dry_run=args.dry_run, check_live=args.check_live,
                  force_send=args.send_digest)

    if not args.dry_run:
        try:
            pushed = sync.push_to_env(storage)
            if pushed:
                print(f"turso push: jobs={pushed['jobs']} user_jobs={pushed['user_jobs']} "
                      f"runs={pushed['runs']} sources={pushed['sources']}")
        except Exception as e:  # noqa: BLE001
            print(f"turso push skipped: {str(e)[:300]}")

    print(f"done in {time.time() - started:.1f}s · db={storage.path}")
    storage.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
