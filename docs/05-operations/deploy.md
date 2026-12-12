# Deploying the dashboard

Step-by-step for taking the repo from "works locally" to "private dashboard at
`app.jobplume.com`". Written for a single operator.

## Domain decision

**Use the `app.jobplume.com` subdomain, not the apex.**

- `jobplume.com` / `www.jobplume.com` stay the public marketing site.
- `app.jobplume.com` is the dashboard, gated by **Cloudflare Access** so only
  your email can load it.
- Both hostnames can serve the same Pages project. Access is attached to the
  `app.` hostname only, so marketing stays public.
- The dashboard is "personal" in the useful sense: the data is behind an email
  OTP login and `/app` is `noindex`. The hostname itself is still discoverable
  (DNS is public), so **do not rely on an obscure subdomain for security** — the
  Access policy is the lock.
- If you want it less guessable, use something like `desk-7f3a.jobplume.com`.
  Nothing in the code hardcodes `app.`; only docs and links would change.

Do **not** put the dashboard on the apex: Access would then also gate the
marketing site.

## What you need

| Thing | Value used by this repo |
|---|---|
| Repo | `<owner>/<repo>` (the new public repo) |
| Branch | `main` |
| Pages root directory | `site` |
| Build command | `npm run build` |
| Build output | `dist` |
| Node version | **22.12+** (Astro 7 requires it) |
| Workflow to dispatch | `scan.yml` |

---

## 1. Turso (the durable database)

Create the database and a token.

Dashboard route:

1. <https://turso.tech> → **Create Database** → name `jobplume`.
2. **Location**: pick **Mumbai (`aws-ap-south-1` / `bom`)** if it is offered,
   otherwise **Singapore (`aws-ap-southeast-1` / `sin`)**. See the note below.
3. **Concurrent writes / MVCC**: leave **OFF**.
4. **Engine**: if you are offered a choice, pick the **libSQL** database (not the
   new "Turso Database" engine). Our Pages Functions and the Python sync client
   speak the libSQL `/v2/pipeline` HTTP API.
5. Open the database → **Create Token** → read/write → copy it.

CLI route:

```bash
turso db create jobplume --location bom     # or sin if bom is unavailable
turso db show jobplume --url                # libsql://jobplume-<org>.turso.io
turso db tokens create jobplume             # eyJ...
```

You now have:

```env
TURSO_URL=libsql://jobplume-<org>.turso.io
TURSO_TOKEN=eyJ...
```

The Python client and the Pages Functions both accept `libsql://` and convert
it to `https://.../v2/pipeline`. Never commit these values.

### Why Mumbai, not the US

- You **read** from the dashboard constantly; the nightly scan **writes** once.
  Turso requests from Pages Functions go to the primary region, so putting the
  primary near you keeps the UI snappy.
- GitHub Actions runners are US-based, so a Mumbai primary adds ~150–250 ms per
  *batched* HTTP round trip to the nightly push. That is a few extra seconds in
  an 8–12 minute background job — irrelevant.
- A US primary instead adds that latency to **every** dashboard query, and
  `/api/stats` issues several sequential queries. That is the one you will feel.
- Moving the primary later is not a one-click operation; choose now.
- If `bom` is not listed for your plan, `sin` is the next best (~60–80 ms from
  India). Do not pick `us-east-*` just because Actions runs there.

### Why concurrent writes stay off

Turso Cloud's concurrent writes (MVCC / `BEGIN CONCURRENT`) are **beta**. This
project has exactly one writer: the `scan` workflow is serialised by
`concurrency: scan`, and dashboard mutations are single-row clicks. Standard
SQLite WAL handles that without contention. Enabling MVCC adds beta behaviour and
conflict-retry handling that neither the sync client nor the Functions implement.

The scan/push race is handled separately: `sync.push` keeps the higher-ranked
`user_jobs` state, so a dashboard "Applied" click made during a scan is not
overwritten by the stale `QUEUED` row the scan started with.


## 2. GitHub Actions (push + secrets)

### 2a. Publish the public repo (fresh single commit)

Do **not** push the existing 159-commit history: it contains `resumes/*.pdf`, a
committed `jobs.db`, and a (later redacted) SSH private key under
`docs/06-history/`. Publish a clean tree instead.

1. On GitHub: **New repository** → name it (e.g. `jobplume`) → **Public** → start
   **empty** (do not add a README, `.gitignore`, or licence).
2. Push the prepared export (one commit, none of the old history):

```bash
cd /tmp/opencode/jobplume-public          # clean export of the current tree
git remote add origin https://github.com/<owner>/jobplume.git
git push -u origin main
```

The export omits `docs/archive/`, `docs/06-history/` and `SESSION.md`, and scans
clean for keys/tokens. Rebuild it at any time with:

```bash
git archive HEAD | tar -x -C /tmp/opencode/jobplume-public
```

3. After the push, the **Actions** tab should list:

   - `scan` (daily + manual)
   - `test` (runs on this push; 76 tests)

   Let `test` finish green before continuing.
4. Keep the old private repo until the new one is green end-to-end, then delete
   it (Settings → Danger Zone) and revoke any fine-grained PAT scoped to it. The
   local `.git` still holds the old history if you ever need it.

Public repos get **free Actions minutes**, so the 300 min/month concern is gone.

### 2b. Check repo settings once

Repo → **Settings**:

- **General → Default branch**: must be `main` (cron and `workflow_dispatch` use
  it).
- **Actions → General → Actions permissions**: *Allow all actions and reusable
  workflows* (or at least allow GitHub-owned actions; the workflow uses
  `checkout`, `setup-python`, `cache`, `upload-artifact`).
- **Actions → General → Workflow permissions**: *Read repository contents*
  (the workflow declares `contents: read`; nothing needs write).
- **Actions → General → Fork pull request workflows**: leave default (this is a
  single-user repo; outside PRs are not expected).
- **Secrets and variables**: this is a brand-new repo, so start clean. If you
  later reuse the old repo, delete its VM-era secrets (SSH keys, VM host/user,
  old tokens) — an unused secret is still a liability.
- **Environments**: nothing to migrate if the repo is new.

The repo is **public**: code is visible, secrets are not. Never commit
`config.json`, `.env`, `data/`, or criteria containing real values — they are
gitignored, keep it that way.

### 2c. Add the secrets

Repo → **Settings → Secrets and variables → Actions → Secrets tab → New
repository secret**. Names are case-sensitive; values cannot be viewed after
saving (only replaced).

| Secret | Value | Where |
|---|---|---|
| `TURSO_URL` | `libsql://jobplume-<org>.turso.io` | Turso → your DB → URL |
| `TURSO_TOKEN` | `eyJ...` (database auth token) | Turso → your DB → **Create Token** |
| `TELEGRAM_BOT_TOKEN` | `123456789:AA...` | @BotFather |
| `TELEGRAM_CHAT_ID` | numeric id, e.g. `987654321` or `-100...` for a group | see below |
| `JOOBLE_API_KEY` | optional | Jooble signup |

Important: `TURSO_TOKEN` is the **database** token created from the database (or
`turso db tokens create jobplume`), **not** a Platform API token from
`turso auth api-tokens mint`. Platform tokens cannot read your data.

#### Telegram, if you do not have a bot yet

1. Open Telegram → **@BotFather** → `/newbot` → pick a name and a username ending
   in `bot`. Copy the token (`123456789:AA...`). That is
   `TELEGRAM_BOT_TOKEN`.
2. Open your new bot and send it any message. A bot cannot message you first.
3. Open this URL in a browser (substitute the token):

   ```
   https://api.telegram.org/bot<TOKEN>/getUpdates
   ```

   Find `"chat":{"id": ...}`. For a DM that is your numeric user id. For a group,
   add the bot to the group and the id is negative (`-100...`).

`JOOBLE_API_KEY` can be skipped for the first run. The Jooble source
self-disables when the key is absent; every other source still runs.

### 2d. First run

Actions → **scan** → **Run workflow** → branch `main` → leave `dry_run`
unchecked → **Run workflow**.

Expected, in order:

```
turso pull: criteria=0 jobs=0 user_jobs=0      # empty first time
...source counters...
turso push: jobs=... user_jobs=... runs=1 sources=...
done in ...s · db=data/jobs.db
```

- ~8–12 minutes. The timeout is 45, so there is headroom.
- The first run **always** sends a digest. If Telegram is not configured yet it
  prints `[telegram] not configured; would send: ...` and leaves rows `QUEUED`.
- `python-jobspy` install is `continue-on-error`; if it fails, LinkedIn/Indeed/
  Google are skipped and everything else still runs.

### 2e. Verify Turso received the data

```bash
turso db shell jobplume \
  "select (select count(*) from jobs) jobs,
          (select count(*) from user_jobs) user_jobs,
          (select count(*) from criteria) criteria;"

turso db shell jobplume \
  "select id, started_at, fetched, new_jobs, tier_a, tier_b, delivered
     from run_records order by id desc limit 3;"
```

`criteria` should be 1, `jobs`/`user_jobs` in the dozens-to-hundreds. If the log
says `turso pull skipped` or `turso push skipped`, the URL/token is wrong.


## 3. GitHub token for "Scan now"

The dashboard dispatches `scan.yml` through the GitHub API, so it needs a token
that can write Actions.

1. GitHub → **Settings → Developer settings → Personal access tokens →
   Fine-grained tokens → Generate new token**.
2. Repository access: **Only select repositories** → the new repo.
3. Repository permissions → **Actions: Read and write** (Metadata: Read is added
   automatically).
4. Generate and copy.

Values for Pages:

```env
GITHUB_REPO=<owner>/<repo>
GITHUB_DISPATCH_TOKEN=github_pat_...
```

A classic token also works with the `repo` and `workflow` scopes.

## 4. Create the Pages project

1. Cloudflare dashboard → **Workers & Pages → Create → Pages → Connect to Git**.
2. Select the new repo.
3. Project name `jobplume` (gives `jobplume.pages.dev`).
4. Build settings:
   - Framework preset: **Astro** (or None)
   - **Root directory: `site`**
   - Build command: `npm run build`
   - Build output directory: `dist`
5. Add a build environment variable **`NODE_VERSION=22`** — without it the build
   image may use an older Node and Astro 7 will fail.
6. Deploy.

`site/functions/` is picked up automatically as Pages Functions; no adapter or
extra config is needed.

### Pages environment variables

Project → **Settings → Variables and secrets** → add for **Production** (and
Preview):

| Variable | Value |
|---|---|
| `TURSO_URL` | step 1 |
| `TURSO_TOKEN` | step 1 |
| `ACCESS_TEAM_DOMAIN` | `<team>.cloudflareaccess.com` (no `https://`) |
| `ACCESS_AUD` | Access application Audience tag (step 6) |
| `OPERATOR_EMAIL` | the email you will log in with |
| `GITHUB_REPO` | `<owner>/<repo>` |
| `GITHUB_DISPATCH_TOKEN` | step 3 |

Do **not** set `DEV_BYPASS` in production — it disables Access verification.

Variables apply to the next deployment: after adding them, **Deployments → Retry
deployment** (or push a commit).

## 5. Attach `app.jobplume.com`

1. Pages project → **Custom domains → Set up a custom domain**.
2. Enter `app.jobplume.com`.
3. Since `jobplume.com` is already a zone on this Cloudflare account, the CNAME
   is created for you. Wait for **Active**.
4. Leave `jobplume.com` / `www.jobplume.com` where they are. If this project is
   also the marketing site, add them here too; if marketing already lives on a
   different Pages project, do **not** repoint it.

Optional redirect so `/app` on the marketing host lands on the dashboard:
**Rules → Redirect Rules** → `www.jobplume.com/app*` and `jobplume.com/app*` →
`https://app.jobplume.com/app` (302).

## 6. Put it behind Cloudflare Access

1. Cloudflare dashboard → **Zero Trust → Access → Applications → Add an
   application → Self-hosted**.
2. Name: `JobPlume Desk`.
3. Application domain: `app.jobplume.com` (add the path if offered).
4. Session duration: 24 hours (or a week).
5. Policy: **Allow**, Include → **Emails** → your email.
   Login methods: **One-time PIN** is enough; add Google/GitHub if you prefer.
6. Save. Then copy:
   - **Team domain**: Zero Trust → Settings → General → Team domain
     (`<team>.cloudflareaccess.com`).
   - **Application Audience (AUD) tag**: on the application's overview page.

Set those as `ACCESS_TEAM_DOMAIN` and `ACCESS_AUD` in Pages (step 4), then
redeploy.

`OPERATOR_EMAIL` must match the email the Access policy issues in the JWT,
otherwise **Scan now** returns 403.

### Lock the `*.pages.dev` hostname too

The Pages project is reachable at `jobplume.pages.dev`, where Access does not
apply. The static `/app` shell there has no data and every `/api/*` call fails
closed (401/503), but close it anyway:

- Pages project → **Settings → General → Preview deployment access** → enable
  Access, **or**
- add a second Access application for `jobplume.pages.dev`.

## 7. Verify

| Check | Expected |
|---|---|
| Incognito → `https://app.jobplume.com` | Access login, then Today |
| `/app` after login | real counts, **no** demo banner |
| `curl -I https://app.jobplume.com/api/jobs` | 302 to Access login (or 401) |
| `curl -I https://jobplume.pages.dev/api/jobs` | 401 / 503, never data |
| Dashboard → **Scan now** | 202, new run in Actions |
| Criteria → change a pay floor → Save | version bumps |
| Next scan | digest arrives, Runs tab updates |

## 8. Ongoing

- The scan runs daily at **01:15 UTC (06:45 IST)**. GitHub cron is best-effort;
  use **Scan now** if it is late.
- Rotate the Turso token and GitHub PAT periodically — update **both** GitHub
  Actions secrets and Pages env vars.
- Turso, Pages, and Access all fit free tiers for a single user.

## Troubleshooting

| Symptom | Cause |
|---|---|
| `/app` shows "Demo snapshot" after login | Pages env vars missing/wrong; redeploy |
| `/api/*` returns 503 "access is not configured" | `ACCESS_TEAM_DOMAIN` / `ACCESS_AUD` unset |
| `/api/*` returns 401 with a valid login | `ACCESS_AUD` doesn't match the app's AUD tag |
| **Scan now** returns 403 | `OPERATOR_EMAIL` ≠ Access login email |
| **Scan now** returns 502 | PAT lacks Actions write, or `GITHUB_REPO` is wrong |
| Scan log says `turso pull skipped` | `TURSO_URL`/`TURSO_TOKEN` missing or malformed |
| Build fails on Node version | `NODE_VERSION=22` not set in Pages build env |
| Build can't find `package.json` | Root directory is not `site` |
