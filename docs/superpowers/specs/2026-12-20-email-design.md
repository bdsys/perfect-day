# Email, first release: confirm your email, password reset, weekly round-up

Tracker row 127 (Phase 3 item 20 in `design/09-poc-scope.md`; "Project 2" of `docs/superpowers/specs/2026-11-20-diary-sharing-design.md`). Decided with Andrew on 2026-12-20. Status: **built and live 2026-12-21** (PR #219; follow-up PR #221). Where the build differs from this design, the line says so; how it works now is in `design/07-notifications.md` § Email.

## Why

Perfect Day sends no email today. That leaves three holes, and closes off a fourth thing Andrew wants:

1. **Invites can be taken by someone else (row 98).** Sign-up with a password never checks that the address belongs to the person typing it (`register`, `apps/api/app/routers/v1/auth.py:138-160`). An invite only checks that the account's email matches (`_resolve_invitation`, `apps/api/app/routers/v1/sharing.py:421`). If an invited person has no account yet and the link leaks, someone else can register that address and read the diary. The real person is then also refused at Google sign-in (`link_required`, `auth.py:249-257`). Andrew accepted this gap on 2026-11-20 until email existed (`design/08-security-privacy.md` § Diary sharing).
2. **A forgotten password is a dead end.** There is no reset.
3. **Deleted accounts can't be restored by link (row 49).** Not in this release, but it uses the same sending.
4. **The family doesn't hear about the diary unless they open the app.** The core goal is "a way for my wife and my mom to see the things me and my daughter do" with almost no effort (`design/00-vision.md`, points 1 and 2). A weekly round-up brings them back. Andrew: "a weekly round-up of activity to drive engagement".

## Goals

- **Confirm your email.** New password sign-ups get a confirm link. Required only to accept a diary invite (Andrew, 2026-12-20: "before acceping the invite I agree"). Google sign-ins count as confirmed.
- **Password reset** from the sign-in page.
- **Weekly round-up** to everyone on Perfect Day who has something new, keepers and family (Andrew: "everyone on pd can get the round-up").
- **Sending that never loses or doubles an email**, through Resend, built so the provider can change in one place.

## Non-goals (this release)

- The odd sign-in alert (Andrew's idea; next release, with "drafts are ready" and invites by email). It needs a country stored per sign-in, which is new data about people.
- "Drafts are ready" (row 100), new entries to family as they happen, invites by email, the invitation and wish-list emails in item 20, the restore link (row 49). Next releases, on the same sending.
- Phone push, quiet hours, per-diary mute, daily digests (`design/07-notifications.md`). Later.
- Receiving email. Replies are not read; the contact form (row 111) is the way to reach us.
- Bounce webhooks. Resend blocks hard-bounced addresses by itself; we read the send result instead (below).

## Anti-goals (a failure even if it works)

- **An email carrying a diary's contents**: entry text, a photo, a child's name, a place. Emails carry a link and counts only (`design/00-vision.md`, point 3). Resend keeps a copy of every email for 30 days in the US with no way to turn that off (<https://resend.com/security/gdpr.md>), so this rule is what keeps that copy harmless.
- **An email that tells someone whether an address has an account.** Reset and confirm answer the same either way.
- **A round-up with nothing in it**, or more than one round-up per person per week.
- **Sign-up that stops at "check your inbox".** The diary keeper's first five minutes stay untouched (vision point 1).
- **A Resend outage that slows sign-up or loses an email.**

## Decided with Andrew (2026-12-20)

| Decision | Andrew's words |
|---|---|
| Provider: Resend, free plan, for now | "I'm only choosing resend because it's free. We will absolutely move to cloudflare or ses when it matters." |
| First release: confirm email, password reset, weekly round-up | "yeah that works" |
| Confirm before accepting an invite, not before signing in | "okay before acceping the invite I agree" |
| Round-up holds a link and counts only | "That looks good for now" |
| Round-up goes to everyone on Perfect Day | "everyone on pd can get the round-up" |
| Round-up: only when something is new, one per person, on by default, one-click off, Sunday 09:00 their time | "no that looks fine" (built as Sunday 09:00–11:59, ruling R22 in PR #219; Andrew, 2026-12-21: "round up is fine") |
| No diary names in email: a diary is named by its keeper ("From Andrew", "Your diary"), because a diary's name is often the child's | "I like your pick. Let's keep children's privacy intact here." |
| Family's round-up counts only entries they haven't seen yet | "I like your pick." |
| Claude's calls listed below under "Calls Claude made" | "I like all of your calls." |
| DMARC `reject` on the whole of `andrewlass.com` | Andrew set it, 2026-12-20 |
| Claiming an account that was never confirmed (Google sign-in or a reset link) keeps everyone's access to its diaries. Known risk, accepted: a stranger who registers someone's address before they do, starts a diary and invites themselves, keeps reading that diary after the real owner claims the account. Revisit if it ever happens; the fix goes in `claim_account` (`apps/api/app/services/email/claim.py`): remove other members, cancel pending invites, disconnect Google. | "No, don't remove access. Log this decision so we can revisit it if it ever becomes a problem." |

Already set up (row 127): Resend account, domain `perfectday.andrewlass.com` verified (us-east-1), open and click tracking off, a test from `no-reply@perfectday.andrewlass.com` reached Andrew's Gmail inbox with SPF, DKIM and DMARC all passing.

## Approaches considered

| | How | Trade-off |
|---|---|---|
| A | Send from the web request (sign-up calls Resend before answering) | Simplest. A slow or down Resend slows or breaks sign-up; a failure loses the email. |
| B | Queue a Celery task with the message | Off the request path. A Redis or worker restart between queue and send can lose it; no record of what was sent. |
| **C (chosen, Claude's call)** | **Write each email to an outbox table in the same database transaction as the change that causes it; a worker sends and retries** | One more table. Nothing is lost on restart, nothing is sent for a change that rolled back, and every send is on record for the admin panel. Resend's idempotency key (the outbox row id) keeps retries from sending twice (<https://resend.com/docs/send-with-python>). |

Provider calls: plain HTTPS with `httpx`, already used for Google and Open-Meteo (`app/services/google_revoke.py`), one `POST https://api.resend.com/emails` with a Bearer key. No new package (Claude's call: one endpoint doesn't need an SDK, and it keeps dependencies few; Andrew prefers long-term support, `feedback-long-term-support`). Andrew asked how we talk to Resend: an API key and a REST API, as above.

## Design

### Sending

- **`email_outbox` table**: id, user_id (cascade on account delete), to address, kind (`confirm_email`, `password_reset`, `weekly_roundup`), subject, text body, HTML body, status (`pending`, `sent`, `failed`, `skipped`), attempts, next_attempt_at, provider message id, last error (code and short text, never the body), created_at, sent_at.
- **One sender interface** (`app/services/email/`): `send(message) -> result`, with two implementations: `ResendSender` (production) and `LogSender` (dev, CI, and any setup without a key: writes subject and recipient to the log, the body to a dev-only mailbox table or file the e2e tests read). Moving to Cloudflare or SES means a third implementation and a setting.
- **Worker**: a Celery task sends one outbox row; a beat task every minute picks up pending rows whose time has come. Retries with backoff (1 min, 5 min, 30 min, 2 h, then `failed`). Resend's 429 (rate or daily quota) waits for the next hour. Account emails are sent before round-ups when both are waiting.
- **Daily cap**: the free plan allows 100 a day (<https://resend.com/pricing.md>). The worker counts today's sends; past 90 it holds round-ups for the next day and keeps sending account emails. The admin panel shows the count.
- **Keeping records**: sent rows lose their bodies after 7 days and are deleted after 30. Failed rows are kept 30 days for the admin panel.
- **From**: `Perfect Day <no-reply@perfectday.andrewlass.com>`. Every email's footer: "Replies to this address aren't read. To reach us, use Contact on the site."
- **Settings**: `RESEND_API_KEY` (secret; empty means `LogSender`), `EMAIL_FROM`, `WEB_BASE_URL` (for links; on the NUC from `WEB_HOST`). The unused `sendgrid_api_key` and the old `email_from` default go. On the NUC: `15-update-config.sh --resend-key` (asks for the key, never takes it on the command line) and `40-update.sh` adds the settings through `scripts/nuc/lib/envfile.py ensure`.
- **The key**: Andrew makes it in Resend: "Sending access", limited to `perfectday.andrewlass.com`. It never passes through a chat or a commit.

### Confirm your email

- Sign-up with a password writes a `confirm_email` outbox row in the same transaction as the account. The person goes straight into the app.
- A reminder on the Diaries page until confirmed: "Confirm your email: we sent a link to a•••@gmail.com. [Send it again]". Dismissable per visit. Not shown to Google accounts.
- The link: `{WEB_BASE_URL}/confirm/{token}`. Token: random, only its hash stored (as invites, `sharing.py`), single use, 7 days. Opening it sets `users.email_verified_at` and shows "Email confirmed". It works signed out too (the token is the proof).
- "Send it again": at most once a minute and 5 a day per account; a new link replaces the old one.
- **Invites**: an account whose email isn't confirmed opens an invite and sees "Confirm your email to open this diary" with a send button. After confirming, the confirm page sends them back to the invite. The screen shows the inviter's name, as the wrong-email screen does today (`owner_name`, `sharing.py`), and hides the diary's name until they confirm. The check is on the server, in `_resolve_invitation`, after the email match.
- **Accounts that exist today without a confirmed email** keep working as before. They are asked to confirm only when they open an invite or reset their password (a reset confirms the email too).
- **A Google sign-in whose address an unconfirmed password account holds** (today `link_required`): Google has proved the address, so the person gets that account. Its password is removed, every session is signed out (refresh tokens revoked; since PR #221 access tokens too, at once, through `users.session_version`), `email_verified_at` is set, and they're signed in. A *confirmed* password account keeps today's behaviour. Claude's call (2026-12-20), shown to Andrew.

### Password reset

- "Forgot password?" on the sign-in page: enter an email, always see "If there's an account for that address, we've sent a link. It works for an hour."
- For a password account: a `password_reset` email with `{WEB_BASE_URL}/reset/{token}`: hashed, single use, 1 hour. Setting a new password (same rules as sign-up) revokes every session (access tokens too, at once, since PR #221), sets `email_verified_at`, and signs this browser in.
- For a Google-only account: an email saying "This account signs in with Google" and a link to sign in. Nothing at all for an address with no account. The page looks the same in all three cases.
- At most 3 reset emails an hour per address, and the existing auth rate limit per visitor.

### Weekly round-up

- Beat runs hourly; on Sundays it picks people whose local time is 09:00 to 11:59 (built wider than the 09:00 to 09:59 designed, so a beat restart on a Sunday morning makes the email late instead of costing the week; ruling R22) and who haven't had this week's round-up. Their time zone: the browser's, saved on sign-in into `notification_preferences.timezone` (the column exists, nothing fills it today); if missing, the time zone of their first diary; else America/Los_Angeles.
- One email per person, covering every diary they keep or follow. What counts (Andrew, 2026-12-20):
  - **Keeper (owner or editor) of a diary**: drafts made in the last 7 days that are still drafts; comments in the last 7 days by other people on that diary's entries. Their own publishing and their own comments never count.
  - **Family (viewer) of a diary**: published entries they haven't seen yet (after `diary_permissions.entries_seen_at`, the Feed's rule from row 121), and those entries' photos. Someone who keeps up in the app gets no round-up that week.
- **No diary names, entry titles, text, photos, places or children's names.** A diary is named by its keeper: "From Andrew" (the owner's display name, which members already see; "Someone" when there is none, as row 125), and "Your diary" / "Your 2 diaries" for the person's own.
  ```
  Subject: This week on Perfect Day
  From Andrew: 3 new entries and 7 photos.
  Your diary: 2 drafts waiting, 4 new comments.
  [Open Perfect Day]
  ```
- Nothing counts for that person: no email (`skipped`, not stored).
- Off switch: Profile → Notices, "Weekly round-up", on by default. Every round-up has an "Unsubscribe" link and `List-Unsubscribe` / `List-Unsubscribe-Post` headers (one-click, RFC 8058) pointing at a signed API address that turns it off without signing in. A diary someone mutes later (not built) would drop out.

### Promise to families

This touches it: Resend is a new company receiving families' email addresses, and Amazon SES behind it while Resend moves domains onto its own servers (Forge, <https://resend.com/docs/resend-forge.md>).

- Before release, `/ai` (`apps/web/src/lib/aiPage.ts`) gets a "Who sends our email" answer: Resend (and Amazon SES), what they receive (your address, a subject, a link, counts and the diary keeper's display name; never diary names or contents), that Resend keeps each email 30 days in the US, and how to turn the round-up off. The page's date moves (`AI_TERMS_VERSION`).
- The sign-up agreement text gains one sentence: account emails (confirm, reset) come from Resend. Existing accounts are told on the page, not asked again (the promise is "we tell you first").
- Confirm and reset emails can't be turned off: they are sent only when the person asks or opens an invite. The round-up can be.
- `design/08-security-privacy.md` gets the email section after it works in production (Andrew's rule: design docs after it works).

### Admin panel

A card "Email" on the home page: sent today (of 100), failed in 24 h, the last 10 sends (built as 10, not the 20 designed; ruling R17) (kind, masked address, status, time; never the body). A failed send appears under Needs attention.

## What a person sees

```
Sign up (password) → Diaries, with "Confirm your email: we sent a link to a•••@gmail.com"
Invite while unconfirmed → "Confirm your email to open this diary" [Send the link]
Sign-in page → "Forgot password?" → "If there's an account…" → email → new password
Sunday 9:00–11:59 → "This week on Perfect Day" (only if something is new)
```

## Calls Claude made (Andrew: "I like all of your calls")

- The outbox table and worker (approach C), plain `httpx` to Resend, no SDK, no webhook.
- Existing unconfirmed accounts keep working; asked only at an invite or a reset.
- A Google sign-in takes over an unconfirmed password account with the same address.
- Round-up on Sunday 09:00 local time (built as 09:00–11:59, R22); time zone from the browser, then the first diary, then America/Los_Angeles.
- Keeper drafts count only those made that week; own actions never count; comments mean other people's on the keeper's diaries.
- The confirm-to-open screen shows the inviter's name, not the diary's.
- Left out of resets and round-ups: accounts pending deletion or blocked, and the admin panel's own login (it isn't a Perfect Day account). Confirm and reset tokens are deleted with the account.

## Left to the builder

- Template wording and layout (plain HTML, a text version always), within the rules above.
- Table and column names, the beat schedule's exact minute, the backoff numbers.
- Where the dev mailbox lives for e2e tests.
- How the browser's time zone reaches the API (a header on sign-in, or the profile call).

## Verify

1. `make test-all` green; new unit tests: outbox retries and idempotency, the daily cap, token hashing and expiry, the confirm gate on invites, the Google takeover of an unconfirmed account, round-up counts per role and the empty-week skip, one-click unsubscribe.
2. e2e (dev mailbox): sign up → confirm link works; invite blocked until confirmed, then opens; reset flow signs other sessions out; round-up built for a keeper and a viewer.
3. Production, after deploy: a real sign-up from Andrew's phone gets the confirm email; Gmail headers (read by Claude through the Gmail connector) show SPF, DKIM and DMARC pass, from `perfectday.andrewlass.com`; a reset email arrives and works; the admin card shows the sends.
4. `/ai` names Resend and its date moved before the release.
5. The first Sunday after release: round-ups went only to people with something new; none to Andrew's test accounts that had nothing.
