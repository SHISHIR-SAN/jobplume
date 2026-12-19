# Credentials, API keys, and LLM integration

The repository is **public**. That is safe *because* no credential ever enters
the repository: keys are injected at runtime from encrypted stores. This page is
the rulebook for adding a new API, token, or model.

## The one rule

> Code is public. Data and keys are private. Anything served from
> `site/public/` is public — never put a secret there.

Two runtimes consume secrets:

| Runtime | Where the secret lives | How code reads it |
|---|---|---|
| **Scan** (GitHub Actions) | Repo → Settings → Secrets and variables → **Actions** | `${{ secrets.NAME }}` → `os.environ["NAME"]` |
| **Dashboard** (`/api/*`) | Cloudflare Pages → Settings → **Environment variables** (encrypted) | `context.env.NAME` in `site/functions/api/` |
| Local development | `.env` (gitignored) or `export` | same process env |

Never use a `PUBLIC_` / `VITE_` prefix for a secret. Astro/Vite inlines those
into the JavaScript shipped to the browser. The dashboard UI gets **no** keys;
it only calls same-origin `/api/*`, and the Pages Functions hold the keys.

## Current variables

| Name | Runtime | Required | Purpose |
|---|---|---|---|
| `TURSO_URL` | Actions + Pages | yes | libSQL database URL |
| `TURSO_TOKEN` | Actions + Pages | yes | database token (read/write) |
| `CRITERIA_YAML_B64` | Actions | one-time | base64 of your private criteria YAML; used by `seed_private_criteria` dispatch only |
| `TELEGRAM_BOT_TOKEN` | Actions | for digest | push-only digest |
| `TELEGRAM_CHAT_ID` | Actions | for digest | destination chat |
| `JOOBLE_API_KEY` | Actions | no | Jooble; source self-disables without it |
| `FINDWORK_API_KEY` | Actions | no | Findwork (`FINDWORK_API` alias accepted) |
| `GITHUB_REPO` | Pages | for Scan now | `<owner>/<repo>` |
| `GITHUB_DISPATCH_TOKEN` | Pages | for Scan now | fine-grained PAT, **Actions: write**, this repo only |
| `ACCESS_TEAM_DOMAIN` | Pages | yes | `<team>.cloudflareaccess.com` |
| `ACCESS_AUD` | Pages | yes | Access application AUD tag |
| `OPERATOR_EMAIL` | Pages | yes | the only email allowed to dispatch |
| `DEV_BYPASS` | local only | never prod | skip Access locally (`1`) |

Never set `DEV_BYPASS` in Pages. `TURSO_TOKEN` must be a **database** token
(`turso db tokens create`), not a Platform API token.

## Restoring private criteria after `force_criteria`

The one-time `force_criteria` dispatch replaced the stored Turso criteria with
`config/criteria.example.yaml`. To restore your real profile without ever
committing it:

1. Keep the private YAML **outside** the repo (for example
   `~/private/jobplume-criteria.yaml`). It must use the same schema as
   `config/criteria.example.yaml`.
2. Base64-encode it into a single line:
   ```bash
   base64 -w0 ~/private/jobplume-criteria.yaml   # Linux
   # macOS: base64 -i ~/private/jobplume-criteria.yaml | tr -d '\n'
   ```
3. Store that line as the Actions secret `CRITERIA_YAML_B64`.
4. Dispatch `scan.yml` with **only** `seed_private_criteria` checked. The runner
   decodes it to `$RUNNER_TEMP` (never into the repo), pulls the existing Turso
   jobs so IDs stay stable, overwrites the criteria document, and pushes it
   back. Later scheduled runs read Turso normally; no flag is needed.
5. Delete the secret after the seed if you do not want it stored in Actions.

Dispatching both `seed_private_criteria` and `force_criteria` is invalid — the
private secret takes precedence and the example is ignored.

## Adding a job-board / aggregator API

1. **Prefer keyless.** A connector that needs no key is one less secret to
   rotate. Several existing sources (Remotive, Himalayas, Jobicy, RemoteOK,
   Arbeitnow) are keyless.
2. **Keyed source checklist:**
   - read it once at module import: `KEY = (os.environ.get("VENDOR_API_KEY") or "").strip()`;
   - `enabled()` returns `False` when the key is missing, and `fetch()` returns
     `[]` — the run must never crash because a key is absent;
   - declare a request budget in `docs/02-architecture/cost-and-quotas.md` and
     enforce it in the connector (daily counter, not "call until 429");
   - add a test that exercises the **no-key** path;
   - add the secret name to the table above and to `.env.example`.
3. Keys are read **only** in `jobpipeline/` (Actions) or `site/functions/api/`
   (Pages). A browser never sees them.

## Adding an LLM

The gate stack is deterministic on purpose: an LLM must never decide whether a
job passes. Use a model only for *presentation* work — blurbs, cover letters,
tailoring, optional re-rank explanations.

Recommended shape:

```
jobpipeline/llm.py          # provider client, retries, budget, cache
jobpipeline/run.py          # calls it for Tier A jobs only
```

- **Where it runs:** inside the scan workflow (server-side). The key is an
  Actions secret (`LLM_API_KEY`), the provider/model are repo *variables*
  (non-secret) or criteria fields.
- **Budget:** cap calls per run (`LLM_MAX_CALLS`), use the cheapest adequate
  model, and stop on the first provider error. A digest must still ship without
  the LLM.
- **Cache:** key on `(job_id, prompt_hash, model)` in sqlite/Turso so a re-run
  costs nothing.
- **Privacy:** resumes are personal data. Do not send a full resume to an LLM
  unless the provider's retention terms are acceptable; prefer a redacted
  profile + job description.
- **On-demand dashboard use:** if you ever add an "improve this blurb" button,
  call a Pages Function that holds the key in Pages env — never call the
  provider from `app.js`.
- **No-key option:** Cloudflare Workers AI can be bound to a Pages Function
  without an API key at all.

Providers used by the legacy tailor (for reference): Groq, OpenRouter, Google
Gemini, via an OpenAI-compatible client. They are not wired into `jobpipeline/`
today.

## Rotation

Rotate immediately if a value is ever pasted into a chat, a commit, a log, or an
issue. Then:

| Secret | Rotate |
|---|---|
| Turso token | create a new DB token → update Actions **and** Pages → redeploy → revoke old |
| Telegram | BotFather → `/mybots` → API Token → Revoke → update Actions |
| GitHub PAT | Settings → Developer settings → Fine-grained tokens → regenerate → update Pages → revoke old |
| Access AUD | create a new Access application/policy → update Pages |

If a secret did land in git history, rotation comes **first**; history rewriting
is secondary and never a substitute.

## Guardrails in this repo

- `.gitignore` excludes `.env`, `config.json`, `*.db`, `data/`, `resumes/`, and
  the local `SESSION.md`.
- `test.yml` fails the build if the tree matches common key patterns.
- Public repos get GitHub secret scanning and push protection for free — keep
  them enabled under **Settings → Code security**.
- Never `git add -f` an ignored data file.
