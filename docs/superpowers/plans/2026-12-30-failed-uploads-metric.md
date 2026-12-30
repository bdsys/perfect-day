# Failed photo uploads metric: implementation plan

**Goal:** count photo upload tries by result, show the failed ones in Grafana and email about them.

**Architecture:** a small ASGI middleware, outermost, reads the answer's status for the two
upload routes and adds one to an OpenTelemetry counter. Same pattern as `ai_metrics.py`.

**Spec:** `docs/superpowers/specs/2026-12-30-failed-uploads-metric-design.md`

## Global constraints

- Labels `sender` and `outcome` only (`ALLOWED_UPLOAD_METRIC_ATTRIBUTES`, a View).
- `deploy/grafana/slo/api-uptime.json` unchanged. Email only (`notify: email`).
- A number never fails an upload.

## Review focus

- The app's empty "did it arrive?" request must not count (Task 1).
- A 429 or an unhandled error never reaches the route's code, and must still count (Task 1).
- A renamed upload route must fail a test, not silently stop the count (Task 1).
- A quiet hour (0 of 0) must not alert or show "no data" (Task 2).

## Task 1: the counter

Files: create `app/services/upload_metrics.py`, `app/middleware/upload_count.py`,
`tests/unit/test_upload_metrics.py`; modify `app/main.py`, `app/core/telemetry.py`,
`app/core/telemetry_scrub.py`, `tests/integration/test_telemetry_privacy.py`,
`tests/integration/test_upload_cancelled.py`.

- [x] Failing tests, then `record_upload(sender, outcome)`, `prime_upload_metrics()`,
  `outcome_of(sender, status)`, `UploadCountMiddleware`.

## Task 2: Grafana

Files: `deploy/grafana/{at-a-glance,overview}.json`, `alerting/rules.json`, `README.md`,
`deploy/nuc-ops.md`, `design/08-security-privacy.md`, `tests/unit/test_grafana_dashboards.py`,
and the rules test.

- [x] Failing tests for the tile, the chart and the rule, then the JSON and the docs.

## Verification

1. Unit tests, lint and types here; the full suites on GitHub.
2. The dev-stack check before the merge (CLAUDE.md).
3. After the deploy (Andrew's yes): 8 series at 0 in Grafana; a test account sends one good photo
   and one cut-off one; the counter shows +1 `stored` and +1 `cut_off`; account removed.
4. Then `apply.py dashboards rules`; the rule reads Normal.
