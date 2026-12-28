# The emailed restore link for a deleted account (tracker row 49)

Status: **built, not deployed.** "Andrew" marks what he decided; "call" marks what Claude filled in and Andrew can change.

## Why

Deleting an account starts a 7-day wait. Until now the only way back was to sign in during those days (row 29). The design always promised an email with a restore link too (Andrew, 2026-11-17, row 49; `design/08-security-privacy.md` § Account deletion). Two people need it: someone who deleted the account and can't sign in (a forgotten password gets no reset while the account is being deleted), and someone whose account was deleted by another person holding their password, who today would hear nothing.

Vision (`design/00-vision.md`): it serves the promise that the diary is safe and stays the family's own, and costs nothing in effort: no setting, no extra step when deleting.

## Goals

1. Deleting an account emails one link that undoes it, for as long as it can be undone.
2. Opening the link shows a page with one button; the button restores.
3. The person then signs in as usual.
4. Restoring by signing in works as before.

## Non-goals

- Telling the members of a shared diary by email. It is in the old design and not built; see Differences.
- Restore links for deleted diaries or entries.

## Anti-goals

- A link that restores when a mail scanner opens it, or that signs someone in.
- A diary's name, a person's name or a photo in the email.
- Handing a stranger the power to undo a deletion.
- Saying "we emailed you" when we didn't.

## Constraints

- The email uses the row 127 outbox, templates, tokens and sending rules. No new company and no new kind of data: an address, a subject, a date and a link.
- **Promise to families: touched, lightly.** `/ai` says the email exists. That text is the branch's first commit, on its own, so it can ship first.

## How it works

| | |
|---|---|
| Token | 32 random bytes, only the hash stored, in `email_tokens` (purpose `restore`). Single use |
| Lasts | Exactly until the account's `hard_delete_after`. The account's own state is checked too, so an admin's block or a passed deadline refuses it |
| Voided by | Being used, restoring by signing in, deleting again |
| Page | `/restore/{token}`: no-store, no-referrer, noindex; redacted in Caddy's logs and in telemetry; no Cloudflare Web Analytics |
| API | `POST /v1/auth/account/restore-link`, signed out, rate-limited like sign-in. 204, no tokens, no cookie |
| Old sessions | Access tokens from before the deletion stop working on restore (they could otherwise come back for up to 15 minutes) |
| Hard delete | The token and the email row go with the account (`ON DELETE CASCADE`) |
| Sending | Goes although the account is deleted: only round-ups skip such accounts. Skipped if the account was restored, or its deadline passed, before the mail went |

## Calls

- **An unconfirmed address gets no email.** It may be a stranger's (a typing mistake, or a made-up address), and the link would let them undo the owner's deletion. The sign-in page then says only "Log in before then to restore it."
- **At most 3 of these emails a day per account**, so deleting and restoring in a loop can't use up the day's 100. Past that, signing in still restores.
- **The email gives the deadline as a date and time in the person's zone** ("December 29 at 9:04 AM PST"), found as the round-up finds it. "In 7 days" goes stale in an inbox.
- **It tells someone who didn't delete the account what to do:** restore, then choose a new password.
- **The page doesn't check the link until the button is pressed**, like the password-reset page.

## Approaches

- **A page with a button, no sign-in needed: chosen.** Works for someone who forgot the password, and a scanner's visit does nothing.
- The link goes to the sign-in page. Nothing new to protect, but no use to someone who can't sign in, which is the main reason for the email.
- The link restores and signs in, as a password reset does. One step fewer, but an old email would become a key to the diary for a week.

## Differences from the older design

| `design/08` and `design/dns-and-email.md` said | Now |
|---|---|
| Confirmation email and restore link on day 0 | Built, for confirmed addresses only |
| Day 6 "last chance" | Built as a follow-up (Andrew, 2026-12-23), below |
| Shared-diary members told "export your content now" | Not built as an email; they see a notice in the app (hand-over, 2026-11-22) |

## The last-chance email (follow-up)

Andrew, 2026-12-23: yes, people get a "last chance" email the day before their deleted account is gone for good. It follows every rule of the first: confirmed addresses only, a date and a link, no names, never to an account that is restored, blocked or gone. `/ai` and `/privacy` mention both.

- **When (call):** from 24 hours before the deadline, so at about the time of day the person deleted the account, not in their night. An hourly task at a clock time (`send_last_chances`) queues it. A missed run makes it late, never lost.
- **Once per deletion (call):** the outbox is the record. Any restore email queued in the last two days before the deadline is this one, since the first goes a week before. The check and the queueing hold the account's lock, so two runs at once send one. No new column and no migration. In the admin panel both emails show as `account_restore`.
- **Late but true:** it names the deadline and never says "tomorrow". After the deadline it is skipped.
- **Both links work (call).** The first link can't be repeated, because only its hash is stored, so this email carries a new one. Replacing the first would make the first email untrue ("this link restores your account until then") and tell someone who opens it on the last day that it has expired, when it matters most. Keeping both adds little risk: same address, same deadline, and using either, or signing in, ends both.
- **Known limit:** if Resend refuses it for about two and a half hours, it gives up like any account email and shows on the admin panel. Signing in and the first link still restore.

## A new link from Forgot password (follow-up)

Someone who deleted their account and uses Forgot password used to hear nothing, though the page says a link was sent. Now they get the first email again, with a new link. The page still says the same to everyone.

- **Same limit as a reset (call):** at most 3 emails an hour, password resets and restore emails counted together.
- **Earlier links keep working (call).** Their emails say so, and anyone can type an address: voiding them would let a stranger break the link in someone's inbox.
- **The last-chance email still goes, once (call).** It is told from the others by its subject.
- **Every answer takes 0.3 s (call),** so its time doesn't show whether there is an account.
- **Still nothing** for an unconfirmed address, or an account an administrator deleted (that one has no deadline).

## Verify

- `tests/integration/test_account_last_chance.py`, `test_account_restore_link.py`, `test_forgot_while_deleted.py`, `test_migration_0051.py`; Jest for the page, the headers and the notices; Playwright "a deleted account: the emailed link restores it" in `e2e/email.spec.ts`.
- After deploy: delete a throwaway account with a confirmed address, read the email, open the link (`curl` the page: still deleted), press the button, sign in.
