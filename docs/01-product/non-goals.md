# Non-goals

These are **out of scope by decision** (see `../DECISIONS.md`). Do not implement
them without superseding the relevant ADR.

## Product non-goals

| Not building | Why |
|---|---|
| **Auto-apply / bot applications** | Violates ATS ToS, produces garbage applications, burns the operator's name |
| **Automated LinkedIn DMs / connection requests** | Account ban within days; requires browser-automation farms |
| **Telegram Mini App** | Replaced by the hosted dashboard; it was an unauthenticated duplicate surface |
| **Multi-user / tenancy** | One operator; adds auth and routing with no value |
| **Billing / subscriptions / plans** | Not a business |
| **Affiliate / CPC monetization** | No revenue, adds a redirect failure mode |
| **Cover letters for every job** | LLM cost with weak conversion; on-demand only, later |
| **Interview coaching / mock interviews** | Out of scope |
| **Job-board crawler for competitors' data** | Out of scope |
| **Mobile app** | Dashboard is responsive; that is enough |

## Source non-goals

| Not using | Why |
|---|---|
| Adzuna | Paid (€8/mo + card) |
| JSearch / RapidAPI | 200 req/month quota |
| Fantastic.jobs | Paid after 14 days |
| USAJobs | US work authorization required |
| Reddit / PullPush / Arctic Shift | No employer identity; karma-farmed fakes |
| Login-walled or CAPTCHA-protected portals | Unethical, fragile, gets IPs burned |

## Engineering non-goals

| Not doing | Why |
|---|---|
| Kubernetes / containers in production | A cron job does not need orchestration |
| Message queues, Redis, Celery | One process, one batch |
| Microservices split | Monolith-with-modules is correct at this scale |
| Postgres | Turso/libSQL is SQLite-compatible; zero migration cost |
| Custom web auth | Cloudflare Access |
| Real-time streaming delivery | Daily batches are better for the operator anyway |

## The test for a new feature

> Does it increase **applications per day** or **response rate**?
> If not, it belongs in the backlog, not the build.
