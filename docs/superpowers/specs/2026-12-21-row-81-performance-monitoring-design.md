# Row 81: performance monitoring (Grafana Cloud and Cloudflare Web Analytics)

Tracker row 81. Design, 2026-12-21.

## Why

Andrew, 2026-12-03, adding the row: "an APM of some kind (New Relic, Dynatrace, etc.)". On 2026-12-21:

- "I'd like it to tell me performance. Database, api, web, any other components."
- "I REALLY need any solutions we have to be usable by you": Claude must be able to read the data itself, to help troubleshoot and explain what it says.
- Page names and timings, with no names, addresses, IDs or diary content, **may go to an outside company**.
- Start with **Cloudflare Web Analytics** (already on) and **Grafana Cloud** (free plan).

Core goal ([design/00-vision.md](../../../design/00-vision.md)): a diary that runs almost untouched. This serves it by showing what is slow or failing before a family notices. It costs nothing that families see, as long as the privacy rules below hold.

## Already done (2026-12-21, before this design)

- **Claude can read both tools.** Cloudflare: the official `cloudflare-api` connector (OAuth). Grafana: `grafana/mcp-grafana` run with `--disable-write`, as the service account `claude-readonly` (Viewer) on the stack `mightymockingbird1978.grafana.net`. Checked: metrics (`grafanacloud-prom`), logs (`grafanacloud-logs`) and traces (`grafanacloud-traces`) answer, and no tool that changes anything is offered.
- **Web Analytics read.** Over 30 days: largest contentful paint 1.30 s, interaction to next paint 56 ms, cumulative layout shift 0.024 (75th percentile); page load 0.49 s median, 1.62 s at the 90th percentile. Cloudflare samples about 1 in 10 page views.
- **Private-link secrets were reaching Web Analytics.** Two records in the last 30 days: a `/p/<secret>` page view (2026-12-01), and a `/login` page view whose "came from" was `/s/<secret>` (2026-12-05). The second was not a referrer leak: `/s/` has sent `Referrer-Policy: no-referrer` since 2026-12-04 (`apps/web/next.config.js`). The visitor followed the in-app "Sign in" link (`ShareLanding.tsx`, a Next `<Link>`, so no page load), and Cloudflare's beacon, already loaded on the `/s/` page, reported the route change with the previous path. No query strings are recorded (`requestPath` never contains `?`). Andrew approved a fix. The Free plan allows no Web Analytics rules ([limits](https://developers.cloudflare.com/web-analytics/limits/)), so it is a Configuration Rule instead: `disable_rum` on `perfectday.andrewlass.com` for paths starting `/p/`, `/s/`, `/invite/`, `/confirm/` or `/reset/` (zone phase `http_config_settings`, the zone's only configuration rule). Checked with a browser user agent: the beacon is gone from those pages and still on `/login`, `/diaries`, `/photos`, `/shared` and `andrewlass.com`. With no beacon on the private-link page, a visit that starts there has no beacon until a full page load, so the "came from" path is closed by the same rule (to be confirmed in a browser, see Verification). The rule also covers `/confirm/` and `/reset/` (row 127's emailed links), added 2026-12-21. The two stored records remain; no way to delete them has been found.

## Goals

1. For every API request and Celery task, and for the pages the web server renders itself: how long it took, whether it failed, and where the time went: database, Redis, photo storage (Garage), the AI, Google, Open-Meteo and email.
2. The health of each part: PostgreSQL, Redis, Garage, Caddy and the NUC itself (processor, memory, swap, disk).
3. The browser side stays on Cloudflare Web Analytics.
4. Claude can answer "why was this slow?" from the data alone, through the two connectors.
5. Everything stays inside the free plans.

## Non-goals

- **Logs stay on the NUC** (row 115, `perfectday_logs`). Nothing here sends log lines to Grafana.
- No alerting or paging yet. The admin panel's Needs attention box stays the alert.
- No Sentry, no Cloudflare Traces, no profiling.
- llm-hub's containers are not ours to instrument ([feedback: gateway is independent]). The NUC's host numbers include them, because they share the box.

## Anti-goals (a failure even if it works)

- Anything that identifies a family leaves the NUC: names, emails, entry or comment text, calendar titles and places, IP addresses, user or diary IDs, link secrets, query strings, SQL values, object keys, coordinates.
- A request or task gets slower or fails because Grafana is slow or unreachable.
- The shared NUC (8 GB, already 1.8 GB into swap on 2026-12-21) is starved.
- Something connects in to the home network.
- The free plan runs out and data stops arriving without anyone knowing.

## Approaches considered

| | How | Trade-off |
|---|---|---|
| **A. Collector on the NUC (chosen)** | The apps send OpenTelemetry data to a Grafana Alloy container, which also collects PostgreSQL, Redis, Garage, Caddy and host numbers, removes anything private, and sends it all out to Grafana Cloud | One more container (memory to measure). One place to enforce privacy and hold the Grafana key. Covers every part. |
| B. Apps send straight to Grafana Cloud | OpenTelemetry in each app, no collector | Lighter, but misses database, Redis, Garage and host health. The Grafana key would be in every app container, and privacy would be enforced only inside each app. |
| C. Grafana Beyla | eBPF instrumentation with no code changes | Needs high privileges on a shared host, and gives less detail (no per-query or per-call breakdown). |

Andrew chose Grafana Cloud. A was laid out and recommended on 2026-12-21, and Andrew went ahead without objecting. It also fits his preference for long-lived tools ([feedback: long-term support]): OpenTelemetry is a CNCF standard, and Alloy and Grafana are the same open-source software we could run ourselves later.

## Design

### Part 1: privacy fixes and the announcement (ships first, its own PR)

1. **Referrer and beacon.** `next.config.js` already sends the private-link headers (`no-referrer`, `noindex`, `no-store`) on `/p/`, `/s/`, `/confirm/`, `/reset/` and `/unsubscribe`, with a test (`apps/web/src/app/p/__tests__/nextConfig.test.ts`). Add `/invite/`, the one secret-in-the-address page missing. The Cloudflare rule is extended to `/confirm/` and `/reset/` (`/unsubscribe` carries its token in the query string, which Web Analytics does not record, so it stays measured); Andrew said yes, see Andrew's answers. Sign-in reaches secret pages by a full page load, so the beacon on `/login` never sees them.
2. **Record the Cloudflare rule** in `deploy/cloudflare.md`: what it does, why, how to check it (curl with a browser user agent, look for `data-cf-beacon`), and that the Free plan has no Web Analytics rules.
3. **Announce on `/ai`** (`apps/web/src/lib/aiPage.ts`, "Who else gets anything?"), and move the page's date (`AI_TERMS_VERSION`, kept equal in `apps/api/app/core/ai_agreement.py`). Proposed text:
   - "Grafana, a monitoring service: how long our server took to answer each page and finish each job, and whether it worked. Never your diary, your name, your email, your address or where you are."
   - "Cloudflare also measures how fast pages load in your browser, without cookies, and never records the secret part of a private link."
4. **Promise to families: touched, announced, no off switch.** After the rules in part 3 below, what leaves is the server's timings and the names of its pages, not a family's data. So it falls outside "a new third party receiving families' data", and needs no control to turn it off. It is still a change families are told about first. (Andrew, 2026-12-21: no off switch.)
5. **Privacy inventory.** A new section in `design/08-security-privacy.md`, "Performance data (row 81)": what is sent, what never is, who can read it (Andrew; Claude through the read-only key), Grafana's retention (traces 14 days; metrics to be confirmed after the first week), the Cloudflare rule. This one ships with part 1, because it is the record of what we promise.

### Part 2: instrumentation and the collector

**The collector.** A `telemetry` service running Grafana Alloy, in `docker-compose.nuc.yml` only (dev and CI never run it):

- Receives OTLP from our containers on the compose network. No port is published to the host or the network.
- Has a memory limit. Starting guess: 256 MB, to be set from measurement.
- Holds the only Grafana Cloud key: an access policy token with `metrics:write` and `traces:write` only, so it cannot read and cannot send logs.
- Collects health numbers itself, with Alloy's built-in exporters:
  - PostgreSQL, through a read-only monitoring role (`pg_monitor`) with its own password in `app.env`;
  - Redis;
  - Garage's `/metrics` on its admin API (internal port 3903);
  - Caddy: a metrics endpoint reachable only from the compose network (the Caddyfile has `admin off` today);
  - the NUC host: `/proc` and `/sys` mounted read-only.
- **No Docker socket** (root-equivalent; row 115 ruled it out too). So no per-container numbers from Docker; each app's own process memory and CPU come from its OpenTelemetry runtime metrics instead.
- **Second layer of privacy:** before export it deletes the attributes listed in "Privacy rules" below. The apps already leave them out; this catches what slips through.
- If Grafana is unreachable it buffers within its memory limit, then drops. It never holds up the apps.

**The apps** (api, worker, beat and web; the admin service is left out, see below):

- Python (api, worker, beat): the OpenTelemetry SDK with these instrumentations:
  - FastAPI;
  - SQLAlchemy and asyncpg;
  - Redis;
  - httpx (the AI SDKs and other outbound HTTP);
  - botocore (Garage);
  - Celery: traces carry over from a request to the task it queued.
- Google's API client uses httplib2, which has no OpenTelemetry instrumentation. Wrap our Google calls in a manual span named for the operation (for example `google.calendar.events.list`). The span carries the time and the outcome, never the URL.
- Web (Next.js standalone server): Next's built-in OpenTelemetry support (`instrumentation.ts`), exporting to the collector, for the time the server spends rendering. Nearly every page is a client component: the browser fetches the page shell from Next, then calls the API itself (`NEXT_PUBLIC_API_URL`). Only the `/p/` pages call the API from the Next server (`apps/web/src/lib/publicApi.ts`), and there W3C `traceparent` joins the two. **Changed in the build (2026-12-21):** the web server sends no trace headers and the API trusts none from outside (a `traceparent` from the internet is client-controlled), so `/p/` pages show as two traces too: one in web, one in api. **So a signed-in page view is not one trace.** The browser's side is Cloudflare Web Analytics (load times per page); the server's side is the API's own traces, per route. Joining them would need tracing in the browser (for example Grafana Faro), which sends families' IP addresses to Grafana: ruled out by the anti-goals. (My call.)
- **Off unless configured.** Every app exports only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set (the NUC's `app.env`). Dev, CI and tests send nothing, and the test suite runs the same with it unset. Export is batched in the background: a slow or absent collector never delays a request.
- **Sampling.** At today's traffic (a few hundred page views a month), keep 100% of traces. One setting can lower the ratio if the free plan gets close.
- **Left out:** `/healthz`, `/readyz`, `/metrics`, the admin service and Celery's own ping tasks, so polling doesn't drown real traffic.
- **Logs to traces.** The trace ID is added to every structlog line alongside `request_id`. A slow trace in Grafana can then be found on the admin panel's Logs page; the log lines themselves stay home.

### Privacy rules (enforced in the apps and again in the collector)

| Kept | Removed or never recorded |
|---|---|
| Route pattern as the span name (`GET /v1/diaries/{diary_id}`), method, status code, duration | Full URL, path with real IDs, query string (`url.full`, `url.path`, `url.query`, `http.target`) |
| Service name, version (git SHA), deploy environment | Client IP (`client.address`, `net.peer.ip`), user agent, all request and response headers |
| Outbound calls: host, method, status, duration, operation name | Outbound URLs and paths (Google event IDs, Open-Meteo coordinates), request and response bodies |
| SQL operation and table (`SELECT diary_entries`), duration, row count | SQL parameter values. Statement text is kept only if a test shows no literal values in it; otherwise only operation and table. |
| Error type only (`exception.type`, e.g. `ValueError`, on the exception event) | `exception.message` (any text, `safe_error_text` included), raw tracebacks, the span status description. Both scrubbers and the collector drop them. |
| Celery task name, queue, outcome, retries | Task arguments and results |
| S3 operation and bucket | Object keys |
| | User, diary or entry IDs in any attribute, anywhere |

### Admin panel

The home page's Needs attention box shows when the collector is down or has failed to send for 15 minutes: "Performance data: not reaching Grafana since <time>. Check the telemetry container (deploy/nuc-ops.md § B-Telemetry)." Admin tools go in the panel, never SSH-only ([row 123 ruling]). The source is Alloy's own health endpoint or metrics, read over the compose network.

### Setup on the NUC

- `15-update-config.sh --grafana-cloud` asks for the stack's OTLP endpoint, instance ID and write token, and stores them in `app.env` without echoing the token.
- `40-update.sh` adds the PostgreSQL monitoring password with `envfile.py ensure`, and starts the `telemetry` service only when the Grafana settings are present. Without them, everything runs as today.
- Runbook: `deploy/nuc-ops.md` § B-Telemetry (check it, change the key, turn it off, how much memory it uses).

### Grafana side

- Andrew creates the write-only access policy token, with Claude walking him through it.
- **Dashboards are kept as JSON in the repo** (`deploy/grafana/`): an overview (requests, errors, slowest routes, time by dependency), one for components (PostgreSQL, Redis, Garage, Caddy, host) and one for Celery tasks. Claude's key is read-only, so Andrew imports them (or a later setup step does). Grafana Cloud's own Application Observability screens may build themselves from OpenTelemetry data; whether they are on the free plan is unknown, so the dashboards don't depend on them.
- **Free plan watch.** Grafana's free plan gives 50 GB a month for logs and traces, kept 14 days. Its metrics allowance was not found ([free tier](https://grafana.com/products/cloud/free-tier)). After the first week, Claude reads the `grafanacloud-usage` data source to check usage against the plan. If needed: fewer histogram buckets, a lower trace ratio, fewer host metrics.

## Memory budget (my call; Andrew to correct)

Measure on the NUC over 24 hours before and after (`free -m`, `docker stats`, swap used).

- **Go:** available memory stays above 3 GB (4.1 GB on 2026-12-21), and swap use grows by no more than 300 MB.
- **If it doesn't fit,** cut in this order, measuring after each step:
  1. Caddy metrics;
  2. Garage metrics;
  3. beat's instrumentation;
  4. host metrics down to memory, swap, CPU and disk only.

  The API, worker and PostgreSQL numbers are kept to the last: they are the "database, api" Andrew asked for first.
- **If it still doesn't fit:** stop, and bring it back to Andrew rather than accept more swap.

## Rollout

1. **PR 1:** part 1 (referrer fix, `/ai` text and date, `deploy/cloudflare.md`, the `design/08` section). Deployed before PR 2, as with #210.
2. **PR 2:** the collector, instrumentation, admin card, runbook, dashboards.
3. **PR 3, after it works locally and in production** ([feedback: design docs after it works]): `design/observability.md` (the plan becomes what's built; Sentry and Better Stack stay "planned"), `design/01-architecture.md` with a diagram, `CLAUDE.md` NUC operations line, `design/THREATMODEL.md`.

## Verification

**Automated (PR 2):**

- **Privacy test.** Use an in-memory span and metric exporter. Drive:
  - an API request on a private-link route with a made-up secret;
  - a save that fails with a made-up calendar title, place and email (row 78's pattern);
  - a Celery task with those values in its arguments;
  - outbound Google and Open-Meteo calls with made-up IDs and coordinates.

  Then assert that none of these strings appear in any span name, attribute, event, link or resource: the made-up values, IP addresses, UUIDs, query strings, object keys.
- **Collector config test.** Run Alloy on a fixture of spans that do contain the forbidden attributes, and assert that what it would export has none. It runs in CI if Alloy can run there; otherwise as a NUC script test, like `keep-logs.test.sh`.
- **Off by default.** `make test-all` passes with no OpenTelemetry settings, and nothing is sent.
- **Unreachable collector.** With the endpoint pointing at a closed port, request latency in a smoke test is unchanged and no errors are raised.
- **Part 1.** A test that `/p/x`, `/s/x` and `/invite/x` send `Referrer-Policy: no-referrer` and other pages don't change. The `/ai` date test (front and back end equal) passes.
- `make test-all`, then the dev stack check (CLAUDE.md), before each merge.

**On the NUC, after deploying (Claude, through the connectors and `ssh-nuc`):**

- Tempo has traces from api, web and worker. An API request shows its database, Redis and outbound spans in one trace, and a request that queues a task links to the task's trace.
- In a real browser, open a `/s/` link, follow "Sign in", and confirm no request goes to `cloudflareinsights.com` (DevTools network tab). Then sign in from that page: the return to the `/s/` link is a full page load, and still no request carries `/s/`.
- Prometheus has PostgreSQL, Redis, Garage, Caddy and host metrics.
- Searching Tempo and Prometheus finds no attribute value matching an IP address, a UUID, `/p/`, `/s/`, `/invite/`, `?`, or a known calendar title (counted, never printed).
- NUC memory and swap before and after; the collector stays under its limit.
- `curl` shows `Referrer-Policy: no-referrer` on a `/p/` page. The Cloudflare beacon is still absent on private-link pages and present elsewhere.
- Stopping the collector leaves the site working, and the admin card says so within 15 minutes.
- One week later: usage against the free plan.

## Left to the builder

- Exact Alloy pipeline and component names, histogram buckets, batch sizes, the memory limit (from measurement).
- How Caddy exposes metrics only on the compose network.
- Which Python instrumentation packages and versions, kept to those maintained by the OpenTelemetry project.
- Whether SQL statement text passes the privacy test (if not, operation and table only).
- How the admin panel reads the collector's health.

## Andrew's answers (2026-12-21)

1. **No off switch.** Server timings and page names are not families' data; announced on `/ai`, no control.
2. **Extending the Cloudflare rule:** "Yes you can extend the cloudflare rule" (2026-12-21). The rule now covers `/p/`, `/s/`, `/invite/`, `/confirm/` and `/reset/`; verified live 2026-12-21: the beacon is absent on those and present on `/login`, `/diaries`, `/photos`, `/shared`, `/forgot` and `/unsubscribe`. `/unsubscribe` keeps its token in the query string, which Web Analytics does not record, so it stays measured. The rule only works on a fresh page load: `/login?next=/s/<token>` loads the beacon, and a client-side jump to `next` would let it report the secret path, so the app now reaches secret pages after sign-in by a full page load (`SECRET_PATH`, `goNext` in `apps/web/src/lib/nextPath.ts`).
