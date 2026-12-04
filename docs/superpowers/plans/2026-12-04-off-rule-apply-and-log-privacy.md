# Apply on an off rule (row 84) and calendar text out of server logs (row 78) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Gray out "Apply to past days" on a rule that is off, refused by the server too. In production, keep saved text (event titles, places, notes) out of logs, Celery results and saved error fields.

**Architecture:** Row 84 is a 409 in `apply_rule` plus a disabled picker, button and hint on the rules page. Row 78 adds one module of pure functions (`safe_error_text`, `safe_traceback`, `scrubbing_on`) in `app/core/redact.py`. Three things use it:
- a structlog processor and a stdlib `logging.Filter` installed by `configure_logging`, which the worker now runs too;
- a Celery base task class;
- the two places that save error text (`scan_runs.errors[].detail`, `llm_generations.error`).

Celery stops keeping results, the engine hides parameters, and Postgres stops logging `ERROR` lines.

**Tech Stack:** FastAPI, SQLAlchemy async + asyncpg, Celery 5, structlog, Next.js/React, Jest, Playwright, pytest (testcontainers).

**Spec:** `docs/superpowers/specs/2026-12-04-off-rule-apply-and-log-privacy-design.md`

## Global Constraints

- Scrubbing is on when `ENV` is anything other than `dev` or `test`. Unset `ENV` stays `dev` (`core/config.py` default unchanged).
- The saved errors (`scan_runs.errors[].detail`, `llm_generations.error`) use `safe_error_text` in **every** mode.
- `safe_error_text(exc)` returns `"<TypeName>: <safe message>"`, following the spec's table.
  - **Integrity errors (SQLSTATE class 23):** keep the first line of the asyncpg error.
  - **Other database errors:** keep the type, the SQLSTATE and `table=`/`column=`/`constraint=` when set, and **no message**.
  - **pydantic errors:** drop input values.
  - **URLs:** remove the query string and fragment from every URL.
  - **Everything else:** `str(exc)`, cut to 500 characters.
- `safe_traceback` keeps file, line, function and source line for the whole `__cause__`/`__context__` chain, never local variables, and each exception line uses `safe_error_text`.
- Made-up test title: `"Zebra Recital Xq7"`.
- Hint text: **"Turn this rule on to use it on past days."** Error code: `rule_disabled` (409).
- Postgres: `log_min_messages=log`. Celery: `task_ignore_result=True`, no `task_track_started`.
- Never print environment files and never run `docker compose config`. The repository is public, so no private details go in committed text.

## Review Focus

1. **A rule turned off in another tab, then Apply pressed here.** Expected: the 409 shows the hint, with no raw `rule_disabled` text. Covered in Task 2.
2. **A task that retries until `max_retries`, then fails.** Expected: neither the retry line nor the final failure line holds the title, and no exception is wrapped twice (`ScrubbedTaskError: ScrubbedTaskError: …`). Covered in Task 5.
3. **An unhandled error in an API request in production.** Expected: uvicorn's "Exception in ASGI application" line has the safe traceback, the title is absent and an app file and line are present. Covered in Task 4.
4. **A redraft that fails with a database error.** Expected: the entry page shows `IntegrityError: …` with no `DETAIL`, and `ai_draft_limit` still matches. Covered in Task 6.
5. **`ENV=dev` on the laptop.** Expected: full messages, `DETAIL` included, in the structlog and stdlib output. Covered in Task 4 (dev case).

---

### Task 1: API refuses Apply on a rule that is off

**Files:**
- Modify: `apps/api/app/routers/v1/rules.py` (`apply_rule`)
- Test: `apps/api/tests/integration/test_rules_endpoint.py` (`TestApplyRule`)

**Interfaces:**
- Produces: `POST /v1/rules/{id}/apply` → 409 with `detail="rule_disabled"` when `rule.enabled` is false. The order is not-found, writable, **rule off**, then plan check. Nothing is queued.

- [ ] **Step 1: Write the failing test** `test_apply_on_an_off_rule_is_refused_and_queues_nothing`.
  - Create a rule, then PATCH it to `{"enabled": false}`.
  - Patch `app.workers.tasks.apply_rule_backfill` as the existing tests do.
  - POST apply `{"days": 30}` and assert `r.status_code == 409`, that the response body carries code `rule_disabled` (use the same assertion style as the file's other error checks), and `mock_task.delay.assert_not_called()`.
  - Then PATCH it to `{"enabled": true}`, POST again, and assert 200 with `{"queued": True}`.
- [ ] **Step 2: Run it.** `cd apps/api && .venv/bin/pytest tests/integration/test_rules_endpoint.py -k off_rule -q`. Expected: FAIL (200 != 409).
- [ ] **Step 3: Implement.** In `apply_rule`, after `ensure_diary_writable`: `if not rule.enabled: raise HTTPException(status_code=409, detail="rule_disabled")`.
- [ ] **Step 4: Run it again.** Run the step-2 command plus `tests/integration/test_rules_owner_only.py`. Expected: PASS.
- [ ] **Step 5: Commit.** `feat(api): Apply refuses a rule that is off (row 84)`.

### Task 2: Rules page grays Apply on an off rule

**Files:**
- Modify: `apps/web/src/app/diaries/[diaryId]/rules/page.tsx`
- Test: `apps/web/src/app/diaries/[diaryId]/rules/__tests__/page.test.tsx`
- Test: `apps/web/e2e/name-switch.spec.ts`

**Interfaces:**
- Consumes: Task 1's 409 `rule_disabled` (`ApiError.code === 'rule_disabled'`).

- [ ] **Step 1: Write the failing Jest tests.** Put them in `describe('Apply on a rule that is off')`:
  - **`'is gray with the reason'`.** With `{ ...rule, enabled: false }`: the `Apply` button and the day picker (`combobox`) are disabled, the text `Turn this rule on to use it on past days.` is shown, and the button's `aria-describedby` points to that text's id.
  - **`'turning it on makes Apply work again'`.** `api.rules.patch` resolves `{ ...rule, enabled: true }`. Click `Enable`. Then `Apply` is enabled and the hint is gone.
  - **`'a refused Apply because the rule is off shows the hint, never the code'`.** The rule is on, and `api.rules.apply` rejects `new ApiError(409, 'rule_disabled', 'rule_disabled')`. After clicking `Apply`: the hint is shown, the `Disabled` badge is shown, `Apply` is disabled, and `queryByText(/rule_disabled/)` is null.
- [ ] **Step 2: Run them.** `cd apps/web && npx jest 'src/app/diaries/\[diaryId\]/rules' -t 'off'`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Give each card's picker and button `disabled={!rule.enabled || applying === rule.id}`.
  - When `!rule.enabled`, render `<span id={`apply-off-${rule.id}`} …muted 0.8rem>` with the hint text, and set `aria-describedby` on both the picker and the button.
  - Let the row wrap on narrow screens (`flexWrap: 'wrap'`).
  - In `handleApply`'s catch: when `e instanceof ApiError && e.code === 'rule_disabled'`, set that rule to `enabled: false` in `rules` and skip `setError`.
- [ ] **Step 4: Run the whole rules test file.** Expected: PASS.
- [ ] **Step 5: Extend the E2E test** in `name-switch.spec.ts`, where the spec already sees the rule `Disabled` and then clicks `Enable`:
  - Before Enable: expect the Apply button to be disabled, and the hint to be visible.
  - After Enable: click Apply and expect `Queued ✓`.
- [ ] **Step 6: Run the E2E test.** `/tmp/claude-1000/s/122652508866/scratchpad/e2e.sh e2e/name-switch.spec.ts`. Expected: all passed.
- [ ] **Step 7: Commit.** `feat(web): Apply is gray on a rule that is off, with the reason (row 84)`.

### Task 3: `safe_error_text`, `safe_traceback`, `scrubbing_on`

**Files:**
- Modify: `apps/api/app/core/redact.py`
- Test: `apps/api/tests/unit/test_safe_errors.py` (pydantic, httpx, chain, generic, fabricated asyncpg errors)
- Test: `apps/api/tests/integration/test_safe_errors_db.py` (real database errors)

**Interfaces:**
- Produces:
  - `scrubbing_on(env: str) -> bool`, which is true unless `env in ("dev", "test")`.
  - `safe_error_text(exc: BaseException) -> str`.
  - `safe_traceback(exc: BaseException) -> str`.
  - `class ScrubbedError(Exception)`: carries already-safe text, for later tasks. `safe_error_text(ScrubbedError(t))` returns `t` unchanged, which avoids double wrapping.

- [ ] **Step 1: Write the failing unit tests.** `T = "Zebra Recital Xq7"`.
  - **`test_scrubbing_on`.** `dev` → False, `test` → False, `production` → True, `prod` → True, `""` → True.
  - **`test_pydantic_input_dropped`.** A model with `title: int` given `T` gives text with no `T` that contains `"ValidationError"` and `"title"`.
  - **`test_httpx_query_dropped`.** `httpx.HTTPStatusError` for `https://nominatim.example/search?q=Zebra%20Recital%20Xq7#x` (build a request and a 500 response) gives text with no `Zebra` and no `?q=`, and contains `"nominatim.example/search"`.
  - **`test_generic_kept_and_cut`.** `KeyError('summary')` gives `"KeyError: 'summary'"`, and a 2,000-character `ValueError` gives text of 500 characters or fewer after the prefix.
  - **`test_chain_and_traceback`.** Raise a fabricated asyncpg `CheckViolationError` whose detail holds `T`, then `raise RuntimeError("wrap") from it`. `safe_traceback` contains `test_safe_errors.py` and `CheckViolationError`, and does not contain `T`.
  - **`test_scrubbed_error_not_wrapped_twice`.** `safe_error_text(ScrubbedError("IntegrityError: x")) == "IntegrityError: x"`.
- [ ] **Step 2: Write the failing integration tests**, using the `db_session` fixture and real statements.
  - **`test_not_null_keeps_first_line_and_constraint`.** Insert into `events` with `source` NULL and `T` in the payload. The text has no `T`, contains `IntegrityError` or `NotNullViolationError`, and contains `null value in column "source"`.
  - **`test_check_failure`.** Hit a check constraint with `T` in the row, for example `auto_creation_rules.source = 'manual'`, which row 80 found the check rejects. The constraint name is present and `T` is absent.
  - **`test_unique`.** No `T`, and `duplicate key value` is present.
  - **`test_data_error_drops_message`.** Run `select CAST(:t AS uuid)` with `t=T`, which gives class 22 with the value in the first line. `T` is absent and `22P02` is present.
  - **`test_asyncpg_argument_error_drops_message`.** Bind `T` where an int is expected, giving asyncpg's `invalid input for query argument`. `T` is absent and the type name is present.
- [ ] **Step 3: Run both test files.** Expected: FAIL (ImportError).
- [ ] **Step 4: Implement** in `redact.py`.
  - Find the asyncpg error by walking `.orig`, then `__cause__`, until an `asyncpg.exceptions.PostgresError` (or `asyncpg`'s `InterfaceError` / `DataError`) turns up.
  - The class-23 test is `(getattr(pg, "sqlstate", "") or "").startswith("23")`.
  - Only class 23 keeps `pg.args[0].splitlines()[0]`.
  - For URLs use `re.sub(r"(https?://[^\s?#'\"]+)[?#][^\s'\"]*", r"\1", text)`.
  - For pydantic use `"; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors(include_input=False, include_url=False, include_context=False))`.
  - Build `safe_traceback` with `traceback.TracebackException(type(exc), exc, exc.__traceback__, capture_locals=False)`: take each frame from `.stack` and each chained exception from `__cause__`/`__context__`, formatting the exception line with `safe_error_text`.
- [ ] **Step 5: Run both test files.** Expected: PASS.
- [ ] **Step 6: Commit.** `feat(api): safe error text and traceback (row 78)`.

### Task 4: Scrub logs in the API and the worker

**Files:**
- Modify: `apps/api/app/core/logging.py` (`configure_logging`)
- Modify: `apps/api/app/core/redact.py` (filter and processor)
- Modify: `apps/api/app/workers/celery_app.py` (signals run `configure_logging`)
- Modify: `apps/api/app/core/errors.py`
- Modify: `apps/api/app/core/database.py`
- Test: `apps/api/tests/unit/test_log_scrub.py`

**Interfaces:**
- Consumes: Task 3.
- Produces:
  - `scrub_exceptions(logger, method, event_dict) -> dict`, a structlog processor.
    - Every `BaseException` value becomes `safe_error_text`.
    - `exc_info`, whether `True`, an exception or a tuple, is removed, and `event_dict["exception"] = safe_traceback(exc)` is added.
  - `class SafeExceptionFilter(logging.Filter)`.
    - When `record.exc_info` is set, it sets `record.exc_text = safe_traceback(exc)`.
    - It maps exception objects in `record.args` (tuple or dict) to `safe_error_text`.
    - It always returns True.
  - `install_safe_exception_filter() -> None`, which adds the filter once to every handler of root, `uvicorn`, `uvicorn.error`, `uvicorn.access`, `celery`, `celery.app.trace` and `logging.lastResort`.
  - `configure_logging(env)`. When `scrubbing_on(env)`, it puts `scrub_exceptions` just before the renderer and calls `install_safe_exception_filter()`.
  - The Celery `after_setup_logger` and `after_setup_task_logger` signals call `configure_logging(get_settings().env)` (which installs the filter on the handlers Celery just made), alongside the existing `quiet_http_loggers()`.

- [ ] **Step 1: Write the failing tests.** Use a fabricated asyncpg `CheckViolationError` wrapped in `sqlalchemy.exc.IntegrityError`, with `T` in the detail and the params. Save and restore structlog config and handlers in a fixture.
  - **`test_production_structlog_line_has_no_title`.** Call `configure_logging("production")`, then `structlog.get_logger().error("x", error=exc)` and `.exception("y")` inside `except`. Capture stdout with `capsys`. `T` is absent, `CheckViolationError` is present, and the second line has an `"exception"` field containing this test file's name.
  - **`test_production_uvicorn_line_has_no_title`.** Attach a `StreamHandler(StringIO)` to `uvicorn.error` before `configure_logging("production")`. Then `logging.getLogger("uvicorn.error").error("Exception in ASGI application", exc_info=exc_tuple)`. The stream has no `T` and contains `test_log_scrub.py`.
  - **`test_last_resort_has_filter`.** After `configure_logging("production")`, `logging.lastResort.filters` contains a `SafeExceptionFilter`.
  - **`test_dev_keeps_everything`.** The same two captures under `configure_logging("dev")` contain `T`.
  - **`test_500_handler_line_has_no_title`.** Use `httpx.AsyncClient(transport=ASGITransport(app, raise_app_exceptions=False))` on an app with a test-only route that raises the fabricated error, after `configure_logging("production")`. The response is 500 and captured stdout has no `T`.
  - **`test_worker_logging_setup_scrubs`.** Fire `after_setup_logger.send(sender=None, logger=logging.getLogger(), ...)` with `ENV=production`, monkeypatching `get_settings`. Root's handlers then all carry `SafeExceptionFilter`.
  - **`test_engine_hides_parameters_in_production`.** With `ENV=production` and a fresh `get_engine()` (reset the `_engine` global), `engine.hide_parameters is True`. With `test` it is False.
- [ ] **Step 2: Run them.** `cd apps/api && .venv/bin/pytest tests/unit/test_log_scrub.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the interfaces above.
  - The 500 handler keeps `exc=exc` and adds no `exc_info`.
  - `get_engine` passes `hide_parameters=scrubbing_on(settings.env)`.
  - Celery's signal handlers call `configure_logging` (idempotent: the filter is added once per handler).
- [ ] **Step 4: Run the step-2 tests, plus `tests/unit/test_http_logging.py` and `tests/unit/test_redact.py`.** Expected: PASS.
- [ ] **Step 5: Commit.** `feat(api): production logs keep no error text that can hold saved data (row 78)`.

### Task 5: Celery base task, no stored results

**Files:**
- Create: `apps/api/app/workers/scrubbed_task.py`
- Modify: `apps/api/app/workers/celery_app.py` (`task_cls`, `task_ignore_result=True`, remove `task_track_started`)
- Test: `apps/api/tests/unit/test_scrubbed_task.py`

**Interfaces:**
- Consumes: `safe_error_text`, `safe_traceback`, `scrubbing_on`, `ScrubbedError` (Task 3).
- Produces: `class ScrubbedTask(celery.Task)`, which is `Celery(..., task_cls="app.workers.scrubbed_task:ScrubbedTask")`.
  - **`__call__`.** It lets `celery.exceptions.Retry`, `Ignore`, `Reject` and `ScrubbedError` through unchanged. Any other `Exception`, when scrubbing is on, is handled like this:
    - it logs a structlog `task_failed` event with `task=self.name` and `exception=safe_traceback(exc)`;
    - it then raises `ScrubbedError(safe_error_text(exc)) from None`.
  - **`retry(..., exc=None, ...)`.** When scrubbing is on and `exc` is not already a `ScrubbedError`, `exc` becomes `ScrubbedError(safe_error_text(exc))` before `super().retry`.

- [ ] **Step 1: Write the failing tests** with `T` in a fabricated asyncpg error. Monkeypatch `get_settings().env` to `"production"`.
  - **`test_failure_line_has_no_title`.** Register a throwaway bound task on `celery_app` that raises the error. Run it through `celery.app.trace.build_tracer(name, task, app=celery_app, eager=False, propagate=False)` with a request dict. Capture the `celery.app.trace` logger with caplog plus `record.exc_text` / `record.data`. `T` is absent from every record's message, `exc_text` and `data`. The text `CheckViolationError` is present.
  - **`test_retry_line_has_no_title_and_final_failure_not_double_wrapped`.** The task calls `raise self.retry(exc=err, countdown=0, max_retries=0)`. The retry or failure record has no `T` and does not contain `ScrubbedError: ScrubbedError`.
  - **`test_dev_unchanged`.** With `env="dev"`, the failure record holds `T`.
  - **`test_results_not_kept`.** `celery_app.conf.task_ignore_result is True`, `not celery_app.conf.task_track_started`, and every task in `celery_app.tasks` whose name starts with `app.` is an instance of `ScrubbedTask`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run** `tests/unit/test_scrubbed_task.py`, `tests/unit/test_celery_beat.py`, `tests/unit/test_worker_imports_smoke.py`, and `tests/integration/test_scan_retry.py tests/integration/test_rule_backfill.py`. Expected: PASS.
- [ ] **Step 5: Commit.** `feat(worker): tasks fail and retry with safe text; Celery keeps no results (row 78)`.

### Task 6: Call sites and saved errors

**Files:**
- Modify: `apps/api/app/workers/tasks.py`. Change `error=str(e)` to `error=e`, and `"detail": str(e)` to `"detail": safe_error_text(e)` in all three places.
- Modify: `apps/api/app/workers/llm.py`. Change `error=str(e)` to `error=e`, and the four `error_msg = str(e)` lines to `safe_error_text(e)`.
- Modify: `apps/api/app/workers/open_meteo.py`, `apps/api/app/services/geocoding.py` and `apps/api/app/routers/health.py`. Change `error=str(…)` to `error=…`.
- Test: `apps/api/tests/integration/test_saved_errors_safe.py`.

**Interfaces:**
- Consumes: `safe_error_text` (Task 3) and the structlog processor (Task 4).

- [ ] **Step 1: Write the failing tests.**
  - **`test_scan_detail_is_safe`.** Make `sync_calendar`, as used by the scan task, raise a fabricated `IntegrityError` with `T`, using the same monkeypatch style as `tests/integration/test_scan_retry.py`. Run the scan. The saved `scan_runs.errors[0]["detail"]` has no `T` and contains the type name.
  - **`test_llm_error_is_safe`.** Make the provider call raise the same error, by monkeypatching the provider used in `tests/unit/test_llm_failover.py`'s style, through the bare `except Exception`. The saved `llm_generations.error` has no `T`.
  - **`test_ai_draft_limit_unchanged`.** The existing assertion that the out-of-drafts generation stores `AI_DRAFT_LIMIT_ERROR` still holds. Reuse it or add it.
  - **`test_no_str_e_left`.** In a unit test, a grep over `app/` finds no `error=str(` and no `"detail": str(`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Change the call sites** as listed under Files.
- [ ] **Step 4: Run** the step-1 tests, then `tests/unit/test_llm_*.py tests/unit/test_geocoding_rules.py tests/unit/test_open_meteo.py tests/integration/test_scan_*.py`. Expected: PASS. Where an existing test asserts the old text of `error_msg`, update it to the `Type: message` form and ledger it.
- [ ] **Step 5: Commit.** `fix(worker): saved scan and AI errors hold safe text only (row 78)`.

### Task 7: Postgres error log, runbook, tracker

**Files:**
- Modify: `docker-compose.yml`. Add `command: ["postgres", "-c", "log_min_messages=log"]` to `postgres`.
- Test: `apps/api/tests/unit/test_compose_storage.py`. Add `test_postgres_logs_no_error_lines`.
- Modify: `deploy/nuc-ops.md`. Add a one-time step: `ALTER SYSTEM SET log_min_messages = 'log'; SELECT pg_reload_conf();`, then `SHOW log_min_messages` should print `log`. Note that the next `perfect-day.service` start recreates the container with the compose command.
- Modify: `design/observability.md`. Add a short paragraph on what production logs keep and drop, linking the spec.
- Modify: `POC_PHASE2_TODO.md`.
  - Row 80: live 2026-12-04 (PR #114), phone-checked by Andrew 2026-12-04.
  - Rows 84 and 78: "built on `feat/rows-84-78` (plan: this file), not deployed".

- [ ] **Step 1: Write the failing test.** `_services()["postgres"]["command"]` contains `"log_min_messages=log"`.
- [ ] **Step 2: Run it.** Expected: FAIL (KeyError).
- [ ] **Step 3: Make the compose and doc edits.**
- [ ] **Step 4: Run** `tests/unit/test_compose_storage.py`. Expected: PASS.
- [ ] **Step 5: Commit.** `chore: Postgres logs no error lines; runbook and tracker (rows 78, 80, 84)`.

### Final

- [ ] Run `make test-all` with `COMPOSE_PROJECT_NAME`, `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL` and `GEMINI_API_KEY` unset, then the dev-stack check (`stack.sh`) with `COMPOSE_PROJECT_NAME=perfect-day`, never at the same time.
- [ ] Run one opus reviewer over the whole branch. Do one fix pass, with RED before GREEN.
- [ ] Push, open a PR, and wait for two CI rounds (12 checks).
- [ ] Merge under the standing OK.
- [ ] Deploy after Andrew's OK, with the dump, the Postgres `ALTER SYSTEM` step (Andrew's OK) and the live count check after.
