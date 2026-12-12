# Goals and metrics

## The only metric that matters

**Interviews per month.** Everything else is a leading indicator.

## Leading indicators (instrument these)

| Metric | Definition | Target |
|---|---|---|
| `discovered_total` | Unique postings ingested per day | ≥ 2,000 |
| `matched_total` | Passing all hard gates per day | 100–400 |
| `tier_a_total` | Pushed to Telegram per day | ≤ 20 (quality ceiling) |
| `applied_total` | Marked applied per day | ≥ 10 |
| `apply_rate` | applied / tier_a | ≥ 50% |
| `response_rate` | responses / applied | track, improve over time |
| `interview_rate` | interviews / applied | ≥ 3% |
| `median_time_to_apply` | posted_at → applied_at | < 48h |
| `precision_tier_a` | "would apply" / tier_a | ≥ 70% |

## Instrumentation rules

- Every metric is derivable from stored rows — no separate analytics service.
- `events` table records: `scan_run`, `source_error`, `delivered`, `applied`,
  `saved`, `skipped`, `follow_up_sent`, `resume_variant`.
- The dry-run report (per-source funnel counters) is emitted on **every** run and
  persisted, so regressions are visible the day they happen.

## Anti-metrics (explicitly not goals)

- Number of sources. (Breadth is a means, not a result.)
- Number of notifications.
- Number of features.
- Users, revenue, MRR. (Not a business.)

## Definition of done for the first release

1. A cron run produces a CSV + a Telegram digest without human intervention.
2. Re-running the same day produces **zero duplicate** notifications.
3. The dry-run report explains every dropped job.
4. The dashboard shows all tiers, lets the operator edit criteria, and marks applied.
5. The operator can go from "new job appears" to "application submitted" in under
   three minutes per job.
