# Row 135 item 3: Uptime target (Grafana SLO) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One "are we keeping our promise" number for the API, 99.5% of requests good over 28 days, with burn-rate alerts and two At a glance tiles.

**Architecture:** The SLO is a JSON file in the repo (`deploy/grafana/slo/api-uptime.json`) that `scripts/grafana/apply.py` sends to the Grafana SLO plugin's API as a new `slo` step. It is matched by name, so a rerun updates the same SLO instead of making a second one. The plugin makes its own recording rules and its two burn-rate alert rules. Our routing labels on those rules send them down the existing email and text routes. The dashboard tiles read the raw request numbers directly, so they don't depend on the plugin's internal metric names.

**Tech Stack:** Python 3.12 (`apply.py`, pytest), Grafana SLO plugin HTTP API (`/api/plugins/grafana-slo-app/resources/v1/slo`, OpenAPI `slo-api.yaml`, read 2026-12-24), Grafana dashboard JSON.

**Spec:** `docs/superpowers/specs/2026-12-23-row-135-telemetry-next-steps-design.md` § 3 (approved by Andrew 2026-12-23).

## What the data says (read 2026-12-24 from Grafana)

- `http_server_request_duration_seconds` (service `api`) has a `le="1"` bucket. Labels used: `http_route`, `http_request_method`, `http_response_status_code`.
- Good share over the last **2 days: 97.2%**. Almost every miss was `GET /v1/photos/{photo_id}` over 1 s (148 of 153). Since #289 (photo queue, deployed about 07:20 UTC 12-24): **99.76%** over 10 hours. The spec said "we currently meet it". That was true only from #289 on, so the 28-day number starts a little under 99.5% and climbs as the slow days age out.
- About 170 counted requests an hour, steady. Most of them come from the real-visitor check (item 1): 8 runs an hour of about 20 requests each.

## Global Constraints

- Target: **99.5% over 28 days**; good = not 5xx **and** under 1 second; `/readyz` and `/healthz` don't count (spec, verbatim).
- Alerts: fast burn → texts and email, same quiet hours (`notify=page`); slow burn → email only (`notify=email`). Labels also carry `app=perfect-day`, like every rule of ours.
- Nothing personal in any file: the existing `test_nothing_personal_or_secret_in_the_files` covers every file under `deploy/grafana/`.
- Free plan only. The SLO's recording rules add about 25 series (spec); verify after apply.
- The Grafana key is never printed; `apply.py` reads `GRAFANA_ADMIN_TOKEN` from the environment as today.

**My calls (flagged for Andrew):**
1. **OPTIONS (browser "may I call you?" checks) don't count either.** They're answered in milliseconds and would pad the good share, and nobody waits on them.
2. **`minFailures` 10 on both alerts.** With about 170 requests an hour, a fast burn (about 7% bad in an hour) is about 12 bad requests. Without this, 2 slow photos in a quiet hour could text Andrew.

## Review Focus

1. A rerun of `apply.py slo` must update the one SLO, never make a second (matched by name).
2. An SLO name that exists twice on the stack (made by hand) must stop the apply with a clear message, not update a random one.
3. The tiles must show a number, not "No data", in a quiet hour: `or vector(1)` when there were no requests (nothing bad happened).
4. The plugin replies to POST with `{"uuid": ...}`; a reply without one must fail loudly.
5. `--dry-run` must check the SLO file and count it without a token, like the other steps.

---

### Task 1: The SLO file and the `slo` step in apply.py

**Files:**
- Create: `deploy/grafana/slo/api-uptime.json`
- Modify: `scripts/grafana/apply.py` (`STEPS`, `plan()`, `apply()`, dry-run counts, new `apply_slos`)
- Test: `apps/api/tests/unit/test_grafana_alerting.py`

**Interfaces:**
- Produces: `SLO_DIR = GRAFANA_DIR / "slo"`; `files["slo"]: list[dict]` (every `*.json` in `SLO_DIR`, sorted); `apply_slos(grafana, slos: list[dict]) -> None`; step name `"slo"`, placed after `"rules"` in `STEPS`.

**The file** (exact values; `description` is plain words):
- `name`: `"API answers well"`
- `description`: `"99.5% of API requests answer without a server error and in under 1 second, over 28 days. Health checks and browser preflights don't count."`
- `objectives`: `[{"value": 0.995, "window": "28d"}]`
- `destinationDatasource`: `{"uid": "grafanacloud-prom"}`
- `query.type` `"ratio"`, `groupByLabels` `[]`:
  - `successMetric.prometheusMetric`: `http_server_request_duration_seconds_bucket{service_name="api",le="1",http_route!~"/readyz|/healthz",http_request_method!="OPTIONS",http_response_status_code!~"5.."}`
  - `totalMetric.prometheusMetric`: `http_server_request_duration_seconds_count{service_name="api",http_route!~"/readyz|/healthz",http_request_method!="OPTIONS"}`
- `labels`: `[{"key": "app", "value": "perfect-day"}]`
- `alerting.labels`: `[{"key": "app", "value": "perfect-day"}]`; `alerting.advancedOptions.minFailures`: `10`
- `alerting.fastBurn.labels`: `[{"key": "notify", "value": "page"}]`; annotation `summary` = `"The API is failing or slow for many requests right now (uptime target burning fast)."`
- `alerting.slowBurn.labels`: `[{"key": "notify", "value": "email"}]`; annotation `summary` = `"The API has been failing or slow more than it should for hours (uptime target burning slowly)."`
- No `uuid` in the file: the stack assigns it.

- [ ] **Step 1: Write the failing tests** in `test_grafana_alerting.py`:
  - `test_uptime_target_is_the_one_andrew_approved`: loads the file; asserts the objective `0.995`/`"28d"`, both metrics contain `le="1"` (success only), `http_route!~"/readyz|/healthz"` and `http_request_method!="OPTIONS"`, success has `http_response_status_code!~"5.."`, and total doesn't.
  - `test_uptime_alerts_follow_our_routes`: fast burn labels `{"notify": "page"}`, slow burn `{"notify": "email"}`, shared `{"app": "perfect-day"}`, `minFailures == 10`; and both `notify` values are matched by a route in `policy.json`.
  - A `_FakeSlo` (same pattern as `_FakeIrm`) holding a list of SLOs and recording calls. Then:
    - `test_apply_slo_creates_when_missing`: one POST to `/api/plugins/grafana-slo-app/resources/v1/slo`, with no uuid in the body.
    - `test_apply_slo_updates_the_one_with_its_name`: a PUT to `…/v1/slo/<uuid>` whose body has that `uuid`, and no POST.
    - `test_apply_slo_refuses_two_with_the_same_name`: raises `ApplyError` naming the SLO, with no write calls.
    - `test_apply_slo_needs_a_uuid_back`: a POST reply without `uuid` raises `ApplyError`.
  - Extend `test_dry_run_needs_no_token` to expect a line `  slo: 1`.

- [ ] **Step 2: Run them; they fail**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_grafana_alerting.py -q -k "uptime or slo or dry_run"`
Expected: FAIL (file missing, `apply_slos` not defined, no `slo:` line).

- [ ] **Step 3: Write the file and `apply_slos`.** List with GET `…/v1/slo` (reply `{"slos": [...]}`), match on `name`, PUT `…/v1/slo/{uuid}` with the body plus `uuid`, or POST and require `uuid` in the reply. Print `  slo <name>: <uuid>` (no secrets in it). `plan()` loads `SLO_DIR/*.json` and raises `ApplyError` if any objective isn't between 0.9 and 0.9999.

- [ ] **Step 4: Run them; they pass, then the whole file**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_grafana_alerting.py tests/unit/test_grafana_dashboards.py -q`
Expected: all pass.

- [ ] **Step 5: Commit** `feat(grafana): API uptime target as an SLO, applied by apply.py (row 135 item 3)`

### Task 2: At a glance tiles, docs

**Files:**
- Modify: `deploy/grafana/at-a-glance.json`, `deploy/grafana/README.md`, `deploy/nuc-ops.md`
- Test: `apps/api/tests/unit/test_grafana_dashboards.py`

**Interfaces:**
- Consumes: Task 1's metric selectors, verbatim (the tiles and the SLO must count the same requests).

**Layout:** A new row `"Uptime target (99.5%, 28 days)"` at `y=12`, below "Sign-in to photo". Every later panel moves down by 5 (row height 1 + tiles 4). The row holds two stat tiles, `h=4`, `w=6`:
- `"Requests answered well, 28 days"`: `GOOD/TOTAL` over `[28d]` with `or vector(1)`, unit `percentunit`, 2 decimals, thresholds red below `0.995`, green at `0.995`.
- `"Allowance left, 28 days"`: `1 - (1 - GOOD/TOTAL) / 0.005`, clamped with `clamp_min(..., -1)`, unit `percentunit`, 0 decimals, thresholds red below `0`, orange below `0.25`, green at `0.25`. The description: "0.5% of requests may be bad in 28 days. This is how much of that is left. Below 0 means we missed the target."
- GOOD and TOTAL are `sum(increase(<Task 1 success>[28d]))` and `sum(increase(<Task 1 total>[28d]))`.
- Each tile has a panel link `"Open the uptime target in Grafana"` → `/a/grafana-slo-app/manage-slos`.

- [ ] **Step 1: Write the failing tests** in `test_grafana_dashboards.py`:
  - `test_at_a_glance_shows_the_uptime_target`: both titles are present, and their exprs contain the exact selectors from `deploy/grafana/slo/api-uptime.json` (read from the file, not copied), `[28d]` and `or vector(1)`.
  - The existing `test_panels_never_overlap` covers the move. Run it as is.

- [ ] **Step 2: Run them; they fail**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_grafana_dashboards.py -q`
Expected: FAIL on the new test only.

- [ ] **Step 3: Add the row and tiles; move the later panels.** Write the JSON with indent 2, so the diff stays small. Then the docs:
  - README: a section "Uptime target (row 135)" covering what counts, the two alerts and the `apply.py slo` step.
  - nuc-ops: an entry for "Uptime target burning" that says what to look at (At a glance → Where to look), and that a slow-photo morning is the usual cause.

- [ ] **Step 4: Run them; they pass**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_grafana_alerting.py tests/unit/test_grafana_dashboards.py -q`
Expected: all pass.

- [ ] **Step 5: Commit** `feat(grafana): uptime target tiles on At a glance; runbook (row 135 item 3)`

### Task 3: Checks, merge, apply, verify

No code. This needs no NUC deploy: only Grafana changes.

- [ ] `make test-all` through `heavy.sh` (`nice -n 19`, `TEST_WORKERS=2`), then the dev-stack check. Expected: green; smoke 17/17.
- [ ] PR, CI 11/11, merge.
- [ ] From main: `. ~/perfect-day-tools/grafana/env.sh && python3 scripts/grafana/apply.py --dry-run`, then `python3 scripts/grafana/apply.py dashboards slo`. Expected: `slo API answers well: <uuid>` and `applied`. Run it a second time. Expected: the same uuid, and still one SLO in the list.
- [ ] **Verify in Grafana** (connector, read only):
  - `GET …/v1/slo/<uuid>` shows status `created`.
  - The two generated alert rules exist, carry `notify=page` / `notify=email` and `app=perfect-day`, and are Normal.
  - Within 15 minutes, `grafana_slo_sli_window{grafana_slo_uuid="<uuid>"}` returns a number close to the tile's.
  - The series count rises by under 100.
  - At a glance loads, with both tiles showing a number.
- [ ] Tracker row 135 item 3 marked done (docs PR, CI only), and memory updated.
