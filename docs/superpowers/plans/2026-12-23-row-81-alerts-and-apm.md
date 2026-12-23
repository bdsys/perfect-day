# Row 81 follow-on: alerts, APM screen and front page — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Andrew learns within minutes, by email and (09:00–21:00 Pacific) by text, when Perfect Day is down or slow, and can open one page to see what is wrong and click into a slow request.

**Architecture:** The NUC's Alloy collector drops unused metric families and stamps one host id; Grafana Cloud's Synthetic Monitoring probes the public site; Grafana-managed alert rules route by a `notify` label to an email contact point and an IRM (SMS) contact point with a night mute timing; a new dashboard is the front page. Grafana objects live as JSON in `deploy/grafana/` and are applied by `scripts/grafana/apply.py` with the admin service-account key.

**Tech Stack:** Grafana Alloy v1.23 (OTTL, `otelcol.processor.filter`), Grafana Cloud (Alerting provisioning API, Synthetic Monitoring, IRM, Application Observability), Python 3 standard library, bash script tests.

**Spec:** `docs/superpowers/specs/2026-12-23-row-81-alerts-and-apm-design.md`

## Global Constraints

- Free tier only: under 10,000 active series (target under 5,000 after Task 1), at most 100,000 synthetic API executions a month, at most 3 IRM users.
- Texts muted 21:00–09:00 `America/Los_Angeles`; email at any hour.
- No email address, phone number, token or Grafana id in the repo. `apply.py` never prints the key.
- No family data in anything new: checks load public pages only; `grafana.host.id = "pd-nuc-1"`.
- `config.alloy` stays `alloy fmt`-clean; the filter test stays green.
- Down = all probes failing for 5 min; slow = 15 min; NUC silent = 10 min.
- Commit trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; PRs end with the Claude Code line; merge only through a PR with the required checks, never `--admin`.

## Review Focus

1. **A dropped family a panel still uses** → panel goes blank. Task 1 greps every dashboard and the admin panel for each dropped name; Task 5 runs every panel query against live data.
2. **Night outage still down at 09:00** → a text should arrive at 09:00. Task 4 checks the policy's `group_interval`/`repeat_interval` so a still-firing alert is re-sent after the mute ends, and records it in the README.
3. **Little traffic at night** → slow/error rules must not fire on no data. Task 3 sets `noDataState: OK` on those, `Alerting` on down rules; the config test asserts it.
4. **One probe's own fault** → no "down" alert. Task 3's down rule needs every probe failing (`max by (job) (probe_success) == 0`).
5. **Re-running `apply.py`** → no duplicates. Fixed `uid`s everywhere; the config test asserts each object has one.

---

### Task 1: Collector drops unused families and stamps the host id

**Files:**
- Modify: `deploy/telemetry/config.alloy` (new `otelcol.processor.filter "unused"` between `transform "private"` and `batch "out"`; resource statements in `transform "private"`)
- Test: `scripts/nuc/tests/telemetry-filter.test.sh` (metrics fixture and checks)

**Interfaces:** Produces the resource attribute `grafana.host.id = "pd-nuc-1"` on every span and metric that leaves.

- [ ] **Step 1: Failing test.** Add to the inline metrics fixture gauges named
  `http.server.request.body.size`, `http.server.response.body.size`, `table_get_request_duration`,
  `rpc_duration`, `block_bytes_read`, `api_admin_request_duration`, `redis_commands_latencies_usec`,
  `redis_latency_percentiles_usec`, `caddy_http_request_size_bytes`, `caddy_http_response_size_bytes`,
  `caddy_http_response_duration_seconds`, `pg_statio_user_tables_heap_blocks_hit`, and keep
  `http.server.request.duration` and `caddy_http_request_duration_seconds`. Checks:
  each dropped name absent from captured metrics; the two kept names present;
  `grafana.host.id == "pd-nuc-1"` on every captured resource (spans and metrics).
- [ ] **Step 2:** `bash scripts/nuc/tests/telemetry-filter.test.sh` → FAIL on the new checks only.
- [ ] **Step 3: Implement.** Filter with `metrics { metric = [ "IsMatch(name, \"<regex>\")" ] }`, one regex:
  `^(http\.server\.(request|response)\.body\.size|(table|rpc|block|api_admin)_.*|redis_(commands_latencies_usec|latency_percentiles_usec)|caddy_http_(request_size_bytes|response_size_bytes|response_duration_seconds)|pg_statio_user_tables_.*)$`.
  Resource statements: `set(attributes["grafana.host.id"], "pd-nuc-1")` in both resource contexts, after the deletes. Comment why (Application Observability host count; names the box, not a person).
- [ ] **Step 4:** Test passes; `grep` each dropped family over `deploy/grafana/*.json apps/admin` → no hit.
- [ ] **Step 5:** Commit. Then full `make test-all`, dev-stack check, PR, CI, merge, deploy (`40-update.sh`), and after 35 min read `grafanacloud_instance_active_series` (usage data source): expect under 5,000.

### Task 2: `apply.py` and the config test

**Files:**
- Create: `scripts/grafana/apply.py`, `scripts/tests/grafana-config.test.sh`
- Modify: `deploy/grafana/README.md`

**Interfaces:**
- `apply.py [--dry-run] [what…]` where `what` ∈ `dashboards folder mute-timings contact-points policy rules checks`; default all. Reads `GRAFANA_URL` and `GRAFANA_ADMIN_TOKEN` from the environment (Claude passes them from `~/.claude.json` without echoing). `--dry-run` validates and prints what it would send, minus secrets.
- Contact-point addresses are filled at apply time: email from the Grafana org's Admin user (`GET /api/org/users`), never from the repo.
- Writes use the provisioning API with fixed uids (`PUT` when present, `POST` otherwise).

- [ ] **Step 1: Failing test** `grafana-config.test.sh`: every `deploy/grafana/**/*.json` parses; every object has a `uid`; no `@`, digit run of 7+ or `glc_`/`glsa_` token in those files; mute timing `night` is `21:00`–`09:00` `America/Los_Angeles`; every rule has `labels.notify` ∈ {`page`,`email`}; down rules `noDataState == "Alerting"`, others `"OK"`; policy routes `notify=page` to both contact points and mutes only the text route; `python3 scripts/grafana/apply.py --dry-run` exits 0 without a token.
- [ ] **Step 2:** Run → FAIL (files missing).
- [ ] **Step 3:** Write `apply.py` (standard library only, `urllib`), then the JSON in Tasks 3–5 makes the test pass.
- [ ] **Step 4:** Run → PASS. Commit.

### Task 3: Alert rules, contact points, policy, mute timing

**Files:** Create `deploy/grafana/alerting/{folder.json,mute-timings.json,contact-points.json,policy.json,rules.json}`

- Folder `Perfect Day` (uid `perfect-day`), shared with the dashboards.
- Mute timing `night`: times `21:00`–`24:00` and `00:00`–`09:00`, location `America/Los_Angeles`.
- Contact points: `pd-email` (email, address filled at apply), `pd-text` (Grafana IRM; uid recorded after Task 4 creates the IRM integration).
- Policy: root receiver `pd-email`, `group_by: [alertname]`, `group_wait 30s`, `group_interval 5m`, `repeat_interval 4h`; child routes `notify=page` → `pd-email` with `continue: true`, then `notify=page` → `pd-text` with `mute_time_intervals: [night]`.
- Rules (group `perfect-day`, every 1m):
  - `website-down` / `api-down`: `max by (job) (probe_success{job="<check>"}) == 0`, for 5m, `notify=page`, noData Alerting.
  - `site-slow`: `avg_over_time(probe_http_total_duration_seconds{job=~"website|api"}[15m]) > max(1, 3 * quantile_over_time(0.5, probe_http_total_duration_seconds[7d]))` per job, for 15m, `notify=email`, noData OK.
  - `api-errors`: 5xx share over 15m > 0.05 and request count ≥ 20, `notify=email`, noData OK.
  - `nuc-silent`: `absent_over_time(node_memory_MemAvailable_bytes[10m])`, `notify=email`, noData Alerting.
  - Each has a plain summary annotation and a link to the front page.
- [ ] Apply; read back through the connector (`/api/v1/provisioning/...`); send a test notification to `pd-email`; confirm it arrives (Gmail search, Andrew's own mailbox).

### Task 4: Text messages through IRM

- [ ] Create the IRM "Grafana Alerting" integration and an escalation chain "notify Andrew by SMS" through IRM's API if the admin key reaches it; otherwise hand Andrew the click steps.
- [ ] Andrew verifies his phone number in IRM (his step, his number).
- [ ] Record the contact point uid in `contact-points.json`; re-apply; a daytime test alert texts and emails.
- [ ] Confirm what happens to a page alert still firing at 09:00 (policy timings), and write it in the README.

### Task 5: Outside checks and the front page

**Files:** Create `deploy/grafana/synthetic-checks.json`, `deploy/grafana/at-a-glance.json`

- Checks `website` (`https://perfectday.andrewlass.com/`) and `api` (`https://perfectday-api.andrewlass.com/readyz`): HTTP, expect 200, every 120 s, two public probes, Oregon and Northern Virginia (Andrew 2026-12-23), timeout 10 s. If the Synthetic Monitoring app needs initialising, do it (or hand Andrew the one click).
- Dashboard `pd-at-a-glance`, folder `Perfect Day`: tiles (Website up, API up, NUC sending, Errors today, Slowest page today), outside-check time with 7-day median, table of slowest routes (24 h), table of slowest traces (24 h, TraceQL `{ resource.service.name="api" && kind=server } | select(span.http.route)` sorted by duration), NUC memory and processor; links to Application Observability and the three existing dashboards.
- [ ] Apply; run every panel query against live data; none empty except ones the README says may be (errors).

### Task 6: Application Observability

- [ ] Open the app's data through the API; confirm services api, web, worker; host count 1 (`grafana.host.id`). Switch on anything it needs.

### Task 7: Docs

- [ ] `deploy/grafana/README.md`: the new files, `apply.py`, 14-day retention for metrics (fix the "metrics keep longer" line), what each alert means and what to do.
- [ ] `deploy/nuc-ops.md`: § B-Telemetry gains "When an alert arrives".
- [ ] After it works in production: `design/observability.md` Alerting section; tracker row 81 note.
