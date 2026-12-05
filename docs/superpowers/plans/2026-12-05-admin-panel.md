# Admin Panel (Home Network Only) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A separate admin service on `http://<NUC>:8081`, reachable only from the home network. It does what `admin.sh` does, and one page shows whether backups, storage, the site, scans and AI, and people are all right.

**Architecture:**
- A new FastAPI app, `app.admin.main:app`, runs from the API's image as its own compose service, `admin`, on port 8001. Its pages are made on the server with Jinja2.
- Caddy's new `:8081` site block is the only way in on the NUC. In dev the service publishes `127.0.0.1:8081` itself.
- `admin.sh` and the panel share one copy of the logic: `app/services/admin_ops.py`. It is **sync**, taking a SQLAlchemy `Session`, because the CLI and its tests are sync. The panel's routes are plain `def` routes, which FastAPI runs in a thread pool, on a sync engine built from `DATABASE_URL_SYNC`. Hard deletes still run the app's async code (`hard_delete_user_now`, `hard_delete_diary`) through one shared runner.
- Sessions, sign-in lockout and the beat heartbeat live in Redis. Two values live in one new table, `admin_status`: the date of the last offsite copy and the model check's result. Every action is written to the existing `audit_log`.

**Tech Stack:** FastAPI, Jinja2 (new), SQLAlchemy 2 (sync for the panel, async in the workers), Alembic, Redis, Celery, Caddy 2, Garage v2.5 admin API, bash with jq for the NUC scripts.

**Spec:** `docs/superpowers/specs/2026-12-05-admin-panel-design.md`

## Global Constraints

- **Reach:** plain HTTP, home network only. No public hostname, no Cloudflare or FortiGate change, and no `/admin` route in the public API or web app.
- **Network lock:** the panel answers only peers inside `ADMIN_ALLOWED_NETWORKS` (comma-separated CIDRs). When the setting is empty it refuses everyone. It always refuses `FORTIGATE_LAN_IP`. Refused requests get `403` with the body `Forbidden`.
- **Who signs in:** `users.is_admin = true`, password only, and `deletion_state(user) == "active"`.
- **Public site:** `/v1/auth/login`, `/v1/auth/social/google` and `/v1/auth/refresh` refuse an `is_admin` account. Login and Google answer `401 invalid_credentials`; refresh answers `401 unauthorized`.
- **Session:**
  - Cookie `pd_admin`: `HttpOnly`, `SameSite=Strict`, `Path=/`, not `Secure`, no `Max-Age`.
  - Server-side record at Redis key `admin:session:<sha256 hex of token>`.
  - Idle limit 30 minutes (1800 s); absolute limit 8 hours (28800 s).
  - Re-ask for the password after 15 minutes (900 s) for any soft delete, hard delete or plan change.
  - Every POST carries a CSRF field named `csrf`.
- **Lockout:** 5 failed sign-ins from one address within 15 minutes lock that address out for 15 minutes. Redis key `admin:login_fail:<ip>`.
- **`users make-admin`:** creates new accounts only, using a `getpass` prompt asked twice. Passwords must be at least 12 characters.
- **Audit:** actions are named `admin.<thing>.<verb>`. `meta` never holds an email address or a name; only tiers, counts and modes go there.
- **Thresholds:**
  - Backups: **problem** if there has been no NAS success in 36 hours, or the result is `failed` or `nas_failed`. **Warning** if the result is `warning`, there has been no drill in 90 days, or there has been no offsite copy in 90 days.
  - Storage: **problem** if Garage is not healthy or free disk is under 10%. **Warning** if free disk is under 20%.
  - Certificate: **warning** under 60 days left, **problem** under 14.
  - Beat heartbeat: stale after 15 minutes.
  - Overdue deletes: `hard_delete_after` more than 2 hours in the past is a **problem**.
- **Unreadable sources:** a card whose source can't be read says so and shows **problem**. It never renders blank and never raises a 500.
- **Privacy:** no photos, entry bodies or places on any page. Lists show emails, plans, counts, diary names, and entry titles and dates.
- **No Docker socket** in any container. Never list the whole photo store.
- **Files:** status files live in `/var/log/perfect-day/status/`, which is mounted read-only into `admin` only, at the same path. A symlink stays at `/var/log/perfect-day/backup-status.json`.
- **Settings:**
  - `ADMIN_ALLOWED_NETWORKS`: the NUC's subnet, worked out by 40-update.sh.
  - `GARAGE_ADMIN_TOKEN`: hex32, generated.
  - `ORIGIN_CERT_NOT_AFTER`: `2027-11-16`.
  - All three are added by `40-update.sh` only if they are absent, and never printed.
- **Migration:** `0031_admin_status`.
- **Repo is public:** no LAN addresses, Tailscale or venue details in committed text. Use `<NUC address>` in docs.

## Review Focus

1. **Entry titles and diary names that contain HTML** (`<script>alert(1)</script>`) are shown escaped on every list and delete page. Test in Task 9.
2. **A status file that is present but bad:** half-written JSON, a field of the wrong type, or `last_nas_success: null`. The card shows **problem** with "can't read", and the page still renders. Test in Task 6.
3. **A probe that hangs** (Garage, API, web, Celery). Every probe has a 2-second timeout and counts as down, so the home page still renders. Test in Task 7.
4. **A peer address in IPv4-mapped IPv6 form** (`::ffff:192.168.1.5`) is judged as its IPv4 address, for both the allow list and the FortiGate refusal. Test in Task 4.
5. **A delete submitted twice, or for a target that's already gone:** the panel shows a "not found" page, not a 500. Two hard deletes never run side by side in the process. Test in Task 9.

---

### Task 0: Workspace

- [ ] **Step 1:** In the worktree, create the API venv: `cd apps/api && python3.12 -m venv .venv && .venv/bin/pip install -q -r requirements-dev.lock`. Expected: `.venv/bin/pytest --version` prints a version.
- [ ] **Step 2:** Commit the spec and the tracker edits that are already in the worktree:

```bash
git add docs/superpowers/specs/2026-12-05-admin-panel-design.md docs/superpowers/plans/2026-12-05-admin-panel.md POC_PHASE2_TODO.md
git commit -m "docs(row-62): admin panel design and plan; row 72 phone-checked; row 86 added"
```

Then rename the branch: `git branch -m feat/row-62-admin-panel`.

---

### Task 1: One copy of the admin logic (`admin_ops`) and the purge-smoke guard

**Files:**
- Create: `apps/api/app/services/admin_ops.py`
- Modify: `scripts/manage.py` (every users, diaries and entries command calls `admin_ops`; `_run_app_hard_delete` and `SMOKE_EMAIL` move out)
- Test: `apps/api/tests/integration/test_admin_ops.py`, plus the existing `apps/api/tests/integration/test_manage_cli.py`

**Interfaces:**
- Produces, all in `app.services.admin_ops`, all sync, none of them committing (the caller commits) unless a docstring below says otherwise:
  - `class AdminOpsError(Exception)`: its `str()` is the CLI's existing message, word for word (for example `No user found with email 'x@example.com'.`).
  - `SMOKE_EMAIL: re.Pattern`, moved unchanged from manage.py.
  - `@dataclass(frozen=True) class DeleteSummary: diaries: int; entries: int; photos: int`
  - `find_user(db: Session, email: str) -> User` and `find_user_by_id(db, user_id: uuid.UUID) -> User`
  - `find_diary(db, diary_id: uuid.UUID) -> Diary` and `find_entry(db, entry_id: uuid.UUID) -> Entry`. Each raises `AdminOpsError` when the row is missing.
  - `user_summary(db, user: User) -> DeleteSummary`: live diaries and entries as the CLI counts them, plus `Photo` rows the user owns that are not soft-deleted.
  - `diary_summary(db, diary: Diary) -> DeleteSummary`: `diaries=1`, live entries, and photos on the diary's entries.
  - `create_user(db, *, email: str, password: str, tier: str, is_admin: bool = False) -> User`
  - `set_tier(db, user: User, tier: str) -> str`: returns the old tier.
  - `soft_delete_user(db, user: User, now: datetime) -> None`: the CLI's cascade, unchanged.
  - `mark_user_for_hard_delete(db, user: User, now: datetime) -> uuid.UUID`
  - `create_diary(db, user: User, name: str, tz: str) -> Diary`: the slug rule and the `ScanJob` row, unchanged.
  - `soft_delete_diary(db, diary, now) -> None` and `mark_diary_for_hard_delete(db, diary, now) -> uuid.UUID`
  - `create_entry(db, diary: Diary, entry_date: date, title: str | None, body: str | None) -> Entry`
  - `soft_delete_entry(db, entry, now) -> None` and `hard_delete_entry(db, entry) -> None`, which is `db.delete`, as today.
  - `purge_smoke(db) -> tuple[int, list[uuid.UUID]]`. It deletes directly every smoke account with no `Photo` row, no `avatar_s3_key` and no `OAuthToken`. It marks the rest for hard delete and returns `(total, ids_needing_full_delete)`. Commits.
  - `run_hard_delete(run: Callable[[], Awaitable[None]]) -> None`. It runs `run()` under `asyncio.run`, then always calls `dispose_engine()` and `close_redis_for_current_loop()`. One module-level `threading.Lock` makes two calls in one process run one after the other. It re-raises the original exception.
- Consumes: `app.workers.hard_delete.hard_delete_user_now` and `hard_delete_diary`.

- [ ] **Step 1: Write the failing tests** in `test_admin_ops.py`. They use the `sync_engine` fixture, `Session(sync_engine)`, and the `photo_helpers` patterns for a stored photo.
  - `test_purge_smoke_deletes_plain_smoke_accounts_directly`: two plain smoke users and one `real@example.com`. Assert `(2, [])` is returned, and only `real@` remains.
  - `test_purge_smoke_sends_smoke_account_with_photo_through_full_delete`: a smoke user with one `Photo` row. Assert the id comes back in the list, the row still exists, and `hard_delete_after` is set.
  - `test_purge_smoke_full_delete_for_avatar_or_google_token`: one smoke user with `avatar_s3_key`, one with an `OAuthToken`. Both ids come back.
  - `test_create_user_refuses_existing_email`: `AdminOpsError` with the message `User with email 'a@example.com' already exists.`
  - `test_user_summary_counts_diaries_entries_photos`: 2 diaries, 3 entries and 1 photo give `DeleteSummary(2, 3, 1)`.
  - `test_run_hard_delete_serialises`: two threads call `run_hard_delete` with a coroutine that records its start and end times and sleeps 0.2 s. Assert the two intervals don't overlap.
- [ ] **Step 2: Run** `cd apps/api && .venv/bin/pytest tests/integration/test_admin_ops.py -q`. Expected: FAIL (`ModuleNotFoundError: app.services.admin_ops`).
- [ ] **Step 3: Implement `admin_ops.py`** with the interfaces above, moving the bodies out of manage.py.
- [ ] **Step 4: Rewrite manage.py's commands** to call `admin_ops`, mapping `AdminOpsError` to `click.ClickException(str(e))`.
  - Output and prompts stay exactly as they are.
  - `purge-smoke` runs `run_hard_delete(lambda: hard_delete_user_now(i))` for each returned id, then prints `Deleted {total} smoke-test user(s).`
  - `_run_app_hard_delete` keeps its error message and calls `admin_ops.run_hard_delete`.
- [ ] **Step 5: Add a CLI test** to `test_manage_cli.py`: `test_purge_smoke_output_unchanged` (two plain smoke users; the output is `Deleted 2 smoke-test user(s).`).
- [ ] **Step 6: Run** `.venv/bin/pytest tests/integration/test_admin_ops.py tests/integration/test_manage_cli.py tests/integration/test_hard_delete.py -q`. Expected: PASS.
- [ ] **Step 7: Commit:** `git add apps/api/app/services/admin_ops.py apps/api/tests/integration/test_admin_ops.py apps/api/tests/integration/test_manage_cli.py scripts/manage.py && git commit -m "refactor(admin): one copy of the admin logic; purge-smoke sends accounts with data through the full delete"`

---

### Task 2: `admin.sh users make-admin`

**Files:**
- Modify: `scripts/manage.py`
- Test: `apps/api/tests/integration/test_manage_cli.py`

**Interfaces:**
- Consumes: `admin_ops.create_user(..., is_admin=True)`.
- Produces: the CLI command `users make-admin --email <e>`. It reads the password with `getpass.getpass("Password: ")`, then `getpass.getpass("Repeat password: ")`. Messages:
  - `Passwords do not match.`
  - `Password must be at least 12 characters.`
  - the existing "already exists" message.
  - On success: `Created admin {email} (id={id}). Sign in at http://<NUC address>:8081.`

- [ ] **Step 1: Write the failing tests.** Monkeypatch `manage.getpass.getpass` with a list-popping fake.
  - `test_make_admin_creates_admin_account`: the row has `is_admin` true and `subscription_tier` free, and the password verifies.
  - `test_make_admin_refuses_existing_email`: `make_user` first; the exit code isn't 0; the existing row's `password_hash` is unchanged and `is_admin` is still false.
  - `test_make_admin_refuses_short_password` (11 characters) and `test_make_admin_refuses_mismatch`: no row is created.
  - `test_make_admin_has_no_password_option`: `--password x` gives exit code 2.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_manage_cli.py -q -k make_admin`. Expected: FAIL (`No such command 'make-admin'`).
- [ ] **Step 3: Implement** the command in manage.py, with `import getpass` at module level so the tests can patch it.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit:** `git commit -m "feat(admin): users make-admin creates a new admin account from a hidden prompt"` (stage the two files).

---

### Task 3: The public site refuses admin accounts

**Files:**
- Modify: `apps/api/app/routers/v1/auth.py` (`login`, `social_google`, `refresh`)
- Test: `apps/api/tests/integration/test_auth_admin_refused.py`

**Interfaces:**
- Produces: nothing new. Behaviour only, per Global Constraints.

- [ ] **Step 1: Write the failing tests.** Set `is_admin` through `db_session` after `make_user`.
  - `test_login_refuses_admin_with_right_password`: `401`, `detail == "invalid_credentials"`, and no `refresh_token` cookie.
  - `test_refresh_refuses_admin`: issue a refresh token to a plain user, flip `is_admin` in the DB, POST `/v1/auth/refresh` with the cookie. Expect `401 unauthorized`.
  - `test_google_signin_refuses_admin_identity`: patch `google_id_token.verify_oauth2_token` as `test_google_identity.py` does, with an existing `SocialIdentity` for an admin user. Expect `401 invalid_credentials`.
  - `test_login_still_works_for_plain_user`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_auth_admin_refused.py -q`. Expected: 3 FAIL, 1 PASS.
- [ ] **Step 3: Implement.**
  - In `login`, add `or user.is_admin` to the bad-credentials condition, after the password check, so timing matches a wrong password.
  - In `social_google`'s existing-identity path, refuse an admin with `invalid_credentials`.
  - In both user lookups in `refresh` (the grace path and the rotate path), treat `user.is_admin` like `user is None`, answering `unauthorized`.
- [ ] **Step 4: Run** the new file plus `tests/integration/test_auth_flow.py tests/integration/test_google_identity.py`. Expected: PASS.
- [ ] **Step 5: Commit:** `git commit -m "feat(auth): admin accounts cannot sign in to the public site"`

---

### Task 4: Admin app skeleton, settings and the network lock

**Files:**
- Modify: `apps/api/pyproject.toml` (add `"jinja2>=3.1",  # admin panel pages (row 62)` under Web); `apps/api/requirements.lock` and `requirements-dev.lock` via `make lock` (and the dev lock target the Makefile defines)
- Create: `apps/api/app/admin/__init__.py`, `config.py`, `netlock.py`, `db.py`, `main.py`, `templates/base.html`
- Test: `apps/api/tests/unit/test_admin_netlock.py`, `apps/api/tests/unit/test_admin_config.py`

**Interfaces:**
- Produces:
  - `app.admin.config.AdminSettings(BaseSettings)`, with `env_file=".env"` and `extra="ignore"`. Fields:
    - `admin_allowed_networks: str = ""`
    - `fortigate_lan_ip: str = ""`
    - `origin_cert_not_after: date | None = None`
    - `admin_status_dir: Path = Path("/var/log/perfect-day/status")`
    - `garage_admin_url: str = "http://garage:3903"`
    - `garage_admin_token: str = ""`
    - `admin_api_url: str = "http://api:8000"`
    - `admin_web_url: str = "http://web:3000"`
  - `get_admin_settings() -> AdminSettings`, cached with `lru_cache`.
  - `app.admin.netlock.parse_networks(value: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]`. It raises `ValueError` on a bad CIDR, and the app refuses to start.
  - `app.admin.netlock.client_allowed(host: str | None, allowed: list[...], refused_ip: str) -> bool`. `None` or an unparsable host → `False`. An IPv4-mapped IPv6 address is unwrapped with `.ipv4_mapped` first. An address equal to `refused_ip` → `False`.
  - `app.admin.netlock.NetworkLockMiddleware`: pure ASGI. It reads only `scope["client"]`, never a header, and answers `403 Forbidden` (text/plain) when the client isn't allowed. On every response it adds `Cache-Control: no-store`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `Content-Security-Policy: default-src 'self'; form-action 'self'; frame-ancestors 'none'`.
  - `app.admin.db.get_sync_session() -> Iterator[Session]`: a FastAPI dependency on a module-level engine from `get_settings().database_url_sync` with `pool_size=2`. It commits on success and rolls back on error.
  - `app.admin.main.create_admin_app() -> FastAPI` with `docs_url=None, redoc_url=None, openapi_url=None`, plus `app = create_admin_app()`. Also `templates = Jinja2Templates(directory=Path(__file__).parent / "templates")` in `app.admin.main`, or a small `app.admin.templating` module if that avoids an import cycle. Plus `GET /healthz` → `ok`.

- [ ] **Step 1: Write the failing tests.**
  - `test_admin_netlock.py`:
    - `test_allowed_inside_subnet`: `192.168.50.7` in `192.168.50.0/24`.
    - `test_refused_outside_subnet`: `10.0.0.5`.
    - `test_refused_fortigate_inside_subnet`: the refused IP is inside the subnet.
    - `test_ipv4_mapped_is_unwrapped`: `::ffff:192.168.50.7` is allowed, and `::ffff:<fortigate>` is refused.
    - `test_empty_setting_refuses_everyone`.
    - `test_none_host_refused`.
    - `test_parse_networks_rejects_garbage`.
    - `test_middleware_ignores_forwarded_headers`: an ASGI call with `client=("10.0.0.5", 1)` and headers `x-forwarded-for: 192.168.50.7` and `cf-connecting-ip: 192.168.50.7` gets 403.
    - `test_middleware_sets_no_store_and_csp`: an allowed client gets a 200 from `/healthz`, carrying all four headers.
  - `test_admin_config.py`:
    - `test_public_app_has_no_admin_routes`: `create_app()` from `app.main` has no route path starting with `/admin`, and no route path from `create_admin_app()` appears in it.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/unit/test_admin_netlock.py tests/unit/test_admin_config.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Add Jinja2:** edit pyproject, run `make lock` (Docker), reinstall the venv from the new dev lock, and confirm `jinja2` appears in both lock files.
- [ ] **Step 4: Implement** the files above. `base.html` has a plain layout, a sign-out form when signed in, and no external assets.
- [ ] **Step 5: Run** the tests. Expected: PASS. Also `make lint typecheck`. Expected: clean.
- [ ] **Step 6: Commit:** `git commit -m "feat(admin): admin app skeleton with a home-network lock"` (stage pyproject, both locks, `app/admin/`, the tests).

---

### Task 5: Sign-in, sessions, CSRF, lockout, asking again, audit

**Files:**
- Create: `apps/api/app/admin/sessions.py`, `apps/api/app/admin/audit.py`, `apps/api/app/admin/auth_routes.py`, `templates/login.html`, `templates/reauth.html`
- Modify: `apps/api/app/admin/main.py` (include the router; add a `require_admin` dependency)
- Test: `apps/api/tests/integration/test_admin_signin.py`, plus a fixture `admin_client` in `apps/api/tests/integration/conftest.py`

**Interfaces:**
- Produces, in `app.admin.sessions`:
  - Constants: `IDLE_SECONDS = 1800`, `ABSOLUTE_SECONDS = 28800`, `REAUTH_SECONDS = 900`, `MAX_FAILS = 5`, `FAIL_WINDOW_SECONDS = 900`, `LOCK_SECONDS = 900`, `COOKIE = "pd_admin"`, `LOGIN_COOKIE = "pd_admin_login"`.
  - `@dataclass class AdminSession: token_hash: str; user_id: uuid.UUID; csrf: str; created_at: datetime; last_seen: datetime; reauth_at: datetime`
  - `create_session(r: redis.Redis, user_id: uuid.UUID, now: datetime) -> tuple[str, AdminSession]`. It returns the raw token; `reauth_at = now`.
  - `load_session(r, token: str, now: datetime) -> AdminSession | None`. It gives `None` when the session is missing, idle longer than `IDLE_SECONDS`, or older than `ABSOLUTE_SECONDS` (and deletes the key). Otherwise it updates `last_seen` and resets the key's TTL to `IDLE_SECONDS`.
  - `end_session(r, token) -> None`
  - `mark_reauth(r, token, now) -> None`
  - `needs_reauth(s: AdminSession, now) -> bool`: `now - s.reauth_at > REAUTH_SECONDS`.
  - `is_locked(r, ip: str) -> bool`, `record_failure(r, ip) -> None`, `clear_failures(r, ip) -> None`. The 5th failure sets the key's TTL to `LOCK_SECONDS`. Earlier failures set it to `FAIL_WINDOW_SECONDS` on the first one.
  - `get_redis_sync() -> redis.Redis`, from `get_settings().redis_url`, cached.
- Produces, in `app.admin.audit`: `record(db: Session, admin_id: uuid.UUID, action: str, target_type: str | None = None, target_id: uuid.UUID | None = None, meta: dict | None = None) -> None`. It raises `ValueError` if any `meta` value is a str containing `@`, as a guard against emails. Also `recent(db, limit: int = 20) -> list[AuditLog]`, which filters `action LIKE 'admin.%'` and orders by `created_at` descending.
- Produces, in `app.admin.main`:
  - `require_admin(request) -> tuple[User, AdminSession]`. It redirects `303 /login` when there's no valid session or the user is no longer an active admin.
  - `check_csrf(form_value: str, s: AdminSession) -> None`, using `hmac.compare_digest`; it answers 403 on a mismatch.
  - `require_fresh_password(s, next_url) -> None`, which raises a `303` redirect to `/reauth?next=<next_url>` when `needs_reauth`. `next_url` must start with `/` and not `//`; otherwise `/` is used.
- Routes: `GET/POST /login`, `POST /logout`, `GET/POST /reauth`. Sign-in failure copy (one message for every failure): `Wrong email or password.` Lockout copy: `Too many tries. Try again in 15 minutes.` Audit action on success: `admin.session.sign_in`.

- [ ] **Step 1: Write the failing tests.** `admin_client` mirrors `client`: it builds `create_admin_app()` with an `ASGITransport(app, client=("192.168.50.7", 5000))` and env `ADMIN_ALLOWED_NETWORKS=192.168.50.0/24`, `FORTIGATE_LAN_IP=192.168.50.1`, plus the DB, Redis and Garage overrides. A helper `admin_sign_in(admin_client, email, password)` does GET `/login` (reading the login cookie and the form's `csrf`) and then POSTs. Tests:
  - `test_admin_signs_in_and_sees_home`: a 303 to `/`; the cookie has `httponly` and `samesite=strict`, without `secure`; an `admin.session.sign_in` audit row exists with `meta` null.
  - `test_non_admin_with_right_password_refused`: the same message as a wrong password, and no `pd_admin` cookie.
  - `test_pending_deletion_admin_refused`.
  - `test_five_failures_lock_the_address`: 5 wrong passwords, then the right one → the lockout copy, and the Redis TTL on `admin:login_fail:192.168.50.7` is between 1 and 900.
  - `test_login_without_csrf_refused`: 403.
  - `test_session_ends_after_idle`: create the session with `now` 31 minutes ago through `create_session` and `load_session` directly, and assert `None`.
  - `test_session_ends_after_8_hours_even_when_active`: `created_at` 8 h 1 m ago and `last_seen` 1 minute ago gives `None`.
  - `test_logout_kills_session`: after POST `/logout`, the old cookie gets a 303 to `/login`.
  - `test_reauth_redirect_keeps_only_local_next`: `next=//evil.example` falls back to `/`.
  - `test_audit_refuses_email_in_meta`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_admin_signin.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the modules and routes. For login CSRF, GET `/login` sets `LOGIN_COOKIE` (random, HttpOnly, SameSite=Strict) and puts the same value in the form; POST compares the two. Password checks use `verify_password` from `app.core.security`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit:** `git commit -m "feat(admin): password sign-in with server sessions, CSRF, lockout and re-asking"`

---

### Task 6: The `admin_status` table and the cards' logic

**Files:**
- Create: `apps/api/alembic/versions/0031_admin_status.py`, `apps/api/app/admin/cards.py`, `apps/api/app/admin/status_store.py`
- Modify: `apps/api/app/models/__init__.py` (add `AdminStatus`); `apps/api/tests/integration/conftest.py` (add `admin_status` to the TRUNCATE list)
- Test: `apps/api/tests/integration/test_migration_0031.py`, `apps/api/tests/unit/test_admin_cards.py`

**Interfaces:**
- Produces:
  - Model `AdminStatus`: `__tablename__ = "admin_status"`, `key: Text` primary key, `value: JSONB NOT NULL`, `updated_at: timestamptz NOT NULL server_default now()`.
  - `app.admin.status_store`:
    - `get_status(db: Session, key: str) -> dict | None`
    - `set_status(db: Session, key: str, value: dict, now: datetime) -> None` (upsert)
    - an async twin `set_status_async(db: AsyncSession, key, value, now) -> None` for the worker.
    - Keys: `OFFSITE = "offsite_copy"` (value `{"date": "YYYY-MM-DD"}`) and `MODEL_CHECK = "model_check"`.
  - `app.admin.cards`:
    - `State = Literal["ok", "warning", "problem"]`
    - `@dataclass class Card: title: str; state: State; as_of: datetime | None; lines: list[tuple[str, str]]; note: str | None = None`
    - `read_status_file(directory: Path, name: str) -> dict | None`: `None` when the file is missing, unreadable, not JSON, or not a JSON object.
    - `backups_card(status: dict | None, drill: dict | None, offsite: dict | None, now: datetime) -> Card`
    - `site_card(deploy: dict | None, probes: dict[str, bool] | None, cert_not_after: date | None, now: datetime) -> Card`. `probes` keys: `api`, `web`, `worker`, `beat`.
    - `storage_card(garage: GarageInfo | None, now) -> Card`
    - `scans_ai_card(stats: ScanAiStats | None, model_check: dict | None, now) -> Card`
    - `people_card(stats: PeopleStats | None, overdue: list[OverdueRow] | None, now) -> Card`
    - The input dataclasses, all in `cards.py` so `sources.py` imports them and nothing imports back:
      - `GarageInfo(healthy: bool, objects: int, bytes: int, disk_free: int, disk_total: int)`
      - `ScanAiStats(failed_scans_24h: int, partial_scans_24h: int, dropped_google_7d: int, ai_drafts_month: int, ai_failed_month: int)`
      - `PeopleStats(by_plan: dict[str, int], signups_7d: int, signups_30d: int, pending_deletion: int)`
      - `OverdueRow(kind: Literal["user", "diary"], id: uuid.UUID, label: str, due: datetime)`
    - A timestamp field that fails `datetime.fromisoformat`, or has the wrong type, makes the card **problem** with the note `Can't read <source>.`.
  - My calls for Andrew to check (noted in the PR):
    - A drill whose `result` is not `passed` is a **problem**.
    - The scans and AI card only ever warns, never shows a problem: any failed or partial scan in 24 hours, any dropped Google connection in 7 days, any failed AI draft this month, any model-check warning, or a model check older than 8 days or never run, is a **warning**.
    - Deploy `result` other than `ok` is a **problem**.

- [ ] **Step 1: Write the failing tests.** `test_migration_0031.py` uses the scratch-DB pattern of `test_migration_0030.py`: upgrade to 0031, insert a row and read it back, downgrade to 0030, and the table is gone. `test_admin_cards.py` uses a fixed `NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)`:
  - `test_backups_ok`: result `ok`, NAS success 10 h ago, a drill 30 days ago that passed, offsite 30 days ago → `ok`.
  - `test_backups_problem_no_nas_success_36h` (36 h 1 m ago).
  - `test_backups_problem_failed` and `test_backups_problem_nas_failed`.
  - `test_backups_warning_result_warning`.
  - `test_backups_warning_no_drill_90_days` (91 days, or no drill file) and `test_backups_warning_no_offsite_90_days` (91 days, or no row).
  - `test_backups_problem_when_status_missing`: `status=None` → `problem`, and the note mentions `backup-status.json`.
  - `test_backups_problem_on_bad_timestamp`: `last_nas_success: "yesterday"` → `problem`, no exception. Likewise for `last_nas_success: None` and `last_nas_success: 5`.
  - `test_read_status_file_half_written`: a file holding `{"result": "ok"` gives `None`, as does a file holding `[1,2]`.
  - `test_cert_warning_under_60_days` (59 days), `test_cert_problem_under_14_days` (13 days), `test_cert_problem_when_unset`.
  - `test_site_problem_when_any_probe_down` and `test_site_problem_when_deploy_failed`.
  - `test_storage_problem_unhealthy`, `test_storage_problem_under_10_percent` (9.9%), `test_storage_warning_under_20_percent` (19.9%), `test_storage_ok_at_25_percent`, `test_storage_problem_when_none`.
  - `test_people_problem_when_any_overdue` and `test_people_ok_with_no_overdue`.
  - `test_scans_ai_warning_cases`: a table-driven test over the warning conditions above, plus all-zero → `ok`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/unit/test_admin_cards.py tests/integration/test_migration_0031.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the migration (revision `"0031"`, down `"0030"`), the model, `status_store.py` and `cards.py`, with the thresholds from Global Constraints. Every card lists what it shows as `(label, value)` lines; the wording is the builder's.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit:** `git commit -m "feat(admin): admin_status table and the health cards' rules"`

---

### Task 7: Reading the sources, and the home page

**Files:**
- Create: `apps/api/app/admin/sources.py`, `apps/api/app/admin/pages.py`, `templates/home.html`
- Modify: `deploy/garage/garage.toml` (add an `[admin]` section with `api_bind_addr = "[::]:3903"`; the token comes from the environment); `apps/api/tests/integration/conftest.py` (`s3_server` exposes 3903 and sets `GARAGE_ADMIN_TOKEN`; `_S3Server.admin_url()` and `.admin_token`); `apps/api/app/workers/beat_tasks.py` and `celery_app.py` (the heartbeat); `apps/api/app/workers/model_check.py` (writes `MODEL_CHECK`)
- Test: `apps/api/tests/integration/test_admin_sources.py`, `apps/api/tests/integration/test_admin_home.py`, `apps/api/tests/integration/test_model_check_status.py`

**Interfaces:**
- Produces, in `app.admin.sources` (every network call has a 2.0 s timeout and returns its "down" value on any exception):
  - `garage_info(url: str, token: str, bucket: str) -> GarageInfo | None`. It uses Garage's v2 admin API with `Authorization: Bearer <token>`. Expected endpoints, to be confirmed against the Garage v2.5 admin API reference and proven by the test below:
    - `GET /v2/GetClusterHealth`: `status == "healthy"`.
    - `GET /v2/GetBucketInfo?globalAlias=<bucket>`: `objects` and `bytes`.
    - `GET /v2/GetClusterStatus`: the node's `dataPartition.available` and `.total`.
    If the names differ in v2.5, use the real ones and record a ruling.
  - `probe_http(url: str) -> bool`: a 2xx is up. It's used for `admin_api_url + "/readyz"` and `admin_web_url + "/"`.
  - `ping_worker() -> bool`: `celery_app.control.ping(timeout=2.0)` is non-empty.
  - `HEARTBEAT_KEY = "admin:beat_heartbeat"`; `beat_fresh(r: redis.Redis, now: datetime) -> bool`: the key holds an ISO time no older than 15 minutes.
  - `scan_ai_stats(db: Session, now: datetime) -> ScanAiStats`. "Month" means the UTC calendar month of `now`.
  - `people_stats(db, now) -> PeopleStats`. It leaves out `is_admin` accounts and emails matching `^smoke2?\+[0-9]+@example\.com$`. Pending means `deleted_at` set and `hard_delete_after > now`.
  - `overdue_deletes(db, now) -> list[OverdueRow]`: users and diaries whose `hard_delete_after < now - 2 h`. The label is the user's email or the diary's name.
  - `build_cards(db: Session, r: redis.Redis, settings: AdminSettings, now: datetime) -> list[Card]`, in the order Backups, Storage, Site, Scans and AI, People. Each source is read inside its own `try`, so one failure makes only that card **problem**. The database reads run in the request's thread (a `Session` is not thread-safe). Only the network probes (Garage, API, web, worker ping) run in a small `ThreadPoolExecutor`, so the page waits for the slowest probe, not their sum. Probe answers count as untrusted input.
- Produces, in workers:
  - Task `app.workers.beat_tasks.heartbeat`, which sets `HEARTBEAT_KEY` to `datetime.now(UTC).isoformat()` with a 1-day TTL, scheduled as `"admin-heartbeat": {"task": ..., "schedule": timedelta(minutes=5)}`.
  - `_check_anthropic_model` ends by calling `set_status_async(..., MODEL_CHECK, {"checked_at": iso, "configured": model, "warnings": [{"code": w.code, "model": w.model}...], "skipped": bool})`, where `skipped` means there was no API key. A failure to write is logged as `model_check_status_write_failed` and never raises.
- Routes: `GET /` (cards; the last 20 audit rows as action, target type, short target id and time; the offsite form) and `POST /offsite` (CSRF; sets `OFFSITE` to today's UTC date; audit `admin.offsite.record`).

- [ ] **Step 1: Write the failing tests.**
  - `test_admin_sources.py`:
    - `test_garage_info_reads_real_garage`: against the session Garage container, with one object put into `photos-test` → `healthy`, `objects >= 1`, `bytes > 0`, `disk_total > 0`.
    - `test_garage_info_none_with_bad_token`.
    - `test_probe_http_times_out`: point at a local socket that accepts and never answers, and assert `False` within 3 s.
    - `test_overdue_lists_user_3h_past_not_1h_past`: one user 3 h past and one 1 h past → only the first.
    - `test_overdue_lists_diary`.
    - `test_people_stats_excludes_admin_and_smoke`.
    - `test_scan_ai_stats_counts_window`: a failed scan 23 h ago is counted; one 25 h ago is not.
    - `test_beat_fresh_stale_after_15_minutes`.
  - `test_admin_home.py`:
    - `test_home_shows_five_cards_with_missing_status_files`: `ADMIN_STATUS_DIR` is an empty tmp dir → 200; the Backups card says problem and names the file.
    - `test_home_reads_backup_status_file`: write a good `backup-status.json` in the tmp dir → the Backups card isn't problem for that reason.
    - `test_offsite_button_records_today_and_audits`.
    - `test_home_requires_sign_in`: 303 to `/login`.
  - `test_model_check_status.py`: `test_model_check_writes_admin_status`. Patch `anthropic.AsyncAnthropic` with the fake models list from `tests/unit/test_model_check.py` and set `ANTHROPIC_API_KEY`; after `_check_anthropic_model()`, the `model_check` row has `warnings == []` and `skipped` false.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_admin_sources.py tests/integration/test_admin_home.py tests/integration/test_model_check_status.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** in this order: `garage.toml` `[admin]` and the fixture changes, then confirm `garage_info` against the real container, then the rest.
- [ ] **Step 4: Run** the tests plus `tests/unit tests/integration/test_object_backup.py`, because `garage.toml` changed. Expected: PASS.
- [ ] **Step 5: Commit:** `git commit -m "feat(admin): home page cards from status files, Garage, probes and the database; beat heartbeat; model check result"`

---

### Task 8: Compose, Caddy and the edge test

**Files:**
- Modify:
  - `docker-compose.yml`:
    - a new `admin` service (`build` like `api`; `env_file`; the same `environment` as worker plus `FORWARDED_ALLOW_IPS: "172.16.0.0/12"`, `GARAGE_ADMIN_TOKEN: ${GARAGE_ADMIN_TOKEN:-perfectday-dev-admin-token-000001}` and the storage env; `depends_on` postgres and redis healthy; `command: uvicorn app.admin.main:app --host 0.0.0.0 --port 8001 --workers 1`; volume `/var/log/perfect-day/status:/var/log/perfect-day/status:ro`; no `ports`);
    - `garage` gets the same `GARAGE_ADMIN_TOKEN` expression;
    - `edge` publishes `"8081:8081"` and depends on `admin`.
  - `docker-compose.dev.yml`: `admin` gets `ports: ["127.0.0.1:8081:8001"]`, both database URLs as `api` has them, `ADMIN_ALLOWED_NETWORKS: "127.0.0.0/8,172.16.0.0/12"`, and the volume `./deploy/dev-status:/var/log/perfect-day/status:ro`. This replaces the base mount by target path.
  - `docker-compose.test.yml`: the same override for `admin`, with the test database URLs.
  - Create `deploy/dev-status/.gitkeep`.
  - `deploy/caddy/Caddyfile.tmpl`:
    - a global `servers :8081 { }` block with a comment saying it trusts no forwarded header;
    - a `:8081 { reverse_proxy admin:8001 { header_up X-Forwarded-For {remote_host} } log { …same filter… } }` site block, with a comment that row 86 changes this.
  - `scripts/nuc/tests/edge-client-ip.test.sh`: the stand-in upstream also answers as `admin` on 8001; the edge also publishes `127.0.0.1:18081:8081`.
- Test: `scripts/nuc/tests/edge-client-ip.test.sh`

**Interfaces:**
- Consumes: `app.admin.main:app` (Task 4).
- Produces: the `admin` compose service name, which Task 10 adds to `APP_SERVICES`.

- [ ] **Step 1: Write the failing checks** in the edge test.
  - `admin listener passes the connection's own address`: a request to 18081 carrying `X-Forwarded-For: 203.0.113.9` and `CF-Connecting-IP: 203.0.113.9` → the upstream sees the Docker gateway's address, not `203.0.113.9`. Run this both with `FORTIGATE_LAN_IP` set to the gateway (the "from the FortiGate" case) and without it.
  - `public listener unchanged`: the existing checks still pass.
- [ ] **Step 2: Run** `bash scripts/nuc/tests/edge-client-ip.test.sh`. Expected: the new checks FAIL (no 8081 listener).
- [ ] **Step 3: Implement** the compose, Caddy and gitkeep changes.
- [ ] **Step 4: Run** the edge test (expected: all ok). Also run `docker compose -f docker-compose.yml -f docker-compose.dev.yml --profile dev up -d --build admin` and `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8081/login` (expected: `200`). Then `curl -s http://127.0.0.1:8081/` (expected: a 303 to `/login`). Then `make down`. Never run this while `make test-all` runs.
- [ ] **Step 5: Commit:** `git commit -m "feat(admin): admin compose service; Caddy :8081 listener that trusts no forwarded header"`

---

### Task 9: The actions

**Files:**
- Create: `apps/api/app/admin/action_routes.py`; templates `users.html`, `user_new.html`, `user_delete.html`, `diaries.html`, `diary_new.html`, `diary_delete.html`, `entries.html`, `entry_new.html`, `entry_delete.html`, `not_found.html`
- Test: `apps/api/tests/integration/test_admin_actions.py`

**Interfaces:**
- Consumes: `admin_ops` (Task 1), `require_admin` / `check_csrf` / `require_fresh_password` / `audit.record` (Task 5).
- Routes (all are `def`; every POST checks CSRF):
  - `GET /users`
  - `GET/POST /users/new` (email, password, tier). The public sign-up's 8-character rule applies. There's no admin option.
  - `POST /users/{id}/plan` (fresh password)
  - `POST /users/purge-smoke`
  - `GET /users/{id}/delete` shows `user_summary`. `POST /users/{id}/delete` takes `mode=soft|hard` and, for hard, `confirm`, which must equal the user's email case-insensitively. Fresh password required.
  - `GET /users/{id}/diaries`
  - `GET/POST /users/{id}/diaries/new`
  - `GET/POST /diaries/{id}/delete`. A hard delete's `confirm` must equal the diary name exactly.
  - `GET /diaries/{id}/entries` lists titles and dates, deleted ones marked.
  - `GET/POST /diaries/{id}/entries/new`
  - `GET/POST /entries/{id}/delete`. *My call:* a hard delete's `confirm` must equal the entry's date `YYYY-MM-DD`, since an entry has no email or name.
- Audit actions: `admin.user.create`, `admin.user.set_tier` (meta `{"from": old, "to": new}`), `admin.user.soft_delete`, `admin.user.hard_delete`, `admin.users.purge_smoke` (meta `{"deleted": n}`), `admin.diary.create`, `admin.diary.soft_delete`, `admin.diary.hard_delete`, `admin.entry.create`, `admin.entry.soft_delete`, `admin.entry.hard_delete`.
  - The hard-delete audit row is written and committed after `mark_*_for_hard_delete`, before `run_hard_delete`.
  - If `run_hard_delete` raises, the page says: `Marked for deletion, but removing it failed. The worker's hourly job will finish it; it shows under Overdue deletes if it doesn't.`
- A missing id, including one already hard-deleted, renders `not_found.html` with status 404.

- [ ] **Step 1: Write the failing tests** (`admin_client` signed in as an admin):
  - `test_user_hard_delete_removes_photos_from_storage`: a user with one stored photo (via `photo_helpers`) and an avatar. POST a hard delete with the right `confirm` → the user row is gone, `s3_client.list_objects_v2` under the user's prefix is empty, and an `admin.user.hard_delete` row exists whose `meta` holds no `@`.
  - `test_user_hard_delete_revokes_google`: following `test_account_deletion_google.py`'s pattern, the revoke call is made.
  - `test_hard_delete_wrong_confirm_refused`: the row stays.
  - `test_delete_needs_fresh_password_after_15_minutes`: set the session's `reauth_at` 16 minutes back in Redis → a 303 to `/reauth?next=/users/<id>/delete`; nothing is deleted.
  - `test_plan_change_needs_fresh_password` and `test_plan_change_audited_without_email`.
  - `test_delete_twice_shows_not_found`: hard delete, then POST the same form again → 404 page.
  - `test_soft_delete_user_cascades`: the user, diaries and entries all have `deleted_at` set.
  - `test_diary_hard_delete_confirm_is_name`.
  - `test_entry_list_escapes_html_title` and `test_diary_list_escapes_html_name`: the title `<script>alert(1)</script>` appears as `&lt;script&gt;`.
  - `test_create_user_form_has_no_admin_option`: the GET response doesn't contain `is_admin` or `admin` as a field name, and a POST with `is_admin=true` makes a non-admin.
  - `test_purge_smoke_from_panel`.
  - `test_post_without_csrf_refused`: 403, and nothing changes.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_admin_actions.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the routes and templates. Link the lists from `home.html` and `base.html`.
- [ ] **Step 4: Run** `.venv/bin/pytest tests/integration -q -k "admin or manage or hard_delete or auth"`. Expected: PASS.
- [ ] **Step 5: Commit:** `git commit -m "feat(admin): users, diaries and entries actions with typed confirmation, re-asking and audit"`

---

### Task 10: NUC scripts: status folder, NAS nights, drill and deploy status, settings, deploy and rollback

**Files:**
- Create: `scripts/nuc/lib/status.sh`, `scripts/nuc/tests/status.test.sh`
- Modify:
  - `scripts/nuc/lib/backup.sh`: source `status.sh`; set `PD_STATUS` to `${PD_STATUS_DIR}/backup-status.json`; `backup_sync_nas` sets the global `NAS_NIGHTS`; `backup_write_status` writes `nas_nights`.
  - `scripts/nuc/backup-run.sh`: call `status_dir_prepare`; the comment points at the new path.
  - `scripts/nuc/drill.sh`: write `drill-status.json`.
  - `scripts/nuc/lib/envfile.py`: add `ensure-value`.
  - `scripts/nuc/40-update.sh`
  - `scripts/nuc/50-rollback.sh`
  - `scripts/nuc/30-backup.sh`: the `cat` path.
  - `scripts/nuc/tests/backup.test.sh`, `envfile.test.sh`, `rollback-guard.test.sh` (only if it lists services)
- Test: those shell tests

**Interfaces:**
- Produces, in `scripts/nuc/lib/status.sh` (paths come from the environment, as `backup.sh` does):
  - `PD_STATUS_DIR="${PD_LOG_DIR}/status"`
  - `status_dir_prepare`: `mkdir -p` with mode 0700. If `${PD_LOG_DIR}/backup-status.json` is a regular file, it moves it into the folder. It then makes `${PD_LOG_DIR}/backup-status.json` a symlink to `status/backup-status.json` (relative). It can be run any number of times.
  - `status_write_json <name> <json>`: validates with `jq -e .`, writes a mktemp file in the folder with mode 0600, then `mv`s it into place.
- `backup_write_status` adds `nas_nights: (if $nas_nights == "" then $prev.nas_nights else ($nas_nights|tonumber) end)`. `backup_sync_nas` sets `NAS_NIGHTS` to the number of dated folders the NAS holds after its deletes. With `--no-delete` or a retention skip, it's the count it listed. On an rsync failure it stays unset.
- `drill.sh` writes `drill-status.json` as `{"finished_at": <UTC ISO>, "night": "<DATE>", "result": "passed"|"failed", "reasons": [...]}` on both the pass and the fail path. It uses an EXIT trap chained into the existing `teardown` trap, so a crash writes `failed` with the reason `stopped before finishing`.
- `envfile.py ensure-value <file> <KEY> <value>` adds `KEY=value` only when KEY is absent. It prints nothing about the value.
- `40-update.sh`:
  - After the existing `ensure GARAGE_RPC_SECRET`:
    - `ensure GARAGE_ADMIN_TOKEN hex32`;
    - `ensure-value ORIGIN_CERT_NOT_AFTER 2027-11-16`;
    - `ensure-value ADMIN_ALLOWED_NETWORKS "$(pd_lan_subnet)"`. Here `pd_lan_subnet` (in `status.sh`) takes the default route's interface, then its IPv4 CIDR via `ip -o -4 addr show dev`, then `python3 -c` `ipaddress.ip_interface(...).network`. If it can't work one out, it writes nothing and warns that the panel will refuse everyone until it's set.
  - Then `status_dir_prepare`.
  - `APP_SERVICES="api worker beat web admin"`.
  - In step 3, a service with no running container that is `admin` is tagged from the running `api` container's image (same image, older code), with a log line. Any other missing service stays an error.
  - An EXIT trap `deploy_finish` writes `deploy-status.json` as `{"commit": NEW_SHA or "", "finished_at": ..., "result": "ok"|"failed"}`, with `ok` only when the script reaches its end with exit 0.
  - After the smoke test: `curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://$(pd_lan_ip):8081/login"` must give `200`. Otherwise it prints `WARNING: the admin panel did not answer on :8081` and exits 1. *My call:* the address is the NUC's LAN address, not 127.0.0.1, because a request from the host to a published port on 127.0.0.1 can arrive from Docker's gateway, which the lock refuses.
- `50-rollback.sh`: `APP_SERVICES` gains `admin`. Rolling back past this release starts `admin` from an image without `app.admin`, so it fails to start; the rollback carries on. Say so in a comment.

- [ ] **Step 1: Write the failing tests.**
  - `status.test.sh`:
    - `prepare moves an old file and links it`: an old regular file at `$PD_LOG_DIR/backup-status.json` ends up inside `status/`, the old path is a symlink, and `jq` reads through it.
    - `prepare twice is harmless`.
    - `write_json refuses bad json`.
    - `write_json is atomic and 0600`.
    - `lan subnet from a fake ip`: put a stub `ip` on PATH printing a default route via `eth9` and `eth9 inet 10.20.30.40/24` → `10.20.30.0/24`.
  - `backup.test.sh`: `status records nas_nights` (with the existing fake NAS holding 3 nights after pruning → `.nas_nights == 3`), and the existing status checks now read `${PD_LOG_DIR}/status/backup-status.json`.
  - `envfile.test.sh`: `ensure-value adds when absent`, and `ensure-value keeps existing value`.
- [ ] **Step 2: Run** `make test-scripts`. Expected: the new checks FAIL.
- [ ] **Step 3: Implement** the files above. Then `shellcheck` every changed script. Expected: clean.
- [ ] **Step 4: Run** `make test-scripts`. Expected: all pass.
- [ ] **Step 5: Commit:** `git commit -m "feat(nuc): status folder for the admin panel; NAS nights, drill and deploy status; admin settings and smoke check in deploys"`

---

### Task 11: Docs, tracker, and the full checks

**Files:**
- Modify:
  - `scripts/ADMIN_CLI.md`: `users make-admin`, and that the panel does the same.
  - `deploy/nuc-ops.md`: a new section, "Admin panel". Make the account with `sudo ./scripts/admin.sh users make-admin --email …`; open `http://<NUC address>:8081`; it works only on the home network; what each card means and the thresholds; check `ADMIN_ALLOWED_NETWORKS` with `envfile.py get`; the status folder.
  - `deploy/nuc.md` line 91: point it at the panel and the new path.
  - `deploy/cloudflare.md`: at renewal, `sudo python3 scripts/nuc/lib/envfile.py set /etc/perfect-day/app.env ORIGIN_CERT_NOT_AFTER <date>`, then restart `admin`.
  - `CLAUDE.md`: the status path in "NUC operations".
  - `docs/superpowers/specs/2026-11-18-nuc-backups-design.md`: a one-line note on the new path.
  - `POC_PHASE2_TODO.md`: set row 62's status to "built, not deployed" with the PR number once it exists.

- [ ] **Step 1:** Write the docs. Run `grep -rn "perfect-day/backup-status.json" --include=*.md --include=*.sh .`. Expected: every hit either names the symlink on purpose or has been changed.
- [ ] **Step 2: Run** `make test-all` with `COMPOSE_PROJECT_NAME`, `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` and `GEMINI_API_KEY` unset, output to a log file. Expected: `All checks passed.`
- [ ] **Step 3:** Run the dev-stack check after test-all, never during it: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, then `curl` `http://127.0.0.1:8081/login` (expected: `200`), then `make down`.
- [ ] **Step 4: Commit:** `git commit -m "docs(row-62): admin panel runbook, CLI, renewal step, status path"`

---

## After the plan (not tasks: each needs Andrew's OK)

1. Final whole-branch review on the most capable model. Then open the PR, with the list of my calls and the deferred minors in its body. Wait for CI 12/12 on the head commit, then merge with `--match-head-commit`.
2. **Deploy, with Andrew's OK:**
   - check the clock against the 11:00 UTC backup;
   - dump with `umask 077` to `/var/backups/perfect-day/`;
   - run `sudo ./scripts/nuc/40-update.sh`;
   - note the `admin` container's memory (`docker stats --no-stream`) in the PR.
3. **On the NUC, with Andrew:** `sudo ./scripts/admin.sh users make-admin --email <his choice>`. He types the password himself, and it never passes through chat.
4. **The spec's Verify list, item by item:**
   - from his phone on Wi-Fi, and from mobile data;
   - a non-admin refused, and the admin refused on the public site;
   - 5 wrong passwords lock the address;
   - 403 from outside the allowed networks, and for spoofed headers (from a container on another network);
   - an overdue user 3 hours past is listed (a throwaway account);
   - renaming `backup-status.json` makes the card show problem;
   - hard-deleting a throwaway account from the panel removes its Garage objects;
   - every `admin.sh` command still works;
   - no `/admin` on the public names.
