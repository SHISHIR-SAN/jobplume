# JobPlume

A single-user, criteria-driven job-search engine. It discovers jobs from company
ATS boards and job APIs, filters them through a taxonomy-driven gate stack, ranks
them, and pushes a small apply-ready digest — while keeping everything else
browsable in a private dashboard.

It is intentionally **not** a SaaS: no billing, no multi-tenant auth, no
auto-apply.

```
SOURCES ─► NORMALIZE ─► DEDUPE ─► GATES ─► SCORE ─► TIER ─► Telegram / CSV / Dashboard
```

- **Sources** — Greenhouse, Lever, Ashby, Workday, Remotive, Himalayas, Jobicy,
  RemoteOK, Arbeitnow, Jooble, JobSpy.
- **Gates** — freshness → quality → function → domain → seniority → geo → pay →
  negative/scam → score. Two lanes: remote-worldwide (primary) and India
  onsite/hybrid with a strong work-from-home signal.
- **Output** — Tier A/B digest to Telegram, full CSV, and a hosted dashboard.
  The dashboard's **Explore** tab searches all discovered jobs (including
  rejected ones) and runs on-demand searches on keyless public boards; saving a
  result never queues it for Telegram. See
  [`docs/03-design/explore.md`](docs/03-design/explore.md).
- **Runtime** — GitHub Actions (cron + manual dispatch) → Turso (libSQL) →
  Cloudflare Pages + Access. No VM.

## Layout

| Path | What |
|---|---|
| `jobpipeline/` | The active pipeline: taxonomy, pay, gates, sources, storage, sync, CLI |
| `site/` | Astro marketing site + `/app` dashboard and Pages Functions |
| `config/` | Example criteria and keyword config |
| `tests/` | Test suite (see `pytest.ini`; legacy tests are excluded) |
| `docs/` | Product, architecture, design, implementation, and operations docs |

Start with [`docs/README.md`](docs/README.md), then
[`docs/DECISIONS.md`](docs/DECISIONS.md).

## Quick start (local)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-core.txt

# edit config/criteria.example.yaml, then:
python -m jobpipeline.run --config config/criteria.example.yaml --dry-run
```

Tests:

```bash
python -m pytest -q tests/test_geo_lanes.py tests/test_taxonomy.py tests/test_pay.py \
  tests/test_gates.py tests/test_dedupe.py tests/test_pipeline_smoke.py \
  tests/test_sources.py tests/test_deliver_local.py tests/test_dashboard.py \
  tests/test_turso_sync.py

cd site && node --test test/*.test.mjs && npm run build
```

## Privacy

The code is public; the **data and credentials are not**. Criteria, job rows,
applications, resume versions, and API tokens live in Turso/Cloudflare
environment variables and local untracked files — never in this repository.
The hosted dashboard is gated by Cloudflare Access and restricted to a single
operator email.

## License

No license has been chosen yet. Treat the code as source-available until one is
added.
