# Row 135 item 4: AI call numbers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every AI call shows up in Grafana as counts, timings, tokens and cost, with an "AI" row on Overview and an "AI failing" email alert. Nothing about a family goes with it.

**Architecture:** `AiMeter._note` (`apps/api/app/services/ai_meter.py`) already sees every provider call, retries and failures included. It will also call one function, `record_ai_call`, in a new module `apps/api/app/services/ai_metrics.py`. That function adds to four OpenTelemetry instruments on the meter `perfectday.ai`. A View in `apps/api/app/core/telemetry.py` limits that meter's labels to a fixed allowlist and sets the time buckets. When telemetry is off (dev, most tests), the meter is a no-op.

**Tech Stack:** Python 3.12, OpenTelemetry SDK (Views, `ExplicitBucketHistogramAggregation`), pytest, Grafana dashboard and alert-rule JSON, `scripts/grafana/apply.py`.

**Spec:** `docs/superpowers/specs/2026-12-23-row-135-telemetry-next-steps-design.md` § 4 (approved by Andrew 2026-12-23).

## Global Constraints

- The four series are named in the spec: `pd_ai_calls_total`, `pd_ai_call_duration_seconds`, `pd_ai_tokens_total` and `pd_ai_cost_usd_total`. The spec lists their labels and the buckets "1–120 s".
- Labels, and only these: `provider`, `model`, `outcome` (answered / unusable / error / abandoned), `kind` (draft / rule_suggestions), `direction` (tokens only). "No prompt, reply, diary, entry or user id is ever attached, and a test proves it."
- Alert: "AI failing": "more than half of calls in the last hour failed, with at least 3 calls. Email only." It must pass `test_rules_that_alert_on_no_data_return_a_number_when_all_is_well`.
- The admin panel's AI costs page stays the place for money. These numbers are for speed and failures.
- A metrics failure must never fail a draft: `record_ai_call` swallows its own errors, like `AiMeter.save`.
- Series: the spec estimates about 300 for AI. After deploy, the total must stay under 6,000.

**My calls (flagged for Andrew):**
1. **The `model` label is the configured model** (`_configured_model(provider)`, already in `ai_meter.py`), not the name the reply gives back. Replies can name dated versions, and each new name would make new series. The `ai_calls` table keeps the exact name.
2. **Every series starts at zero when the process starts.** Prometheus's `increase()` can't see a series' first value, so the first call after a restart would never be counted. AI calls are rare: a few drafts a day, and the worker restarts on every deploy. So at startup, `prime_ai_metrics()` adds 0 for each configured provider × kind × outcome, about 24 call series per process. *I don't know* whether Grafana Cloud already handles this on its own (it has an optional "created timestamp" mode). The verification step checks it either way.
3. **Tokens have four directions** (`in`, `out`, `cache_write`, `cache_read`), not the spec's three. Cache writes and reads are billed very differently, so one "cache" number would mislead.

## Review Focus

1. A provider call that raises, whether it's unusable, a timeout, a cancel or an outage, is still counted with the right outcome. The `abandoned` outcome has no cost and no tokens, and records neither.
2. `cost=None` (unknown) records no cost at all; it never records 0 as if the call were free.
3. If the meter itself raises, the draft still succeeds.
4. The worker's forked children each prime their own series after the fork. The parent never does.
5. The dashboard's fallback panel must not divide by zero on a day with no drafts.

---

### Task 1: `record_ai_call`, the View, priming

**Files:**
- Create: `apps/api/app/services/ai_metrics.py`
- Modify: `apps/api/app/services/ai_meter.py` (`_note` calls `record_ai_call`); `apps/api/app/core/telemetry.py` (View and priming hook); `apps/api/app/core/telemetry_scrub.py` (`ALLOWED_AI_METRIC_ATTRIBUTES`)
- Test: `apps/api/tests/integration/test_telemetry_privacy.py` (uses its `exported` fixture); `apps/api/tests/unit/test_ai_meter.py` (create it if it doesn't exist)

**Interfaces:**
- Produces:
  - `AI_METER = "perfectday.ai"`.
  - `record_ai_call(kind: str, provider: str, model: str, outcome: str, seconds: float, tokens: tuple[int | None, int | None, int | None, int | None], cost: Decimal | None) -> None`.
  - `prime_ai_metrics() -> None`.
  - `ALLOWED_AI_METRIC_ATTRIBUTES = frozenset({"provider", "model", "outcome", "kind", "direction"})`.
- Instruments:
  - counter `pd.ai.calls`, no unit;
  - histogram `pd.ai.call.duration`, unit `s`, buckets `[1, 2, 5, 10, 20, 30, 60, 120]`;
  - counter `pd.ai.tokens`, no unit;
  - counter `pd.ai.cost_usd`, no unit.

  These become `pd_ai_calls_total`, `pd_ai_call_duration_seconds`, `pd_ai_tokens_total` and `pd_ai_cost_usd_total`, the same way `http.server.request.duration` becomes `http_server_request_duration_seconds` today.
- `kind` is `AiMeter.purpose` (`"draft"` or `"rule_suggestions"`).

- [ ] **Step 1: Write the failing tests**
  - `test_ai_metrics_carry_only_the_allowed_labels` (integration, `exported`): drive `AiMeter("draft", <a diary uuid>)` through a fake provider that answers with known tokens and cost. Then flush `metrics` and assert:
    - every data point's attribute keys ⊆ `ALLOWED_AI_METRIC_ATTRIBUTES`;
    - nothing anywhere matches `UUID`, or the diary id, or the prompt text;
    - `pd.ai.calls` has one point `{kind: draft, provider: <fake name>, outcome: answered}` = 1;
    - tokens: `in` and `out` match the fake's values;
    - cost matches.
  - `test_ai_metrics_count_failures_by_outcome` (integration): one call each for `LLMUnusableResponseError`, `TimeoutError` and `RuntimeError` gives outcomes `unusable`, `abandoned` and `error`. `abandoned` adds nothing to cost or tokens.
  - `test_unknown_cost_is_not_recorded_as_free` (integration): `cost=None` leaves no `pd.ai.cost_usd` point for that label set.
  - `test_a_broken_meter_never_fails_the_call` (unit): monkeypatch the counter's `add` to raise; `AiMeter.generate` still returns the result, and `meter.calls` has one entry.
  - `test_priming_makes_zero_series_for_configured_providers` (integration): after `prime_ai_metrics()`, `pd.ai.calls` has value-0 points for `anthropic` and `gemini` × both kinds × 4 outcomes. Add `gateway` only when `settings.llm_gateway_url` is set.

- [ ] **Step 2: Run them; they fail**

Run: `cd apps/api && .venv/bin/pytest tests/integration/test_telemetry_privacy.py -q -k ai_ tests/unit/test_ai_meter.py`
Expected: FAIL (`app.services.ai_metrics` not found).

- [ ] **Step 3: Implement.**
  - `ai_metrics.py` gets its instruments from `metrics.get_meter(AI_METER)` the first time they're needed after a provider change. The tests call `setup_telemetry` more than once, so the meter isn't cached at import.
  - `_note` calls `record_ai_call` with `kind=self.purpose`, the configured model and seconds = `latency_ms / 1000`.
  - `telemetry._views()` adds `View(meter_name=AI_METER, attribute_keys=set(ALLOWED_AI_METRIC_ATTRIBUTES))`, plus a second View for `instrument_name="pd.ai.call.duration"` with the buckets.
  - `prime_ai_metrics()` runs at the end of `setup_telemetry`, so it happens in each worker child after the fork, the same place telemetry already starts.

- [ ] **Step 4: Run them; they pass. Then the AI tests, so nothing else moved**

Run: `cd apps/api && .venv/bin/pytest tests/integration/test_telemetry_privacy.py tests/integration/test_ai_costs.py tests/unit -q -k "ai or telemetry"`
Expected: all pass.

- [ ] **Step 5: Commit** `feat(telemetry): AI calls, timings, tokens and cost as metrics (row 135 item 4)`

### Task 2: Overview "AI" row, the alert, docs

**Files:**
- Modify: `deploy/grafana/overview.json`, `deploy/grafana/alerting/rules.json`, `deploy/grafana/README.md`, `deploy/nuc-ops.md`
- Test: `apps/api/tests/unit/test_grafana_dashboards.py`, `apps/api/tests/unit/test_grafana_alerting.py`

**Panels** (new row `"AI (row 135)"` at the bottom of Overview, `y=52`; each panel `h=8`, `w=12`):
- `"AI calls per hour, by outcome"`: `sum by (outcome) (increase(pd_ai_calls_total[1h]))`, bars.
- `"AI call time, 95th percentile"`: `histogram_quantile(0.95, sum by (le, provider) (rate(pd_ai_call_duration_seconds_bucket[1h])))`, unit `s`.
- `"Fell back to Gemini, share of draft calls per day"`: Gemini's draft calls ÷ all draft calls, both `increase(...[1d])`. The denominator uses `clamp_min(..., 1)` (Review Focus 5). Unit `percentunit`.
- `"Tokens per day"`: `sum by (direction) (increase(pd_ai_tokens_total[1d]))`.
- `"AI cost per day (US$)"`: `sum by (provider) (increase(pd_ai_cost_usd_total[1d]))`, unit `currencyUSD`. The description: "Money is exact on the admin panel's AI costs page. This is for spotting a jump."

**Rule** `pd-ai-failing`, "AI failing":
- query A: `(sum(increase(pd_ai_calls_total{outcome!="answered"}[1h])) / sum(increase(pd_ai_calls_total[1h])) and sum(increase(pd_ai_calls_total[1h])) >= 3) or vector(0)`;
- C: threshold `gt 0.5`; `for` `0s`;
- `noDataState` `OK`, `execErrState` `Error`;
- labels `notify=email`, `app=perfect-day`;
- annotations: `summary` "More than half of AI calls failed in the last hour"; `description` points to the Overview AI row and the admin panel's AI costs page; `dashboard` `/d/pd-overview`.

- [ ] **Step 1: Write the failing tests**
  - `test_overview_has_the_ai_row`: five titles, the exact exprs above, and `clamp_min` in the fallback panel.
  - `test_ai_failing_rule_needs_three_calls_and_half_failing`: the expr contains `>= 3` and `or vector(0)`, the threshold is `0.5`, and it's email only.
  - The existing no-data and overlap tests cover the rest. Run them as they are.

- [ ] **Step 2: Run them; they fail**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_grafana_dashboards.py tests/unit/test_grafana_alerting.py -q`
Expected: FAIL on the two new tests only.

- [ ] **Step 3: Add the panels and the rule** (JSON written with indent 2). Then the docs:
  - README: an "AI numbers (row 135)" section with the labels and the "admin page is for money" note.
  - nuc-ops: an "AI failing" entry: check the Overview AI row's outcome, the provider status pages, and `ai_calls` on the admin panel.

- [ ] **Step 4: Run them; they pass**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_grafana_dashboards.py tests/unit/test_grafana_alerting.py -q`
Expected: all pass.

- [ ] **Step 5: Commit** `feat(grafana): AI row on Overview and the AI failing alert (row 135 item 4)`

### Task 3: Checks, merge, deploy, verify

- [ ] `make test-all` through `heavy.sh` (`nice -n 19`, `TEST_WORKERS=2`), then the dev-stack check. Expected: green; smoke 17/17.
- [ ] PR, CI 11/11, merge.
- [ ] Before deploying, tell the backlog session and wait for its OK. Then `sudo ./scripts/nuc/40-update.sh` on the NUC. Expected: smoke 17/17 and a deploy mark.
- [ ] `apply.py dashboards rules`. Expected: 14 rules, applied.
- [ ] **Verify:**
  - Within 5 minutes of the deploy, `pd_ai_calls_total` shows value-0 series for the worker's children (priming works).
  - The next real AI call (a draft from the hourly scan, or a rule suggestion) shows as +1 in `increase(pd_ai_calls_total[1h])`, with the same provider, outcome and tokens as its `ai_calls` row on the NUC (psql, `ORDER BY created_at DESC LIMIT 1`). If that +1 doesn't show, priming isn't enough, and I report back before going further.
  - The label names on all four series are only the five allowed: `count by (__name__) ({__name__=~"pd_ai_.*"})` plus a label-names query.
  - The series total stays under 6,000.
  - The Overview AI row loads, and "AI failing" is Normal.
- [ ] Tracker row 135 item 4 marked done (docs PR), and memory updated.
