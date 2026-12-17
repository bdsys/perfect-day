# Admin panel: logs with a severity filter, and problems at the top (tracker row 115)

Andrew, 2026-12-16. Approach chosen by Andrew: a log collector filing lines into a database (Fluent Bit), "because it makes it so we can scale horizontally one day when we outgrow the NUC". Retention: Andrew first agreed to 14 days ("make this variable so we can change it as needed"), then set it to **90 days** ("That should be 90 days / 3 months"). Andrew approved the design 2026-12-16, including the one-time restart of the database, cache and photo store.

## Why

The admin panel (row 62, `http://<NUC>:8081`, home network only) is where Andrew checks the app's health. Two gaps:

1. **Problems hide.** The home page is six cards in a fixed order (Backups, Storage, Site, Scans and AI, Local AI, People, `build_cards` in `apps/api/app/admin/sources.py`). The worker is one line inside Site, the third card. On 2026-12-16 the worker showed "down" and Andrew had to scroll to find it. Cards show only the current state, so a restart during a deploy (the row 114 deploy at 21:08 UTC restarted it) looks the same as an outage.
2. **Logs are out of reach.** App containers log to Docker's per-container files, which a deploy deletes with the container. Row 74 copies them to root-only gzip files for 14 days, so "what happened yesterday" means unzipping files over SSH. The NUC's own logs (kernel, Docker, backups, watchdog) are in journald. The database, cache and photo store's Docker logs have no size limit (photo storage: 82 MB in 9 days).

Core goal (design/00-vision.md): a diary that works without being touched depends on Andrew noticing and fixing faults quickly. This serves that; it costs a few MB of memory and some database writes on the shared NUC.

**Promise to families:** not touched. Logs stay on the NUC; nothing new is sent anywhere. Logs already hold what design/08 § Kept container logs lists (visitors' IP addresses, account and entry ids); this keeps the same content, readable by the admin panel, for 90 days by default. No public page promises a retention period (checked `/ai`); `design/08-security-privacy.md` gets a "Collected logs" section saying 90 days, who can read them, and that they are not backed up.

## Goals

- **Logs page** (`/logs`): app logs and the NUC's system logs together, newest first.
  - Opens filtered to **Critical and Error** (Andrew: "the default filter show critical/high priority logs"). Warning, Info and Debug are a click away.
  - Filters: severity (one or more), service, time range.
- **"Needs attention" at the top of the home page:** every red or amber item, what is wrong, and **since when** ("Worker down since 21:08 UTC (3 min)"); "N errors in the last hour" linking to `/logs` already filtered. "All good" when nothing is wrong. The cards stay below.
- **Retention:** 90 days by default, set by `LOG_RETENTION_DAYS` in `/etc/perfect-day/app.env`; changing it needs no code change.
- **Grows past one machine:** every future host runs the same collector, pointed at the same logs database.

## Non-goals

- Email or phone alerts (email isn't set up; row 49 waits on it).
- A search box (added later if filters aren't enough).
- Retiring row 74's deploy-time copies (later, once this has run for a while).
- The admin makeover (row 96).
- Changing the NUC's journald settings (the box is shared; journald already caps its own size).

## Anti-goals (a failure even if it works)

- Logs leaving the house, to Grafana Cloud or anywhere else (`design/observability.md`'s old plan).
- The admin container getting the Docker socket or reading the NUC's whole journal itself.
- Other services' logs on the shared NUC ending up in our database.
- Logs filling the disk, or the logs database slowing the app's database.
- App log lines kept anywhere longer than the retention setting, or readable by more than root and the admin panel: in particular not in the NUC's journal, which keeps about 7 months and which the `adm` group (Andrew's account) reads without sudo (checked 2026-12-16).
- The dev stack or CI breaking on a machine without journald.

## Approaches considered

1. **Everything in journald, the admin panel reads it.** Fewest parts; logs survive deploys. Rejected by Andrew: per-host, so it doesn't grow past the NUC.
2. **The admin panel reads Docker's files.** Two sources, Docker's internal layout, files deleted with the container. Messiest.
3. **A collector filing lines into a database (chosen).** Fluent Bit over Vector: Fluent Bit is a CNCF graduated project ([fluentbit.io](https://fluentbit.io/)), Vector is Datadog's, its PostgreSQL output is beta ([docs](https://vector.dev/docs/reference/configuration/sinks/postgres/)), and its Docker input needs the Docker socket ([docs](https://vector.dev/docs/reference/configuration/sources/docker_logs/)). Loki and Grafana: rejected (heavy, separate screens).

## Design

### How a line gets to the page

```
our containers --(Docker fluentd driver)--> Fluent Bit forward input --+
NUC journal (kernel, Docker, backups, watchdog) --(systemd input)----+--> Lua: service + severity
                                                                            --> PostgreSQL `perfectday_logs` --> admin /logs
```

1. **Our containers send their logs straight to Fluent Bit** with Docker's `fluentd` log driver (Fluent Bit's `forward` input speaks the same protocol), **on the NUC only**. App lines never enter the NUC's journal (anti-goals).
   - Driver options: `fluentd-address` the loopback port Fluent Bit listens on (127.0.0.1:24224, published on loopback only), `fluentd-async: "true"` so a container still starts and runs while Fluent Bit is down, and `tag: perfect-day/{{.Name}}`. Each record carries `container_name`, `container_id`, `source` (stdout/stderr) and `log`. Buffer limits and what is dropped while Fluent Bit is down are the builder's to read from Docker's fluentd driver docs.
   - `docker logs` keeps working through Docker's local cache (dual logging, Docker 20.10+; the NUC runs 29.1.3): root-only, size-capped, deleted with the container, as today. The builder confirms the cache's size settings.
   - Services: api, worker, beat, web, admin, edge, postgres, redis, garage, cloudflare-ddns. Fluent Bit itself keeps `json-file` with a size cap (it can't log to itself).
   - **Dev and CI keep `json-file`.** Production uses `docker-compose.yml` with `--profile nuc` and no override today (`scripts/nuc/40-update.sh`), while dev and test add their own overrides to the same file. So the logging settings go in a production-only override (e.g. `docker-compose.nuc.yml`) that every NUC script uses. How the scripts pick it up is the builder's call.
   - **The cost of skipping the journal:** the journal would have held lines safely while Fluent Bit restarts. Now Docker holds them in memory (async) and Fluent Bit keeps its own filesystem buffer (`storage.type filesystem`) for when the logs database is down. A long Fluent Bit outage can lose lines; the home page's "No new log lines" item shows it.
2. **Fluent Bit** (`cr.fluentbit.io/fluent/fluent-bit:5.2.2`, pinned by digest) runs as a new service `logs` in the `nuc` profile.
   - The official image includes the `systemd` input, the `lua` filter and the `pgsql` output (checked 2026-12-16 with `fluent-bit --help`).
   - Inputs: `forward` (our containers) and `systemd` (the NUC's own lines). Mounts read-only: `/var/log/journal`, `/etc/machine-id`; a small volume for its journal cursor (`db`) and its filesystem buffer.
   - The `systemd` input reads the whole journal; the Lua filter drops everything that isn't on the list below before anything is stored (anti-goal: other services' logs).
   - Kept from the journal: the kernel (`_TRANSPORT=kernel`), and these units: `docker.service`, `containerd.service`, the backup, watchdog and LLM gateway units (`perfect-day-*`), `cron.service` lines that mention perfect-day. The builder lists the exact unit names from `scripts/nuc/`.
   - Memory: about 4 MiB measured locally with a test input at 50 lines a second and a Lua filter; to be measured on the NUC with the real input.
3. **The Lua filter sets two fields on every kept line**:
   - `service`: the container's compose service name (`api`, `worker`, …, from `container_name`), or `nuc:<unit>` / `nuc:kernel`.
   - `severity`: one of `critical`, `error`, `warning`, `info`, `debug`, read from the line itself, in this order:
     - JSON lines with `level` (our structlog: debug/info/warning/error/critical; Caddy: debug/info/warn/error/panic/fatal → critical).
     - Celery's plain lines `[time: LEVEL/Process]`, **only when the message isn't JSON**: Celery prints our structlog lines under `WARNING/ForkPoolWorker` even when they are `"level": "info"`.
     - uvicorn (`INFO:` / `ERROR:` prefixes), PostgreSQL (`LOG`, `WARNING`, `ERROR`, `FATAL`, `PANIC`), Redis (`#` warning, `*`/`.`/`-` info/debug), Garage (Rust `INFO`/`WARN`/`ERROR`), Next.js (unrecognised → info).
     - System lines: journald `PRIORITY` (0–2 critical, 3 error, 4 warning, 5–6 info, 7 debug).
     - A container line with no recognisable level is `info`, never `error` for `source: stderr`: uvicorn and others write ordinary lines to stderr.
   - It also keeps `message` and the fields the page shows; journal fields not needed are dropped to save space.
4. **The logs database `perfectday_logs`**, on the existing PostgreSQL container, separate from the app's database:
   - Not in the nightly backup: `scripts/nuc/lib/backup.sh:136` dumps `$POSTGRES_DB` only.
   - Size at 90 days: the app and edge wrote about 2.6 MB a day on 2026-12-16 and the photo store about 9 MB a day (82 MB in 9 days); with JSONB and indexes, roughly 2–3 GB at 90 days, against 313 GB free. The builder measures the real daily growth in the first week; if the photo store's info lines dominate, keeping only its warnings and errors is the builder's call.
   - Fluent Bit's `pgsql` output writes rows `tag TEXT, time TIMESTAMP WITHOUT TIMEZONE, data JSONB` ([docs](https://docs.fluentbit.io/manual/pipeline/outputs/postgresql)); the connection's `timezone` must be UTC, because the column has no zone.
   - Roles: `pd_log_writer` (insert only; or table owner if the plugin insists on creating the table, builder to check), `pd_log_reader` (select only, for the admin panel), `pd_log_pruner` (delete only, for the nightly job). The app's role has no access, and these roles have none to the app's database.
   - Indexes for the page's queries: `time`, and `(data->>'severity', time)`, `(data->>'service', time)`.
   - Created by an idempotent setup step the deploy runs (the builder's call where: an init SQL, `40-update.sh`, or an Alembic branch of its own). Passwords generated like the others in `app.env`, never re-running `10-secrets.sh`.
5. **Pruning:** a Celery beat task once a day deletes rows older than `LOG_RETENTION_DAYS` (default 90; whole days; values below 1 are refused and logged, keeping 90). Deleting in batches is enough at this size; daily partitions are the builder's call. Changing the setting: `envfile.py set … LOG_RETENTION_DAYS 30`, then restart worker and beat, the same as `PLACE_LIST_MAX_AGE_DAYS` (`deploy/nuc-ops.md`).

### The Logs page

- `/logs`, behind the admin login like every page; queries through `pd_log_reader` (`LOGS_DATABASE_URL`, unset outside the NUC: the page then says "Logs aren't collected here").
- Defaults: severity Critical + Error, all services, last 24 hours, newest first, 100 lines a page, "Older" link by time.
- Each line: time (UTC), service, severity, message (long ones folded, the whole line on click). Text is escaped (Jinja autoescape), never rendered as HTML.
- Filters in the URL (`?severity=error&severity=critical&service=worker&since=24h`), so a link from the home page opens it filtered.
- Time ranges: last hour, 24 hours, 7 days, everything kept.

### "Needs attention" on the home page

- At the very top, above the mailbox line: one line per card whose state is `problem` or `warning`, naming the item and what is wrong ("Site: Worker down"), and since when.
- **Since when:** today nothing records when a state began, and the admin page only runs when someone opens it. A small loop inside the admin app probes every 60 seconds (the same probes `build_cards` uses) and stores each item's state and the time it changed, in Redis. The page reads "since" from there. It works while the worker is down, because it doesn't depend on Celery.
- "N errors in the last hour" (Critical + Error in `perfectday_logs`), linking to `/logs?since=1h`. If the logs database can't be read: "Can't read the logs" as an item.
- **Collector silent:** if the newest log line is older than 15 minutes (the beat heartbeat logs every 5 minutes), an amber item "No new log lines for N min": Fluent Bit or journald stopped.
- "All good" when there's nothing to list. The cards stay below, unchanged.

## Constraints

- NUC: 4 cores, 8 GB RAM, shared with about 10 other containers.
- PostgreSQL 16 (`postgres:16-alpine`), one container for both databases.
- Admin panel: FastAPI + Jinja, sync SQLAlchemy sessions (`apps/api/app/admin/`), home network only, runs as root on purpose (reads root-only status files).
- Deploy builds on the NUC; `40-update.sh` adds new `app.env` settings through `envfile.py ensure`.

## Verification

- **Unit:** the Lua filter, through a script test that runs the pinned Fluent Bit image over sample records (forward records for each container source and journal records for the system sources, including a Celery line wrapping a structlog `"level": "info"` → `info`, uvicorn on stderr → `info`, a kernel line with PRIORITY 3 → `error`, an unlisted unit → dropped) and checks the output. Added to `make test-scripts` (CI's Lint job).
- **Integration:** the Logs page and its filters against a test logs database (testcontainers); the prune task with `LOG_RETENTION_DAYS` 1 and 90 and an invalid value; Needs attention with a card down, with the logs database down, and "All good".
- `make test-all`, the dev-stack check (the dev stack must start unchanged with `json-file`), CI.
- **On the NUC after deploy:** our containers' driver is fluentd (`docker inspect`) and no new app line appears in the journal (`journalctl CONTAINER_NAME=perfect-day-api-1 --since -10min` is empty); a line written by a line written to the API's own output (`docker exec perfect-day-api-1 sh -c 'echo "{\"level\": \"error\", \"event\": \"row 115 check\"}" > /proc/1/fd/1'`; a `docker exec` process's own output goes to the caller, not the log driver) shows on `/logs` within a minute as `api`/`error`; a stopped worker shows in Needs attention with its time; Fluent Bit's memory from `docker stats`; no other container's lines in `perfectday_logs`; the backup's dump still holds only the app's database.

## Calls made while checking this design (Claude, 2026-12-16)

- **The first deploy restarts the database, cache and photo store once.** A container's log driver only changes when the container is recreated. A normal deploy recreates only the app's containers; this one also recreates postgres, redis and garage, a few seconds of downtime, with the usual database dump first. Leaving them on `json-file` would keep the database's own errors off the Logs page, and their logs unbounded.
- **No backfill.** Fluent Bit's first start reads the NUC's journal from its end (`read_from_tail`), so months of system lines aren't imported; its cursor file continues from there after every restart. The Logs page starts empty on day one. The builder checks how `read_from_tail` and `db` interact.
- **App logs skip the journal** (side-agent note, confirmed on the NUC 2026-12-16): with the journald driver, app lines would have stayed in the journal for about 7 months, readable by the `adm` group without sudo, whatever `LOG_RETENTION_DAYS` said.
- **One prober.** If the admin app runs more than one process, only one runs the 60-second loop (a Redis lock), so "since" times aren't written twice.

## Left to the builder

- How production scripts include the production-only compose override.
- Where the logs database and roles are created, and whether the writer must own the table.
- Batch deletes or daily partitions.
- The exact unit-name list for system logs, and sample lines for each source's severity.
- The admin loop's mechanism (a background thread or asyncio task in the admin app) and its Redis key layout.
