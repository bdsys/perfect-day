# Mailbox Sender Details and Deleting Messages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The admin Mailbox shows who wrote a message and the state of their account, and Andrew can delete messages.

**Architecture:** `POST /v1/developer-messages` saves the request's IP, country and browser on the message. The Mailbox looks everything else up when it opens, in a fixed number of queries. A nightly Celery job clears old IPs; a confirm page deletes a message for good.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic, Celery beat, Jinja2 (admin), Next.js and Jest (contact form). No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-19-mailbox-sender-details-design.md` (tracker row 123)

## Global Constraints

- Contact form copy, exactly: "We'll see your account details, browser, country and IP address with this message, to help us fix problems."
- Nothing is added to `/ai` (`apps/web/src/lib/aiPage.ts` and `AI_TERMS_VERSION` unchanged). Andrew, 2026-12-19.
- IP, country, browser, message text and emails never reach a log line, the audit log's `meta`, the AI or any user-facing API response. The API logs only a message's id and length, as today.
- No outside IP lookup service.
- IP kept `LOG_RETENTION_DAYS` days (default 90); country and browser stay with the message.
- Admin pages: no inline styles or scripts (strict Content-Security-Policy; a test checks styles). Times in UTC. Colours through the variables in `admin.css`, so light and dark both work.
- Migration is `0046`, after `0045`. If another branch has taken 0046 by then, take the next free number.
- `/tmp/pd-test-postgres` and ports 3000/8000/5432/6379 are shared with other sessions: check nobody is using them before `make test-e2e`, `make up` or `make test-all`.

## Review Focus

- A `User-Agent` holding HTML, or thousands of characters: escaped on the page, cut to 300, message still sent (Tasks 1 and 3).
- A forged or malformed `CF-IPCountry`, or none (dev, home network): stored as NULL, message still sent (Task 1).
- A sender with many diaries, or many open messages from one sender: the number of queries stays the same (Task 2).
- A scan that is still running, or whose `errors` is empty, NULL or has no `message`: the page renders (Tasks 2 and 3).
- Delete pressed twice, or in a second tab after the message is gone: back to the Mailbox, no error, one audit entry (Task 4).

---

### Task 1: Save IP, country and browser with a message, and say so on the form

**Files:**
- Create: `apps/api/alembic/versions/0046_message_sender.py`
- Modify: `apps/api/app/models/__init__.py` (`DeveloperMessage`), `apps/api/app/routers/v1/developer_messages.py`, `apps/web/src/app/contact/page.tsx`
- Test: `apps/api/tests/integration/test_developer_messages.py`, `apps/web/src/app/contact/__tests__/page.test.tsx`

**Interfaces:**
- Produces: `DeveloperMessage.sender_ip`, `.sender_country`, `.sender_browser`, each `Mapped[str | None]`, nullable `Text`, no default.

- [ ] **Step 1: Write the failing API tests.** `_rows` and `_signed_in` already exist; `payload` is a valid body and callback email.

```python
async def test_ip_country_and_browser_are_saved(client, db_session):
    # headers: User-Agent "Mozilla/5.0 (iPhone) Safari", CF-IPCountry "US"
    assert r.status_code == 201
    assert set(r.json()) == {"id", "created_at"}      # nothing new goes back to the user
    assert row.sender_ip == "127.0.0.1"               # httpx ASGITransport's client address
    assert (row.sender_country, row.sender_browser) == ("US", "Mozilla/5.0 (iPhone) Safari")

@pytest.mark.parametrize("country", [None, "", "USA", "us", "<b", "U S"])
async def test_a_bad_country_is_not_saved(client, db_session, country):
    assert r.status_code == 201
    assert row.sender_country is None

async def test_a_long_browser_is_cut_to_300(client, db_session):   # User-Agent "x" * 2000
    assert r.status_code == 201
    assert row.sender_browser == "x" * 300
```

Extend `test_message_text_is_not_logged` so it also asserts that the IP, country and browser sent are absent from the log output.

- [ ] **Step 2: Run them and see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/integration/test_developer_messages.py -q`
Expected: FAIL, `DeveloperMessage` has no attribute `sender_ip`.

- [ ] **Step 3: Implement.** Migration `0046` adds the three columns and drops them on downgrade; follow `0042_*.py`, with a docstring saying existing messages stay NULL. The route takes `request: Request` and uses:

```python
def sender_facts(request: Request) -> tuple[str | None, str | None, str | None]:
    """IP, country, browser as saved with a message; None for what isn't known."""
```

IP is `request.client.host` (the visitor's, row 71). Country must fully match `[A-Z0-9]{2}`. Browser is the `User-Agent` cut to 300; empty becomes None.

- [ ] **Step 4: Run the tests again.** Same command. Expected: PASS.

- [ ] **Step 5: Write the failing form test,** then add the line as a `profile-helper` paragraph directly above the Send button.

```tsx
it('says what we will see with the message (row 123)', () => {
  render(<ContactPage />)
  expect(
    screen.getByText("We'll see your account details, browser, country and IP address with this message, to help us fix problems."),
  ).toBeInTheDocument()
})
```

Run: `cd apps/web && npx jest --ci src/app/contact`
Expected: FAIL before the change, PASS after.

- [ ] **Step 6: Commit** `feat(row 123): save IP, country and browser with a message to the developers`

### Task 2: Look up the sender's account

**Files:**
- Create: `apps/api/app/admin/sender.py`
- Test: `apps/api/tests/integration/test_admin_sender.py`, `apps/api/tests/unit/test_admin_browser_name.py`

**Interfaces:**
- Consumes: `calendar_state(oauth_token)` from `app.services.calendar_connection` (`"none" | "lost" | "connected"`).
- Produces:

```python
@dataclass(frozen=True)
class DiaryScan:
    name: str
    started_at: datetime | None    # None: never scanned
    status: str | None             # ScanRun.status
    problems: tuple[str, ...]      # each error's "message", never its "detail"

@dataclass(frozen=True)
class SenderAccount:
    calendar: Literal["none", "lost", "connected"]
    calendar_lost_at: datetime | None
    published: int
    drafts: int
    shares: int                    # own diaries with at least one DiaryPermission
    shared_with_them: int
    diaries: tuple[DiaryScan, ...] # own diaries, by name; len() is the diary count

def sender_accounts(db: Session, user_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, SenderAccount]: ...
def browser_name(user_agent: str | None) -> str: ...
def country_label(code: str | None) -> str: ...
```

- [ ] **Step 1: Write the failing unit tests.**

`browser_name`, using real `User-Agent` strings for each: Safari on iPhone, Chrome on iPhone (`CriOS`), Chrome on Android, Chrome on Windows, Edge on Windows (`Edg/`), Firefox on Linux, Safari on Mac. Expected text is exactly `"Safari on iPhone"` and so on. `None` gives `"browser not recorded"`; `"curl/8.0"` gives `"unknown browser"`.

`country_label`: `"US"` gives `"US"`, `None` gives `"country not recorded"`, `"XX"` gives `"unknown country"`, `"T1"` gives `"Tor network"`.

- [ ] **Step 2: Write the failing integration tests** for `sender_accounts`, adding rows with `Session(sync_engine)`:

```python
def test_counts_leave_out_what_is_deleted(sync_engine):
    # 2 live diaries and 1 deleted; 3 published, 1 draft, 1 deleted entry in the live ones,
    # 1 published entry in the deleted one
    assert (len(a.diaries), a.published, a.drafts) == (2, 3, 1)

def test_shares_each_way(sync_engine):
    # one own diary shared with 2 people, one with nobody; 2 diaries shared with them, 1 of those deleted
    assert (a.shares, a.shared_with_them) == (1, 1)

def test_the_latest_scan_and_its_message(sync_engine):
    # an older "success" run, then a "failed" one:
    # errors=[{"source": "rules", "message": "Couldn't check", "detail": "SECRET"}]
    assert d.status == "failed"
    assert d.problems == ("Couldn't check",)
    assert "SECRET" not in repr(a)

@pytest.mark.parametrize("errors", [None, [], [{}], [{"source": "rules"}]])
def test_a_scan_without_messages(sync_engine, errors):   # status "running"
    assert (d.status, d.problems) == ("running", ())

def test_calendar_states(sync_engine):
    # no token: ("none", None); granted: ("connected", None); granted and revoked: ("lost", revoked_at)

def test_an_account_with_nothing(sync_engine):
    assert a == SenderAccount("none", None, 0, 0, 0, 0, ())

def test_query_count_does_not_grow(sync_engine):
    # count statements with sqlalchemy.event "before_cursor_execute":
    # 1 user with 1 diary, then 5 users with 4 diaries each
    assert many == one
```

- [ ] **Step 3: Run both and see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_admin_browser_name.py tests/integration/test_admin_sender.py -q`
Expected: FAIL, no module `app.admin.sender`.

- [ ] **Step 4: Implement `app/admin/sender.py`.** One grouped query per fact, filtered by `user_ids`; the latest scan is PostgreSQL `DISTINCT ON (diary_id)` ordered by `started_at DESC`. Every id asked for is in the result. `browser_name` checks Edge before Chrome and Chrome before Safari, because each one's string contains the next one's name.

- [ ] **Step 5: Run the tests again.** Same command. Expected: PASS.

- [ ] **Step 6: Commit** `feat(row 123): look up a sender's account for the Mailbox`

### Task 3: Show it in the Mailbox

**Files:**
- Modify: `apps/api/app/admin/mailbox.py`, `apps/api/app/admin/templates/mailbox.html`, `apps/api/app/admin/static/admin.css` (only if needed)
- Test: `apps/api/tests/integration/test_admin_mailbox.py`

**Interfaces:**
- Consumes: Task 1's columns; Task 2's `sender_accounts`, `browser_name`, `country_label`.
- Produces: template macro `sender_lines(m)`, the first two lines of a message (who, and when, browser, country, IP). Task 4's page uses it too, so put it in `templates/_message.html`.

- [ ] **Step 1: Write the failing tests.** Extend the `_message` helper to take the three new columns.

```python
async def test_open_message_shows_sender_and_account(admin_client, sync_engine):
    # display_name "Sam Example", plan plus, one diary "Trips" with a failed scan, calendar lost
    for text in ("Sam Example", "sam@example.com", "Plus", "Safari on iPhone", "US", "203.0.113.7",
                 "Account now", "disconnected since", "Trips", "failed", "Couldn't check"):
        assert text in html

async def test_done_message_shows_no_account_details(admin_client, sync_engine):
    assert "Sam Example" in done_part and "203.0.113.7" in done_part
    assert "Account now" not in done_part

async def test_a_message_from_before_reads_clearly(admin_client, sync_engine):
    # no name, no diaries, the three columns NULL
    for text in ("no name", "IP not recorded", "country not recorded", "browser not recorded",
                 "never connected", "No diaries"):
        assert text in html

async def test_browser_name_and_diary_names_are_escaped(admin_client, sync_engine):
    # sender_browser, display_name and a diary name each "<script>x</script>"
    assert "<script>x" not in html
```

- [ ] **Step 2: Run them and see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/integration/test_admin_mailbox.py -q`
Expected: the four new tests FAIL; the old ones PASS.

- [ ] **Step 3: Implement.** Lay it out as in the spec's sketch. `mailbox_page` calls `sender_accounts` once, for the open messages' senders. The full `User-Agent` sits in a `<details>` under the sender lines, so it works on a phone without a script. Keep the "(account being deleted)" label and the link to `/users`.

- [ ] **Step 4: Run again, with the admin CSS test**

Run: `cd apps/api && .venv/bin/pytest tests/integration/test_admin_mailbox.py tests/unit/test_admin_css.py -q`
Expected: PASS.

- [ ] **Step 5: Commit** `feat(row 123): the Mailbox shows who wrote and their account`

### Task 4: Delete a message

**Files:**
- Create: `apps/api/app/admin/templates/message_delete.html`
- Modify: `apps/api/app/admin/mailbox.py`, `apps/api/app/admin/templates/mailbox.html`
- Test: `apps/api/tests/integration/test_admin_mailbox.py`

**Interfaces:**
- Consumes: `sender_lines(m)` from Task 3; `audit.record`, `check_csrf`, `page`, `redirect`.
- Produces: `GET /mailbox/{message_id}/delete` (confirm page) and `POST /mailbox/{message_id}/delete`; audit action `admin.message.delete`.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_delete_asks_first(admin_client, sync_engine):
    # GET the confirm page
    assert r.status_code == 200 and "Delete this one" in r.text   # the message's text
    assert _exists(sync_engine, mid)

@pytest.mark.parametrize("done", [False, True])
async def test_delete_removes_the_message(admin_client, sync_engine, done):
    assert r.status_code == 303 and r.headers["location"] == "/mailbox"
    assert not _exists(sync_engine, mid)
    assert audit.target_id == mid and audit.meta is None

async def test_delete_lowers_the_home_count(admin_client, sync_engine): ...   # open_message_count 2, then 1

async def test_delete_twice_is_harmless(admin_client, sync_engine):
    # POST twice, then GET the confirm page
    assert second.status_code == 303 and confirm.status_code == 303
    assert audit_count == 1

async def test_delete_without_csrf_is_refused(admin_client, sync_engine):
    assert r.status_code == 403 and _exists(sync_engine, mid)

async def test_delete_signed_out_goes_to_sign_in(admin_client, sync_engine):
    assert r.headers["location"].endswith("/login") and _exists(sync_engine, mid)
```

- [ ] **Step 2: Run them and see them fail.** Run: `cd apps/api && .venv/bin/pytest tests/integration/test_admin_mailbox.py -q`. Expected: 404s.

- [ ] **Step 3: Implement.** Delete is a link on every message, open and done. The confirm page shows the sender lines and the text, says "This can't be undone.", and has a "Delete for good" button and a "Cancel" link to `/mailbox`. No password again (spec). Audit only when a row was deleted, as `mark_done` does.

- [ ] **Step 4: Run again.** Same command. Expected: PASS.

- [ ] **Step 5: Commit** `feat(row 123): delete a message from the Mailbox`

### Task 5: Clear old IPs, and update the docs

**Files:**
- Create: `apps/api/app/services/developer_messages.py`
- Modify: `apps/api/app/workers/beat_tasks.py`, `apps/api/app/workers/celery_app.py`, `design/02-data-model.md`, `design/08-security-privacy.md`, `deploy/nuc-ops.md` (§ Mailbox), `POC_PHASE2_TODO.md` (row 123)
- Test: `apps/api/tests/integration/test_message_ip_sweep.py`

**Interfaces:**
- Consumes: `retention_days(value)` from `app.workers.log_retention`; `settings.log_retention_days`.
- Produces: `async def clear_old_message_ips(db: AsyncSession, now: datetime, days: int) -> int`; task `app.workers.beat_tasks.clear_old_message_ips`.

- [ ] **Step 1: Write the failing tests.**

```python
async def test_ip_cleared_after_90_days_rest_kept(client, db_session):
    # messages sent 91 and 89 days before now, each with IP, country and browser
    assert await clear_old_message_ips(db_session, now, 90) == 1
    assert (old.sender_ip, old.sender_country, old.sender_browser, old.body) == (None, "US", "UA", "Hi")
    assert recent.sender_ip == "203.0.113.7"
    assert await clear_old_message_ips(db_session, now, 90) == 0

def test_the_sweep_is_scheduled():
    entry = celery_app.conf.beat_schedule["clear-old-message-ips"]
    assert entry["task"] == "app.workers.beat_tasks.clear_old_message_ips"
    assert entry["schedule"] == crontab(minute=40, hour=4)
```

- [ ] **Step 2: Run and see them fail.** Run: `cd apps/api && .venv/bin/pytest tests/integration/test_message_ip_sweep.py -q`. Expected: FAIL, no module `app.services.developer_messages`.

- [ ] **Step 3: Implement,** following `clear_old_food_notes` in `beat_tasks.py`. The task passes the setting through `retention_days`, so a value below 1 keeps 90, and logs the count only. It runs everywhere, not only on the NUC.

- [ ] **Step 4: Run again.** Same command. Expected: PASS.

- [ ] **Step 5: Update the docs.**
  - `02-data-model.md`: the three columns; `done_at`'s "never deleted by the admin" is no longer true.
  - `08-security-privacy.md` § Messages to the developers: what is saved, who sees it, the 90 days, about 3 more months in backups, deleting; replace "Promise to families: not touched". § Our promise to families: one line saying that Andrew decided (2026-12-19) this is told on the contact form and not on `/ai`, and why.
  - `nuc-ops.md` § Mailbox: the account details and Delete; "they go only when the family's account is deleted" is no longer true.
  - Tracker row 123: built, with the branch, spec, plan and migration number.

- [ ] **Step 6: Commit** `feat(row 123): clear message IPs after 90 days; docs`

### Task 6: Check the whole change

- [ ] **Step 1:** Merge `origin/main` into the branch, and check `cd apps/api && .venv/bin/alembic heads` prints one head.
- [ ] **Step 2:** With the shared ports free, run `make test-all`. Expected: "All checks passed."
- [ ] **Step 3:** Then, never at the same time: `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Expected: smoke test passes.
- [ ] **Step 4:** Before that last `make down`, send a message from the contact form and look at the Mailbox and the delete page in light and dark, at phone width.
- [ ] **Step 5:** Open the pull request. Merging and deploying each wait for Andrew's go-ahead.
- [ ] **Step 6: After the deploy:** Andrew sends a message from the phone on Wi-Fi and one on mobile data. Name, plan, browser and country are right, the two IPs differ and match the phone's, the counts match a read-only SQL count, and Delete removes one of the messages.
