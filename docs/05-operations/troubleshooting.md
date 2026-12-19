# Troubleshooting: "I got no jobs"

This was historically the single biggest source of confusion. Work top-down; each
step tells you where the break is.

## Step 0 — Did a run happen?

| Observation | Meaning | Fix |
|---|---|---|
| No new row in `Runs` | Cron never fired | Repo inactive 60 days → heartbeat missing; or the workflow file is broken; or Actions disabled |
| Run row exists but `finished_at` is null | Run crashed | Open the Actions log; check `errors_json` |
| Run exists, `delivered = 0` | Pipeline ran, delivery skipped | Go to Step 3 |

## Step 0.5 — The run is slow or seems stuck

JobSpy scrapers retry with backoff. LinkedIn answers datacenter IPs with `429`
and each query burns ~90 s, so an unbounded query budget can turn a 10-minute
run into 30+. CI therefore restricts JobSpy to Indeed + Google and caps it at
six queries (`JSP_JOPSPY_SITES`, `JSP_JOPSPY_MAX_QUERIES`).

| Cause | Fix |
|---|---|
| LinkedIn is in `JSP_JOPSPY_SITES` | drop it in CI; enable it only for local runs |
| stored criteria still say `jobspy_per_run: 20` | code caps at 6; also lower the criteria value |
| one lane hangs and you need the run to finish | re-dispatch with `JSP_DISABLE_SOURCES=jobspy` |

A scan is expected to take **8–12 minutes** end to end; the job timeout is 45.

## Step 0.6 — `turso push skipped`

The scan can finish green while the database is empty. The tell is:

```
turso pull: criteria=0 jobs=0 user_jobs=0
turso push skipped: turso HTTP 400: ... invalid type: string "20.0", expected f64
```

That exact error is a **protocol encoding bug**, not a bad token. libSQL's v2
HTTP API wants `float` values as JSON numbers; sending `"20.0"` as a string
rejects the whole batch. Fixed in `jobpipeline/turso.py` (`encode`). After the
fix, a successful run prints:

```
turso pull: criteria=1 jobs=43 user_jobs=43
turso push: jobs=43 user_jobs=43 runs=1 sources=12
```

Verify from the dashboard host or locally:

```bash
turso db shell jobplume \
  "select (select count(*) from jobs) jobs,
          (select count(*) from user_jobs) user_jobs,
          (select count(*) from criteria) criteria;"
```

`criteria=0` after a "successful" push means the push never landed. Fix the
error, then **re-run the scan**; the local DB cache is restored, so the existing
jobs are pushed without re-scraping everything.

## Step 0.7 — The digest has far-away jobs

`geo` is the second-biggest reject bucket after freshness, and it is intentionally
conservative (see `docs/03-design/gates-and-scoring.md`):

- `country_pinned` — the posting names a country other than India (US, Canada,
  Colombia…). Rejected.
- `unverifiable_remote` — location is just "Remote" and nothing proves worldwide
  eligibility. Rejected by default.
- `region_pinned` — "Remote, EMEA" etc. Only APAC is allowed by default.

A role that says "fully remote" is **not** worldwide; most US companies use
that phrase for a US-only role. To audit the rejects, read the `geo` column in
the run report or the CSV `reject_stage`/`reject_reason` columns.

## Step 1 — Read the counters table

Every run stores, per source:

```
fetched  new  resolved  dup  stale  dead  quality  function  seniority  pay  geo  queued
```

Find the column where the numbers collapse.

| Collapse point | Diagnosis | Fix |
|---|---|---|
| `fetched = 0` everywhere | Network/secrets | Check `TURSO_*`, run locally with `--dry-run` |
| `fetched > 0`, `new = 0` | Dedupe too aggressive, or re-running the same data | Check `dedup_key` and the fuzzy window; verify sources are rotating |
| `stale` dominates | Freshness gate too tight or sources are old | Raise `max_age_days`; drop the stale source's priority |
| `dead` dominates | Liveness check false-positiving | Check HEAD handling (403/405 fallbacks) |
| `quality` dominates | Scam heuristic too harsh | Review `quality.min_score` and the signals table |
| `function` dominates (>70%) | Taxonomy too narrow | Open the review queue; add stems/titles |
| `seniority` dominates | Year parser wrong | Check `min_years`/`max_years` and the JD year regex |
| `pay` dominates | Floor too high or CTC correction inverted | Verify `ctc_factor` direction and lane basis |
| `geo` dominates | Lane config too strict | Check `require_worldwide`; most remote jobs are country-pinned |
| `queued > 0` but `tier_a = 0` | Tier rule too strict | Check domain strictness and the threshold |

## Step 2 — Is it a digest-hour problem?

Historically the most common false alarm.

- Only the run nearest `digest_time` sends. Every other run **queues silently**.
- A manual test at 14:00 will queue jobs and send **nothing**. That is correct.
- Verify: `Runs` → `queued > 0`, `delivered = 0`, and the run was not the digest
  run.
- Force: dashboard → **Send digest now**, or
  `python -m jobpipeline.run --once --send-digest`.

## Step 2.5 — Read the `DIGEST:` line in the run log

Every run now prints a single decision line before the counters table:

```
DIGEST: send=yes (digest_time) · queue=43 A=5 B=31 · selected=20/20 · reason=thin Tier A (5) + 15 Tier B
```

It tells you four things at once:

- `send=` and the gate reason (`digest_time`, `forced`, `throttled (Xh since last
  delivery)`, `first delivery`, `stale backlog`).
- How many queued matches exist and their tier split.
- How many cards were selected versus the `tier_a_cap`.
- Why the selection looked the way it did. `thin Tier A` means the fallback
  promoted Tier B rows into the digest. Primary-function B rows fill first;
  aspirational rows are capped by `digest_fallback_aspirational_max`.

If `send=no`, this is a scheduling/throttle issue, not a discovery problem. If
`send=yes` but `selected=0`, inspect the function gate and tier floors.

## Step 3 — Tier A exists but no Telegram message

| Check | Expected |
|---|---|
| `delivered` column | > 0 |
| Bot token valid | `getMe` returns ok |
| Chat id correct | send a test message |
| Chat not muted / correct chat | open Telegram |
| Message too long | splitting logic triggered? |
| Markdown parse error | 3-tier fallback should catch it; check the log for all three attempts |

## Step 4 — Jobs are wrong (not missing)

| Symptom | Likely cause | Fix |
|---|---|---|
| Right function, wrong seniority | Year parser reading "3-5 years" as senior | Inspect `years_required` on 20 samples |
| "Data Engineer" matched as annotation | Stem `data quality` too broad | Use strong titles; check stem precedence |
| Lots of sales/commission jobs | Negative list not loaded | Verify `negative_keywords` is applied before scoring |
| Staffing agencies everywhere | `block_agencies` off | Enable and add domains |
| Same job 3 times | Fuzzy window broken | Check the time window, not `LIMIT 600` |
| LinkedIn links instead of ATS | Resolution failing | Check `resolve_rate`; add the company slug |
| Old jobs dominating | `posted_at` missing → treated as fresh | Set `on_missing_posted_at: deprioritize` |
| Pay shows ₹1L but take-home is ₹75k | Comparing CTC to take-home | Verify `salary_basis` tagging and `ctc_factor` |

## Step 5 — One source is silent

```
Runs → source row → last_error
```

| Error | Meaning |
|---|---|
| `403` / `429` | blocked or rate-limited → back off, park for the day |
| `robots_disallowed` | respect it; disable the source |
| `parse_error` | selector drift → alert fires after 3 runs |
| `0 parsed out of N fetched` | HTML changed → update the YAML selectors |
| `timeout` | slow host → raise timeout or drop the source |

## Step 6 — Everything looks fine but precision is bad

This is a **tuning** problem, not a bug. Use the review loop:

1. `All jobs` → filter `state = BAD` → read the titles.
2. Add the clear misses to `blocked_titles`.
3. Add missing synonyms to `taxonomy_overrides.extra_function_stems`.
4. Raise `scoring.threshold` by 5 and re-measure for a week.
5. Re-check `precision_tier_a` — target ≥ 70%.

## The dry-run snapshot

Before changing any gate, run against a stored snapshot:

```bash
python -m jobpipeline.run --snapshot tests/fixtures/jobs_1000.json --dry-run
```

Diff the counters before/after. If `matched` drops more than 30%, the change is too
aggressive. This is how gate tuning stays honest.

## Known past failures (context, already fixed)

| Failure | Root cause | Prevention now |
|---|---|---|
| Deploy green, bot stale | tar/deploy path mismatch | No deploy step: `git push` is deploy |
| SQLite corrupt on boot | unclean shutdown on 1 GB VM | No server; Turso |
| Readonly DB after deploy | ownership on the VM | No filesystem state |
| Digest says 12, sends 8 | header computed before sends | Header count computed from actual sends |
| Apply buttons 1016 | `PUBLIC_BASE_URL` pointed at :8000 | Direct `apply_url`, no gateway |
| Spain job to India user | geo gate missing remote-with-no-country case | Lane A/B gates + tests |
| No notifications in a test | digest-hour gating | Explicit dry-run report + "Send digest now" |
