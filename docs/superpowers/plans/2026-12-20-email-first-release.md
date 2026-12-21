# Email, first release: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Perfect Day sends email through Resend: confirm your email (required to accept an invite), password reset, and a weekly round-up.

**Architecture:** Every email is written to an `email_outbox` row in the same transaction as the change that causes it. A Celery task sends it through a one-method sender (Resend over `httpx`, or a log sender when no key is set), retrying with backoff; the outbox row id is Resend's idempotency key. Tokens for confirm and reset links are stored hashed. Round-ups are built hourly by beat for people whose local time is Sunday 09:00–09:59.

**Tech Stack:** FastAPI, SQLAlchemy 2 async, Alembic, Celery + beat, httpx, Next.js 16 (App Router), Playwright.

**Spec:** `docs/superpowers/specs/2026-12-20-email-design.md` (approved by Andrew 2026-12-20). Read it first; this plan argues from it.

## Global Constraints

- Emails carry a link, counts and the keeper's display name only: never a diary name, entry title or text, photo, place or child's name. A unit test pins every template's output (Task 8).
- Never reveal whether an address has an account: forgot-password answers 202 the same way for a password account, a Google-only account and no account.
- From: `Perfect Day <no-reply@perfectday.andrewlass.com>`. Footer on every email: "Replies to this address aren't read. To reach us, use Contact on the site."
- Resend: `POST https://api.resend.com/emails`, `Authorization: Bearer <RESEND_API_KEY>`, header `Idempotency-Key: <outbox id>`. No `resend` package.
- Empty `RESEND_API_KEY` means the log sender: dev, CI and e2e never send real email.
- Token lifetimes: confirm 7 days, reset 1 hour; single use; only `hash_token(raw)` (`app/core/security.py:84`) is stored.
- Limits: confirm "send again" 1 a minute and 5 a day per account; reset 3 an hour per address, plus the existing `auth_limiter`.
- Backoff after a failed send: 1 min, 5 min, 30 min, 2 h, then `failed`. Resend 429: retry at the top of the next hour, attempts not counted.
- Daily cap: past 90 sends today (UTC), round-ups wait for the next day; account emails still go.
- Outbox retention: bodies cleared 7 days after sending; rows deleted after 30 days.
- Round-up: Sunday 09:00–09:59 in the person's zone; zone = `notification_preferences.timezone`, else their first diary's (owned, then followed), else `America/Los_Angeles`.
- Accounts pending deletion or blocked (`deletion_state`) get no round-up and no reset email.
- Promise to families: `/ai` names Resend and Amazon SES before release; `AI_TERMS_VERSION` moves in both `apps/api/app/core/ai_agreement.py` and `apps/web/src/lib/aiPage.ts` (kept equal by `test_ai_terms_version_matches.py`).
- Run `make test-all`, then the dev-stack check (`make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`) before the PR merges (CLAUDE.md).

## Review Focus

1. **The same confirm or reset link opened twice, or in two tabs at once:** the second gets "This link has already been used", never a second password change. Test in Task 4 (`test_token_consumed_once_under_race`).
2. **Resend down for hours, then back:** every pending email goes out exactly once, in order, account emails first. Test in Task 3 (`test_retry_reuses_idempotency_key`, `test_account_emails_before_roundups`).
3. **Someone changes their mind:** unsubscribes from the email, then turns the round-up on again in Profile; the next Sunday they get it. Test in Task 8 (`test_unsubscribe_then_profile_on_again`).
4. **A person both keeps one diary and follows another:** one email with both lines, never two. Test in Task 8 (`test_keeper_and_follower_get_one_email`).
5. **A diary owner with no display name:** the line reads "From Someone", never their email. Test in Task 8 (`test_owner_without_name_is_someone`).

---

### Task 1: Settings, tables and the sender

**Files:**
- Modify: `apps/api/app/core/config.py:69-71` (replace the SendGrid block)
- Modify: `apps/api/app/models/__init__.py` (new `EmailOutbox`, `EmailToken`; `User.notify_roundup`, `User.roundup_sent_at`)
- Create: `apps/api/alembic/versions/0047_email.py`
- Create: `apps/api/app/services/email/__init__.py`, `apps/api/app/services/email/sender.py`
- Modify: `apps/api/.env.example`
- Test: `apps/api/tests/unit/test_email_sender.py`, `apps/api/tests/unit/test_config.py`

**Interfaces:**
- Produces:
  - Settings: `resend_api_key: str = ""`, `resend_api_url: str = "https://api.resend.com/emails"`, `email_from: str = "Perfect Day <no-reply@perfectday.andrewlass.com>"`, `web_base_url: str = "http://localhost:3000"`, `api_base_url: str = "http://localhost:8000"`, `email_daily_cap: int = 90`. `sendgrid_api_key` removed.
  - `EmailOutbox` (`email_outbox`): `id` UUID pk, `user_id` FK users CASCADE not null, `to_address` text, `kind` text CHECK in (`confirm_email`, `password_reset`, `weekly_roundup`), `subject` text, `text_body` text null, `html_body` text null, `headers` JSONB default `{}`, `status` text CHECK in (`pending`, `sent`, `failed`) default `pending`, `attempts` int default 0, `next_attempt_at` timestamptz default now(), `provider_id` text null, `last_error` text null, `created_at`, `sent_at` null. Index (`status`, `next_attempt_at`).
  - `EmailToken` (`email_tokens`): `id` UUID pk, `user_id` FK users CASCADE, `purpose` text CHECK in (`confirm`, `reset`), `token_hash` text unique, `expires_at`, `used_at` null, `created_at`. Index (`user_id`, `purpose`).
  - `User.notify_roundup: bool` (server default true), `User.roundup_sent_at: datetime | None`.
  - `sender.py`: `@dataclass(frozen=True) OutgoingEmail(to: str, subject: str, text: str, html: str, headers: dict[str, str], idempotency_key: str)`; `class SendError(Exception)` with `code: str`, `retryable: bool`, `retry_next_hour: bool`; `class Sender(Protocol): async def send(self, msg: OutgoingEmail) -> str` (returns the provider id); `ResendSender(api_key: str, url: str, client: httpx.AsyncClient | None = None)`; `LogSender()` (logs `email_logged` with kind-free fields: masked `to`, subject; returns `"log-" + idempotency_key`); `get_sender() -> Sender` (Resend when the key is set).

- [ ] **Step 1: Write failing tests** in `test_email_sender.py` using `httpx.MockTransport`:
  - `test_resend_sends_bearer_and_idempotency_key`: the request is `POST` to the settings URL with `Authorization: Bearer k`, `Idempotency-Key: abc`, JSON `{"from": email_from, "to": ["a@x.com"], "subject": ..., "text": ..., "html": ..., "headers": {...}}`; returns the `id` from a 200 `{"id": "re_1"}`.
  - `test_resend_429_is_retry_next_hour`, `test_resend_5xx_is_retryable`, `test_resend_422_is_not_retryable` (`SendError` fields), `test_network_error_is_retryable`.
  - `test_error_text_never_holds_body`: `SendError.code` and `str(err)` hold the status and Resend's error `name` only.
  - `test_get_sender_without_key_is_log_sender`.
  - In `test_config.py`: `test_no_sendgrid_setting`.
- [ ] **Step 2: Run** `cd apps/api && ../../.venv/bin/pytest tests/unit/test_email_sender.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** settings, models, migration `0047_email` (down revision `0046`), and `sender.py`. Update `.env.example` (`RESEND_API_KEY=`, `EMAIL_FROM=…`, `WEB_BASE_URL=http://localhost:3000`, `API_BASE_URL=http://localhost:8000`; SendGrid lines removed).
- [ ] **Step 4: Run** the unit tests and `make migrate` against the dev stack. Expected: PASS; migration applies and downgrades cleanly (`alembic downgrade -1 && alembic upgrade head`).
- [ ] **Step 5: Commit** `feat(email): settings, outbox and token tables, Resend sender (row 127)`.

### Task 2: Templates

**Files:**
- Create: `apps/api/app/services/email/templates.py`
- Test: `apps/api/tests/unit/test_email_templates.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) Rendered(subject: str, text: str, html: str)`; `confirm_email(link: str) -> Rendered`; `password_reset(link: str) -> Rendered`; `google_only(sign_in_link: str) -> Rendered`; `@dataclass(frozen=True) RoundupLine(text: str)`; `weekly_roundup(lines: list[RoundupLine], open_link: str, unsubscribe_link: str) -> Rendered`.
- Subjects (exact): "Confirm your email for Perfect Day", "Reset your Perfect Day password", "Signing in to Perfect Day", "This week on Perfect Day".

- [ ] **Step 1: Write failing tests:** each template's text and HTML contain its link and the footer sentence from Global Constraints; `weekly_roundup` contains every line's text and the unsubscribe link; HTML escapes `<` in a line (`From <b>` renders as `From &lt;b&gt;`); `confirm_email` says the link works for 7 days, `password_reset` for an hour.
- [ ] **Step 2: Run** the tests. Expected: FAIL.
- [ ] **Step 3: Implement** with `html.escape` and plain inline-styled HTML (no external images, no tracking pixels).
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(email): templates (row 127)`.

### Task 3: Outbox and the sending worker

**Files:**
- Create: `apps/api/app/services/email/outbox.py`, `apps/api/app/workers/email_tasks.py`
- Modify: `apps/api/app/workers/celery_app.py` (`include` the module; beat entries `dispatch-email` every 60 s, `prune-email-outbox` `crontab(minute=10, hour=5)`)
- Test: `apps/api/tests/integration/test_email_outbox.py`, `apps/api/tests/unit/test_celery_beat.py`

**Interfaces:**
- Consumes: Task 1's `EmailOutbox`, `OutgoingEmail`, `Sender`, `SendError`; Task 2's `Rendered`.
- Produces:
  - `async def enqueue(db: AsyncSession, *, user_id: UUID, to: str, kind: str, rendered: Rendered, headers: dict[str, str] | None = None) -> EmailOutbox` (adds; never commits).
  - `async def send_one(db: AsyncSession, outbox_id: UUID, sender: Sender, now: datetime) -> None` (locks the row `FOR UPDATE SKIP LOCKED`; skips unless `pending` and due).
  - `def next_delay(attempts: int) -> timedelta | None` (`BACKOFF = [1, 5, 30, 120]` minutes; `None` after the 4th).
  - `async def due_ids(db: AsyncSession, now: datetime, limit: int = 50) -> list[UUID]` (account kinds before `weekly_roundup`, then oldest first; leaves out round-ups when `sent_today >= email_daily_cap`).
  - `async def sent_today(db: AsyncSession, now: datetime) -> int`; `async def prune(db: AsyncSession, now: datetime) -> None`.
  - Celery: `send_email(outbox_id: str)`, `dispatch_email()`, `prune_email_outbox()`.
  - Enqueuing code calls `send_email.delay(str(id))` after its commit; `dispatch_email` is the safety net.

- [ ] **Step 1: Write failing tests** (integration, fake `Sender` recording calls): `test_send_marks_sent_with_provider_id`; `test_retryable_error_backs_off` (attempts 1, `next_attempt_at` = now + 1 min); `test_fifth_failure_marks_failed`; `test_rate_limit_waits_for_next_hour_without_counting`; `test_retry_reuses_idempotency_key` (two attempts, same key = outbox id); `test_account_emails_before_roundups`; `test_daily_cap_holds_roundups_not_account_emails` (91 sent today); `test_rolled_back_transaction_sends_nothing`; `test_prune_clears_bodies_after_7_days_and_rows_after_30`; `test_account_delete_removes_outbox_rows`. In `test_celery_beat.py`: the two beat entries exist with those schedules.
- [ ] **Step 2: Run** `make test` scoped: `../../.venv/bin/pytest tests/integration/test_email_outbox.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `outbox.py` and `email_tasks.py` (`run_sync` and `db_session` from `app/workers/utils.py`, as `beat_tasks.py` does). `last_error` stores `SendError.code` only.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(email): outbox, sending worker and retries (row 127)`.

### Task 4: Confirm your email

**Files:**
- Create: `apps/api/app/services/email/tokens.py`, `apps/api/app/routers/v1/email.py`
- Modify: `apps/api/app/routers/v1/auth.py` (`register` enqueues), `apps/api/app/services/profile.py` (`UserProfile.email_verified: bool`), `apps/api/app/main.py` (include `email.router`)
- Test: `apps/api/tests/integration/test_email_confirm.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces:
  - `async def issue_token(db: AsyncSession, user: User, purpose: Literal["confirm", "reset"], now: datetime) -> str` (raw token, `secrets.token_urlsafe(32)`; marks the person's older unused tokens of that purpose used).
  - `async def consume_token(db: AsyncSession, raw: str, purpose: Literal["confirm", "reset"], now: datetime) -> User | None` (row lock; `None` if unknown, expired or used).
  - `async def send_confirm(db: AsyncSession, user: User, now: datetime) -> None` (token + outbox row; link `{web_base_url}/confirm/{raw}`).
  - Routes (prefix `/v1`): `POST /auth/email/confirm` body `{token}` → 200 `{"email_verified": true}`, 400 `{"code": "token_invalid"}`; works signed out. `POST /auth/email/confirm/send` (signed in) → 202; 429 `{"code": "confirm_send_limit"}`; 409 `{"code": "already_confirmed"}`.

- [ ] **Step 1: Write failing tests:** `test_register_enqueues_confirm_email` (one `confirm_email` row, link contains `/confirm/`); `test_confirm_sets_email_verified`; `test_confirm_token_expires_after_7_days`; `test_token_consumed_once_under_race` (two concurrent consumes, one user returned); `test_new_link_replaces_old`; `test_send_again_limited_per_minute_and_day` (2nd within a minute 429; 6th in a day 429); `test_google_signup_needs_no_confirm` (no outbox row, `email_verified` true); `test_me_reports_email_verified`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Register calls `send_confirm` inside its transaction.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(email): confirm your email (row 127)`.

### Task 5: Invites need a confirmed email; Google takes over an unconfirmed account

**Files:**
- Modify: `apps/api/app/routers/v1/sharing.py:421-429` (`_resolve_invitation`), `apps/api/app/routers/v1/auth.py:249-257` (`social_google`)
- Test: `apps/api/tests/integration/test_invite_confirm_gate.py`, `apps/api/tests/integration/test_google_takeover.py`

**Interfaces:**
- Produces: invite error 403 `{"code": "invite_email_unconfirmed", "details": {"owner_name": ...}}`, raised after the email match and before expiry; no diary name in it.

- [ ] **Step 1: Write failing tests:** `test_unconfirmed_account_cannot_preview_or_accept` (both 403 `invite_email_unconfirmed`, `owner_name` present, no `diary_name`); `test_confirmed_account_accepts`; `test_wrong_email_still_wins_over_unconfirmed` (wrong email gets `invite_wrong_email`); `test_google_signin_takes_over_unconfirmed_password_account` (same user id; `password_hash` null; every refresh token revoked; `SocialIdentity` added; `email_verified_at` set; 200 with tokens); `test_google_signin_with_confirmed_password_account_still_link_required`; `test_google_unverified_email_never_takes_over` (Google says `email_verified: false` → 409 `link_required`). Mock `google_id_token.verify_oauth2_token` as the existing Google tests do.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** these plus `tests/integration/test_sharing*.py`. Expected: PASS (update older sharing tests that accept with an unconfirmed password account: confirm them in `sharing_helpers.register`).
- [ ] **Step 5: Commit** `feat(email): confirmed email to accept an invite; Google takes over an unconfirmed account (rows 98, 127)`.

### Task 6: Password reset

**Files:**
- Modify: `apps/api/app/routers/v1/email.py`
- Test: `apps/api/tests/integration/test_password_reset.py`

**Interfaces:**
- Consumes: Task 4's `issue_token`, `consume_token`; Task 2's `password_reset`, `google_only`.
- Produces: `POST /v1/auth/password/forgot` body `{email}` → 202 always; `POST /v1/auth/password/reset` body `{token, password}` → `TokenResponse` (same password rules as `RegisterRequest`), 400 `{"code": "token_invalid"}`.

- [ ] **Step 1: Write failing tests:** `test_forgot_same_answer_for_all_three` (password account, Google-only account, unknown address: identical status and body); `test_forgot_password_account_enqueues_reset`; `test_forgot_google_only_enqueues_google_email`; `test_forgot_unknown_enqueues_nothing`; `test_forgot_pending_deletion_enqueues_nothing`; `test_reset_limit_three_an_hour` (4th enqueues nothing, still 202); `test_reset_sets_password_revokes_sessions_and_confirms` (old refresh tokens revoked, new tokens returned, `email_verified_at` set); `test_reset_link_expires_after_an_hour`; `test_reset_token_cannot_confirm` (purpose checked).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** The 3-an-hour count reads `email_outbox` rows of kind `password_reset` for that user in the last hour.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(email): password reset (row 127)`.

### Task 7: Time zone and the round-up switch

**Files:**
- Modify: `apps/api/app/routers/v1/profile.py` (`ProfilePatch.time_zone: str | None`, `notify_roundup: bool | None`), `apps/api/app/services/profile.py` (`UserProfile.time_zone`, `notify_roundup`)
- Test: `apps/api/tests/integration/test_profile_email_settings.py`

**Interfaces:**
- Produces: `time_zone` stored in `notification_preferences.timezone`; validated with `zoneinfo.ZoneInfo` (unknown → 422).

- [ ] **Step 1: Write failing tests:** `test_patch_time_zone_saved`; `test_unknown_time_zone_rejected`; `test_notify_roundup_defaults_on_and_patches_off`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(email): time zone and round-up switch (row 127)`.

### Task 8: The weekly round-up

**Files:**
- Create: `apps/api/app/services/email/roundup.py`
- Modify: `apps/api/app/workers/email_tasks.py` (`send_roundups`), `apps/api/app/workers/celery_app.py` (beat `send-roundups` `crontab(minute=5)`), `apps/api/app/routers/v1/email.py` (unsubscribe)
- Test: `apps/api/tests/integration/test_roundup.py`, `apps/api/tests/unit/test_email_no_diary_contents.py`

**Interfaces:**
- Consumes: `feed._new_entries` rule (`app/services/feed.py:34`) for followers; Tasks 2, 3, 7.
- Produces:
  - `async def zone_for(db: AsyncSession, user: User) -> ZoneInfo` (Global Constraints order).
  - `async def due_user_ids(db: AsyncSession, now: datetime) -> list[UUID]` (local Sunday 09:00–09:59, `notify_roundup`, not pending deletion or blocked, `roundup_sent_at` older than 6 days or null).
  - `async def lines_for(db: AsyncSession, user: User, now: datetime) -> list[RoundupLine]` (empty means no email). Keeper (owner or editor): drafts created in the last 7 days still `draft` and not deleted; comments in the last 7 days by others on that diary's entries. Follower (viewer): published entries new to them by the Feed's rule, and those entries' photo count. Owned diaries: one line "Your diary: …" or "Your N diaries: …"; followed diaries: one line per owner "From {member_name}: N new entries and M photos." (`member_name`, `app/services/profile.py`, gives "Someone").
  - `def unsubscribe_token(user_id: UUID) -> str` and `def check_unsubscribe(user_id: UUID, token: str) -> bool` (HMAC-SHA256 over the user id with a key derived from `master_secret` via HKDF, `info=b"email-unsubscribe"`; `hmac.compare_digest`).
  - `POST /v1/email/unsubscribe?u=<id>&t=<token>` (no sign-in; sets `notify_roundup` false; 200 either way for a valid token, 400 `token_invalid` otherwise). Headers on each round-up: `List-Unsubscribe: <{api_base}/v1/email/unsubscribe?u=…&t=…>`, `List-Unsubscribe-Post: List-Unsubscribe=One-Click`; the body's link is `{web_base_url}/unsubscribe?u=…&t=…`. `api_base` is the `api_base_url` setting from Task 1.

- [ ] **Step 1: Write failing tests:** `test_quiet_week_sends_nothing`; `test_keeper_drafts_made_this_week_only` (an 8-day-old draft doesn't count); `test_own_actions_never_count` (own publish, own comment); `test_follower_counts_only_unseen` (after `entries_seen_at` moves, no email); `test_keeper_and_follower_get_one_email`; `test_owner_without_name_is_someone`; `test_sunday_nine_local_only` (Los Angeles user picked at 17:00 UTC Sunday in winter, not at 16:00); `test_zone_falls_back_to_first_diary_then_los_angeles`; `test_once_a_week` (second run the same Sunday sends nothing); `test_switch_off_sends_nothing`; `test_unsubscribe_one_click_turns_off`; `test_unsubscribe_bad_token_400`; `test_unsubscribe_then_profile_on_again`. Unit `test_email_no_diary_contents`: render a round-up from a diary named "Emma", an entry titled "Emma's first swim" with a place and body; assert none of "Emma", the title, the place or the body appears in subject, text, HTML or headers.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(email): weekly round-up (row 127)`.

### Task 9: Dev mailbox for e2e

**Files:**
- Create: `apps/api/app/routers/v1/dev_mailbox.py`
- Modify: `apps/api/app/main.py` (include only when `settings.env in ("dev", "test")` and `resend_api_key == ""`)
- Test: `apps/api/tests/integration/test_dev_mailbox.py`

**Interfaces:**
- Produces: `GET /v1/dev/mailbox?to=<address>` → the newest 10 outbox rows to that address: `[{kind, subject, text_body, created_at}]`.

- [ ] **Step 1: Write failing tests:** `test_mailbox_lists_latest_for_address`; `test_mailbox_absent_in_production` (app built with `env="production"` returns 404 on the route).
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `test(email): dev mailbox for e2e, never in production (row 127)`.

### Task 10: Web pages

**Files:**
- Create: `apps/web/src/app/confirm/[token]/page.tsx`, `apps/web/src/app/forgot/page.tsx`, `apps/web/src/app/reset/[token]/page.tsx`, `apps/web/src/app/unsubscribe/page.tsx`, `apps/web/src/components/ConfirmEmailReminder.tsx`
- Modify: `apps/web/src/lib/api.ts` (calls and `UserProfile` fields), `apps/web/src/app/login/page.tsx` ("Forgot password?" link to `/forgot`), `apps/web/src/app/invite/[token]/page.tsx` (`invite_email_unconfirmed` state), `apps/web/src/app/diaries/page.tsx` (reminder), `apps/web/src/app/profile/page.tsx` (`NOTICES` gains `{ field: 'notify_roundup', label: 'Weekly round-up' }`), `apps/web/src/lib/auth-context.tsx` (after loading the user, PATCH `time_zone` from `Intl.DateTimeFormat().resolvedOptions().timeZone` when it differs)
- Test: `__tests__` beside each page (Vitest + Testing Library, as the existing pages)

**Interfaces:**
- Consumes: the routes from Tasks 4–8.
- Copy (exact): reminder "Confirm your email: we sent a link to {masked}. [Send it again]"; invite "Confirm your email to open this diary." with button "Send the link", naming the inviter as the wrong-email screen does; forgot answer "If there's an account for that address, we've sent a link. It works for an hour."; confirm success "Email confirmed."; used or expired link "This link has already been used or has expired."; unsubscribe "You won't get the weekly round-up any more. You can turn it back on in Profile."

- [ ] **Step 1: Write failing tests** for each page: renders the copy above; the invite page sends the link and, after confirming, `/confirm/[token]?next=/invite/<token>` returns there (`nextPath.ts` rules); the reminder is absent for Google accounts and for confirmed ones, and a dismissed reminder stays hidden until the next visit (session storage); the Profile switch PATCHes `notify_roundup`; `auth-context` PATCHes the zone once.
- [ ] **Step 2: Run** `cd apps/web && npx vitest run <paths>`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `make test-web` and `make typecheck`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(web): confirm, forgot, reset, unsubscribe and the reminder (row 127)`.

### Task 11: `/ai` and the sign-up agreement

**Files:**
- Modify: `apps/web/src/lib/aiPage.ts` (new section "Who sends our email?"; `AGREEMENT_TEXT` gains one sentence; `AI_TERMS_VERSION` = release date), `apps/api/app/core/ai_agreement.py` (same date)
- Test: existing `apps/api/tests/unit/test_ai_terms_version_matches.py`, `apps/web/src/lib/__tests__/aiPage*`

**Interfaces:**
- Copy (exact, Claude's wording from the spec): section answer "Resend sends our emails, and Amazon SES delivers some of them for Resend. They receive your email address, the subject, a link, counts and the display name of the person who keeps a diary you follow. Never diary names, entries or photos. Resend keeps each email for 30 days, in the US. You can turn the weekly round-up off in Profile or from any round-up." Agreement sentence: "Account emails, such as confirming your address or resetting your password, are sent through Resend."

- [ ] **Step 1: Write a failing test:** the page lists Resend and Amazon SES; the agreement text contains the sentence.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Existing accounts are not asked to agree again.
- [ ] **Step 4: Run** `make test-web` and the API unit test. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ai-page): name Resend before email ships (row 127)`.

### Task 12: Admin "Email" card

**Files:**
- Modify: `apps/api/app/admin/cards.py` (`EmailStats`, `email_card`), `apps/api/app/admin/sources.py` (`email_stats`, add the card to the home list)
- Test: `apps/api/tests/unit/test_admin_cards.py`, `apps/api/tests/integration/test_admin_home.py`

**Interfaces:**
- Produces: `@dataclass EmailStats(sent_today: int, failed_24h: int, recent: list[tuple[str, str, str, datetime]])` (kind, masked address via `mask_email`, status, time); `def email_card(stats: EmailStats | None, now: datetime) -> Card`. Findings: `email-failed` (warning, "N emails failed in the last 24 hours; see the Email card") and `email-cap` (warning at 90 sent today, "Round-ups are waiting until tomorrow").

- [ ] **Step 1: Write failing tests:** card lines show "Sent today: N of 100"; a failed send makes the card amber and appears in Needs attention; no subject or body in the card.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(admin): Email card (row 127)`.

### Task 13: NUC configuration and runbook

**Files:**
- Modify: `scripts/nuc/15-update-config.sh` (`--resend-key`: asks with a hidden prompt, writes `RESEND_API_KEY`; sets `WEB_BASE_URL=https://${WEB_HOST}` and `API_BASE_URL=https://${API_HOST}` with the hostnames), `scripts/nuc/10-secrets.sh` (template: `RESEND_API_KEY=`, `EMAIL_FROM`, `WEB_BASE_URL`, `API_BASE_URL`; no SendGrid), `scripts/nuc/40-update.sh` (`envfile.py ensure` for `EMAIL_FROM`, `WEB_BASE_URL`, `API_BASE_URL`, `RESEND_API_KEY` empty), `deploy/nuc-ops.md` (new § B-Email: making the sending-only key, `--resend-key`, checking the admin card)
- Test: `scripts/nuc/tests/envfile.test.sh` and a new `scripts/nuc/tests/resend-key.test.sh`

- [ ] **Step 1: Write failing tests:** `--resend-key` never echoes the key and never takes it from argv; `ensure` adds the three settings once and keeps existing values.
- [ ] **Step 2: Run** `make test-scripts`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `make test-scripts`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(nuc): Resend key and email settings (row 127)`.

### Task 14: End-to-end

**Files:**
- Create: `apps/web/e2e/email.spec.ts`
- Modify: `docker-compose.test.yml` (`WEB_BASE_URL`, `API_BASE_URL` for the test stack)

- [ ] **Step 1: Write the specs** (read links from `GET /v1/dev/mailbox`): sign up → reminder shown → open confirm link → reminder gone; owner invites an unconfirmed account → invite page asks to confirm → confirm → back on the invite → accept; forgot → reset link → new password signs in, and the old session's next request is signed out; unsubscribe page turns the Profile switch off.
- [ ] **Step 2: Run** `make test-e2e`. Expected: the new specs fail before Tasks 4–10 are merged in the branch, pass after.
- [ ] **Step 3: Run** `make test-all`. Expected: "All checks passed."
- [ ] **Step 4: Run** the dev-stack check from Global Constraints. Expected: smoke passes after the second `make up`.
- [ ] **Step 5: Commit** `test(e2e): email flows (row 127)`.

### After merge (with Andrew)

1. Andrew makes the `PD NUC` sending-only key; on the NUC `sudo ./scripts/nuc/15-update-config.sh --resend-key`, then `sudo ./scripts/nuc/40-update.sh`.
2. Check: `/ai` shows the new section and date before anyone gets an email.
3. Andrew signs up a test account from his phone; Claude reads the confirm email's headers through the Gmail connector (SPF, DKIM, DMARC pass, from `perfectday.andrewlass.com`); a reset email arrives and works; the admin Email card shows both.
4. First Sunday: check the outbox and the card: round-ups only for people with something new.
5. Update `design/08-security-privacy.md` (email section), `design/07-notifications.md`, `design/dns-and-email.md` (Resend replaces SendGrid) and row 127, once it works in production.
