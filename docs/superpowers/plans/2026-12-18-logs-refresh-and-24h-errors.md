# Row 120: Logs refresh choices, next-refresh bar, errors over 24 hours — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The admin Logs page refreshes every 10 s / 30 s / 1 min / 5 min (remembered per browser) with a bar filling to the next refresh, and the home page's Needs attention counts errors and criticals over 24 hours, red only when the newest is under an hour old.

**Architecture:** Server: one query returns the 24-hour count and newest time; `health_watch.attention` words and colours the item. Browser: `logs.js` replaces its 10-second `setInterval(tick)` with a 1-second `step()` that fills a native `<progress>` and calls `tick()` when it is full.

**Tech Stack:** FastAPI + Jinja2 admin app, PostgreSQL logs database, plain JS (no libraries) tested in jsdom, pytest.

**Spec:** `docs/superpowers/specs/2026-12-18-logs-refresh-and-24h-errors-design.md`

## Global Constraints

- Choices: 10, 30, 60, 300 seconds; labels `10 s`, `30 s`, `1 min`, `5 min`; default 10.
- Remembered in `localStorage` key `pd-admin-logs-every`; missing or unknown → 10.
- Status texts: `Refreshing every 10 seconds.` / `30 seconds` / `1 minute` / `5 minutes`; `Paused.`; `Paused while Details is open.`; `Couldn't refresh; trying again in <same words>.`; `N new line(s). Refreshing every <words>.`
- Home item: `N error(s) in the last 24 hours (newest <ago> ago)`; `<ago>` as Needs attention's since times (`12 min`, `4 h`, `3 days`); red (`problem`) when now − newest < 1 hour, else amber (`warning`); link `/logs?since=24h&severity=critical&severity=error`.
- No inline style or script; CSP unchanged; colours only through the row 118 variables (`tests/unit/test_admin_css.py` enforces).
- "Don't count" rules leave matching lines out of both the count and the newest time.

## Review Focus

1. Browser storage refused (Safari private mode throws on `localStorage`) → page still refreshes at 10 s, the choice just isn't kept. Test in Task 2.
2. A refresh slower than the interval (busy NUC, 10 s) → never two requests at once; the bar keeps going. Test in Task 2.
3. Newest error at exactly the hour → 59 min red, 61 min amber. Test in Task 1.
4. A log line timestamped slightly in the future (clock skew) → "newest 0 min ago", red, no negative. Test in Task 1.
5. Quiet-rule lines newer than every counted line → newest comes from counted lines only. Test in Task 1.

---

### Task 1: Errors over 24 hours on the home page

**Files:**
- Modify: `apps/api/app/admin/logs.py` (`error_count` → `error_summary`)
- Modify: `apps/api/app/admin/health_watch.py` (`attention`, new `ago_text`, `since_text` uses it, module docstring)
- Modify: `apps/api/app/admin/pages.py` (`_attention`)
- Test: `apps/api/tests/unit/test_health_watch.py`, `apps/api/tests/integration/test_admin_logs.py`
- Docs: `design/01-architecture.md` (diagram line "errors in the last hour" → "errors in the last 24 hours"; keep box widths)

**Interfaces:**
- Produces: `error_summary(engine: Engine, since: timedelta, now: datetime | None = None, *, quiet: Sequence[Rule] = ()) -> tuple[int, datetime | None]` (count, newest UTC-aware time or None), one `SELECT count(*), max(time)`; replaces `error_count`.
- Produces: `ago_text(gap: timedelta) -> str` (`"12 min"`, `"4 h"`, `"3 days"`, negative gap → `"0 min"`); `since_text` calls it.
- Produces: `attention(cards, since, errors: int | None, newest_error: datetime | None, newest_log, now, *, logs_collected=True)` — `errors_last_hour` renamed `errors`; `None` still means "Can't read the logs".
- Constant: `ERROR_WINDOW = timedelta(hours=24)`, `ERROR_FRESH = timedelta(hours=1)` in `health_watch.py`; `pages.py` passes `ERROR_WINDOW` to `error_summary`.

- [ ] **Step 1: Write the failing tests** (unit, `test_health_watch.py`; replace `test_errors_in_the_last_hour_link_to_the_logs`; rename `errors_last_hour=` to `errors=` across the file, adding `newest_error=None` where errors is 0 or None)

```python
LINK = "/logs?since=24h&severity=critical&severity=error"

def test_errors_over_a_day_link_to_the_logs():
    out = attention([_ok("Site")], {}, errors=3, newest_error=NOW - timedelta(hours=4), newest_log=NOW, now=NOW)
    assert [(a.text, a.link, a.state) for a in out] == [
        ("3 errors in the last 24 hours (newest 4 h ago)", LINK, "warning")]
    one = attention([_ok("Site")], {}, errors=1, newest_error=NOW - timedelta(minutes=12), newest_log=NOW, now=NOW)
    assert (one[0].text, one[0].state) == ("1 error in the last 24 hours (newest 12 min ago)", "problem")

def test_an_error_turns_amber_after_an_hour():
    def state(m): return attention([_ok("Site")], {}, errors=1, newest_error=NOW - timedelta(minutes=m), newest_log=NOW, now=NOW)[0].state
    assert (state(59), state(61)) == ("problem", "warning")

def test_an_error_from_the_future_counts_as_just_now():
    out = attention([_ok("Site")], {}, errors=1, newest_error=NOW + timedelta(seconds=30), newest_log=NOW, now=NOW)
    assert (out[0].text, out[0].state) == ("1 error in the last 24 hours (newest 0 min ago)", "problem")

def test_ago_text():
    assert [ago_text(timedelta(minutes=m)) for m in (-1, 12, 240, 4320)] == ["0 min", "12 min", "4 h", "3 days"]
```

Integration (`test_admin_logs.py`): rewrite `test_the_error_count_leaves_known_lines_out` for `error_summary` (asserts `(2, NOW - 1 min)` and with quiet `(1, NOW - 1 min)`), plus:

```python
async def test_home_page_shows_an_error_three_hours_old(admin_client, sync_engine, logs_url):
    add_line(logs_url, NOW - timedelta(hours=3), "api", "error", "old error")
    add_line(logs_url, NOW - timedelta(hours=25), "api", "error", "too old")
    # sign in, GET "/": "1 error in the last 24 hours (newest 3 h ago)" in the page,
    # the item has class "warning", and href="/logs?since=24h&amp;severity=critical&amp;severity=error"

def test_newest_skips_quiet_lines(sync_engine, logs_url):
    # counted error 2 h ago; quiet-matching error 1 min ago
    # error_summary(..., quiet=quiet) == (1, NOW - 2 h)
```

The home-page test pins `NOW` through whatever the existing home tests use for the clock (read `test_home_page_count_uses_the_quiet_rules`; if the page reads the real clock, add lines relative to `datetime.now(UTC)`). `test_home_page_count_uses_the_quiet_rules` changes its assertion to `"in the last 24 hours" not in home`.

- [ ] **Step 2: Run to see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_health_watch.py tests/integration/test_admin_logs.py -q -p no:cacheprovider`
Expected: FAIL (ImportError for `ago_text` / `error_summary`, or TypeError on `errors=`).

- [ ] **Step 3: Implement** `error_summary`, `ago_text`, the new `attention` item and `pages._attention` (calls `error_summary(engine, health_watch.ERROR_WINDOW, now, quiet=quiet_rules(db))`), and the diagram line.

- [ ] **Step 4: Run to see them pass**

Run: same as Step 2, then `cd apps/api && .venv/bin/pytest tests/unit -q -p no:cacheprovider -k "admin or health"` and `.venv/bin/ruff check app tests && .venv/bin/ruff format --check app/admin tests/unit/test_health_watch.py tests/integration/test_admin_logs.py`
Expected: all pass.

- [ ] **Step 5: Commit** — `feat(admin): Needs attention counts errors over 24 hours, red only when fresh (row 120)`

### Task 2: Refresh choices and the next-refresh bar

**Files:**
- Modify: `apps/api/app/admin/templates/logs.html` (inside `#log-live`)
- Modify: `apps/api/app/admin/static/logs.js`
- Modify: `apps/api/app/admin/static/admin.css` (bar)
- Test: `scripts/tests/admin-logs-js.test.sh`, `apps/api/tests/integration/test_admin_logs.py`, `apps/api/tests/unit/test_admin_css.py` (unchanged, must still pass)
- Docs: `deploy/nuc-ops.md` § B-Logs (one sentence: the Every choice, kept per browser, and the bar); tracker row 120 → **built**

**Interfaces:**
- Template, inside `#log-live` after Pause:
  `<label>Every <select id="log-every">` with options `value="10|30|60|300"` labelled `10 s|30 s|1 min|5 min` `</select></label> <progress id="log-next" max="10" value="0"></progress>`, then the existing status span (its initial text stays "Refreshing every 10 seconds.").
- `logs.js` produces `window.pdLogs = { tick, updateAges, step, every }` where `step()` is the 1-second clock (exposed so tests drive time) and `every()` returns the current seconds.
- `logs.js` constants: `CHOICES = [10, 30, 60, 300]`, `STORE = "pd-admin-logs-every"`.

Behaviour of `step()` (the algorithm the tests don't fully fix): if paused or the panel is open, set `progress.value = 0`, `elapsed = 0`, status `Paused.` / `Paused while Details is open.`, and return. Otherwise `elapsed += 1`, `progress.value = elapsed`; when `elapsed >= every`, set `elapsed = 0` and call `tick()` (whose `busy` guard already prevents overlap). Changing the select stores the value (inside `try`), sets `progress.max`, resets `elapsed` and the status; no refresh. Resume and Close call `tick()` at once and reset `elapsed`. `start()` replaces `setInterval(tick, EVERY_MS)` with `setInterval(step, 1000)`. All texts use one `words(seconds)` helper.

- [ ] **Step 1: Write the failing tests** in `admin-logs-js.test.sh`. Extend the harness's `page()` with the select and progress above and let `load()` take an optional `storage` setup function; tests drive `w.pdLogs.step()`:

```js
// 30 s chosen: no refresh after 29 steps, one at 30; the bar matches
const c = load("1", counting);        // counting fetch increments n
c.document.getElementById("log-every").value = "30";
c.document.getElementById("log-every").dispatchEvent(new c.Event("change"));
for (let i = 0; i < 29; i++) c.pdLogs.step();
ok(n === 0 && c.document.getElementById("log-next").value === 29 && c.document.getElementById("log-next").max === 30, "30 s: bar at 29 of 30, no refresh yet");
c.pdLogs.step(); await settle();
ok(n === 1, "30 s: refreshes on the 30th second");
ok(c.document.getElementById("log-live-status").textContent.includes("every 30 seconds"), "status names 30 seconds");
ok(c.localStorage.getItem("pd-admin-logs-every") === "30", "the choice is stored");

// remembered: a new page with 300 stored starts at 5 minutes
// (storage set before the script runs) → select value "300", every() === 300, status "every 5 minutes"
// unknown stored value "7" → every() === 10
// storage that throws on access → every() === 10, the select still changes the interval, no exception
// 10 s default: 10 steps → 1 refresh
// paused: 20 steps → 0 refreshes, bar 0, status "Paused."; Resume → 1 refresh at once, bar 0
// panel open: steps → status "Paused while Details is open.", bar 0; Close → 1 refresh at once
// slow refresh: fetch never resolves; 25 steps at 10 s → exactly 1 request
// failed refresh at 60 s: status "Couldn't refresh; trying again in 1 minute."
// changing the choice mid-way resets the bar to 0 and doesn't refresh
```

Integration test (`test_admin_logs.py`): the newest page contains `id="log-every"` with the four options in order (`10`, `30`, `60`, `300`) and `<progress id="log-next"`; an older page (`before=…`) has `data-live="0"` (existing) so the live block stays hidden.

- [ ] **Step 2: Run to see them fail**

Run: `bash scripts/tests/admin-logs-js.test.sh; cd apps/api && .venv/bin/pytest tests/integration/test_admin_logs.py -q -p no:cacheprovider -k "every or progress or choice"`
Expected: the new `FAIL` lines (no `log-every`, `step` undefined) and a failing integration test.

- [ ] **Step 3: Implement** the template, `logs.js` and CSS: `#log-next { width: 8rem; vertical-align: middle; accent-color: var(--accent); }` (no literal colours).

- [ ] **Step 4: Run to see them pass**

Run: `bash scripts/tests/admin-logs-js.test.sh && cd apps/api && .venv/bin/pytest tests/integration/test_admin_logs.py tests/unit/test_admin_css.py -q -p no:cacheprovider`
Expected: every line `ok`, exit 0; pytest all pass.

- [ ] **Step 5: Look at it.** Render the newest Logs page in light and dark at 390 and 1280 px (as row 118: admin test client → HTML → headless Chromium with the installed `chromium_headless_shell-1223`), and read the PNGs: the choice and bar sit on one line at 1280, wrap cleanly at 390, the bar is visible in dark.

- [ ] **Step 6: Commit** — `feat(admin): choose how often the Logs page refreshes, with a bar to the next refresh (row 120)`

### Task 3: Full checks, review, PR

- [ ] `make test-all` (to a file in the plan workspace; read the tail). Expected: rc 0.
- [ ] Dev-stack check: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Expected: smoke 17/17.
- [ ] One fresh whole-branch review (opus) with this plan's Review Focus; Critical/Important fixed RED→GREEN; minors into the PR body.
- [ ] PR with rulings and deferred minors; CI green; merge. Deploy only with Andrew's go-ahead (backup first).
