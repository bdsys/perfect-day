# Contact the developers: admin Mailbox Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Signed-in families send a message with a callback email to the developers; it appears in a Mailbox page in the admin panel, counted on its home page, and Andrew answers by email from pd@bdsys.net outside Perfect Day.

**Architecture:** A `developer_messages` table (user FK with ON DELETE CASCADE). `POST /v1/developer-messages` checks sign-in, the email's form, 5,000 characters and 3 per account per rolling 24 hours (counted in the table). The admin panel gets `/mailbox` (open and done lists, `mailto:` callback, a CSRF-protected Done button, audited) and a "N new messages" link on its home page. The web gets `/contact` and a "Contact the developers" link in the footer (signed-in only) and on the profile page.

**Tech Stack:** FastAPI, async SQLAlchemy, Alembic, Jinja admin panel (sync sessions), Next.js 16, Jest, pytest with testcontainers.

**Spec:** `docs/superpowers/specs/2026-12-15-developer-mailbox-design.md`

## Global Constraints

- Build on `main` after row 89 (migration 0037) has merged: merge `origin/main` into this branch before Task 1.

- Signed-in only; a signed-out request gets 401.
- Message: 1 to 5,000 characters after trimming. Callback email: a valid address (pydantic `EmailStr`), up to 320 characters, prefilled with the account's email and editable.
- At most 3 messages per account per rolling 24 hours (Andrew, 2026-12-15: "Let's move the limit from 5 to 3"); the 4th gets 429 with code `too_many_messages`.
- Confirmation text after sending: "Sent. We'll reply by email from pd@bdsys.net."
- The form says: "We use this email only to reply to this message."
- Never sent to the AI, never shown to any user, never logged: logs carry only the message id and its length.
- Deleted with the account (ON DELETE CASCADE on `user_id`).
- Admin: Mailbox in the top menu; open messages newest first with sender (email, linking to `/users`), sent time, text, `mailto:` callback, Done; done messages in a second list, kept. Home shows "N new messages" linking to `/mailbox` while N > 0. Marking done is audited (`admin.message.done`, target the message id, no text).
- Promise to families: not touched (messages stay in Perfect Day).

## Review Focus

1. **Text that looks like HTML or a script** in a message or callback email: shown as text in the admin panel, never run (Jinja autoescape). Test in Task 2.
2. **A callback email with odd characters** (`a+b@x.com`, quotes): the `mailto:` link is URL-encoded and still opens the right address. Test in Task 2.
3. **Done twice** (double click, two tabs): the second does nothing and keeps the first `done_at`. Test in Task 2.
4. **A message from an account being deleted** (soft-deleted, not yet hard-deleted): still shown in the Mailbox, sender marked deleted; gone after hard delete. Test in Task 1 (cascade) and Task 2 (label).
5. **Whitespace-only message:** refused with 422, nothing stored. Test in Task 1.

---

### Task 1: The message table and the send endpoint

**Files:**
- Create: `apps/api/alembic/versions/0038_developer_messages.py` (revision `"0038"`, down `"0037"`)
- Modify: `apps/api/app/models/__init__.py` (`DeveloperMessage`)
- Create: `apps/api/app/routers/v1/developer_messages.py`; Modify: `apps/api/app/main.py` (include the router)
- Modify: `apps/api/tests/integration/conftest.py` (add `developer_messages` to the TRUNCATE list)
- Test: `apps/api/tests/integration/test_developer_messages.py`

**Interfaces:**
- Produces:
  - Table `developer_messages(id uuid PK, user_id uuid NOT NULL FK users.id ON DELETE CASCADE, callback_email text NOT NULL, body text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), done_at timestamptz NULL)`, index on `(done_at, created_at)` and on `(user_id, created_at)`.
  - `class DeveloperMessage(Base)` with those columns.
  - `POST /v1/developer-messages` body `{"body": str, "callback_email": str}` → 201 `{"id": uuid, "created_at": datetime}`.
  - `MAX_BODY = 5000`, `PER_DAY = 3` in the router module.

- [ ] **Step 1: Write the failing tests**
  - `test_signed_in_user_sends_a_message`: 201; one row with the user's id, trimmed body, callback email.
  - `test_signed_out_is_refused`: 401, no row.
  - `test_whitespace_only_message_is_refused`: body `"   \n"` → 422, no row.
  - `test_too_long_message_is_refused`: 5,001 characters → 422; exactly 5,000 → 201.
  - `test_bad_callback_email_is_refused`: `"not-an-email"` → 422.
  - `test_fourth_message_in_a_day_is_refused`: 3 → 201 each, the 4th → 429 with `error.code == "too_many_messages"`; a row dated 25 hours ago does not count.
  - `test_messages_go_with_the_account`: after `DELETE FROM users WHERE id = …` (the hard delete's final step), no rows remain.
  - `test_message_text_is_not_logged`: with structlog output captured (`capsys`), POST a body containing `"SECRET-MSG-TEXT"`; it is absent from captured output.

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/api && /home/andrew/perfect-day/apps/api/.venv/bin/pytest tests/integration/test_developer_messages.py -q`
Expected: FAIL (404 for the route, then missing table)

- [ ] **Step 3: Implement.** Count with `SELECT count(*) WHERE user_id = :u AND created_at > now() - interval '24 hours'` before inserting. Log `developer_message_received` with `message_id` and `length` only. Use the app's existing error shape for 429 (`app.core.errors.error_response`).

- [ ] **Step 4: Run** the test file, `ruff check`, `mypy app`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(api): families can message the developers (row 111)`

### Task 2: The admin Mailbox

**Files:**
- Create: `apps/api/app/admin/mailbox.py` (router), `apps/api/app/admin/templates/mailbox.html`
- Modify: `apps/api/app/admin/main.py` (include router), `apps/api/app/admin/templates/base.html` (nav link "Mailbox"), `apps/api/app/admin/pages.py` and `templates/home.html` (the count link), `apps/api/app/admin/static/admin.css` only if needed
- Test: `apps/api/tests/integration/test_admin_mailbox.py` (use the helpers in `tests/integration/admin_helpers.py` for an admin session and CSRF)

**Interfaces:**
- Consumes: Task 1's `DeveloperMessage`.
- Produces: `def open_message_count(db: Session) -> int` in `app/admin/mailbox.py`; `GET /mailbox`; `POST /mailbox/{message_id}/done` (form field `csrf`).

- [ ] **Step 1: Write the failing tests**
  - `test_mailbox_lists_open_messages_newest_first`: two messages; the page shows the newer first, each with the sender's email, the text and a `mailto:` link.
  - `test_message_text_is_escaped`: body `<script>alert(1)</script>` appears as `&lt;script&gt;`; no raw `<script>alert` in the page.
  - `test_mailto_is_encoded`: callback `a+b@example.com` gives `href="mailto:a%2Bb@example.com"` (or the exact encoding `urllib.parse.quote(addr, safe="@")` produces).
  - `test_done_moves_the_message_and_lowers_the_count`: POST done with CSRF → 303 to `/mailbox`; the message is under "Done"; `open_message_count` goes 2 → 1; an audit row `admin.message.done` with target id and no body in its meta.
  - `test_done_twice_keeps_the_first_time`: the second POST leaves `done_at` unchanged.
  - `test_done_without_csrf_is_refused`: 403 (or the guard's refusal), nothing changes.
  - `test_home_shows_the_new_message_count`: with 2 open → home contains "2 new messages" linking `/mailbox`; with 0 → no such text.
  - `test_a_deleting_account_is_labelled`: sender with `deleted_at` set → "(account being deleted)" beside the email.
  - `test_signed_out_admin_is_sent_to_sign_in`: GET `/mailbox` without a session → redirect to `/login`.

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/api && /home/andrew/perfect-day/apps/api/.venv/bin/pytest tests/integration/test_admin_mailbox.py -q`
Expected: FAIL (404)

- [ ] **Step 3: Implement.** Done: `UPDATE … SET done_at = now() WHERE id = :id AND done_at IS NULL`; audit only when a row changed. Home: compute the count with `_safe`-style error handling so a database fault never breaks the home page.

- [ ] **Step 4: Run** the file plus `tests/integration/test_admin_home.py`. Expected: PASS.

- [ ] **Step 5: Commit** `feat(admin): Mailbox for families' messages (row 111)`

### Task 3: The web form and its links

**Files:**
- Create: `apps/web/src/app/contact/page.tsx`, `apps/web/src/components/ContactLink.tsx`
- Modify: `apps/web/src/lib/api.ts` (`developerMessages.send(body, callbackEmail)`), `apps/web/src/components/SiteFooter.tsx` (render `<ContactLink />`), `apps/web/src/app/profile/page.tsx` (a "Contact the developers" link)
- Test: `apps/web/src/app/contact/__tests__/page.test.tsx`, `apps/web/src/components/__tests__/ContactLink.test.tsx`

**Interfaces:**
- Consumes: Task 1's endpoint.
- Produces: `api.developerMessages.send(body: string, callbackEmail: string): Promise<{ id: string; created_at: string }>`.

- [ ] **Step 1: Write the failing tests**
  - Contact page: signed out → `router.replace('/login?next=/contact')` (match how other pages redirect; check `app/photos/page.tsx`).
  - Prefills the callback email with the account's email; the field is editable.
  - Shows "We use this email only to reply to this message."
  - Send calls `developerMessages.send` with the trimmed text and the email; then shows "Sent. We'll reply by email from pd@bdsys.net." and clears the message box.
  - Send is disabled while the message is empty or only spaces, and while sending.
  - A 429 shows "You've sent 3 messages today. Please try again tomorrow."; any other error shows "Couldn't send. Please try again." and keeps the text.
  - The message box has `maxLength={5000}` and shows a remaining-characters count under 500 left.
  - ContactLink: renders "Contact the developers" linking `/contact` when signed in; nothing when signed out or loading.
  - Profile page: has a "Contact the developers" link to `/contact`.

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/web && npx jest src/app/contact src/components/__tests__/ContactLink.test.tsx src/app/profile`
Expected: FAIL

- [ ] **Step 3: Implement.** `ContactLink` is a client component using `useAuth()`; the footer stays a server component that renders it. Style the form like the profile page's forms.

- [ ] **Step 4: Run** `npx jest`, `npx tsc --noEmit`, `npm run lint`. Expected: all pass.

- [ ] **Step 5: Commit** `feat(web): Contact the developers form and links (row 111)`

### Task 4: Docs, full checks, ship

- [ ] **Step 1: Docs:** `design/02-data-model.md` (`developer_messages`), `design/03-api-surface.md` (the endpoint), `design/08-security-privacy.md` (data inventory line: messages stay in Perfect Day, deleted with the account, never logged or sent to the AI; replies from pd@bdsys.net), `deploy/nuc-ops.md` § B-Admin (Mailbox), tracker row 111. Commit `docs: developer mailbox (row 111)`.
- [ ] **Step 2:** `make test-all` in the main checkout at the branch head. Expected: "All checks passed."
- [ ] **Step 3:** Dev-stack check; `make migrate` shows `0037 -> 0038`; smoke 17/17.
- [ ] **Step 4:** PR; CI 12/12; merge.
- [ ] **Step 5:** Production: database dump first; `40-update.sh` (expect `0037 -> 0038`, smoke 17/17, no errors in logs); `POST /v1/developer-messages` signed out → 401; admin `/mailbox` signed out → redirect to sign-in.
- [ ] **Step 6:** Andrew's check: send a message from the phone; it shows in the admin Mailbox with the callback email; home says "1 new message"; Done moves it.
