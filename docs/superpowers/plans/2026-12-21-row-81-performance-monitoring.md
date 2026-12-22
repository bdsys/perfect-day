# Row 81: Performance Monitoring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Send Perfect Day's server timings and component health to Grafana Cloud through a privacy-filtering collector on the NUC, and close the remaining private-link gaps in Cloudflare Web Analytics.

**Architecture:** The API, worker, beat and web server emit OpenTelemetry traces and metrics, scrubbed in-process against an allowlist, to a Grafana Alloy container (`telemetry`) on the compose network. Alloy scrubs again, adds PostgreSQL, Redis, Garage, Caddy and host metrics, and pushes everything to Grafana Cloud over OTLP. Nothing is sent unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set (only on the NUC).

**Tech Stack:**
- Python: OpenTelemetry SDK with the FastAPI, SQLAlchemy, Redis, httpx, botocore, Celery and system-metrics instrumentations.
- Web: Next.js `instrumentation.ts` with `@vercel/otel`.
- Collector: Grafana Alloy, pinned by digest.
- Grafana Cloud (OTLP gateway).

**Spec:** `docs/superpowers/specs/2026-12-21-row-81-performance-monitoring-design.md` (approved by Andrew 2026-12-21).

## Global Constraints

- **Never exported:**
  - names, emails, entry or comment text, calendar titles and places, IP addresses;
  - user, diary or entry IDs, link secrets, query strings, SQL values, object keys, coordinates;
  - request and response headers and bodies, task arguments and results.
- Span names are route patterns (`GET /v1/diaries/{diary_id}`), never real paths.
- **Errors:** keep `exception.type` only. Drop `exception.message`, `exception.stacktrace` and the span status description. The row 78 rule applies.
- **Off by default:** no exporter, no provider and no network calls unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Dev, CI and tests run with it unset.
- **Export never blocks a request or task:** batch processors only, with short exporter timeouts (5 s).
- **Left out:** `/healthz`, `/readyz`, `/metrics` and the admin service.
- **The Grafana key:**
  - lives in `/etc/perfect-day/grafana.env` (root, 600), read only by the `telemetry` service, never `app.env`;
  - is an access policy token with `metrics:write` and `traces:write` only.
- **The collector:** `docker-compose.nuc.yml` only, profile `telemetry`, no published ports, memory limit 256 MB to start. No Docker socket.
- **Memory budget (NUC, 24 h before and after):**
  - Go: available memory stays above 3 GB and swap grows by at most 300 MB.
  - If not, cut in order: Caddy metrics, Garage metrics, beat instrumentation, host metrics (keep memory, swap, CPU, disk).
  - If it still doesn't fit, stop and ask Andrew.
- **`/ai` text** for "Who else gets anything?", copied verbatim from the spec:
  - "Grafana, a monitoring service: how long our server took to answer each page and finish each job, and whether it worked. Never your diary, your name, your email, your address or where you are."
  - "Cloudflare also measures how fast pages load in your browser, without cookies, and never records the secret part of a private link."
- `AI_TERMS_VERSION` (web `apps/web/src/lib/aiPage.ts`, API `apps/api/app/core/ai_agreement.py`) moves to the day PR 1 deploys, equal in both.
- **Before each merge:** `make test-all`, then the dev-stack check (`make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`), never at the same time.

## Review Focus

1. A request to an unknown path carrying a secret (`/v1/public/<token>/nope`, a 404) must not export the path in the span name or any attribute. Pinned in Task B1 and Task B2.
2. A failing save whose exception text holds a calendar title must export only `exception.type`. Pinned in Task B2.
3. With the collector unreachable, requests still succeed in normal time and no `error`-level log line is written per request. Pinned in Task B2.
4. Redis commands whose keys hold IP addresses (slowapi's rate-limit keys) or IDs must export the command name only. Pinned in Task B1.
5. Celery's prefork children must set up telemetry after the fork (a provider made before it exports nothing). Pinned in Task B2 (signal wiring test); confirmed on the NUC in Task C2.

---

## Part A: privacy fixes and announcement (PR 1)

Branch `feat/row-81-privacy-announce`, from `docs/row-81-apm-design`, which already holds the spec and this plan. It ships and deploys before Part B.

### Task A1: `/invite/` gets the private-link headers

**Files:**
- Modify: `apps/web/next.config.js` (the `headers()` list)
- Test: `apps/web/src/app/p/__tests__/nextConfig.test.ts`

- [ ] **Step 1:** Add the failing test `it('keeps /invite/ links out of search, referrers and caches')`. Find the rule with `source === '/invite/:path*'` and expect its headers to equal `{ 'X-Robots-Tag': 'noindex, nofollow', 'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store' }`.
- [ ] **Step 2:** Run `cd apps/web && npx jest src/app/p/__tests__/nextConfig.test.ts`. Expected: FAIL (rule undefined).
- [ ] **Step 3:** Add `{ source: '/invite/:path*', headers: privateLink }` to `next.config.js`, with a comment: row 81, invitation links carry a secret.
- [ ] **Step 4:** Rerun. Expected: PASS.
- [ ] **Step 5:** Commit `fix(web): invitation links get the private-link headers (row 81)`.

### Task A2: announce on `/ai`, and record the privacy facts

**Files:**
- Modify: `apps/web/src/lib/aiPage.ts`
  - the "Who else gets anything?" answer: the two lines from Global Constraints, after the Cloudflare line;
  - `AI_TERMS_VERSION`.
- Modify: `apps/api/app/core/ai_agreement.py` (`AI_TERMS_VERSION`, the same date)
- Modify: `apps/web/src/lib/agentMarkdown.ts` only if its tests show it does not pick the text up from `AI_SECTIONS`.
- Modify: `design/08-security-privacy.md`: a new section "Performance data (row 81, 2026-12-21)" after "Collected logs". It covers:
  - what is sent (route patterns, timings, status, component health), and what never is (the Global Constraints list);
  - the in-app allowlist and the collector's second layer;
  - who reads it: Andrew, and Claude through the read-only `claude-readonly` service account;
  - Grafana's 14-day retention;
  - no off switch, because it is not families' data (Andrew, 2026-12-21);
  - the Cloudflare Configuration Rule (`disable_rum` on `/p/`, `/s/`, `/invite/`, `/confirm/`, `/reset/`).
- Modify: `deploy/cloudflare.md`: a section "Web Analytics stays off pages with a secret in the address (row 81)". It covers:
  - the rule's expression and why a Configuration Rule (the Free plan allows 0 Web Analytics rules);
  - how to check it: `curl -s -A "<browser UA>" -H "Accept: text/html" https://perfectday.andrewlass.com/p/x | grep -c data-cf-beacon` prints `0`, and `/login` prints `1`;
  - that `/unsubscribe` stays measured because Web Analytics records no query strings;
  - that a new secret-in-the-path page must be added to both the rule and `next.config.js`.
- Modify: `POC_PHASE2_TODO.md` row 81 status: "designed 2026-12-21 (spec + plan paths); PR 1 …".
- Test: `apps/web/src/app/ai/__tests__/` (the existing page test file), and `apps/api/tests/unit/test_ai_terms_version_matches.py` (existing, unchanged).

- [ ] **Step 1:** Add the failing test `it('names Grafana and page-speed measuring under who else gets anything')`. Render `AiPage` and expect the "Who else gets anything?" section to contain both Global Constraints lines verbatim.
- [ ] **Step 2:** Run `cd apps/web && npx jest src/app/ai`. Expected: FAIL.
- [ ] **Step 3:** Add the two lines. Set `AI_TERMS_VERSION` in both files to the planned deploy day (`YYYY-MM-DD`).
- [ ] **Step 4:** Run `cd apps/web && npx jest src/app/ai src/lib` and `make test-fast`. Expected: PASS, including `test_ai_terms_version_matches`.
- [ ] **Step 5:** Write the `design/08`, `deploy/cloudflare.md` and tracker changes.
- [ ] **Step 6:** Commit `feat(ai-page): tell families about performance data before it ships (row 81)`.

### Task A3: merge and deploy PR 1

- [ ] **Step 1:** Run `make test-all`, then the dev-stack check. Expected: both green.
- [ ] **Step 2:** Open the PR, CI green, merge, deploy on the NUC (`sudo ./scripts/nuc/40-update.sh`).
- [ ] **Step 3:** Verify:
  - `curl -sI https://perfectday.andrewlass.com/invite/x | grep -i referrer-policy` prints `no-referrer`;
  - `/ai` shows the new lines and the date;
  - the beacon check from Task A2 prints `0` and `1`.

---

## Part B: instrumentation and collector (PR 2)

Branch `feat/row-81-telemetry`, from `main` after PR 1 merges.

### Task B1: the scrubbing rules (Python)

**Files:**
- Create: `apps/api/app/core/telemetry_scrub.py`
- Test: `apps/api/tests/unit/test_telemetry_scrub.py`

**Interfaces:**
- Produces:
  - `ALLOWED_SPAN_ATTRIBUTES: frozenset[str]`;
  - `ALLOWED_METRIC_ATTRIBUTES: frozenset[str]`;
  - `normalize_sql(statement: str) -> str`;
  - `scrub_attributes(attrs: Mapping[str, Any]) -> dict[str, Any]`;
  - `scrub_span_name(name: str) -> str`;
  - `class ScrubbingSpanExporter(SpanExporter)`, wrapping an inner exporter; `export()` passes on scrubbed copies of each `ReadableSpan`.

**The allowlists.** Old and stable semantic-convention names both:
- HTTP: `http.method`, `http.request.method`, `http.status_code`, `http.response.status_code`, `http.route`;
- outbound host: `server.address`, `server.port`, `net.peer.name`;
- database: `db.system`, `db.name`, `db.operation`, `db.operation.name`, `db.sql.table`, `db.collection.name`, `db.statement`, `db.query.text` (statements through `normalize_sql`; for `db.system == "redis"`, the first token only);
- RPC and AWS: `rpc.system`, `rpc.service`, `rpc.method`, `aws.region`;
- Celery and messaging: `celery.action`, `celery.state`, `celery.task_name`, `messaging.system`, `messaging.operation`, `messaging.destination`, `messaging.destination.name`;
- errors: `error.type`, `exception.type`.

Everything else is dropped. Metric attributes are the HTTP and database subsets.

**Rules:**
- `normalize_sql` replaces `'...'` string literals (with `''` escapes), numeric literals and `IN (...)` lists with `?`, and caps the result at 2,000 characters.
- `scrub_span_name` replaces UUIDs with `{id}`, and anything after `/p/`, `/s/`, `/invite/`, `/confirm/`, `/reset/` or `/v1/public/` up to the next `/`, with `{token}`. It strips the query string.
- Span events: only `exception` events survive, holding `exception.type` only.
- Status description: dropped.
- Links: kept, without attributes.

- [ ] **Step 1:** Write failing tests:
  - `test_drops_everything_not_allowed`: input with `url.full`, `http.target`, `url.query`, `client.address`, `user_agent.original`, `http.request.header.cookie`, `enduser.id`, `celery.args`, `aws.s3.key`; expect none in the output and `http.route` kept.
  - `test_sql_literals_become_placeholders`: `normalize_sql("SELECT * FROM events WHERE title = 'Zoo trip' AND n = 42 AND id IN ('a','b')")` returns `"SELECT * FROM events WHERE title = ? AND n = ? AND id IN (?)"`.
  - `test_redis_statement_is_command_only`: `{"db.system": "redis", "db.statement": "INCR LIMITER/203.0.113.9/login"}` becomes `"INCR"`.
  - `test_span_name_has_no_ids_or_secrets`: `"GET /v1/public/abc123/nope?x=1"` becomes `"GET /v1/public/{token}/nope"`, and a UUID path segment becomes `{id}`.
  - `test_exporter_strips_exception_message`: an in-memory inner exporter receives a span whose exception event kept `exception.type` only, and whose status description is empty.
- [ ] **Step 2:** Run `cd apps/api && pytest tests/unit/test_telemetry_scrub.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3:** Implement `telemetry_scrub.py`. Add the OpenTelemetry dependencies to `apps/api/pyproject.toml`:
  - `opentelemetry-sdk`, `opentelemetry-exporter-otlp-proto-http`;
  - `opentelemetry-instrumentation-fastapi`, `-sqlalchemy`, `-redis`, `-httpx`, `-botocore`, `-celery`, `-system-metrics`.

  Use one matching release set: the SDK `1.x` with its `0.xb0` instrumentations, the newest that resolves together, and record the versions.
- [ ] **Step 4:** Rerun. Expected: PASS.
- [ ] **Step 5:** Commit `feat(api): telemetry allowlist and scrubbing exporter (row 81)`.

### Task B2: telemetry setup in the API, worker and beat

**Files:**
- Create: `apps/api/app/core/telemetry.py`
- Modify:
  - `apps/api/app/core/config.py`: `otel_exporter_otlp_endpoint: str = ""` and `otel_traces_sample_ratio: float = 1.0`;
  - `apps/api/app/main.py` (`create_app`);
  - `apps/api/app/workers/celery_app.py` (signals);
  - `apps/api/app/core/logging.py`: a processor adding `trace_id` when a span is recording.
- Test: `apps/api/tests/unit/test_telemetry_setup.py`, `apps/api/tests/integration/test_telemetry_privacy.py`

**Interfaces:**
- Consumes: `ScrubbingSpanExporter`, `ALLOWED_METRIC_ATTRIBUTES` (Task B1).
- Produces:
  - `setup_telemetry(service_name: Literal["api", "worker", "beat"], *, exporter: SpanExporter | None = None) -> bool`. Returns `False` and does nothing when the endpoint is unset and no exporter is given. `exporter` is the test hook. It is idempotent per process.
  - `instrument_app(app: FastAPI) -> None`, excluding `healthz,readyz,metrics`.
  - The structlog processor `add_trace_id`.

**Wiring:**
- Resource: `service.name`, `service.version` (the git SHA the image already carries, as `/version` uses), `deployment.environment = settings.env`.
- Sampler: `ParentBased(TraceIdRatioBased(otel_traces_sample_ratio))`.
- Spans: `BatchSpanProcessor(ScrubbingSpanExporter(OTLPSpanExporter(endpoint + "/v1/traces", timeout=5)))`.
- Metrics: a `MeterProvider` whose `View`s keep `ALLOWED_METRIC_ATTRIBUTES` only, exporting every 60 s.
- Instrumentations: SQLAlchemy on the app's engines; Redis with `sanitize_query=True`; httpx; botocore; Celery; system metrics, limited to process memory and CPU.
- Google calls already go through httpx (`calendar_sync.py`, `google_photos.py`, `token_refresh.py`; checked 2026-12-21), so the spec's manual httplib2 spans are not needed. `google.auth`'s `requests` use in `auth.py` (ID-token certificates) is left uninstrumented.
- The worker sets up in `worker_process_init`, so each prefork child does it after the fork. Beat sets up in `beat_init`. The API sets up in `create_app`.

- [ ] **Step 1:** Write failing unit tests:
  - `test_off_without_endpoint`: `setup_telemetry("api")` returns `False`, and the global tracer provider is still the no-op default.
  - `test_worker_sets_up_after_fork`: the `worker_process_init` and `beat_init` receivers are connected, and call `setup_telemetry` with `"worker"` and `"beat"`.
  - `test_structlog_has_trace_id_inside_a_span`.
- [ ] **Step 2:** Write the failing integration test `test_telemetry_privacy.py`. It uses `InMemorySpanExporter` through the `exporter=` hook, the real app and the test database.
  - **Drive:**
    - a 404 on `/v1/public/S3CRETTOKEN/nope?x=1`;
    - a public-link GET with a seeded secret;
    - a save made to fail with the title `Zoo trip with Grandma Pearl`, the place `12 Elm Street` and the email `pearl@example.com` (row 78's pattern: the existing failing-save fixture in `tests/integration`, or a forced integrity error);
    - one Celery task run with `.apply()`, given those values as arguments;
    - an Open-Meteo call and a Google Calendar call through `httpx.MockTransport`, with lat/lon `47.6062,-122.3321` and event ID `evtSECRET123`.
  - **Assert:** search every exported span name, attribute value, event attribute and resource attribute (stringified). None contains:
    - `S3CRETTOKEN`, `Zoo trip`, `Grandma Pearl`, `12 Elm Street`, `pearl@example.com`, `47.6062`, `evtSECRET123`;
    - any UUID (regex), any `?`, `testclient` or `127.0.0.1`.
  - **Also assert:**
    - the failing save's span has `exception.type`;
    - the httpx spans have `server.address` `api.open-meteo.com` and `www.googleapis.com`;
    - one API request shows its SQL spans as children of the request span.
- [ ] **Step 3:** Write `test_unreachable_collector_does_not_slow_requests`: endpoint `http://127.0.0.1:9` (closed). 20 GETs to the cheapest real GET route that is not excluded each return 200 under 500 ms, and no log record at `ERROR` comes from `opentelemetry`.
- [ ] **Step 4:** Run `cd apps/api && pytest tests/unit/test_telemetry_setup.py tests/integration/test_telemetry_privacy.py -q`. Expected: FAIL.
- [ ] **Step 5:** Implement `telemetry.py`, then the calls in `main.py` and `celery_app.py` and the logging processor.
- [ ] **Step 6:** Rerun, then `make test`. Expected: PASS, and the rest of the suite is unchanged with the endpoint unset.
- [ ] **Step 7:** Commit `feat(api): OpenTelemetry for api, worker and beat, off unless configured (row 81)`.

### Task B3: telemetry in the web server

**Files:**
- Create:
  - `apps/web/src/instrumentation.ts`, which calls `registerOTel` from `@vercel/otel` only when `process.env.OTEL_EXPORTER_OTLP_ENDPOINT` is set and `NEXT_RUNTIME === 'nodejs'`;
  - `apps/web/src/lib/telemetryScrub.ts`.
- Modify: `apps/web/package.json` (`@vercel/otel`, `@opentelemetry/api`, `@opentelemetry/exporter-trace-otlp-http`, `@opentelemetry/sdk-trace-base`)
- Test: `apps/web/src/lib/__tests__/telemetryScrub.test.ts`

**Interfaces:**
- Produces:
  - `scrubSpanName(name: string): string`, with the same rules as Python `scrub_span_name`;
  - `class ScrubbingExporter implements SpanExporter`, wrapping an `OTLPTraceExporter`;
  - `ALLOWED_SPAN_ATTRIBUTES`: the Python HTTP subset plus `next.route`, `next.span_type`, `next.span_name`, with `next.span_name` passed through `scrubSpanName`.

- [ ] **Step 1:** Write failing tests:
  - `drops url and header attributes`: `http.url`, `http.target`, `url.full`, `next.rsc`, `http.user_agent` are removed and `next.route` is kept;
  - `scrubs secret paths in span names`: `"GET /p/S3CRET"` becomes `"GET /p/{token}"`, and `"render route (app) /p/[token]"` is unchanged;
  - `forwards scrubbed spans to the inner exporter`.
- [ ] **Step 2:** Run `cd apps/web && npx jest src/lib/__tests__/telemetryScrub.test.ts`. Expected: FAIL.
- [ ] **Step 3:** Implement `telemetryScrub.ts` and `instrumentation.ts` (`serviceName: 'web'`, `traceExporter: new ScrubbingExporter(...)`, `propagators` W3C).
- [ ] **Step 4:** Rerun, then `make test-web` and `cd apps/web && npm run build`. Expected: PASS; the build succeeds with the env var unset.
- [ ] **Step 5:** Commit `feat(web): server-side OpenTelemetry, off unless configured (row 81)`.

### Task B4: the collector

**Files:**
- Create:
  - `deploy/telemetry/config.alloy`;
  - `scripts/nuc/tests/telemetry-filter.test.sh`;
  - `scripts/nuc/tests/fixtures/telemetry/spans.json`, `scripts/nuc/tests/fixtures/telemetry/capture.py`.
- Modify:
  - `docker-compose.nuc.yml`: the `telemetry` service;
  - `deploy/caddy/Caddyfile.tmpl`: a `:9180 { metrics }` site, not published (check `render-caddyfile.sh` still renders);
  - `deploy/garage/garage.toml`: `metrics_token` from env, or `metrics_require_token = false` on the internal-only admin API. Pick by Garage v2.6 docs and record why.
  - `scripts/nuc/tests/compose-nuc.test.sh`.
- Create: `deploy/logs/monitor.sql`: the `pd_monitor` role with `pg_monitor`, password `:'monitor_pw'`, idempotent like `deploy/logs/setup.sql`.

**The `telemetry` service:**
- image `grafana/alloy:<version>@sha256:<digest>`;
- `profiles: [telemetry]`;
- `env_file: [/etc/perfect-day/grafana.env]`;
- `environment: PD_MONITOR_PASSWORD: ${PD_MONITOR_PASSWORD:?…}`;
- `mem_limit: 256m`, `GOMEMLIMIT: 200MiB`;
- volumes: the config read-only; `/proc:/host/proc:ro`, `/sys:/host/sys:ro`, `/:/host/root:ro,rslave`;
- no `ports`;
- `logging: *fluentd`.

**The pipeline:**
1. `otelcol.receiver.otlp` (HTTP `0.0.0.0:4318`);
2. `otelcol.processor.attributes`: deletes `url.*`, `http.url`, `http.target`, `http.user_agent`, `user_agent.*`, `client.address`, `net.peer.ip`, `http.client_ip`, `http.request.header.*`, `http.response.header.*`, `enduser.*`, `exception.message`, `exception.stacktrace`, `celery.args`, `celery.kwargs`, `aws.s3.key`, `process.command_args`, `process.command_line`;
3. `otelcol.processor.transform`: span names with the Task B1 rules (OTTL `replace_pattern`), and `db.statement` and `db.query.text` with the literal rules;
4. `otelcol.processor.batch`;
5. `otelcol.exporter.otlphttp` to `env("GRAFANA_OTLP_ENDPOINT")`, basic auth `env("GRAFANA_INSTANCE_ID")` / `env("GRAFANA_OTLP_TOKEN")`.

Metrics come from:
- `prometheus.exporter.postgres` (`pd_monitor`);
- `prometheus.exporter.redis`;
- `prometheus.scrape` of `garage:3903/metrics` and `edge:9180/metrics`;
- `prometheus.exporter.unix` with the `/host` paths and collectors `cpu,meminfo,loadavg,filesystem,diskstats,netdev,pressure,vmstat`.

All of them go through `otelcol.receiver.prometheus` into the same pipeline. Alloy's own HTTP server listens on `0.0.0.0:12345`, for the admin card.

- [ ] **Step 1:** Write the failing `telemetry-filter.test.sh` (Docker, like `fluent-bit-filter.test.sh`):
  - start `capture.py`, an HTTP server that appends request bodies to a file;
  - run Alloy with `config.alloy`, with env pointing the exporter at the capture server, `encoding = "json"` set through an env override, and the metrics sources off through env flags;
  - POST `spans.json` (OTLP JSON) to `:4318/v1/traces`.

  `spans.json` holds every forbidden attribute above, a span named `GET /p/S3CRET/x?y=1`, a `db.statement` with `'Zoo trip'`, and an exception event with a message.

  Assert the captured body contains:
  - none of `S3CRET`, `Zoo trip`, `?y=1`, `exception.message`, `client.address`;
  - `http.route`, `exception.type` and `GET /p/{token}/x`.
- [ ] **Step 2:** Add failing checks to `compose-nuc.test.sh`:
  - `telemetry` exists only in the NUC file, with profile `telemetry`, a digest-pinned image, no `ports`, a `mem_limit` and `env_file` `/etc/perfect-day/grafana.env`;
  - no other service's resolved environment contains `GRAFANA_OTLP_TOKEN`;
  - `edge` publishes nothing new.
- [ ] **Step 3:** Run `bash scripts/nuc/tests/telemetry-filter.test.sh` and `bash scripts/nuc/tests/compose-nuc.test.sh`. Expected: FAIL.
- [ ] **Step 4:** Implement the config, the compose service, Caddy, Garage, `monitor.sql`. The config must pass `alloy fmt` without changes.
- [ ] **Step 5:** Rerun both, then `make test-scripts`. Expected: PASS.
- [ ] **Step 6:** Commit `feat(nuc): Alloy collector with privacy filter and component metrics (row 81)`.

### Task B5: NUC setup scripts

**Files:**
- Modify:
  - `scripts/nuc/15-update-config.sh`: a `--grafana-cloud` option;
  - `scripts/nuc/40-update.sh`: `ensure PD_MONITOR_PASSWORD hex32`; apply `monitor.sql`; set `OTEL_EXPORTER_OTLP_ENDPOINT=http://telemetry:4318` and add `telemetry` to `COMPOSE_PROFILES` only when `/etc/perfect-day/grafana.env` exists; otherwise unset both;
  - `scripts/nuc/50-rollback.sh` if the profile logic needs mirroring (follow how `compose_files_follow_checkout` handles a release without the override).
- Test: `scripts/nuc/tests/update-config.test.sh`, `scripts/nuc/tests/compose-nuc.test.sh`

**`--grafana-cloud`:**
- prompts for the OTLP endpoint, the instance ID, and the token (`read -s`);
- writes `GRAFANA_OTLP_ENDPOINT`, `GRAFANA_INSTANCE_ID` and `GRAFANA_OTLP_TOKEN` to `/etc/perfect-day/grafana.env`, mode 600 owner root, through `envfile.py set`;
- never prints the token;
- `--grafana-cloud off` deletes the file.

- [ ] **Step 1:** Write failing tests:
  - the option writes the three keys with mode 600 and nothing to `app.env`;
  - the token appears in no output;
  - `off` removes the file;
  - `40-update.sh`'s helper sets or unsets `OTEL_EXPORTER_OTLP_ENDPOINT` and the profile by the file's presence;
  - `PD_MONITOR_PASSWORD` is ensured.
- [ ] **Step 2:** Run the two test scripts. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Rerun, then `make test-scripts`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(nuc): --grafana-cloud setup, telemetry only when configured (row 81)`.

### Task B6: admin panel "Performance data" card

**Files:**
- Modify:
  - `apps/api/app/admin/config.py`: `admin_telemetry_url: str = ""`, empty meaning not configured, and the card is not shown;
  - `apps/api/app/admin/sources.py`: `telemetry_info(url: str, r: redis.Redis, now: datetime) -> TelemetryInfo | None`;
  - `apps/api/app/admin/cards.py`: `telemetry_card(info: TelemetryInfo | None, now: datetime) -> Card`;
  - `build_cards`;
  - `docker-compose.nuc.yml`: `ADMIN_TELEMETRY_URL: ${ADMIN_TELEMETRY_URL:-}` on `admin`. `40-update.sh` (Task B5) sets `ADMIN_TELEMETRY_URL=http://telemetry:12345` in `app.env` with the endpoint, and unsets it with it.
- Test: `apps/api/tests/unit/test_admin_cards.py`, `apps/api/tests/unit/test_admin_findings.py`

**Interfaces:** `TelemetryInfo(ready: bool, sent_total: int, sent_changed_at: datetime | None)`. `telemetry_info` reads:
- `GET {url}/-/ready`;
- `GET {url}/metrics`: the sum of `otelcol_exporter_sent_spans_total` and `otelcol_exporter_sent_metric_points_total`.

It keeps `(sent_total, changed_at)` in Redis key `admin:telemetry:sent` and updates `changed_at` when the total changes. Beat's 5-minute heartbeat task guarantees traffic.

**Findings:**
- code `down`, state `problem`, text "The telemetry container isn't answering. Check it: deploy/nuc-ops.md § B-Telemetry.";
- code `not-sending`, state `problem` when unchanged for 15 minutes or more, text "Not reaching Grafana since <time>. Check the key and the container: deploy/nuc-ops.md § B-Telemetry.".

- [ ] **Step 1:** Write failing tests:
  - card absent when the URL is empty;
  - `down` when not ready;
  - `not-sending` after 15 minutes unchanged, and ok at 14;
  - the finding texts exact as above.
- [ ] **Step 2:** Run `cd apps/api && pytest tests/unit/test_admin_cards.py tests/unit/test_admin_findings.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Rerun, then `make test`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(admin): Performance data card (row 81)`.

### Task B7: runbook and dashboards

**Files:**
- Create:
  - `deploy/grafana/overview.json`: requests per minute, error rate, p50/p95 by route, time by dependency (db, redis, garage, httpx host);
  - `deploy/grafana/components.json`: PostgreSQL, Redis, Garage, Caddy, host memory, swap, CPU, disk;
  - `deploy/grafana/tasks.json`: Celery task duration and failures by task name;
  - `deploy/grafana/README.md`: how to import.
- Modify: `deploy/nuc-ops.md`, a new § B-Telemetry. It covers:
  - creating the write-only token (grafana.com → stack → OpenTelemetry → Configure);
  - `15-update-config.sh --grafana-cloud`;
  - checking it (admin card; `docker compose logs telemetry`);
  - turning it off;
  - memory (`docker stats perfect-day-telemetry-1`);
  - the cut order from Global Constraints.
- Test: `apps/api/tests/unit/test_grafana_dashboards.py`

- [ ] **Step 1:** Write the failing test: each `deploy/grafana/*.json` parses, and every panel's datasource uid is in `{"grafanacloud-prom", "grafanacloud-traces"}`. No panel query contains `user_id`, `diary_id` or `client`.
- [ ] **Step 2:** Run it. Expected: FAIL (no files).
- [ ] **Step 3:** Write the dashboards and the runbook.
- [ ] **Step 4:** Rerun. Expected: PASS.
- [ ] **Step 5:** Commit `docs(nuc): telemetry runbook and Grafana dashboards (row 81)`.

### Task B8: local end-to-end check, merge

- [ ] **Step 1:** Andrew creates the write-only token (Task B7's runbook steps) and puts it in a local file outside the repo, mode 600. The token never goes into the conversation.
- [ ] **Step 2:** With the dev stack up, run Alloy with `config.alloy` on the dev compose network (`docker run --network perfect-day_default --env-file <that file> …`), and set `OTEL_EXPORTER_OTLP_ENDPOINT=http://<alloy container>:4318` for api, worker, beat **and web** through a temporary override file that is not committed (web exports only when its own environment names the collector). Before expecting `pg_up`, apply `deploy/logs/monitor.sql` to the dev database with a throwaway password, and give Alloy the same one as `PD_MONITOR_PASSWORD`:
  ```bash
  { printf '\\set monitor_pw %s\n' "<throwaway>"; cat deploy/logs/monitor.sql; } |
    docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -q'
  ```
  Click through the app, and request one path that matches no route, with free text in it (for example `/no-such-page/Zoo trip`).
- [ ] **Step 3:** Claude checks through the Grafana connector:
  - `search_tempo_traces` finds `service.name` `api`, `web` and `worker` (web traces are expected: the override sets its endpoint);
  - `query_prometheus` returns `pg_up`, `redis_up` and `node_memory_MemAvailable_bytes`. Caddy's numbers are not checked here: only in Task C2, on the NUC;
  - a TraceQL search for spans with an attribute matching a UUID, `/p/`, `?` or `127.0.0.1` returns none;
  - the unmatched free-text path's web span is exported as its method only (`GET`), and nothing of the path appears in any span name or attribute;
  - one worker metric (for example `process.memory.usage` with `service.name="worker"`) shows two `service.instance.id` values, one per prefork child;
  - the day-1 active series count, read from the `grafanacloud-usage` data source, against the free plan's metrics allowance (not found when the spec was written: look it up then and note both numbers here). Tell Andrew if it is near the allowance (spec, "Free plan watch").
- [ ] **Step 4:** Remove the override and stop Alloy. Run `make test-all`, then the dev-stack check. Expected: green.
- [ ] **Step 5:** Open the PR, CI green, merge.

---

## Part C: production

### Task C1: deploy PR 2

- [ ] **Step 1:** Measure the NUC baseline for 24 h before: `free -m`, swap used, and `docker stats --no-stream` every 15 minutes into `/var/log/perfect-day/status/` (a temporary cron, removed after).
- [ ] **Step 2:** Deploy (`40-update.sh`). Andrew runs `sudo ./scripts/nuc/15-update-config.sh --grafana-cloud` on the NUC, then `40-update.sh` again to start the collector.
- [ ] **Step 3:** Verify:
  - `/readyz` is ok and smoke passes;
  - the admin card is green;
  - `docker stats` shows `telemetry` under its limit.

### Task C2: verify in production (Claude)

- [ ] **Step 1:** Run the Task B8 Step 3 checks against production data, including the active-series count (now with Caddy, Garage and the host's numbers) against the allowance. Also confirm a worker task trace (Review Focus 5), and that one API request shows database, Redis and outbound spans in one trace. Check Caddy's numbers arrive (`job="caddy"`), which B8 could not.
- [ ] **Step 1b:** Before trusting the dashboards, check which label names the service on each kind of metric in Grafana Cloud, `service_name` or `job` (the apps' OTLP metrics and the collector's scraped ones may differ). List the values of both (`list_prometheus_label_values`) and confirm each dashboard panel filters on the label its metric actually has; fix the dashboard JSON if not.
- [ ] **Step 1c:** Run the runbook's ready check once on the NUC (`deploy/nuc-ops.md` § B-Telemetry, Check it, "Ready"), and confirm it prints the collector's ready answer.
- [ ] **Step 2:** In a real browser, open a `/s/` link and follow "Sign in". DevTools shows no request to `cloudflareinsights.com`. Then, signed out, open a `/s/` link, use "Sign in" (it opens `/login?next=/s/...`) and sign in. In DevTools Network, no request to `cloudflareinsights.com` carries `/s/`, and the page loaded after sign-in has no beacon script.
- [ ] **Step 3:** Stop `telemetry`. The site still works, and the admin card says "isn't answering" within a minute. Start it again.
- [ ] **Step 4:** After 24 h, compare memory against the budget. Apply the cut order if needed; if it still doesn't fit, stop and tell Andrew.
- [ ] **Step 5:** Update tracker row 81 and the memory note.

### Task C3: one week later

- [ ] **Check (Web Analytics):** In the Web Analytics data (GraphQL `rum*` datasets, through the Cloudflare connector), recorded paths never contain `?` and, after the deploy day, never start with a secret prefix (`/p/`, `/s/`, `/invite/`, `/confirm/`, `/reset/`).
- [ ] **Step 1:** Query `grafanacloud-usage` for the week's traces bytes and active series. Compare with the free plan (50 GB a month for traces, 14 days); look up the metrics limit then. Lower `otel_traces_sample_ratio` or histogram buckets if over half.
- [ ] **Step 2:** PR 3, docs only (no local tests):
  - `design/observability.md`: what's built; Sentry and Better Stack stay planned;
  - `design/01-architecture.md`, with a diagram;
  - `CLAUDE.md` NUC operations line;
  - `design/THREATMODEL.md`.
