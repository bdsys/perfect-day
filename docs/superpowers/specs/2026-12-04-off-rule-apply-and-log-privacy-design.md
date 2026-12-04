# Apply on a rule that is off (row 84) and calendar text in server logs (row 78)

Approved approach: Andrew, 2026-12-04 ("Yeah I like it. Go ahead."), for row 84 as below and
for row 78 option C. Both ship in one branch and one pull request. The same pull request
marks row 80 live and phone-checked (Andrew, 2026-12-04: "I checked the auto-create toggle it
looks good").

Core goal (`design/00-vision.md`): a diary the parent barely touches, shared privately with
family. Row 84 removes a button that looks like it works but doesn't, so the parent can trust
what the screen says. Row 78 keeps a child's calendar (event titles, places, notes) out of
places nobody chose to put it. That serves "privately". The cost to R&D speed is kept small on
purpose (below).

---

## Part 1: row 84, "Apply to past days" on a rule that is off

### Today

The rules page (`apps/web/src/app/diaries/[diaryId]/rules/page.tsx`) shows each rule with a
day picker (7, 30 or 90 days) and an **Apply** button. `POST /v1/rules/{id}/apply`
(`apps/api/app/routers/v1/rules.py`, `apply_rule`) queues `apply_rule_backfill`. That task
runs **every enabled rule** of the diary over the past events. A rule that is off is skipped
(`workers/rules.py`). So Apply on an off rule says "Queued ✓", runs the other rules and makes
nothing from the rule you pressed it on. Row 80 makes off rules more common: the name rule
starts off when the switch is off.

### Design

- **The page.** When `rule.enabled` is false, the day picker and the Apply button are
  disabled. Next to them, in muted text, it says **"Turn this rule on to use it on past
  days."** The button and picker point to that text with `aria-describedby`. When the rule is
  turned on, both work again straight away (no reload).
- **The server.** `apply_rule` answers **409** with `detail="rule_disabled"` for a rule
  that is off. The check comes after the existing "not found" and "diary writable" checks and
  before the plan check. Nothing is queued. This covers a page that is out of date, for
  example a second tab, or the rule turned off on a phone.
- **The page on a 409 `rule_disabled`.** It marks that rule as off in its own state, which
  shows the hint above, and it shows no other error.
- **Unchanged.** Apply on a rule that is on still runs every enabled rule of the diary, as
  today. The worker still skips rules that are off. Lifting the name rule's 5-draft limit
  stays tied to applying the name rule (row 79).

### Verify

- API integration test: Apply on an off rule → 409 `rule_disabled` and nothing queued.
  Turned on → 200 `{"queued": true}`.
- Jest: off rule → picker and button disabled, hint shown and linked by `aria-describedby`.
  Enable → both enabled, hint gone. A 409 `rule_disabled` from Apply → the hint appears.
- E2E (Playwright): on the rules page, turn a rule off, see Apply gray with the hint, turn it
  on, Apply, see "Queued ✓".

---

## Part 2: row 78, calendar text in server logs (option C)

### What is wrong today

When a save fails, the text being saved can end up in places nobody reads on purpose and that
nobody cleans up. Found while designing (2026-12-04). Line numbers are as of `f9b9b7e`:

1. **Database error messages.** An asyncpg error's text adds a `DETAIL:` line after its first
   line (`asyncpg/exceptions/_base.py:168-175`). For a check or not-null failure that line is
   "Failing row contains (…)", every value of the row. For a unique failure it is
   "Key (…)=(…) already exists". SQLAlchemy's wrapper adds the bound values
   (`[parameters: …]`) and the SQL. For integrity errors (SQLSTATE class 23: unique,
   not-null, check, foreign key) the first line holds no values, for example
   `duplicate key value violates unique constraint "…"`. **Other errors can hold a value on
   the first line:** asyncpg's own `DataError` says
   `invalid input for query argument $N: <the value, up to 40 characters>`
   (`asyncpg/protocol/prepared_stmt.pyx:204-206`), and Postgres data errors (class 22)
   say, for example, `invalid input syntax for type …: "…"`.
2. **The worker's logs.** The worker never runs `configure_logging`
   (`apps/api/app/workers/celery_app.py`), so structlog uses its default console renderer.
   `log.exception` and `exc_info=True` (16 in `workers/tasks.py`, more in other workers) print
   the full traceback and message. `error=str(e)` (14 call sites in `workers/tasks.py`,
   `workers/llm.py`, `workers/open_meteo.py`, `services/geocoding.py` and
   `routers/health.py`) prints the message in every mode.
3. **Celery's own lines.** A failed task is logged by `celery/app/trace.py` (`_log_error`).
   The exception's text is already a string by then (`args['exc'] = safe_repr(exc)`), and
   the formatted traceback is in `extra={'data': …}`. A retry (`self.retry(exc=exc)`) is
   logged as `str(reason)`, which holds the exception's text.
4. **Celery task results.** The result backend (Redis) keeps each task's result for a day by
   default, and a failed task's result holds its exception text and traceback. Nothing in the
   app reads task results (no `AsyncResult` anywhere).
5. **The API on a 500.** `unhandled_exception_handler` (`apps/api/app/core/errors.py`)
   logs `exc=exc` as a field, which the JSON renderer prints as the exception's text.
   Starlette's `ServerErrorMiddleware` then re-raises. uvicorn logs
   `"Exception in ASGI application"` with the full traceback and message on `uvicorn.error`
   (`uvicorn/protocols/http/httptools_impl.py:426-427`). So every 500's full text is in the
   API container's log today. (The `log.exception` call sites elsewhere print only
   `"exc_info": true` in production, so their traceback is lost.)
6. **The database's own log.** Postgres logs each failed statement's error, its `DETAIL`
   line and the statement, so a failing row's values can be in the Postgres container's log.
   That log survives deploys (row 74).
7. **Errors with web addresses.** httpx errors name the URL, query string included. The
   geocoder's query is a place name from the calendar.
8. **The scan's saved error.** `scan_runs.errors[].detail` stores `str(e)`
   (`workers/tasks.py`, three places). It is never sent to the browser (`ScanRunError` has
   only `source` and `message`), but it stays in the database.
9. **The AI draft's saved error.** `workers/llm.py` stores `str(e)` in
   `llm_generations.error`, including from a bare `except Exception`. The entries API sends
   it to editors (`routers/v1/entries.py`), and the entry page shows it when a redraft fails
   (`apps/web/src/app/entries/[entryId]/page.tsx`). The page also matches `ai_draft_limit`
   in it.

### Goal and limits

- **Goal.** In production, no event title, place, description or other saved value reaches a
  log line, a Celery result, a scan's saved error or an AI draft's saved error **through an
  error message**.
- **Keep for debugging.** Each error's type, the chain of causes, and the traceback's files,
  lines and function names. Keep its message where that kind of message holds no data (table
  below). The worker's `log.exception` lines gain a traceback in production; today the JSON
  renderer prints only `"exc_info": true`.
- **Laptop and tests unchanged.** With `ENV=dev` (the dev stack, and the default when `ENV`
  is unset, `core/config.py`) and `ENV=test` (the test suite, `apps/api/tests/conftest.py`
  and CI), logs stay as complete as today. Any other value is scrubbed, so a mistyped `ENV`
  fails closed. The NUC sets `ENV=production` (`scripts/nuc/10-secrets.sh` template).
  **Ruling (mine):** the unset default stays `dev`. Changing it would also turn off `/docs`,
  SQL echo and more for everyone who relies on the default, which is outside this row.
  The exceptions are items 8 and 9: saved errors use the safe text in every mode.
- **Not a guarantee (told to Andrew).** Only the kinds of error known to carry data are cut
  down (table below). An unknown library error that puts saved text in its message would get
  through until spotted.
- **Non-goals.** Log shipping or retention (row 74). Info-level lines that log ids. Errors
  that never carry user text (startup, config). Anything in `ENV=dev`. Friendlier wording
  for a failed AI draft on the entry page.

### Design

**One function decides what an error may say: `safe_error_text(exc) -> str`** (new, in
`apps/api/app/core/redact.py` next to the existing token filters). It returns
`"<TypeName>: <safe message>"`, where the safe message is:

| Error | Safe message |
|---|---|
| Database error, integrity (SQLSTATE class 23), through SQLAlchemy (`.orig`) or raw asyncpg | the **first line** of the asyncpg error. No `DETAIL`, `HINT`, SQL or parameters |
| Any other database error (asyncpg's input `DataError`, class 22, anything else) | the asyncpg type, its SQLSTATE and the names of its table, column and constraint when set. **No message** (it can hold the value) |
| pydantic `ValidationError` | rebuilt from `errors(include_input=False, include_url=False, include_context=False)`: location and message, no input values |
| httpx errors | the message with every URL's query string and fragment removed |
| anything else | `str(exc)` with every URL's query string removed, cut to 500 characters |

**Ruling (mine):** for a non-integrity database error, I keep the error code and names but
drop the message. Example: `value too long for type character varying(255)` becomes
`StringDataRightTruncationError 22001 table=events column=…`, which still says what broke.
Keeping every first line would let a value through (item 1).

**One safe traceback: `safe_traceback(exc) -> str`.** It has the stack frames as
`traceback` prints them (file, line, function and source line; no local variables) for the
whole chain (`__cause__` and `__context__`). Each exception line in it is
`safe_error_text(...)` in place of the full message.

**Where the scrubbing applies** (only when `ENV` is not `dev` or `test`, except where it
says "every mode"):

- **structlog** (`configure_logging`). A processor, before the renderer, replaces every
  exception value in the event dict with `safe_error_text`, and replaces `exc_info` with an
  `exception` field holding `safe_traceback`. Call sites pass the exception itself
  (`error=e`, not `error=str(e)`), so dev still shows the full text and production the safe
  one. This fixes item 2.
- **The worker runs `configure_logging(settings.env)`** at Celery's logging setup. Its
  production output becomes the same JSON as the API's.
- **stdlib logging** (uvicorn, Celery, SQLAlchemy and anything else). A `logging.Filter` is
  added to every handler present after setup: the root logger's, uvicorn's
  (`uvicorn.error`, `uvicorn.access`), Celery's (in `after_setup_logger` and
  `after_setup_task_logger`) and `logging.lastResort`. When the record has `exc_info`, it
  sets `record.exc_text` to `safe_traceback`, so the formatter uses that. It replaces
  exception objects in `record.args` (tuple or dict) with `safe_error_text`. This fixes
  uvicorn's 500 line (item 5).
- **The API on a 500.** The 500 handler's structlog line keeps `exc=exc` (now scrubbed by
  the processor) and the path, and adds no traceback. uvicorn's "Exception in ASGI
  application" line carries the one scrubbed traceback. **Ruling (mine):** one traceback
  per 500, not two.
- **Celery failures and retries** (item 3). Celery turns the exception into text before it
  logs, so a filter can't fix it afterwards. Instead, all tasks use a base task class
  (`Task` subclass set with `create_celery(task_cls=…)`):
  - When a task body raises, outside dev and test, it logs `safe_traceback` itself. It then
    raises `ScrubbedTaskError(safe_error_text(exc))` from `None`, which keeps the original
    type name. `Retry`, `Ignore` and `Reject` pass through unchanged.
  - The class's `retry(exc=…)` swaps `exc` for the scrubbed form the same way, so the retry
    line and the final failure after the last retry carry only safe text.
  - In dev and test both pass the exception unchanged.
- **Celery results.** `task_ignore_result=True` in `create_celery`, in every mode (item 4).
  `task_track_started` goes, as it has no effect without results.
- **SQLAlchemy engine.** `hide_parameters=True` when scrubbing is on (`core/database.py`;
  the API and the worker share it). This is a second guard for any path that formats a
  `StatementError` without the filter.
- **Postgres** (item 6). `log_min_messages=log` stops Postgres writing `ERROR` and
  `WARNING` lines, with their `DETAIL` and statement, to its log. `LOG`, `FATAL` and
  `PANIC` lines stay, so startup, checkpoints and crashes are still there. The app logs every
  database error it meets, scrubbed. **Ruling (mine):** this, not `log_error_verbosity=terse`.
  `terse` keeps the first line, which can hold a value (item 1).
  - It goes in the `postgres` service's `command` in `docker-compose.yml`, so dev, the e2e
    stack and new installs get it.
  - *Correction after the deploy (2026-12-04): this was wrong. `40-update.sh`'s migration step (`docker compose run`) recreated Postgres with the new command, so the deploy applied it; see `deploy/nuc-ops.md` § B-Update.* `40-update.sh` does not recreate Postgres (`--no-deps`). So on the NUC it is applied
    once with `ALTER SYSTEM SET log_min_messages = 'log'` and `SELECT pg_reload_conf()`,
    which needs no restart. That step goes in `deploy/nuc-ops.md` and needs Andrew's OK at
    deploy time.
  - The next NUC reboot or `perfect-day.service` restart runs `docker compose up -d`
    (`00-bootstrap.sh`). That recreates the Postgres container with the new command. The
    data is untouched, since it sits on a volume, and the old Postgres log goes away.
- **The scan's saved error** (item 8). `detail` stores `safe_error_text(e)` in every mode.
- **The AI draft's saved error** (item 9). Every `error_msg = str(e)` in
  `workers/llm.py` becomes `safe_error_text(e)`, in every mode.
  - For the bare `except Exception` (a database error, for example) this is the real fix.
  - For the app's own LLM errors (`llm_providers.py`: a provider's error text, or
    `stop_reason=…`) it changes nothing beyond the type-name prefix, removing URL queries,
    and the 500-character cut.
  - `ai_draft_limit` is set without an exception and stays as it is, so the entry page's
    check still matches.

### Verify

- **Unit tests for `safe_error_text` and `safe_traceback`**, each with a made-up title
  such as `"Zebra Recital Xq7"`:
  - a real SQLAlchemy `IntegrityError` from the test database (a check or not-null failure
    with the title in the row): the first line and the constraint name are present;
  - a unique failure;
  - asyncpg's input `DataError` with the title as a bound value, and a Postgres class-22
    error with the title in the first line (for example, the title cast to an enum or a
    uuid): SQLSTATE present, title absent;
  - a pydantic `ValidationError` whose input holds the title;
  - an httpx error whose URL query holds the title;
  - a chained exception (`raise … from e`).

  Each test asserts the title is absent and the type name is present.
- **Integration tests that drive a real failure** with the made-up title:
  - **The worker.** Run a task that saves an event and fails on it, through Celery's real
    tracer (`celery.app.trace.build_tracer` or a worker fixture, not `.apply()` alone, so
    Celery's own failure line runs) with `configure_logging("production")`. Capture stdout
    and every handler. The title is absent from the output and from the scan's saved
    `detail`; the error type is present. The same goes for a task that retries.
  - **The API, structlog line.** A request that hits the 500 handler with that error: the
    title is absent.
  - **The API, uvicorn line.** Log through `logging.getLogger("uvicorn.error")` with
    `exc_info` of that error, after `configure_logging("production")`. The title is absent,
    and a file and line of the app are present. This is a separate test because an httpx
    `ASGITransport` request never reaches uvicorn's logger.
  - **The AI draft.** A draft whose LLM call raises an error holding the title: the title is
    absent from `llm_generations.error`. `ai_draft_limit` is still stored as before.
  - **Dev unchanged.** In dev mode, the same failures still show the title.
- **Celery:** the app config has `task_ignore_result` true, and every registered task uses
  the base class.
- **Postgres:** a unit test reads `docker-compose.yml` and finds `log_min_messages=log` on
  the `postgres` service. The pytest database comes from testcontainers, not compose, so
  `SHOW` there proves nothing. After the deploy, `SHOW log_min_messages` on the NUC is
  `log`.
- **Live check, read-only, no OK needed (before and after the deploy).** On the NUC, take the
  distinct event titles and places from the database. Count how many lines of each
  `perfect-day-*` container's log contain any of them, ignoring very short ones. Print only
  the counts per container, never the matches. Do the same for `scan_runs.errors` detail and `llm_generations.error`.
  Report the counts to Andrew. If any are found, ask him whether to clear them: Postgres's
  log goes only by recreating its container, and old scan details by an update. The deploy
  itself replaces the API, worker and beat containers, and their old logs with them.
- **Result of the first live check (2026-12-04, before any change).** I searched for 234
  distinct titles and places of 6 or more characters. There were 0 matching lines in all
  nine `perfect-day-*` container logs, and 0 lines with `DETAIL:`, `Failing row contains`
  or `[parameters:`. There were 0 scan errors with a `detail`. Redis held 8,339 stored
  task results, none failed or retried. So nothing needs clearing today. The fix is
  preventive.

---

## Calls left to the builder

- Exact hint wording may change if it does not fit on a 390px screen. Keep its meaning.
- How the filter is attached to handlers that are created later. A test must prove the
  Celery worker's handlers have it after startup.
- Names of the helpers other than `safe_error_text` and `safe_traceback`.
- Whether `routers/health.py`'s three `error=str(...)` lines change too (they carry no
  user text). Changing them to `error=e` keeps one style.

## Tracker

- Row 80: live since 2026-12-04 (PR #114), phone-checked by Andrew 2026-12-04.
- Row 84 and row 78: built on this branch. Their status changes to live after the deploy.
