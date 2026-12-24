# Row 135 item 1: "real visitor" browser check, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every 15 minutes, from Oregon and Northern Virginia, a real browser signs in as a test account, opens its diary and entry, and sees the photo. If both places fail for about 30 minutes, an email goes out.

**Architecture:** A k6 browser script in the repo becomes a Synthetic Monitoring `browser` check through `scripts/grafana/apply.py`. The password lives only in a Grafana secret and a root-only file on the NUC. A small seeding script gives the account its made-up diary through the public API. A nightly task deletes long-expired session rows, so the check's sign-ins don't pile up.

**Tech Stack:** k6 browser (Synthetic Monitoring), Python 3.12 (apply.py, httpx, click, Celery), Grafana alerting provisioning.

**Spec:** `docs/superpowers/specs/2026-12-23-row-135-telemetry-next-steps-design.md` § 1.

## Global Constraints

- Test account email: `real-visitor-check@example.com`, free tier. The password is never printed, never on a command line, and never in the repo.
- Check: job `real-visitor`, probes `Oregon` and `NorthVirginia`, frequency `900000` ms, timeout `60000` ms, a run over 30 s counts as failed.
- Browser runs must stay ≤ `10_000` a month (the free allowance). API runs stay ≤ `100_000`, as today.
- Grafana secret names: `pd-real-visitor-password`, with decrypters `["synthetic-monitoring"]`.
- Alert `pd-real-visitor-failing`: `max by (job) (max_over_time(probe_success{job="real-visitor"}[35m]))` below 1, `for: 0s`, noData Alerting (like the site-down rules), labels `notify: email`, `app: perfect-day`.
- Session cleanup: delete `refresh_tokens` rows whose `expires_at` is more than 7 days ago. Never touch unexpired rows, revoked or not: revoked rows that haven't expired are what reuse detection needs.
- Seeded data is made up: diary "Synthetic check", one entry "Synthetic check entry" with one generated picture (shapes, no people). No Google connection. `notify_comments`, `notify_reactions` and `notify_roundup` all false.
- Grafana objects are applied only through `scripts/grafana/apply.py`. Dashboards stay JSON in `deploy/grafana/`.

## Review Focus

1. The probe hits a Cloudflare handshake failure (525) on one run: one probe's single failure must not alert. The 35 m window across both probes covers this, and Task 3's rule test pins the window and the `max by (job)`.
2. The account's password changes on the NUC but not in Grafana: every run fails and the alert fires. That's correct, and the runbook says how to set both at once (Task 4).
3. The seeding script runs twice: it must not make a second diary, entry or photo. Task 2 has a test that runs it twice.
4. A page shows a new screen after sign-in (the AI agreement, a name prompt): the check fails at sign-in rather than passing a half-loaded page. The script waits for the diary list, and seeding records the AI agreement (Task 2).
5. A deploy restarts the web container mid-run: one failed run, no alert (the same window as 1).

---

### Task 1: Nightly cleanup of expired sessions

**Files:**
- Create: `apps/api/app/services/session_cleanup.py`
- Modify: `apps/api/app/workers/beat_tasks.py` (new task beside `clear_old_message_ips`), `apps/api/app/workers/celery_app.py` (schedule `crontab(minute=50, hour=4)`)
- Test: `apps/api/tests/integration/test_session_cleanup.py`

**Interfaces:**
- Produces: `async def delete_expired_sessions(db: AsyncSession, now: datetime, grace_days: int = 7) -> int` (rows deleted); Celery task `app.workers.beat_tasks.delete_expired_sessions`.

- [ ] **Step 1: Write the failing tests**

`test_expired_sessions_older_than_a_week_are_deleted`: rows expiring 8 days ago (one revoked, one not) are deleted. A row that expired 6 days ago, one that's unexpired, and one that's unexpired but revoked all stay. The function returns `2`.
`test_the_nightly_task_is_scheduled`: `celery_app.conf.beat_schedule` has an entry whose task is `app.workers.beat_tasks.delete_expired_sessions`, with schedule `crontab(minute=50, hour=4)`.

- [ ] **Step 2:** Run `cd apps/api && .venv/bin/pytest tests/integration/test_session_cleanup.py -v`. Expected: FAIL (import error).
- [ ] **Step 3:** Implement the function as one `DELETE … WHERE expires_at < now - grace`, then the task (logs `delete_expired_sessions count=<n>`) and the schedule entry, with a comment pointing to row 135.
- [ ] **Step 4:** Rerun. Expected: PASS.
- [ ] **Step 5:** Commit `feat(api): delete sessions a week after they expire (row 135)`.

### Task 2: Create the account without a visible password, and seed it

**Files:**
- Modify: `scripts/manage.py` (`users create` gets `--password-stdin`; `--password` stays for existing use; exactly one of the two is required)
- Create: `scripts/grafana/real_visitor_account.py`
- Test: `apps/api/tests/integration/test_manage_cli.py` (add), `apps/api/tests/integration/test_real_visitor_account.py`

**Interfaces:**
- Produces: `async def seed(client: httpx.AsyncClient, email: str, password: str) -> SeedResult`, where `SeedResult` is a dataclass with `diary_id: str`, `entry_id: str`, `photo_id: str` and `created: bool`. CLI: `python3 scripts/grafana/real_visitor_account.py --api https://perfectday-api.andrewlass.com < password` (the password on stdin, one line).

- [ ] **Step 1: Write the failing tests**

- `test_users_create_reads_the_password_from_stdin`: `CliRunner().invoke(manage.cli, ["users","create","--email","stdin@example.com","--password-stdin"], input="pw-from-stdin-123\n")` exits 0, and the stored hash verifies `pw-from-stdin-123`.
- `test_users_create_needs_exactly_one_password_option`: both options, or neither, exits non-zero with a message naming both.
- `test_seed_makes_a_diary_entry_and_photo_once` (via the integration `client` fixture; the user is made with `admin_ops.create_user`):
  - The first `seed` has `created=True`.
  - The user's `ai_agreed_at` is set, and all three `notify_*` are false.
  - There is one diary named "Synthetic check" and one published entry "Synthetic check entry" with one photo.
  - A second `seed` has `created=False`, returns the same three ids, and the row counts are unchanged.
- `test_seed_never_connects_google`: after `seed`, the user has no `OAuthToken` rows.

- [ ] **Step 2:** Run both test files. Expected: FAIL.
- [ ] **Step 3:** Implement. The `seed` steps:
  - log in (`/v1/auth/login`)
  - `POST /v1/auth/ai-agreement`
  - `PATCH /v1/auth/me` with the three `notify_*` false and `display_name: "Synthetic check"`
  - find or create the diary
  - find or create the entry for today's date, titled "Synthetic check entry"
  - if the entry has no photo, generate a 640×480 PNG with Pillow (coloured rectangles and circles), `POST /v1/photos` with the raw body, then `POST /v1/entries/{id}/photos`
  - publish
  - log out (`/v1/auth/logout`), so no session is left behind

  The CLI reads stdin with `sys.stdin.readline().rstrip("\n")` and never echoes it.
- [ ] **Step 4:** Rerun. Expected: PASS.
- [ ] **Step 5:** Commit `feat(admin): users create --password-stdin; seed the real-visitor account (row 135)`.

### Task 3: The browser check, its secret, its budget and its alert

**Files:**
- Create: `deploy/grafana/synthetic/real-visitor.js`
- Modify:
  - `deploy/grafana/synthetic/checks.json`: add an entry with `"job": "real-visitor"`, `"target": "https://perfectday.andrewlass.com/login"`, the frequency, timeout and probes from Global Constraints, `"script_file": "real-visitor.js"`, `"alertSensitivity": "none"`, `"basicMetricsOnly": true`.
  - `scripts/grafana/apply.py`: browser support, the secret step and the budgets.
  - `deploy/grafana/alerting/rules.json`: add `pd-real-visitor-failing`.
- Test: `apps/api/tests/unit/test_grafana_alerting.py`

**Interfaces:**
- Produces, in apply.py:
  - `FREE_BROWSER_EXECUTIONS = 10_000`
  - `executions_per_month(checks)`: counts only checks without `script_file`
  - `browser_executions_per_month(checks) -> int`
  - `check_body(check: dict, here: Path) -> dict`: drops `probe_names` and `script_file`, and sets `settings = {"browser": {"script": <base64 of the file>}}` for browser checks
  - a new step `secret`, which reads one line from stdin and creates or updates the secure value `pd-real-visitor-password` at `/apis/secret.grafana.app/v1beta1/namespaces/stacks-<id>/securevalues` (id from `GET /api/frontend/settings` or the stack's `namespace`), decrypters `["synthetic-monitoring"]`, and prints only its name. `secret` is never part of the default "all steps" run.

- [ ] **Step 1: Write the failing tests**

- `test_browser_check_runs_fit_the_free_allowance`: `browser_executions_per_month(checks) == 5_760 <= FREE_BROWSER_EXECUTIONS`. Two probes × 2,880 runs a 30-day month.
- The existing `executions_per_month(checks) == 86_400` assertion stays, proving the browser check isn't counted as API runs.
- `test_real_visitor_check_is_a_browser_check_from_both_probes`: the job, probes, frequency `900000`, timeout `60000`, and `check_body` gives `settings["browser"]["script"]` decoding to the file's text.
- `test_the_script_signs_in_with_the_secret_and_waits_for_the_photo`:
  - The script text contains `secrets.get('pd-real-visitor-password')`, `real-visitor-check@example.com`, `ul.photo-grid img.thumbnail`, and a 30 s total-time check.
  - It contains no other `@` address.
- `test_real_visitor_rule_waits_for_both_probes_for_35_minutes`: the expr, `lt 1`, `for: 0s`, noData `Alerting`, and labels from Global Constraints.
- Add `pd-real-visitor-failing` to the email-only set in `test_rules_say_who_is_told_and_how_quietly`.

- [ ] **Step 2:** Run `cd apps/api && .venv/bin/pytest tests/unit/test_grafana_alerting.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Write the script**

  - k6 browser, chromium, one iteration.
  - Go to `/login` and fill `#email` and `#password`. The password comes from `secrets.get`.
  - Click `button[type=submit]` and wait for the URL `**/diaries` (15 s).
  - Click the text "Synthetic check" and wait for `/diaries/<id>`.
  - Click "Synthetic check entry" and wait for `/entries/<id>`.
  - Wait for `ul.photo-grid img.thumbnail` to be visible with `naturalWidth > 0` (15 s).
  - Fail (`throw`) if the elapsed time exceeds 30 000 ms.
  - Always close the page in `finally`.

  Then the apply.py changes and the rule.
- [ ] **Step 4:** Rerun. Expected: PASS. Then run the script locally against the dev stack:

  ```
  docker run --rm --network host -v "$PWD/deploy/grafana/synthetic:/s" grafana/k6:latest-with-browser run \
    --secret-source=mock=pd-real-visitor-password=<dev password> -e BASE=http://localhost:3000 /s/real-visitor.js
  ```

  The account must first be made in the dev database with Task 2's CLI and seed. The script takes an optional `BASE` (default `https://perfectday.andrewlass.com`). Expected: `checks... 100%`, exit 0. Then break it on purpose (a wrong password): exit non-zero.
- [ ] **Step 5:** Commit `feat(grafana): real-visitor browser check, its secret and alert (row 135)`.

### Task 4: Dashboard panels and the runbook

**Files:**
- Modify:
  - `deploy/grafana/at-a-glance.json`: a "Sign-in to photo" row. A state timeline of `probe_success{job="real-visitor"}` by probe, and a stat of `probe_duration_seconds{job="real-visitor"}` (last, by probe, thresholds 20 s amber, 30 s red).
  - `deploy/grafana/overview.json`: the check's page timings, `probe_browser_web_vital_lcp` and `probe_browser_web_vital_ttfb` by probe. First confirm the exact metric names in Grafana after the first runs, and use what's there.
  - `deploy/nuc-ops.md`: under "When an alert arrives", a "Real visitor check failing" entry. Also a short "Setting the test account's password" section: generate, `sudo ./scripts/admin.sh users create … --password-stdin` (or reset), store in `/etc/perfect-day/real-visitor.password` (root 600), pipe to `apply.py secret`.
  - `deploy/grafana/README.md`: the check, its budget and the secret step.
- Test: `apps/api/tests/unit/test_grafana_dashboards.py`

- [ ] **Step 1:** Failing test `test_at_a_glance_shows_the_real_visitor_check`: a panel titled "Sign-in to photo" whose queries include `probe_success{job="real-visitor"}`.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Add the panels and the docs.
- [ ] **Step 4:** Rerun the dashboard and alerting tests. Expected: PASS.
- [ ] **Step 5:** Commit `feat(grafana): real-visitor panels and runbook (row 135)`.

### Task 5: Ship it (after the full checks)

- [ ] `make test-all` (agree an order with other sessions first; `nice -n 19`, `TEST_WORKERS=2`), then the dev-stack check. Both green.
- [ ] Open the PR, get CI green, merge, deploy to the NUC (after checking no other session holds the NUC slot).
- [ ] On the NUC, generate the password into `/etc/perfect-day/real-visitor.password` (root 600) with `umask 077` inside the command. Create the account with `--password-stdin` from that file.
- [ ] From the laptop, seed the account (password piped from the NUC over ssh, never echoed). Pipe the same password to `apply.py secret`. Then run `apply.py checks rules dashboards`.
- [ ] Verify:
  - Both probes pass for an hour.
  - Change the secret to a wrong value and the alert emails within 35 minutes. Put it back and it resolves.
  - The admin panel's Email card shows nothing sent to `real-visitor-check@example.com`.
  - `browser_executions_per_month` is 5,760.
- [ ] Tracker row 135: item 1 done. The design doc stays as is until all six are done.
