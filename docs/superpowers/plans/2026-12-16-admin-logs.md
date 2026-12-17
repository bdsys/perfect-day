# Admin Logs and Needs Attention Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Collect Perfect Day's container logs and the NUC's own lines into a logs database with Fluent Bit, show them on an admin Logs page filtered by severity, and list every problem, with since when, at the top of the admin home page.

**Architecture:** Our containers use Docker's `fluentd` log driver to send lines to a Fluent Bit service (`logs`), which also reads the NUC journal. A Lua filter keeps only our lines, sets `service` and `severity`, and Fluent Bit's `pgsql` output stores them in `perfectday_logs`. A daily Celery task prunes by `LOG_RETENTION_DAYS`. The admin app reads the logs database and runs a 60-second health watcher that records when each item changed state.

**Tech Stack:** Fluent Bit 5.2.2 (Lua filter, `forward` + `systemd` inputs, `pgsql` output), Docker Compose, PostgreSQL 16, FastAPI + Jinja (admin), Celery beat, Redis, bash script tests, pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-admin-logs-design.md`

## Global Constraints

- Image `cr.fluentbit.io/fluent/fluent-bit:5.2.2`, pinned by digest `sha256:eea52a2acac36efb36a1c19b14adce3b739ac2fe75aaa1a2cb6947a314db4caa` (pulled 2026-12-16).
- Severities, exactly: `critical`, `error`, `warning`, `info`, `debug`.
- Logs database `perfectday_logs`, table `log_lines (tag TEXT, time TIMESTAMP WITHOUT TIME ZONE, data JSONB)`, times in UTC. Roles `pd_log_writer`, `pd_log_reader`, `pd_log_pruner`; the app's role gets nothing there.
- `LOG_RETENTION_DAYS` default **90**; values below 1 are refused, logged, and 90 is used.
- Fluent Bit listens on `127.0.0.1:24224` only. App lines never reach the NUC journal.
- Production-only: everything Fluent Bit-related lives in `docker-compose.nuc.yml`; `docker-compose.yml`, dev and CI keep `json-file`.
- Admin Logs page defaults: severity critical + error, last 24 hours, newest first, 100 lines a page.
- No new setting is ever written by re-running `10-secrets.sh`; `40-update.sh` adds them with `envfile.py ensure` / `ensure-value`.

## Review Focus

- A Celery line `[… WARNING/ForkPoolWorker-1] {"level": "info", …}` must be `info`; an unrecognised stderr line must be `info`, not `error`.
- A journal line from a unit that isn't on the list (another service on the shared NUC) must never be stored.
- `LOG_RETENTION_DAYS` of `0`, `-3` or `abc` must not delete everything.
- A Logs page message containing `<script>` must show as text.
- The health watcher must not run twice (two admin processes) and must keep a "since" time across page loads and admin restarts (Redis), and the home page must still render when the logs database or Redis is down.

---

### Task 1: The Lua filter and Fluent Bit config

**Files:** Create `deploy/fluent-bit/fluent-bit.yaml`, `deploy/fluent-bit/perfect-day.lua`, `scripts/nuc/tests/fluent-bit-filter.test.sh`.

**Interfaces:**
- Produces: Lua function `pd_filter(tag, timestamp, record)` returning `-1` (drop) or `2, timestamp, record` with `record.service`, `record.severity`, `record.message` set and unneeded journal fields removed. Config with inputs `forward` (listen 0.0.0.0:24224 inside the container) and `systemd` (path `/var/log/journal`, `db /fluent-bit/state/journal.db`, `read_from_tail on`), filter `lua`, output `pgsql` (host `postgres`, database `perfectday_logs`, table `log_lines`, user `pd_log_writer`, password `${LOGS_WRITER_PASSWORD}`, `connection_options -c timezone=UTC`), `storage.type filesystem` under `/fluent-bit/state/buffer`.

- [ ] Write `fluent-bit-filter.test.sh`: runs the pinned image with the Lua script, one `dummy` input per sample record (`samples 1`) and `stdout` `json_lines`, and asserts `service`/`severity` per sample (or that it was dropped):
  - forward, `container_name=/perfect-day-worker-1`, `log=[… WARNING/ForkPoolWorker-1] {"level": "info", "event": "x"}` → `worker`/`info`
  - forward api `{"level": "error", …}` → `api`/`error`; `"critical"` → `critical`
  - forward api `source=stderr`, `log=INFO:     172.18.0.5:0 - "GET /readyz HTTP/1.1" 200 OK` → `info`
  - forward edge Caddy `{"level":"warn"}` → `warning`; `"fatal"` → `critical`
  - forward postgres `… ERROR:  duplicate key` → `error`; `FATAL:` → `critical`; `LOG:` → `info`
  - forward redis `1:M 16 Dec 2026 # WARNING overcommit` → `warning`
  - forward garage `… ERROR garage_api` → `error`
  - forward web `▲ Next.js 16` → `info`
  - journal `_TRANSPORT=kernel PRIORITY=3` → `nuc:kernel`/`error`; `_SYSTEMD_UNIT=docker.service PRIORITY=4` → `nuc:docker.service`/`warning`
  - journal `_SYSTEMD_UNIT=tailscaled.service` → dropped; forward `container_name=/other-app-1` → dropped
- [ ] Run it: FAIL (no script). Add the test to nothing else: `make test-scripts` finds it.
- [ ] Write the Lua and the config. The kept system units are listed in one Lua table at the top: the units in `scripts/nuc/` (`grep -h '\.service\|\.timer' scripts/nuc/*.sh`) plus `docker.service`, `containerd.service`.
- [ ] Run: PASS. Commit.

### Task 2: The logs database and its roles

**Files:** Create `deploy/logs/setup.sql`, `scripts/nuc/lib/logs-db.sh` (`pd_logs_db_setup`), `scripts/nuc/tests/logs-db.test.sh`.

**Interfaces:**
- Consumes: Task 1's config and Lua.
- Produces: `pd_logs_db_setup` (idempotent; reads `LOGS_WRITER_PASSWORD`, `LOGS_READER_PASSWORD`, `LOGS_PRUNER_PASSWORD` from the env file; runs `setup.sql` through `pd_compose exec -T postgres psql -U "$POSTGRES_USER" -v writer_pw=… …`). The SQL creates the database if missing (`\gexec`), the three roles with passwords (re-set every run), `log_lines` with indexes on `time`, `((data->>'severity'), time)`, `((data->>'service'), time)`, and grants: writer INSERT (and whatever Task 2's test shows the `pgsql` plugin needs), reader SELECT, pruner SELECT + DELETE; `REVOKE CONNECT … FROM PUBLIC`.

- [ ] Write `logs-db.test.sh` against a throwaway `postgres:16-alpine` container: run the setup twice (second run changes nothing and fails nothing); run the pinned Fluent Bit with a `dummy` record through Task 1's Lua and the `pgsql` output as `pd_log_writer`; assert one row with `data->>'severity'`; reader can SELECT and cannot INSERT/DELETE; pruner can DELETE and cannot INSERT; writer cannot DELETE; the database owner role used by the app cannot CONNECT as a non-superuser app role (create one in the test to stand for it).
- [ ] Run: FAIL. Write the SQL and the shell function. Run: PASS. If the plugin insists on creating the table, record what it needs as a ledger ruling and grant the minimum.
- [ ] Commit.

### Task 3: Production compose and the deploy

**Files:** Create `docker-compose.nuc.yml`, `scripts/nuc/tests/compose-nuc.test.sh`. Modify `scripts/nuc/40-update.sh`, `scripts/nuc/10-secrets.sh` (template: the new settings for fresh installs), `scripts/nuc/20-deploy.sh` (fresh install calls `pd_logs_db_setup`).

**Interfaces:**
- Consumes: `pd_logs_db_setup` (Task 2), the config files (Task 1).
- Produces: env settings `COMPOSE_FILE=docker-compose.yml:docker-compose.nuc.yml` (compose reads it from the deploy dir's `.env`, the symlink to `app.env`, so every `docker compose` call in the scripts picks up the override), `LOGS_WRITER_PASSWORD`, `LOGS_READER_PASSWORD`, `LOGS_PRUNER_PASSWORD` (hex32), `LOG_RETENTION_DAYS=90`. Container env: admin `LOGS_DATABASE_URL=postgresql://pd_log_reader:${LOGS_READER_PASSWORD}@postgres:5432/perfectday_logs`; worker `LOGS_PRUNE_DATABASE_URL=postgresql://pd_log_pruner:${LOGS_PRUNER_PASSWORD}@postgres:5432/perfectday_logs`; logs `LOGS_WRITER_PASSWORD` only (never the whole `app.env`).

- [ ] Write `compose-nuc.test.sh`: `docker compose -f docker-compose.yml -f docker-compose.nuc.yml --profile nuc config` gives the `fluentd` driver with `fluentd-address 127.0.0.1:24224`, `fluentd-async true`, `tag perfect-day/{{.Name}}` for api, worker, beat, web, admin, edge, postgres, redis, garage, cloudflare-ddns; `logs` has `json-file` with `max-size`, port `127.0.0.1:24224:24224`, the image digest, read-only `/var/log/journal` and `/etc/machine-id`, and no `env_file`; `docker compose -f docker-compose.yml -f docker-compose.dev.yml config` has no `fluentd` and no `logs` service. And `40-update.sh` calls `envfile.py ensure-value … COMPOSE_FILE` before its first `docker compose` call, and `pd_logs_db_setup` after postgres is up and before the app services are recreated.
- [ ] Run: FAIL. Write the override and the script changes. First-deploy switch: when `docker inspect -f '{{.HostConfig.LogConfig.Type}}' perfect-day-postgres-1` isn't `fluentd`, `40-update.sh` brings `logs` up first, then recreates postgres, redis and garage (after its usual database dump), and says so in its output.
- [ ] Run: PASS. Commit.

### Task 4: Pruning

**Files:** Create `apps/api/app/workers/log_retention.py`, `apps/api/tests/unit/test_log_retention.py`, `apps/api/tests/integration/test_log_retention.py`. Modify `apps/api/app/core/config.py`, `apps/api/app/workers/celery_app.py`.

**Interfaces:**
- Produces: settings `log_retention_days: int = 90`, `logs_prune_database_url: str = ""`; `retention_days(value: int) -> int`; `prune_logs_once(url: str, days: int, now: datetime, batch: int = 5000) -> int` (rows deleted, in batches by `ctid`); Celery task `app.workers.log_retention.prune_logs`, a no-op returning 0 with a log line when the URL is empty; beat entry `prune-logs`, `crontab(minute=30, hour=4)`.

- [ ] Unit tests: `retention_days(90) == 90`, `(1) == 1`, `(0) == 90`, `(-3) == 90`.
- [ ] Integration test (scratch database on the test Postgres container, `log_lines` created by the test): rows at 1, 89, 91 and 400 days old; `prune_logs_once(..., days=90)` deletes 2 and keeps the 1- and 89-day rows; `days=1` keeps only today's; batch 1 still deletes all due rows.
- [ ] Run: FAIL. Implement. Run: PASS. Commit.

### Task 5: The Logs page

**Files:** Create `apps/api/app/admin/logs.py`, `apps/api/app/admin/templates/logs.html`, `apps/api/tests/integration/test_admin_logs.py`. Modify `apps/api/app/admin/config.py` (`logs_database_url: str = ""`), `apps/api/app/admin/main.py` (router), `apps/api/app/admin/templates/base.html` (nav link "Logs"), `apps/api/app/admin/static/` (styles).

**Interfaces:**
- Produces: `LogFilter(severities: tuple[str, ...], services: tuple[str, ...], since: timedelta | None, before: datetime | None)` with `LogFilter.from_query(params) -> LogFilter` (unknown values ignored; default critical + error, 24 hours); `query_lines(engine, f, limit=100) -> list[LogLine]`; `LogLine(time, service, severity, message)`; `error_count(engine, since: timedelta) -> int`; `newest_line_time(engine) -> datetime | None`; `logs_engine() -> Engine | None` (None when the URL is empty). Route `GET /logs`.

- [ ] Integration tests with a seeded scratch logs database: default view shows critical and error from the last 24 hours only, newest first; `?severity=warning` shows warnings; `?service=worker`; `?since=7d`; "Older" link pages by time; a message `<script>alert(1)</script>` appears escaped; no `LOGS_DATABASE_URL` → "Logs aren't collected here"; logs database down → the page says it can't read the logs and returns 200; signed-out → login redirect.
- [ ] Run: FAIL. Implement. Run: PASS. Commit.

### Task 6: Needs attention

**Files:** Create `apps/api/app/admin/health_watch.py`, `apps/api/tests/unit/test_health_watch.py`, `apps/api/tests/integration/test_admin_attention.py`. Modify `apps/api/app/admin/main.py` (start the watcher in a lifespan, unless `admin_health_watch: bool = True` is False; tests set it False), `apps/api/app/admin/pages.py`, `apps/api/app/admin/templates/home.html`.

**Interfaces:**
- Consumes: `build_cards` (`app/admin/sources.py`), `error_count`, `newest_line_time` (Task 5).
- Produces: `items_from_cards(cards: list[Card]) -> dict[str, tuple[State, str]]` (one item per card, and for Site one per service line: `site:worker` etc.; value = state and a short reason); `record(r: redis.Redis, items, now) -> dict[str, datetime]` (hash `admin:health`: state and since per item; since changes only when the state changes); `attention(cards, since: dict[str, datetime], errors_last_hour: int | None, newest_log: datetime | None, now) -> list[Attention]`; `Attention(text: str, since: datetime | None, link: str | None)`; the loop `run_forever(stop: threading.Event)` holding Redis lock `admin:health_watch:lock` (SET NX EX 90) every 60 s.

- [ ] Unit tests: a state change sets since; the same state keeps it; worker down shows "Site: Worker down" with its since; 3 errors → "3 errors in the last hour" linking to `/logs?since=1h`; newest log 20 minutes old → "No new log lines for 20 min"; logs unreadable (`None` count) → "Can't read the logs"; all ok → empty list.
- [ ] Integration tests: the home page shows the box above the cards with "All good" when nothing is wrong; with the worker probe failing it lists the worker with a since time; a second `record` call by another holder of the lock doesn't run (lock held); Redis down → the home page still renders, without since times.
- [ ] Run: FAIL. Implement. Run: PASS. Commit.

### Task 7: Docs and tracker

**Files:** `design/08-security-privacy.md` (new § Collected logs: what, 90 days by `LOG_RETENTION_DAYS`, readers, not backed up, app lines never in the journal), `deploy/nuc-ops.md` (§ B-Logs: change retention, restart Fluent Bit, check it, what the first deploy restarts), `design/observability.md` (logs stay on the NUC; Grafana Cloud plan dropped for logs), `design/02-data-model.md` (the logs database, apart from the app's), `CLAUDE.md` NUC operations (one line), `POC_PHASE2_TODO.md` row 115 built.

- [ ] Write them. Commit.

### Task 8: Ship (after `make test-all`, the dev-stack check, CI, merge)

- [ ] Before deploy: `pg_dump` to `/var/backups/perfect-day/` (`sudo sh -c 'umask 077; …'`).
- [ ] `sudo ./scripts/nuc/40-update.sh`; it reports recreating postgres, redis and garage.
- [ ] Verify (spec § Verification): drivers via `docker inspect`; `journalctl CONTAINER_NAME=perfect-day-api-1 --since -10min` empty; a test error line written to `/proc/1/fd/1` in the API container shows on `/logs` as `api`/`error` within a minute; Needs attention lists a stopped worker with its time (stop it for a minute with `docker compose stop worker`, then start it); `docker stats` for `logs`; no unlisted unit in `perfectday_logs`; tonight's backup still dumps only the app database.
