# Observability

## Stack

Budget constraint: free-tier or < $5/mo. Mix of self-hosted and cloud OK.

| Concern | Tool | Tier | Cost |
|---|---|---|---|
| Logs | **Fluent Bit → `perfectday_logs` on the NUC (built, row 115)** | Self-hosted | $0. Read on the admin panel's Logs page; see [01-architecture.md](01-architecture.md) § Logs path |
| Traces (api, worker, beat, web) | **OpenTelemetry → Grafana Alloy on the NUC → Grafana Cloud Traces (built, row 81)** | Free | $0. Kept 14 days |
| Metrics | **Same path → Grafana Cloud metrics (built, row 81)** | Free | $0. 10,000 active series included; 4,889 at go-live (2026-12-22) |
| Errors | **Exception type on the failing span (built, row 81)**, and the full, scrubbed error in the NUC's logs | — | $0. No Sentry: see below |
| Browser page speed | **Cloudflare Web Analytics (on, row 81)** | Free | $0. No cookies; off on private-link pages |
| Dashboards | **Grafana Cloud, three dashboards (built, row 81, `deploy/grafana/`)** | Free | $0 |
| Alerts | The admin panel's Needs attention box (rows 62, 115, 81). Grafana alerting: not set up | — | $0 |
| Uptime / synthetic monitoring | Better Stack: planned, not built | Free | $0, **verify quota at provisioning** |
| Push notification receipts | Expo | Bundled | $0. Polled by Celery; receipts logged (to `perfectday_logs`) |

**Total cost: $0/mo.**

**What is built (checked 2026-12-22):** logs (row 115), and performance data (row 81: traces, metrics, dashboards, the admin card). The design and its privacy reasoning: `docs/superpowers/specs/2026-12-21-row-81-performance-monitoring-design.md`; what is sent and never sent: `design/08-security-privacy.md` § Performance data; how to set it up, check it and turn it off: `deploy/nuc-ops.md` § B-Telemetry.

**Why no Sentry.** Row 81 compared it with Grafana Cloud. Sentry's strength is error text and stack traces with local variables, which here would mean calendar titles, names and places; the app already keeps a scrubbed error in its own logs (row 78). One collector and one service cover traces and metrics for every component, and the collector can be pointed elsewhere without touching the apps.

**Quota re-verification:** check provider free-tier terms quarterly. Free tiers change. Tracker row 132 holds the first check (memory, series count, metrics retention).

## Logging

**Where logs live today (row 115, 2026-12-17):** on the NUC, in the `perfectday_logs` database, filed by Fluent Bit and read on the admin panel's Logs page (`/logs`), kept `LOG_RETENTION_DAYS` (90). Logs are not shipped to Grafana Cloud Loki; the Loki plan below is dropped for logs, because the NUC keeps families' request lines at home (`design/08-security-privacy.md` § Collected logs). Fluent Bit can also send to another store later, if Perfect Day outgrows the NUC.

### Format

All services (FastAPI, Celery worker, Celery beat) emit **structured JSON to stdout**. On the NUC, Docker's fluentd log driver sends every container's output to Fluent Bit, which files it in `perfectday_logs` (row 115). The path, with diagrams: [01-architecture.md](01-architecture.md) § Logs path. In dev and CI, Docker keeps its own log files.

```json
{
  "ts": "2024-10-03T14:00:00.123Z",
  "level": "info",
  "service": "api",
  "request_id": "01J...",
  "user_id": "550e8400-e29b-41d4-a716-446655440000",
  "msg": "entry.published",
  "entry_id": "...",
  "diary_id": "..."
}
```

`request_id` is a UUIDv4 generated at request ingress and propagated to all downstream Celery tasks via task `headers`. It stays a log field: traces (row 81) carry their own trace ids and are not joined to log lines.

### PII rules

**Never log:**
- `users.email` or any raw email address
- `body_markdown` or any entry content
- File paths or object keys that expose user IDs in context (log `photo_id`, not `{user_id}/{uuid}.enc`)
- OAuth `access_token` or `refresh_token` values
- JWT tokens or cookie values
- Calendar text (event titles, places, descriptions) or any other saved value, including inside an error message

**How error messages are kept safe (tracker row 78, `docs/superpowers/specs/2026-12-04-off-rule-apply-and-log-privacy-design.md`).** Outside `ENV=dev` and `ENV=test`, every error in a log is cut down by `safe_error_text` and `safe_traceback` (`apps/api/app/core/redact.py`): the error's type, the chain of causes and the traceback's files and lines stay; a database error keeps its first line only for integrity errors (the others keep their SQLSTATE and the names of the table, column and constraint); URLs lose their query string. structlog does it in a processor, stdlib handlers (uvicorn, Celery, SQLAlchemy) through `SafeExceptionFilter`, and Celery tasks through `ScrubbedTask`. Celery keeps no task results, the engine hides parameters, and Postgres writes no `ERROR` lines to its own log. Saved errors (`scan_runs.errors[].detail`, `llm_generations.error`) use the same text in every mode. Pass the error itself to the logger (`error=e`), never `str(e)` (`tests/unit/test_no_raw_error_text.py`).

**Acceptable to log:**
- `user_id` (UUIDv4 — not human-readable without a DB lookup)
- `diary_id`, `entry_id`, `photo_id` (internal UUIDs)
- HTTP status codes, endpoint paths, latency
- Error types, Celery task names, queue depths

Performance data has its own, stricter rules (row 81): an allowlist of attributes in each app (`apps/api/app/core/telemetry_scrub.py`, `apps/web/src/lib/telemetryScrub.ts`) and a delete list in the collector (`deploy/telemetry/config.alloy`). No ids at all leave the NUC there, not even the internal UUIDs that logs may hold.

### Log levels

| Level | When to use |
|---|---|
| `debug` | Disabled in production. Local dev only. |
| `info` | Normal operations: request handled, task completed, scan finished |
| `warning` | Recoverable issue: LLM rate limit, soft-deleted item accessed, retried task |
| `error` | Unhandled exception, failed task (after retries exhausted), missing required dependency |
| `critical` | Startup failure, secret loading failure, encryption system failure |

## Metrics

The apps export OpenTelemetry metrics to the collector; there is no `/metrics` endpoint on the API. Grafana Cloud stores them with Prometheus names (dots become underscores, units and `_total` are appended).

| Source | Examples | Labels kept |
|---|---|---|
| api (FastAPI) | `http_server_request_duration_seconds` | method, route template, status code |
| api, worker | `http_client_request_duration_seconds` (outgoing calls) | method, host, status code |
| api, worker, beat | `process_memory_usage_bytes`, process CPU time | `service_name`, `service_instance_id` |
| worker | Celery task duration and runs (from spans and metrics) | task name, outcome |
| PostgreSQL (exporter in the collector) | `pg_up`, connections, transactions, cache hits, deadlocks, size | database. **No per-table row counts** (they would say how many accounts exist) |
| Redis | `redis_up`, memory, commands, clients, keyspace hits | — |
| Garage | S3 requests, request time, errors, free space, cluster health | call name |
| Caddy | requests by status code, request time | status code |
| The NUC | memory, swap, processor, disk, memory pressure | mount, device. No network numbers and no per-container numbers (the collector has no Docker access and not the NUC's network) |

Nothing is grouped by a person, a diary or a client (`apps/api/tests/unit/test_grafana_dashboards.py` checks the dashboards' queries).

### Not built (ideas from the first plan)

`scan_run_total`, LLM token counters, `llm_api_errors_total`, `hard_delete_runs_total`, `backup_runs_total`, Celery queue depth. Some of this is on the admin panel already (AI costs, backups, scans). A per-diary label (`diary_id`) would not be allowed now: no ids leave the NUC.

## Alerting

**Built:**

- The admin panel's home page and its Needs attention box (rows 62, 115), home network only. Row 81 added "Performance data: down" (the collector isn't answering) and "not-sending" (its sent count hasn't moved for 15 minutes).
- **Grafana alerting (2026-12-23).** Andrew wanted to know within minutes, without looking, when the site is down or slow.
  - Website or API down from outside for 5 minutes: email and text.
  - Slow (3 times the usual and over 1 second), server errors (over 5%), NUC silent (10 minutes): email only.
  - Texts never between 21:00 and 09:00 Pacific.
  - "Down" comes from Grafana's Synthetic Monitoring: two outside probes, Oregon and Northern Virginia, every 2 minutes. If the NUC or the home internet is down, the NUC sends nothing, so it cannot report itself down.
  - Texts go through Grafana IRM (free tier: 3 users, texts to US numbers).
  - All of it is kept in `deploy/grafana/` and applied by `scripts/grafana/apply.py`; details in `deploy/grafana/README.md`.
- **NUC health alerts (row 134, 2026-12-23).** The five above fire only once the site is down; these seven, all email, catch the NUC failing slowly: a disk over 85% full, under 500 MB of memory, the processor over 90 °C, a restart (the watchdog's, or by hand), last night's backup not ok or the NAS copy over 26 hours old, a failed deploy, and background work stopped (the 5-minute "diaries due a scan" task not finished once in 30 minutes: the site stays up while scans, drafts and emails stop, which no other alert sees).
  - Backup and deploy results reach Grafana as numbers: the NUC's status writers (`scripts/nuc/lib/status.sh`) also write `/var/log/perfect-day/metrics/perfect-day.prom`, results and times only, world-readable for the unprivileged collector; the status files stay root-only. The collector reads it with its textfile collector, plus the processor's temperature and the boot time.
  - A rule that treats missing data as trouble must return a number when all is well: "Backup problem" first used filtering comparisons, returned nothing with a good backup, and fired (fixed the same day, #272; a test now checks every such rule).
  - Chosen within Grafana's free plan (Andrew, 2026-12-23: "Not willing to pay for anything yet"): about 35 more series. The free next steps are tracker row 135, ideas that need a paid plan row 136.

**Not built:** the rest of the first plan's conditions: Celery backlog (row 134 alerts on no runs at all, not on a backlog); `process_hard_deletes` failing; LLM error rate > 5% for 15 min; OAuth refresh failures > 10% for 1 hour; TLS certificate expiry < 14 days; and, without paging, scan failures, deletion spikes, the free-tier quota above 80%, email bounce and complaint rates.

## Dashboards

Four, in Grafana Cloud's "Perfect Day" folder, from `deploy/grafana/` (how to apply: `deploy/grafana/README.md`):

- **At a glance (the front page, 2026-12-23):** up or down for the website, the API and the NUC; errors, requests and the slowest page today; the slowest routes and requests, each opening the request's timeline (database, Redis, photo storage, outside calls). Built because the component dashboards below were hard to read at a few hundred requests a day.
- **Overview:** requests per minute, 5xx error rate, p50 and p95 by route, and time spent in the database, Redis, photo storage and outgoing calls (from traces).
- **Components and host:** PostgreSQL, Redis, Garage, Caddy, the NUC, and each app's memory and processor time.
- **Background tasks:** Celery task duration, runs and failures by task name.

**Deploy marks (2026-12-23):** every time chart on all four draws a band across each deploy (blue), rollback (orange) or failed one (red), labelled with the commit and the pull request's title, so a change in a chart can be lined up with what shipped (Andrew: "so that it's obvious when a deploy to prod may have caused a change"). The deploy and rollback scripts post them through a key that can only write annotations; nothing of a family's is sent. Live since #263; details in `deploy/grafana/README.md` § Deploy marks.

Grafana's own **Application Observability** screens (menu Observability → Application) cover the New Relic-style views: each service's speed, errors and traffic, its slowest operations, and a service map. The collector's `grafana.host.id = pd-nuc-1` makes it count one host.

The first plan's "Product" (entries per day, active users) and "Compliance" dashboards are not built; counting users from logs or traces would need ids that no longer leave the NUC.

## Tracing

Built (row 81). OpenTelemetry in api, worker, beat and web, exported to the collector over the compose network:

- **Every trace is kept** (`OTEL_TRACES_SAMPLE_RATIO`, default 1.0), except polling: the web `/healthz` probe and beat's admin heartbeat start no trace.
- **API → worker:** a task published from a request carries the trace on in its Celery headers.
- **No trace headers cross the edge.** The API ignores any `traceparent` from outside; neither the API nor the web server sends one to Google, Open-Meteo, the AI providers, Resend or storage. So the web server and the API are separate traces, and a signed-in page view (the browser calls the API itself) is too.
- Kept 14 days on Grafana Cloud's free plan.

## Self-hosted fallback

If a Grafana Cloud free tier is exhausted, or to leave it: run Grafana, Tempo and Prometheus (or Mimir) somewhere else, such as a small VPS (~€4/mo), and point the NUC's collector at it. Only the endpoint in `/etc/perfect-day/grafana.env` changes (`15-update-config.sh --grafana-cloud`); the apps send to the collector either way, so no app code changes. Logs already stay on the NUC.
