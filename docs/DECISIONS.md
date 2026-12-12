# Architecture Decision Record

Numbered decisions, newest last. Format: **Decision → Context → Consequence.**
Do not silently reverse one of these; supersede it with a new ADR that says so.

---

## ADR-001 — Reuse this repository; do not rewrite from scratch
**Context:** The repo already contains the two hardest assets: a validated
truth-locked resume tailoring pipeline and a ~100k-company ATS slug pool with
harvesting. A rewrite would re-earn every past bug (geo leak, digest count
mismatch, SQLite corruption, source rot).
**Consequence:** Scope is reduced, not the stack replaced. Python + SQLAlchemy stay.

## ADR-002 — Single-user product; multi-tenant surfaces removed
**Context:** One operator, one criteria set, one dashboard. Multi-user added auth
and routing complexity with zero value.
**Consequence:** No user onboarding flow, no `/user/{id}` pages, no per-user
settings JSON. Criteria live in one row + one config document.

## ADR-003 — Push-only Telegram; no interactive bot daemon
**Context:** `bot_daemon.py` (56 KB of conversation handlers) was the main source
of crash loops, stale webhooks, and deploy failures.
**Consequence:** `bot_daemon.py` is archived. Delivery uses the raw Bot API send
calls in `delivery.py`. All interaction moves to the dashboard.

## ADR-004 — Hosting: GitHub Actions + Turso + Cloudflare Pages. No VM.
**Context:** GCP free tier expired and charged; Oracle rejected the account.
Every past outage came from *server state* (corrupt SQLite, systemd, readonly DB).
A batch runner has no state to corrupt.
**Consequence:** Scans run on cron (10–12×/day). No long-running process. No
instant `/scan` command; a dashboard button dispatches the workflow instead.

## ADR-005 — Public repo is acceptable
**Context:** Public repos get unlimited Actions minutes; private repos cap at
2,000/month, which limits scans to ~6/day.
**Consequence:** Code is public. **Data, resumes, tokens and DB never enter the
repo.** State lives in Turso; PDFs go straight to Telegram.

## ADR-006 — ATS-first source strategy
**Context:** Aggregator APIs are downstream of ATS, cost money or quota, and are
staler. ATS boards are free, unlimited, employer-direct and include salary data
more often.
**Consequence:** ~80% of job volume must come from ATS. Aggregators are for
India volume and *discovery*, not the core feed.

## ADR-007 — Rejected sources
| Source | Reason |
|---|---|
| Adzuna | No longer free (25 test calls, then €8/mo + card) |
| JSearch (RapidAPI) | 200 req/month — one day of ATS volume |
| Fantastic.jobs | 14-day trial, then $45+/mo |
| USAJobs | Most roles require US work authorization |
| Reddit / PullPush / Arctic Shift | No employer identity, karma-farmed fakes, low precision |

## ADR-008 — Tavily is a batched discovery job, never on the scan path
**Context:** Tavily is shared with another app (1,000 searches/month total).
**Consequence:** 250/month cap, 90-day query cache, ~2 runs/week, hard stop when
exhausted. Used only for residual company/ATS discovery after free slug-probing.

## ADR-009 — Slug probing is the primary discovery mechanism
**Context:** 74k company names already exist in `seeds/` with no connectors.
**Consequence:** Guess-and-probe ATS endpoints (Greenhouse/Lever/Ashby/Workable)
before spending any Tavily quota.

## ADR-010 — Two-axis taxonomy: function × domain
**Context:** A flat "data annotation" keyword search misses "Customer Success
Manager at an AI annotation company" — same domain, different function.
**Consequence:** Titles are **parsed** into `seniority × function head × domain
qualifier`, never enumerated. Function is a hard gate; domain is a score boost
(hard only if the domain is marked strict).

## ADR-011 — Tiers A/B/C; no hard digest cap
**Context:** A cap of 8/day is arbitrary; 200 raw notifications are unusable.
**Consequence:** Store everything, push only Tier A (≤20), expose A+B via CSV and
all tiers in the dashboard. See `03-design/delivery-and-tiers.md`.

## ADR-012 — Dual pay model with min *and* max, basis correction
**Context:** India and global roles need different floors; posted CTC is not
take-home; a max cap filters out over-band roles.
**Consequence:** Per-lane min/max/currency/period/basis. `min` is a hard gate,
`max` soft by default. Interval-overlap comparison. `ctc_factor` 0.75.

## ADR-013 — Seniority bands
**Context:** ~10 years total, 6+ excluding Google/Accenture. Entry-level roles are
unacceptable; the target is senior/lead/manager.
**Consequence:** Primary = senior, lead, team_lead, manager, asst/deputy manager,
SME. Allowed but deprioritized = mid. Rejected = junior/associate/entry/fresher/
intern/trainee. Required-years in the JD is the primary signal (4–12 strong).

## ADR-014 — Aggregators are pointers, not sources
**Context:** LinkedIn/Indeed URLs are stale, login-walled, and duplicate the
employer's real posting.
**Consequence:** When an aggregator job matches a company, resolve to that
company's ATS posting and deliver that URL. Aggregator URL is a fallback only.

## ADR-015 — Layered scraper engine with YAML site definitions
**Context:** Many portals (India boards, annotation platforms) have no API.
**Consequence:** Extraction order = JSON-LD → RSS → sitemap → YAML selectors →
Playwright. Adding a portal must be a YAML file, not Python. Public pages only;
no login walls, no CAPTCHA bypass.

## ADR-016 — Platform registry for AI-annotation work
**Context:** Annotation work is onboarding-gated, not a daily job feed.
**Consequence:** A YAML registry of ~60–80 platforms with onboarding status,
polled for new roles, surfaced as a checklist. See `03-design/platform-registry.md`.

## ADR-017 — Dashboard on Cloudflare Pages behind Cloudflare Access
**Context:** The user owns `jobplume.com` and a Cloudflare account. Auth must not
be hand-written.
**Consequence:** `app.jobplume.com` (Pages + Workers) reading Turso, protected by
Cloudflare Access (email OTP). `site/` is repurposed as the dashboard shell.

## ADR-018 — CSV is a first-class output
**Context:** It is the fastest path to usable results and the fallback if hosting
is unavailable.
**Consequence:** Every run writes a tiered CSV artifact. Schema is contractual
(see `03-design/delivery-and-tiers.md`).

## ADR-019 — Archive before delete
**Context:** Cleanup must be reversible.
**Consequence:** Removals go through `git mv` into `docs/archive/` first; real
deletion happens only after the rewritten pipeline is green.

## ADR-020 — Dry-run report is mandatory
**Context:** "No notifications" was historically indistinguishable from "no
matches" because gates were silent.
**Consequence:** Every run emits per-source counters (fetched → new → each gate
rejection → queued). See `05-operations/troubleshooting.md`.
