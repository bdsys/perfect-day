# Notification Design

## The bell (row 122, built 2026-12-18)

The app's in-app notices. Email is § Email below (row 127, built 2026-12-21). The rest of this document is the plan for push and for the other kinds.

- **Who hears what:** a diary's owner, about every reaction and comment on its entries; someone who commented on another person's entry, about later comments there. Nobody about their own.
- **Replies and reactions on comments (row 166, 2026-12-31):** "Joe replied to your comment on 'Zoo'", for the comment's writer; "Joe replied to a comment on 'Zoo'", for the diary's owner; "Joe also replied to a comment on 'Zoo'", for whoever replied under that comment before. Somebody who only wrote another comment isn't told of replies. "Joe and Ana reacted ❤️ to your comment on 'Zoo'", for its writer only, one line per comment. A line about a comment opens the entry at that comment. Settings as for comments and reactions.
- **Nothing is stored.** The list and its number are worked out on each read from `entry_comments`, `entry_reactions`, `comment_reactions`, the reader's current access and `users.bell_seen_at`. A deleted comment, a reaction taken back, an unpublished entry or a removed person drops out by itself, also when the reader's own comment, the reason they were told, is deleted.
- **New drafts (row 128, 2026-12-22):** the diary's owner and its editors, never a viewer, get "3 new drafts to look at in …", one line per diary. "New" is row 100's rule, in one place for the diary page's "Draft (3)" and the bell (`app/services/new_drafts.py`). The line opens the page to review them (Andrew, 2026-12-24). Opening that page or the diary's Draft list removes the line; opening the bell only clears its number. Design: `docs/superpowers/specs/2026-12-22-draft-notices-design.md`.
- **Entries that share themselves (row 169, 2027-01-01):** "'Zoo' will be shared with 2 people tomorrow at 4:10 PM", and afterwards "'Zoo' was shared with 2 people", for the owner and editors, under the same switch as new drafts. Dated when the clock first started: a change moves the time it says, and isn't news again. Gone when it is stopped, unpublished or deleted. Until there is a phone notice for it, a banner at the top of the diary list, the diary and the Feed says the same (`SharingSoon.tsx`). A rule set to "Keep as draft" leaves its drafts out of "new drafts", here and on the diary's page.
- **Friends (row 147, 2026-12-28):** "You and Kate are friends now", to the person whose link was accepted, and "Sam shared Emma's Diary with you", to a friend picked by name. Always on: each is about access that somebody was given. The line goes when the friendship or the access does.
- **Sent by name (row 147 release 2):** "Sam sent you 5 photos", leading to the photo inbox. "Sam sent you a wish list: 'Nora turns 6'" and the same for an invitation, leading to the page: there while they are friends and the page opens (published, link on, within its week), with the link as it is now. "Uma sent Kate 2 photos from 'Beach day'", for the diary's owner when an editor sends them to somebody outside the diary.
- **What a line says:** who, and on which entry. Never what the comment says. Reactions to one entry share a line. The last 30 days, at most 50 lines.
- **Tags (row 148, 2026-12-28):** "Sam tagged you in 'Beach day'", for the tagged friend, from the later of the tag and the publishing; somebody in the diary gets it too. "Uma tagged Kate in 'Beach day'", for the diary's owner when an editor tags somebody from outside the diary: at once, also on a draft, so there is time to take it off before it opens. Somebody tagged who commented hears about later comments, as people in the diary do. Bell only: no email or phone notice.
- **Photos deleted (row 156, Andrew 2026-12-30):** "Uma deleted 3 photos that were on 'Zoo'. Only Uma can restore them, until January 28.", for the diary's owner, when somebody else deletes their own photos that were on its entries: one line per person, diary and day, always on. It goes when the photos are restored. The second sentence only while they can still edit the diary: afterwards, restored photos come back to their library, not to the entry.
- **Clearing:** opening the bell clears its number. Opening one of your own diaries clears the counts on that diary's card. They don't clear each other.
- **When it updates:** with the header's summary (`GET /v1/feed/summary`): on a page change or on coming back to the tab, when the last answer is over 30 seconds old. Not by itself on a page left open.
- **Settings:** Profile → Notices, "Comments and replies", "Reactions" and "Diary notifications" (new drafts), all on by default. Off means no notices and no "new" counts of that kind.
- **Not used:** the `notifications` table below. When push and email are built, they can write to it as a comment is posted.

## Notification events (PoC)

| Kind | Trigger | Channels | Priority |
|---|---|---|---|
| `draft_ready` | Scan generates new draft entry/entries | Push + Email | Normal |
| `draft_failed` | LLM generation failed for an entry | Push + Email | Normal |
| `integration_revoked` | Google scope removed or app revoked | Push + Email | High |
| `entry_published` | Owner publishes a draft (notifies shared users only) | Push + Email | Normal |
| `invite_received` | Diary invite sent to user | Email always + Push if app installed | Normal |
| `tier_limit` | Auto-generation skipped due to tier | Push | Normal |
| `deletion_grace` | Day 6/28 reminder before hard delete | Email only, at 09:00 user-local | High |

High-priority notifications bypass quiet hours. Normal notifications respect them.

## Channels

### Expo Push (primary mobile channel)

- Token registered via `POST /v1/notifications/devices`.
- Stored in `notification_preferences.expo_push_tokens text[]` (multi-device).
- Delivered via Expo Push API (`https://exp.host/--/api/v2/push/send`). Expo handles APNs (iOS) + FCM (Android).
- `DeviceNotRegistered` response → remove that token immediately.
- 5xx → retry with backoff (3 attempts).

### Email (row 127, built 2026-12-21)

Six emails so far, sent through Resend (Andrew, 2026-12-20: "I'm only choosing resend because it's free. We will absolutely move to cloudflare or ses when it matters."). Design: `docs/superpowers/specs/2026-12-20-email-design.md`. Build rulings and the findings left for later: PR #219, then #221. DNS and the provider: [`dns-and-email.md`](dns-and-email.md). Privacy: [`08-security-privacy.md`](08-security-privacy.md) § Email.

| Email | Subject | Sent when |
|---|---|---|
| Confirm your email | "Confirm your email for Perfect Day" | A password sign-up, or "Send again" (at most 1 a minute and 5 a day, the sign-up's included). The link lasts 7 days. |
| Password reset | "Reset your Perfect Day password"; for an account that signs in only with Google, "Signing in to Perfect Day" with a sign-in link | `POST /v1/auth/password/forgot`, at most 3 an hour per account. An account its owner deleted gets the restore email below instead. Nothing for an address with no account; the page looks the same, and takes as long, in every case. The link lasts 1 hour. |
| Restore a deleted account (row 49) | "Your Perfect Day account is set to be deleted" | The account is deleted by its owner and its address is confirmed; at most 3 a day. Again, with another link, when its owner uses Forgot password: at most 3 an hour, password resets included. Every link lasts until the account is deleted for good (7 days). Skipped if the account is restored, or gone, before it is sent. |
| Last chance to restore (row 49) | "Last chance to restore your Perfect Day account" | Once per deletion, the day before the account is gone for good (`send_last_chances`, hourly, from 24 hours before the deadline); confirmed addresses only. A missed run makes it late, not lost. It names the deadline, and is skipped once the account is restored or gone. A link asked for with Forgot password doesn't replace it. Its link and the earlier emails' all work until one is used. |
| Weekly round-up | "This week on Perfect Day" | Saturday 09:00–11:59 in the person's time zone (Sunday until 2026-12-24; Andrew: no email on a Sunday if it can be helped), only when something is new for them. |
| An entry shares itself (row 169) | "An entry is about to be shared", or "3 entries are about to be shared" | 15 minutes after the last change that started an entry's 24 hours, to the diary's owner and editors with a confirmed address: one email for all that started together. A later change moves the time and sends no other. Skipped if, when it is sent, nothing of theirs shares itself any more. |

- **What confirming gates:** accepting a diary invite, nothing else (Andrew, 2026-12-20: "before acceping the invite I agree"). An unconfirmed account signs in and uses its own diaries. Google sign-ins count as confirmed.
- **The outbox.** A request only adds a row to `email_outbox`, inside its own transaction, so a request that rolls back sends nothing. The beat task `dispatch_email` (every 60 s) sends what is due; `send_email.delay` sends sooner. Each send passes the row's id to Resend as its `Idempotency-Key`. Status: `pending`, then `sent`, `failed` or `skipped`. A failure retries after 1, 5, 30 and 120 minutes, then is `failed`; an error the sender didn't expect, or a crash elsewhere in sending, counts as a failure too (`last_error` `error:<type>`), so a mail that keeps failing backs off instead of being tried every minute. A round-up whose four retries are used up on an error that may pass keeps trying every 2 hours until a day after it was queued, so a few hours' outage doesn't cost the week. A 429 doesn't count as a try, and it stops the rest of the batch: Resend's per-second limit (`rate_limit_exceeded`) waits its `retry-after` (1 to 60 s); the daily or monthly quota (`daily_quota_exceeded`, `monthly_quota_exceeded`) holds every waiting email until midnight UTC (<https://resend.com/docs/api-reference/rate-limit.md>). `last_error` holds a code, never body text.
- **Daily cap.** Resend's free plan allows 100 a day (<https://resend.com/pricing.md>). Once `EMAIL_DAILY_CAP` (90) have gone in the UTC day, round-ups wait for the next day. Confirm, reset and restore emails still go. The day's count is kept in `email_daily_sends` (one number per UTC day, no addresses), not worked out from the outbox, whose rows go with the account: mail to an account deleted since still counts, as it does at Resend.
- **What is kept.** A confirm, reset or restore email's body holds a link that acts on an account, so it is cleared as soon as the email is sent or fails. Other bodies are dropped 7 days after sending, and rows after 30 days (`prune_email_outbox`, daily at 05:10 UTC). Rows go with the account.
- **Test addresses are never sent (PR #221).** An address at a domain reserved for testing (RFC 2606 and RFC 6761: names ending `.test`, `.example`, `.invalid` or `.localhost`, and `example.com`, `example.net` and `example.org` with their subdomains) is marked `skipped`, `last_error` `reserved_domain`, and never handed to Resend. The deploy's smoke test signs up at `@example.com`. Only the real sender skips them: dev and the browser tests use the log sender, whose dev mailbox reads links from `@example.com` sign-ups.
- **The round-up.** One email per person, covering every diary they keep or follow. A link and counts only, never a diary's name: a diary is named by its keeper ("From Andrew", "Your diary"), because a diary's name is often the child's. Keepers (owners, and editors while the owner's plan allows them) count drafts made that week and still waiting, and other people's comments. Family (viewers) count published entries they haven't seen and those entries' photos (the Feed's rule, row 121), so someone who keeps up in the app gets none. Time zone: the browser's, saved at sign-in; else the first diary's; else America/Los_Angeles. The window is three hours, not one, so a beat restart on a Sunday morning makes the email late instead of costing the week. Never sent to accounts pending deletion or blocked, or to the admin account.
- **The email before an entry shares itself** says how many entries, with how many people (when it is one entry) and when; no title, diary or id. Its link opens the diary list, where the banner is. Switch: Profile → Notices (`users.notify_self_share`), or one click from the email (`k=share` on the unsubscribe address). The daily cap doesn't hold it back.
- **Turning the round-up off.** Profile → Notices, or one click from the email. The `List-Unsubscribe` and `List-Unsubscribe-Post` headers (RFC 8058) point at `POST /v1/email/unsubscribe`, which needs no sign-in. Opened in a browser (`GET`), the same address changes nothing and redirects to a page with the button, so a link scanner can't turn it off. Confirm and reset emails go only when someone asks for them, and the restore email only when someone deletes their account or then asks with Forgot password, so they have no switch.
- **Admin panel.** The home page's Email card shows sent today (of 100), failures in the last 24 hours and the newest 10 sends (kind, masked address, status, time, and for a failure its reason in plain words with its code and tries; never the body). Each failed try is logged as `email_send_failed` (code, kind, try, gave up; never the address); a failed row's `next_attempt_at` is set to when it gave up. Under Needs attention: failed sends, naming the latest reason and linking to the worker's log at that time, mail due over 10 minutes and still not sent (`email-waiting`: no key, or a stopped worker or beat; mail waiting for a retry, the cap or a Resend limit isn't due, and the Waiting line shows its next try instead), and round-ups held by the cap (`email-cap`).
- **Not built yet:** bounce handling (Resend stops sending to an address that hard-bounced), the "odd sign-in" alert, and every kind in the table at the top. They are planned on the same outbox.

### In-app feed (all users)

- `notifications` table always written, regardless of push/email status.
- `GET /v1/notifications` reads it. Fallback when external channels are off or fail.

## Default preferences (new user)

| Setting | Default | Rationale |
|---|---|---|
| `push_enabled` | `true` | Immediate value delivery. |
| `email_enabled` | `true` | Catches web-only users without mobile app. |
| `quiet_hours_start` | `20:00` (user TZ) | Default night window. |
| `quiet_hours_end` | `07:00` (user TZ) | |
| `timezone` | Inferred from browser/device at signup | |
| `kinds_disabled` | `[]` | All kinds active. |
| `email_digest_only` | `false` | Per-event by default; user can switch to daily 09:00 digest. |

## Per-diary mute

- Owner: `diaries.notifications_muted` — mutes all notifications for that diary.
- Shared user: `diary_permissions.notifications_muted` — mutes that diary's notifications for the shared user only.
- Dispatcher checks the relevant field before sending.

## Notification dispatcher

```
notify(user, kind, payload, priority='normal'):
  prefs = notification_preferences(user.id)

  if kind in prefs.kinds_disabled:
    write_inapp(kind='skipped'); return

  if priority == 'normal' and now_in_quiet_hours(user, prefs):
    eta = next_active_window_start(user, prefs)
    enqueue this task at eta
    return

  # Coalesce: batch same-kind notifications within 5-min window
  # Push AND email both coalesce together (one batch per window, not separate)
  pending = unsent notifications for user, kind, within last 5 min
  if len(pending) > 1:
    payload = batch(payload, pending)  # merge entry_ids etc.

  if prefs.push_enabled and not diary_muted(user, payload):
    send_expo_push(user, kind, payload)

  if prefs.email_enabled and not diary_muted(user, payload):
    if prefs.email_digest_only:
      schedule_for_daily_digest(user, kind, payload)
    else:
      send_email(user, kind, payload)

  write_inapp_notification(user, kind, payload)
```

## Coalescing (critical for backfill UX)

Without coalescing, a 50-entry backfill generates 50 push notifications. Mitigation:
- 5-minute coalescing window per (user, kind).
- Max one push + one email per window. Both channels coalesce together (not independently).
- `email_digest_only=true` batches to a single daily email at 09:00.

**Coalescing is atomic.** The dispatcher acquires a Redis key `coalesce:{user_id}:{kind}` using `SETNX` (set-if-not-exists) with a 5-minute TTL. If `SETNX` returns 0 (key already held), the incoming notification is appended to the pending payload instead of triggering a new send. The first setter is the designated sender for that window — it reads the accumulated payload and dispatches at window close. This replaces the previous read-then-write approach, which had a race condition where two concurrent notifications could both see an empty window and send independently.

## Quiet hours — release storm mitigation

When a batch of notifications are deferred until `quiet_hours_end`, they all become eligible at the same moment. To prevent a burst of simultaneous sends:

- At dispatch time, add a random jitter of 0–15 minutes to the `eta` of each notification in the quiet-hours queue: `eta = quiet_hours_end + random(0, 900 seconds)`.
- At the `eta` fire time, re-check the coalescing key. If another notification in the same `(user, kind)` window already fired, add this notification's payload to the in-flight batch instead.

This spreads the post-quiet-hours send over a 15-minute window and gives coalescing a second bite at batching.

## Notification payload schemas

Each `notifications.payload` jsonb field has a fixed shape per `kind`:

| Kind | Payload fields |
|---|---|
| `draft_ready` | `{diary_id, diary_name, entry_ids: [uuid], entry_dates: [date], count: int}` |
| `draft_failed` | `{diary_id, diary_name, entry_id, entry_date, error_summary: string}` |
| `integration_revoked` | `{provider: "google", diary_ids: [uuid], scope: string}` |
| `entry_published` | `{diary_id, diary_name, entry_id, entry_date, entry_title: string}` |
| `invite_received` | `{diary_id, diary_name, inviter_display_name: string, role: "viewer|editor", invitation_token: string}` |
| `tier_limit` | Planned, not built — nothing sends this notification yet. `{diary_id, limit_type: "diary|ai_draft|photo|diary_read_only", current: int, limit: int, required_tier: string}` (`limit_type` values match the API's `LimitSource`). |
| `deletion_grace` | `{target_type: "account|diary", target_id: uuid, hard_delete_after: datetime, days_remaining: int}` |

Payload is stored in the `notifications` row and also passed to push/email channels. Email and push templates consume the same payload struct.

When owner calls `POST /v1/entries/{id}/publish`:
- Fires `entry_published` to all users with `diary_permissions` rows for that diary (editors + viewers — not the owner).
- Respects each recipient's `diary_permissions.notifications_muted` and their global notification preferences.
- Payload: diary name, entry title, entry date.

## Failure handling

| Failure | Behavior |
|---|---|
| `DeviceNotRegistered` from Expo | Remove token from `expo_push_tokens`. |
| Expo 5xx | Retry backoff (3 attempts). Set `channel_push_status='failed'`. |
| Email hard bounce | Not built. Resend stops sending to an address that hard-bounced. Plan: after 3 hard bounces in 30 days, set `email_enabled=false` and notify via push. |
| User has no push tokens AND email disabled | In-app feed only. |
| All channels fail | Notification still in `notifications` table; visible on next app open. |

## Mobile-specific notes

- iOS and Android (12+) require explicit permission request in the Expo app for push.
- Backend handles "app installed, permission not granted" gracefully — falls through to email or in-app.
- Background refresh on notification arrival is out of PoC scope; app fetches fresh data on open.
