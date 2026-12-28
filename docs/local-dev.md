# Local Development Guide

This guide walks through setting up, running, and validating Perfect Day on your local machine. The goal is to exercise the complete golden path: **sign in → connect Google Calendar → scan → draft entry → edit → publish**.

Covers: macOS and Linux (x86_64 and ARM). Requires Docker.

---

## Prerequisites

| Tool | Version | Install |
|---|---|---|
| Docker + Docker Compose | 24+ | https://docs.docker.com/get-docker/ |
| uv | any | https://docs.astral.sh/uv/getting-started/installation/. uv fetches Python 3.14 itself, so you do not need to install it. After installing uv you may need a new shell, or run `export PATH="$HOME/.local/bin:$PATH"`. |
| Node.js | 24+ | `brew install node` or `nvm install 24` |
| pnpm | 9+ | `npm install -g pnpm` |
| jq | any | `brew install jq` or `apt install jq` |

The API venv (`apps/api/.venv`) is Python 3.14 installed from `requirements-dev.lock`, the same as CI and the production image.

Verify:
```bash
docker compose version    # must show v2+
uv --version              # any
node --version            # v20.x
```

---

## Quick Start (One Command)

```bash
# From the repo root:
make bootstrap
```

This runs `scripts/bootstrap-local.sh` which:
1. Creates `apps/api/.env` from `.env.example` and generates cryptographic secrets.
2. Starts `postgres`, `redis`, and `garage` (the photo store) via Docker Compose.
3. Waits for all three to be healthy.
4. (Garage creates the `photos` bucket itself on first start.)
5. Builds `apps/api/.venv` with `uv` (Python 3.14) from `requirements-dev.lock`.
6. Runs Alembic migrations (`alembic upgrade head`).
7. Installs Node deps.

Bootstrap is **idempotent** — safe to re-run.

After bootstrap, open `apps/api/.env` and add your API keys:
```
GOOGLE_CLIENT_ID=...        # Required for Calendar OAuth
GOOGLE_CLIENT_SECRET=...    # Required for Calendar OAuth
ANTHROPIC_API_KEY=...       # Required for LLM draft generation
```
These can be left blank to test auth, diary CRUD, and entry management without the integrations.

`LLM_GATEWAY_URL` and `LLM_GATEWAY_KEY` (the optional local AI gateway, row 28) stay blank in development: with them blank the app never tries the gateway. To try it by hand, run something that answers like LiteLLM as a container named `litellm` on a network named `llm-hub-clients` (`docker network create llm-hub-clients`), attach the dev `api` and `worker` containers to it with `docker network connect`, pass the two settings to `api` and `worker` with a throwaway compose override (not in `.env`), and turn the switch on in the dev admin panel. The 2026-12-06 local check did exactly that with a small fake; the PR #132 comment lists what it checked.

See **[Obtaining API Keys](#obtaining-api-keys)** below for step-by-step instructions on creating these credentials.

### Dependencies are locked

Docker images and CI install exact versions, so a rebuild never picks up a new library on its own:

- **API:** `apps/api/requirements.lock` (runtime) and `requirements-dev.lock` (plus test and lint tools), with hashes. They are resolved under Python 3.14, the version the API image and CI use.
- **Web:** `apps/web/package-lock.json`, installed with `npm ci`.

To change a Python dependency, edit `apps/api/pyproject.toml`, then run `make lock`. It keeps every other version as it is. `make lock-upgrade` moves everything to the newest allowed versions. Either way, run `make test-all` before committing the new lock.

Your local `.venv` from bootstrap installs the same `requirements-dev.lock`. After a move to a newer Python, `make bootstrap` replaces a `.venv` made with the old one; until then pytest stops and says so.

---

## Running the Stack

### Option A — Full Docker stack

```bash
make up          # docker compose up -d (all 7 services)
make logs        # follow all logs
```

Services started: `postgres`, `redis`, `garage`, `pgadmin`, `api`, `worker`, `beat`, `web`.

### Option B — Hot-reload local dev (recommended for iteration)

Keep infra in Docker, run app services locally for faster feedback:

```bash
make infra       # starts postgres, redis, garage only
# Then in separate terminal panes:
make api         # FastAPI on :8000 with --reload
make worker      # Celery worker
make beat        # Celery beat scheduler
make web         # Next.js dev server on :3000
```

### Service endpoints

| Service | URL | Notes |
|---|---|---|
| API | http://localhost:8000 | FastAPI |
| API docs | http://localhost:8000/docs | Swagger UI (dev mode only) |
| Web UI | http://localhost:3000 | Next.js |
| Garage S3 API | http://localhost:3900 | `perfectday-dev` / `perfectday-dev-secret-0001` (no web console) |
| pgAdmin 4 | http://localhost:5050 | Postgres web GUI; admin@example.com / admin |

---

### Start over (`make nuke-dev`)

`make nuke-dev` wipes the local dev stack: the `perfect-day` containers and volumes
on this machine (database, Garage photo store, pgAdmin) and the e2e scratch folders
`/tmp/pd-test-*`. It lists what it will delete and asks you to type `nuke`. Images
are never removed. It refuses on the NUC (where `/etc/perfect-day` exists) and when
Docker points anywhere but this machine. Then `make up && make migrate` starts empty;
sign in again locally.

## Running the Test Suite

### Run everything at once (`make test-all`)

```bash
make test-all
```

Chains lint → typecheck → API unit+integration tests → web unit tests (Jest, also `make test-web`) → end-to-end (Playwright), fail-fast. This is the recommended command to run after any non-trivial change. It does **not** include `make test-live` (calls the real Anthropic API — see below) or `make test-smoke` (requires a running stack).

What it does and doesn't touch:

- **It tests throwaway databases, not yours.** The API tests start their own Postgres, Redis and Garage containers (testcontainers); every integration test is pointed at that Redis, never at `localhost:6379`. The e2e step migrates and uses a separate `perfectday_test` database. Your dev database is never migrated by it: run `make migrate` yourself.
- **It replaces your dev containers.** The e2e step uses the same compose project as `make up`, so it swaps your running dev containers for test ones and removes them at the end (`down -v`). Your dev data volumes survive. Run `make up` afterwards.

### Before merging a PR: the dev-stack check

After `make test-all` is green, bring the dev stack up to date and prove it restarts:

```bash
make up && make migrate && make down && make up && make test-smoke && make down
```

`make test-smoke` checks the dev database is at the latest migration, then walks the API with curl. Never run this while `make test-all` is running: they share ports and the compose project.

### Unit tests only (~30s)

```bash
make test-fast
```

Tests: `apps/api/tests/unit/` — argon2/JWT/AES-GCM, timezone utilities, citation validator, config validation.

### Unit + integration tests

```bash
make test
```

Integration tests spin up **real** Postgres, Redis, and Garage containers via `testcontainers` — no mocking of these services (see `design/testing.md` § Mocking policy). Requires Docker.

They run in 4 parallel workers, each with its own containers. With little free memory, or another test run on the machine, use fewer: `make test TEST_WORKERS=2`. If pytest says `unrecognized arguments: -n`, your `.venv` is older than `requirements-dev.lock`: in `apps/api`, run `uv pip sync --python .venv/bin/python requirements-dev.lock && uv pip install --python .venv/bin/python --no-deps -e .` (not while tests are running from that `.venv`).

### With coverage report

```bash
make test-coverage
# HTML report at apps/api/htmlcov/index.html
```

### TypeScript + mypy

```bash
make typecheck
```

### Lint

```bash
make lint
```

### End-to-end smoke (Playwright)

```bash
make test-e2e
```

This:
1. Boots the full stack via `docker-compose.test.yml` overlay (ephemeral volumes, deterministic `PYTHONHASHSEED`).
2. Waits for `/readyz`.
3. Runs `apps/web/e2e/golden-path.spec.ts` — the 5-step golden-path smoke.
4. Tears down and removes volumes.

Playwright report on failure: `apps/web/playwright-report/`.

**Linux / WSL (incl. Ubuntu > 24.04, e.g. 26.04):** Playwright doesn't ship a
prebuilt Chromium for Ubuntu > 24.04. On Linux, `apps/web/playwright.config.ts`
sets `channel: 'chrome'` so Playwright drives the system Google Chrome instead
of its bundled Chromium — `make test-e2e` / `make web-e2e-install` (and
`bootstrap-local.sh`) skip the Chromium download entirely on Linux. See the
"Linux / WSL one-time setup" section in the root `README.md` for installing
Google Chrome. This is a no-op on macOS, which still uses Playwright's bundled
Chromium.

### Live LLM goldens (manual, never in CI)

```bash
make test-live
# Requires ANTHROPIC_API_KEY set in apps/api/.env
```

Calls the real Anthropic API. Use this to refresh `tests/cassettes/llm_draft_simple.yaml`.

---

## Automated Smoke (curl)

`make test-smoke` (wrapping `scripts/smoke-test.sh`) runs a full curl walkthrough and asserts HTTP status codes at each step. It exercises all core API endpoints and exits non-zero on any failure. Requires a running stack.

```bash
make test-smoke                                                    # default: http://localhost:8000
make test-smoke BASE=https://perfectday-api.andrewlass.com  # against deployed stack
```

---

## Validation Matrix

Each row maps a scope item (`design/09-poc-scope.md` items 1–10) to the command that validates it.

| # | Scope item | Validated by |
|---|---|---|
| 1 | Postgres schema + Alembic migrations | `make migrate` exits 0; `psql -c "\dt"` lists ~20 tables |
| 2 | FastAPI skeleton (health, CORS, rate limit) | `curl /healthz`, `curl /readyz`; both return 200 |
| 3 | Auth: email+password + Google OAuth login | `make test` → `test_auth_flow.py`; `smoke-test.sh` register/login steps |
| 4 | Diary + Entry CRUD | `make test` → `test_diaries.py`, `test_entries.py`; `smoke-test.sh` diary/entry steps |
| 5 | Google Calendar OAuth grant | `make test` → `test_google_oauth.py`; manual browser flow with real GCP creds |
| 6 | Celery + Redis (worker + beat) | `make worker` starts; `smoke-test.sh` `/scan/run` step queues task; check worker logs |
| 7 | Scan worker: calendar only | Integration test `test_scan_loop.py`; manual trigger via `curl /v1/diaries/{id}/scan/run` |
| 8 | LLM draft generation | `make test-live`; or manual entry regenerate from UI |
| 9 | Web UI: timeline + entry detail | `make test-e2e` runs golden-path.spec.ts (steps 1–5) |
| 10 | Soft/hard delete flows | `make test` → `test_hard_delete.py`; account delete via `/v1/auth/account` |

---

## Troubleshooting

**`GET /readyz` returns 503**
Garage isn't healthy or has no `photos` bucket. Check `docker compose logs --tail=50 garage`.
Garage creates the bucket on first start; if the dev secret changed, it refuses to start
(it remembers the first one): `make nuke-dev` and start again.

**Alembic migration fails with `citext extension does not exist`**
Your Postgres container is missing the extension. The migration enables it automatically via `CREATE EXTENSION IF NOT EXISTS citext`. If you're using an external Postgres, ensure the `citext` extension is available. The official `postgres:16-alpine` image includes it.

**Celery worker shows `KeyError: 'redis'` or `ConnectionRefusedError`**
Redis is not healthy. Check: `docker compose ps redis`. If it shows `unhealthy`, `docker compose restart redis`.

**`CORS error` in browser console when calling the API**
`CORS_ORIGINS` in `apps/api/.env` doesn't include `http://localhost:3000`. Fix:
```
CORS_ORIGINS=["http://localhost:3000"]
```
Then restart the API.

**`DATABASE_URL` / `DATABASE_URL_SYNC` confusion**
`DATABASE_URL` must use `postgresql+asyncpg://` (for SQLAlchemy async). `DATABASE_URL_SYNC` must use plain `postgresql://` (for Alembic). Both are in `.env.example`.

**Unit tests fail with `pydantic ValidationError: master_secret`**
`MASTER_SECRET` env var is not set or is not 64 hex characters. The test `conftest.py` sets it automatically for unit tests. If running pytest manually outside the Makefile, ensure env vars are set:
```bash
export MASTER_SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))")
```

**`docker compose up web` fails with `dockerfile not found`**
`apps/web/Dockerfile` is required and should exist at `apps/web/Dockerfile`. If it's missing, check git status.

---

## Obtaining API Keys

### Google Cloud — Project Strategy

**As set up on 2026-11-16 (Andrew): one project in Andrew's new Google account (project ID `perfect-day-dev-514922`), with two Web OAuth clients.** **Moving production to a project of its own** (row 35 in `POC_PHASE2_TODO.md`, Andrew chose this on 2026-12-14): steps in [`deploy/google-production-project.md`](../deploy/google-production-project.md). Until that is done, the table below is how things are. Afterwards this project keeps only `Perfect Day local` and stays in Testing. CI never calls Google, so it needs no project.

| OAuth client | Used by | Authorized JavaScript origins | Authorized redirect URIs |
|---|---|---|---|
| `Perfect Day local` | Local development | `http://localhost`, `http://localhost:3000` | `http://localhost:8000/v1/integrations/google/callback` |
| `Perfect Day NUC` | NUC production | `https://perfectday.andrewlass.com` | `https://perfectday-api.andrewlass.com/v1/integrations/google/callback` |

- The JavaScript origins serve the "Sign in with Google" button; for local testing Google says to add both `http://localhost` and `http://localhost:<port>` (<https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid>).
- The redirect URI serves Calendar and Photos connect and must match exactly, scheme and trailing slash included (<https://developers.google.com/identity/protocols/oauth2/web-server>).
- **Changing clients or projects disconnects Google for every user:** stored Calendar/Photos tokens belong to the old client, so each user reconnects once. Photos Picker sessions only work with the client that created them.
- The project is in **Testing**: only listed test users can connect Calendar or Photos, and their consent expires after 7 days (<https://support.google.com/cloud/answer/15549945>). Sign in with Google alone is exempt: Google says such users need not be listed and never expire (same page). Publishing a project (**In production**) ends the expiry without verification; see [`deploy/google-production-project.md`](../deploy/google-production-project.md).

The steps below create the project. Create both clients in Step 4.

---

### Step 1 — Create a GCP project

1. Go to [console.cloud.google.com](https://console.cloud.google.com).
2. Click the project dropdown at the top → **New Project**.
3. Name: `perfect-day` → **Create**.
4. Make sure the new project is selected in the dropdown before continuing.

---

### Step 2 — Enable APIs

1. In the left sidebar: **APIs & Services → Library**.
2. Search for and enable each of the following. Do this before Step 3: Google only lists scopes for APIs that are turned on.
   - **Google Calendar API**
   - **Google Photos Picker API** (needed for "Add from Google Photos" on an entry). Not the similarly named "Google Picker API", which is for Google Drive. See [Get started with the Picker API](https://developers.google.com/photos/picker/guides/get-started-picker). The old Photos Library API cannot read a person's photos any more, so do not enable it for this.

---

### Step 3 — Configure the consent screen (Google Auth platform)

1. **Google Auth platform → Branding:** app name `Perfect Day`; support email and developer contact: your Google account email. Under **Authorized domains** add `andrewlass.com` (proving you own it, through Search Console, is only needed when applying for app verification: <https://support.google.com/cloud/answer/13464321>).
2. **Audience:** user type **External**, status **Testing**. Under **Test users**, add every Google account that will connect Calendar or Photos.
3. **Data Access → Add or Remove Scopes:** `openid`, `.../auth/userinfo.email`, `.../auth/userinfo.profile`, `https://www.googleapis.com/auth/calendar.readonly`, `https://www.googleapis.com/auth/photospicker.mediaitems.readonly`. Type any that aren't listed under **Manually add scopes**. Save.

---

### Step 4 — Create the two OAuth clients

**Google Auth platform → Clients → Create client → Web application**, once per row of the table in § Project Strategy above (`Perfect Day local` and `Perfect Day NUC`), with exactly those JavaScript origins and redirect URIs. Copy each Client ID and secret into your password manager.

---

### Step 5 — Add Google credentials to `.env`

Use the **`Perfect Day local`** client. Open `apps/api/.env` and set:
```
GOOGLE_CLIENT_ID=<Client ID of Perfect Day local>
GOOGLE_CLIENT_SECRET=<Client secret of Perfect Day local>
```
The web's Sign in with Google button reads the same client ID from `NEXT_PUBLIC_GOOGLE_CLIENT_ID`. The `Perfect Day NUC` client's values go into the NUC's `app.env` (`deploy/nuc-ops.md`).

**Connecting Google from a phone.** The cookie that ties a Google connect to your browser (`__Host-pd_google_connect`) is always `Secure`. Browsers only keep a `Secure` cookie on HTTPS or on `localhost`. So Google connect from a phone on your LAN, or from any other plain-http address, fails with `reason=browser_mismatch`. Use HTTPS for that test (for example the Cloudflare-fronted dev domain). Photo upload from a phone does not need this; only the Google connect does.

---

### Anthropic API Key

1. Go to [console.anthropic.com](https://console.anthropic.com).
2. Sign in (or create an account).
3. In the left sidebar: **API Keys → + Create Key**.
4. Name: `perfect-day-dev` → **Create Key**.
5. Copy the key immediately — it is only shown once.
6. Open `apps/api/.env` and set:
   ```
   ANTHROPIC_API_KEY=sk-ant-...
   ```

> **Note:** LLM draft generation is only triggered when a scan completes and finds calendar events. If you just want to test auth and diary CRUD, you can leave `ANTHROPIC_API_KEY` blank.

---

### Verifying credentials work

After setting the keys and restarting the API (`make api`):

**Google OAuth:**
```bash
# Register and get a token
TOKEN=$(curl -s -X POST http://localhost:8000/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"test@example.com","password":"Password1!","ai_agreement":true}' | jq -r .access_token)

# Get the Google authorize URL
curl -s http://localhost:8000/v1/integrations/google/authorize?scopes=calendar \
  -H "Authorization: Bearer $TOKEN" | jq .url
# Should return a URL starting with https://accounts.google.com/...
# Open that URL in a browser and complete the flow with your test user account
```

**Anthropic:**
```bash
# LLM is invoked automatically during scan — check worker logs after triggering a scan:
curl -s -X POST http://localhost:8000/v1/diaries/<diary_id>/scan/run \
  -H "Authorization: Bearer $TOKEN"
# Then: make logs | grep llm
```

---

## Security notes for local dev

- Generated secrets in `apps/api/.env` are for local use only. Never commit `.env` (it's in `.gitignore`).
- `MASTER_SECRET` and `OAUTH_TOKEN_SECRET` are AES-256-GCM encryption keys. If you rotate them after the database has data, existing encrypted rows become unreadable. See [`deploy/nuc-ops.md`](../deploy/nuc-ops.md) for the production secrets workflow and the upgrade path to sops+YubiKey.
- The dev Garage key (`perfectday-dev`/`perfectday-dev-secret-0001`) is only used locally. The NUC deployment uses random credentials via `scripts/nuc/10-secrets.sh`.
