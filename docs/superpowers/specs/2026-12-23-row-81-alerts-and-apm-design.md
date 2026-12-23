# Row 81 follow-on: alerts, an APM screen and a front page (design)

**Status:** approved by Andrew 2026-12-23 (option C, "you have full authority to make it happen").
**Builds on:** `docs/superpowers/specs/2026-12-21-row-81-performance-monitoring-design.md`, `design/observability.md`.

## Why

Andrew, 2026-12-23: the Grafana data is hard to read next to New Relic. What he used there:
"I could see slow calls and dig down on why (database, network, cpu, etc.) and it was obvious
when the site was down or slower than normal." He wants an email and a text when the site is
down or slow.

Core goal (`design/00-vision.md`): a diary that just works for a busy family. Knowing within
minutes that it is down, without having to look, serves that directly.

## Goals

1. A list of slow requests; one click shows where the time went (database, Redis, photo
   storage, outside calls) and how busy the NUC was then.
2. One page that says at a glance whether anything is wrong now.
3. Alerts:
   - **Down**: the website or the API fails from outside for 5 minutes → **text and email**;
     an email when it recovers.
   - **Slow**: much slower than usual for 15 minutes → **email**.
   - **NUC silent**: no data from the NUC for 10 minutes → **email**.
   - **Texts only 09:00–21:00 Pacific** (Andrew: "a blackout time for sms between 9pm - 9am").
     Email at any hour.

## Non-goals and anti-goals

- No paid Grafana plan. Everything stays inside the free tier (pricing page, read 2026-12-23):
  10,000 active series, 2,232 Application Observability host hours, 100,000 synthetic API
  test executions a month, 3 IRM users, 14 days' retention for metrics and traces.
- No alert that texts on a blip: a home-internet hiccup must not wake or nag anyone.
- No family data in any new place. Checks load public pages only; alerts carry numbers only.
- Not replacing the admin panel's "Needs attention" box: it stays for in-app problems.

## Approaches (Andrew picked C)

- **A. Grafana's Application Observability** (its ready-made APM screens): service overview,
  slowest operations, click through to one request's timeline, service map. Maintained by
  Grafana. Costs host hours (one NUC ≈ 744 a month, inside 2,232) and the span metrics Grafana
  derives from traces.
- **B. Our own dashboards only.** No new limits used; my imitation of New Relic, maintained here.
- **C. Both (chosen):** A for digging in, one small front page of our own, plus the alerts.
  Matches Andrew's standing preference for long-maintained tools over custom ones. If A breaks
  a free limit, turn it off and keep the front page.

## Design

### 1. Make room under 10,000 series (collector, `deploy/telemetry/config.alloy`)

Active series were 8,362 on 2026-12-23 (usage data source). Drop the families no panel or alert
uses (checked with grep over `deploy/grafana/` and the admin panel):

| Family | Series (12-23) | Where it comes from |
|---|---|---|
| `http_server_request_body_size_*`, `http_server_response_body_size_*` | 1,584 | the apps' HTTP instrumentation (OTLP) |
| Garage internals: `table_*`, `rpc_*`, `block_*`, `api_admin_*` (its own admin API, which our scrape calls) | about 870 | Garage admin API scrape |
| `redis_commands_latencies_usec*`, `redis_latency_percentiles_usec` | 570 | Redis exporter |
| Caddy size histograms and the duplicate response-duration histogram | 648 | Caddy scrape |
| `pg_statio_user_tables_*` (per-table block counters) | 464 | Postgres exporter |

Scraped families are dropped in `prometheus.relabel "labels"` (a `drop` rule on `__name__`);
OTLP families with an `otelcol.processor.filter` on metric name before the batch. About 4,100 series go (measured from 8,057 counted
by name on 12-23). Target: under 5,000, leaving room for span metrics and synthetic checks. The filter test asserts each
dropped family never leaves and a kept one (`http_server_request_duration_seconds`) still does.

### 2. Count the NUC as one host

Set the resource attribute `grafana.host.id = "pd-nuc-1"` in the collector, after the
resource allowlist, on traces and metrics. It names the box, not a person; Application
Observability then counts one host. The Python and web scrubbers are unchanged (the collector
adds it after them). The filter test asserts it is present on what leaves.

### 3. Application Observability

Grafana's metrics generator already derives span metrics (`traces_spanmetrics_*`, 62 series on
12-23). Open the app, confirm it lists api, web and worker, and that its host count is 1. If it
needs a setting switched on, do it with the admin key.

### 4. Outside checks (Synthetic Monitoring, already initialised on the stack)

Two HTTP checks, each from **two** public probes, **every 2 minutes**:
`2 checks × 2 probes × 21,600 = 86,400` executions a month (limit 100,000).

- Website: `https://perfectday.andrewlass.com/`, expect 200.
- API: `https://perfectday-api.andrewlass.com/readyz`, expect 200 (it already reports storage
  and database readiness, and is already public).

Two probes, so one probe's own trouble is not an outage.

### 5. Alert rules (Grafana-managed, folder "Perfect Day")

| Rule | Condition | Label |
|---|---|---|
| Website down / API down | every probe failing (`probe_success` max over probes = 0), pending 5 min | `notify=page` |
| Slow | outside check time, 15-minute average, above 3× its 7-day median **and** above 1 s | `notify=email` |
| Server errors | API 5xx share over 15 min above 5 %, with at least 20 requests | `notify=email` |
| NUC silent | no `node_memory_MemAvailable_bytes` for 10 min | `notify=email` |

"No data" on the down rules counts as firing; "no data" on the slow and error rules does not
(little traffic is normal at night).

### 6. Who is told, and when

- Contact point **email**: Andrew's address (set in Grafana only; never committed).
- Contact point **text**: Grafana IRM integration → escalation chain → Andrew, by SMS. Andrew
  verifies his own phone number in IRM (free tier texts +1 numbers).
- Notification policy: `notify=page` → email **and** text; `notify=email` → email only.
- Mute timing **"night"**, 21:00–09:00 `America/Los_Angeles`, on the text route only.
- Recovery messages by email.

### 7. Front page dashboard "Perfect Day: at a glance"

- Top row, coloured tiles: Website up, API up, NUC sending, Errors today, Slowest page today.
- Outside check response time, with the 7-day usual as a band.
- Table: slowest API routes (24 h, 95th percentile and count), each linking to its traces.
- Table: the slowest requests of the last 24 h from traces, each opening its timeline.
- NUC memory and processor, the same time axis.
- Links to Application Observability and the three existing dashboards.

### 8. Everything as code

Alert rules, contact-point names (no addresses), policy, mute timing, checks and the dashboard
live in `deploy/grafana/`, applied with the admin service-account key by a small script that
never prints it. Claude reads them back through the read-only Grafana connector.

## Promise to families

Does not touch it: no new family data goes anywhere. Checks load public pages; the host id
names the NUC; alerts and texts carry counts and timings to Andrew only.

## Verification

1. Series after the collector change: under 5,000 (usage data source), and every panel of the
   three dashboards still returns data.
2. Application Observability shows api, web and worker; host count 1.
3. Both checks report success from both probes; executions estimate ≤ 86,400.
4. Test notifications reach Andrew's email and phone.
5. A temporary always-firing `notify=page` rule during the day texts and emails; the mute
   timing's preview shows the text route muted 21:00–09:00 Pacific.
6. Front page: every panel returns data.

## Left to the builder

Exact probe locations (two in the western US), panel colours, the alert message text (plain,
says what is wrong and links the front page).
