# API Surface

All endpoints prefixed `/v1/`. JSON. Auth via `Authorization: Bearer <jwt>` unless noted. Errors return `{error: {code, message, details?}}`. Pagination via `?cursor=&limit=`.

## Auth

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/auth/register` | Email + password registration. Requires `ai_agreement: true` (row 112; missing or anything else is 422) and records the agreement. Returns access + refresh tokens. |
| POST | `/v1/auth/ai-agreement` | Record the caller's agreement to the terms, the privacy policy and the AI (rows 112 and 133). Body `{version}`: the newest change shown (`agreement_version` in the profile); without one, 1. Accepts nothing newer than that, and changes nothing when it is accepted already. When the AI had to wait for it, queues drafts for the owner's entries skipped meanwhile (draft, events, no text, no draft tried; up to 50, newest first). Also served to an account pending deletion. Returns the profile. |
| POST | `/v1/auth/login` | Email + password login. |
| GET | `/v1/auth/sign-in-notice` | Open. `{"recently_restored": bool}`: true for 14 days after a backup was restored; the sign-in page then points to Forgot password (Andrew, 2026-12-27). |
| POST | `/v1/auth/social/google` | Exchange Google ID token for app JWTs. Auto-creates user on first login. |
| POST | `/v1/auth/social/facebook` | Same, for Facebook. |
| POST | `/v1/auth/social/apple` | Same, for Apple (required for iOS App Store). |
| POST | `/v1/auth/magic-link/request` | Send magic link email. |
| GET | `/v1/auth/magic-link/consume` | Exchanges token, sets refresh-token cookie, then `302`-redirects to a clean URL (token stripped from query string). The redirect target sets `Referrer-Policy: no-referrer`. `consumed_at` protects against retry leaks. |
| POST | `/v1/auth/refresh` | Rotate refresh token; return new access token. Reuse of a just-rotated token within a 30-second grace window is treated as a client retry (returns an access token, sets no cookie), not a theft signal. Outside the window, an old token is exchanged again if the one it was exchanged for was never used (its answer was lost); otherwise it is reuse and revokes the entire token family (`08-security-privacy.md`). Revocation rate is recorded for monitoring. |
| POST | `/v1/auth/logout` | End this sign-in: revokes the refresh token's whole family, also when an old token is presented. |
| POST | `/v1/auth/logout-all` | Revoke all of the user's refresh tokens and raise `users.session_version`, so every access token already issued stops working at once (PR #221). |
| GET | `/v1/auth/me` | Current user profile: `id`, `email`, `display_name`, `subscription_tier`, `is_admin`, `email_verified_at` and `email_verified`, `temperature_unit` (`F`/`C`), `theme` (`system`/`light`/`dark`), `notify_comments` and `notify_reactions` (row 122), `notify_roundup`, `show_gifs` (row 158), `time_zone` (the saved IANA zone or null) `restored_from` (row 67: the night we went back to, for 14 days after a restore, else null) and `confirm_pending` (true while an unused confirm link is out; row 127), `avatar` (`{kind: "photo"}`, `{kind: "icon", name}` or `{kind: "initial"}`) `deletion_scheduled_for` (the deadline while the account is pending deletion, else null) and `ai_agreed_at` (row 112; null until the account agrees). Also served to an account pending deletion. |
| PATCH | `/v1/auth/me` | Save profile choices: `display_name` (1 to 100 characters after trimming, not null; the name a shared wish list shows), `temperature_unit` (`F`/`C`, not null), `theme` (`system`/`light`/`dark`, not null), `notify_comments` and `notify_reactions` (booleans, not null; row 122), `notify_roundup` (boolean, not null; row 127), `show_gifs` (boolean, not null; row 158), `time_zone` (an IANA name; the web app sends the browser's at sign-in, row 127) and `avatar_icon` (a preset name; explicit `null` = use my initial). Choosing either keeps every uploaded picture (row 94). Unknown fields are refused. Returns the profile. |
| PUT | `/v1/auth/me/avatar` | Upload a profile picture, keep it and use it; the body is the raw image bytes (same types and size cap as `POST /v1/photos`). Replaces any icon. 409 `avatar_limit` (`details.limit` 5) once 5 are kept: nothing is stored. 413 over the cap, 415 `unsupported_mime`. Returns the profile. |
| GET | `/v1/auth/me/avatar` | The picture in use as `image/jpeg` (`Cache-Control: private, no-store`); 404 `not_found` without one or when its file is gone (the picture is then hidden, row 94). 503 `storage_unavailable` when storage fails otherwise. |
| DELETE | `/v1/auth/me/avatar` | Use my initial: stop using a picture or icon. Kept pictures stay. Returns the profile. |
| GET | `/v1/auth/me/avatars` | Row 94: the kept pictures, newest first: `[{id, created_at, in_use}]`, no storage keys. Hidden ones (file gone) are left out. 503 `storage_unavailable` when storage can't be reached (nothing changes). |
| GET | `/v1/auth/me/avatars/{id}` | One kept picture as `image/jpeg` (`private, no-store`). Another person's id is 404. |
| PUT | `/v1/auth/me/avatars/{id}/use` | Use a kept picture again (clears any icon). Returns the profile. |
| DELETE | `/v1/auth/me/avatars/{id}` | Delete a kept picture for good: its file first, then the row; the initial if it was in use. 503 `storage_unavailable` keeps both. Returns the profile. |
| POST | `/v1/auth/email/confirm` | Row 127. Confirm the address with the emailed token `{token}`; works signed out. Returns where to go next (an invite, when the sign-up came from one). A used link for an account already confirmed goes on as if it worked. |
| POST | `/v1/auth/email/confirm/send` | Row 127. Send the confirm email again, `{next?}` (an `/invite/<token>` path only). 202; `429 confirm_send_limit` past 1 a minute or 5 a day (the sign-up's email counts). |
| POST | `/v1/auth/password/forgot` | Row 127. `{email}`. Always 202 with the same body: a password account gets a reset link, a Google-only account a sign-in link, an account pending deletion with a confirmed address another restore link (row 49), no account nothing. Always takes about 0.3 s, so the time says nothing either. At most 3 an hour per account. Nothing for an admin account or a blocked one. |
| POST | `/v1/auth/password/reset` | Row 127. `{token, password}`, signed out. Sets the password, ends every other session at once (refresh tokens and session version), voids unused links, confirms the address and signs this browser in (`TokenResponse`). |
| POST | `/v1/email/unsubscribe?u=&t=` | Row 127. Turn the weekly round-up off, no sign-in: the mail app's one-click button (RFC 8058) or the unsubscribe page. `t` is an HMAC of the user id. Same answer whether it was on or already off. |
| GET | `/v1/email/unsubscribe?u=&t=` | Row 127. Changes nothing (a link scanner's visit): `303` to the web page with the button. The access log redacts the query. |
| POST | `/v1/auth/reauth` | Confirm password to elevate session for sensitive admin actions (15-min window). |
| DELETE | `/v1/auth/account` | Mark account for deletion; sets `hard_delete_after = now() + 7 days`, revokes every refresh token and the Google grant. Returns 200 `{deletion_scheduled_for, restore_link_emailed}` (the deadline; whether a restore link was emailed, row 49: not to an unconfirmed address, and at most 3 a day). |
| POST | `/v1/auth/account/restore` | Cancel deletion within grace window (204). Logging in during the window also reaches it: the web app shows one restore screen. Google must be reconnected afterwards. |
| POST | `/v1/auth/account/restore-link` | Row 49. `{token}` from the emailed link, signed out. Cancels the deletion (204), ends old access tokens and signs nobody in. 400 `token_invalid` for a link that is unknown, used or past the deadline, or an account no longer pending deletion. |

### Account linking rules

**Email-as-link-key (Google, Facebook):** when a social login arrives with an email that already exists on a different account, the API returns `409 link_required` instead of auto-linking. The frontend must guide the user through verification (existing-credentials login OR a verification email click-through) before `POST /v1/auth/social/{provider}/link` performs the merge. Auto-linking without verification enables account takeover.

**Exception: an unconfirmed password account (row 127, 2026-12-21).** A Google sign-in whose address belongs to a password account that never confirmed its email takes that account over: Google has proved the address. The password is removed, every session ends at once, unused links are voided, the address is confirmed and the Google identity is linked. The account keeps its diaries and access (Andrew, 2026-12-20). A confirmed account, an admin account or a blocked one still gets `409 link_required`.

**Apple Sign In (relay-aware):** Apple identities are keyed by `sub` (the durable `provider_user_id`), never by email. Apple Private Relay may rotate the relay address, and users can revoke it entirely. The relay address is stored separately in `social_identities.relay_email` for reference only and is never used as a lookup key. Apple users who sign in through multiple paths may end up with separate accounts; the design accepts this outcome rather than risking email-based takeover.

**`POST /v1/auth/social/{provider}/link`** — merges a verified social identity into an existing account. Requires active session of the target account; rejects if the `provider_user_id` is already linked to a different account.

**Deletion note:** Phase 1 ships `DELETE /v1/diaries/{id}` and `DELETE /v1/auth/account`. The `process_hard_deletes` Celery beat task is therefore promoted from Phase 2 to Phase 1 — see [09-poc-scope.md](09-poc-scope.md). Without it, soft-deleted rows accumulate indefinitely.

## OAuth integrations

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/integrations` | List connected providers, scopes granted, status. |
| GET | `/v1/integrations/google/authorize` | Returns OAuth consent URL with requested scopes. |
| GET | `/v1/integrations/google/callback` | OAuth redirect target. Persists tokens + `scopes_granted`. |
| POST | `/v1/integrations/google/refresh-scopes` | Re-request previously denied scopes (partial-grant recovery). |
| DELETE | `/v1/integrations/google` | Revoke. |
| GET/POST/DELETE | `/v1/integrations/spotify*` | Same shape (deferred, stub only). |

## Diaries

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/diaries` | Diaries the user owns or has access to. |
| POST | `/v1/diaries` | Create diary. Tier check (free=1 / plus=2 / family=4). `name_rule_enabled` (default true): false makes the name rule turned off; it does nothing when the name gives no rule. |
| GET | `/v1/diaries/{id}` | Details + permissions + scan config, for the owner. Editors get what viewers get plus `timezone`, `plan` and `guest_photos` (Andrew, 2026-12-27; the allow lists are in `services/viewer_diary.py`). Viewers get a shorter form without any settings (see § Diary sharing). |
| PATCH | `/v1/diaries/{id}` | Owner only. Patchable fields: `name`, `slug`, `subject_name`, `subject_relation`, `birth_date` (also on POST; the child's, or `null`. 422 `birth_date_in_future`, `birth_date_too_old` over 100 years, `birth_date_needs_child` for a diary not about a child; returned to the owner only), `voice_override`, `tone_hint`, `timezone`, `scan_interval_minutes`, `scan_enabled`, `cover_photo_id` (must be a photo owned by the diary owner), `notifications_muted`. |
| DELETE | `/v1/diaries/{id}` | Soft delete + 30-day hard-delete schedule. Owner only. |
| POST | `/v1/diaries/{id}/restore` | Restore within grace window. Makes or updates the name rule (see § Rules, "Name rule"). |

## Diary sharing

Built 2026-11-22 (item 19). People limits count members plus pending, unexpired invites per diary: Free 3, Plus 10, Family unlimited; editors are Family only. Over a limit: 403 `tier_limit` with `source` `people` or `editor`. Errors come in two shapes. Plain-string errors (`already_member`, `already_invited`, `cannot_invite_self`, `forbidden`, `not_found`, `invalid_handover`) come back as `{"error": {"code": "http_error", "message": "<code>"}}`: the code is in `message`. Errors with details (`tier_limit`, `invite_not_found`, `invite_wrong_email`, `invite_expired`) come back as `{"detail": {"code": ..., "details": {...}}}`; `tier_limit` details are `limit`, `current`, `source` and `required_tier`. The `403`/`404`/`409`/`410`/`422` codes below name the code in the matching shape.

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/diaries/{id}/invitations` | Owner only. Body `{email, role}` (`viewer` default, or `editor`). 201 with `{id, invited_email, role, expires_at, status, token}`: `token` is the raw link token, shown here and in new-link only; the page builds `{origin}/invite/{token}`. 422 `cannot_invite_self`, 409 `already_member`, 409 `already_invited`, 403 `tier_limit`, then 409 `display_name_required` while the owner has no display name (row 125). Refused on a read-only diary. |
| GET | `/v1/diaries/{id}/invitations` | Owner only. Unaccepted invites, newest first, `status` `pending` or `expired`, no token. |
| POST | `/v1/diaries/{id}/invitations/{invitationId}/new-link` | Owner only. A new token and 7 more days; the old link stops working. Returns the invitation with the new raw `token`. An expired invite takes a seat again, so the limits are re-checked. 409 `display_name_required` as for a new invite; the old link then keeps working. |
| DELETE | `/v1/diaries/{id}/invitations/{invitationId}` | Owner only. Cancel an unaccepted invite. 204; 404 once accepted. |
| GET | `/v1/diaries/{id}/permissions` | Owner only. Members `{user_id, name, email, role, effective_role, last_looked}`; `last_looked` is `today`, `this_week`, `this_month`, `before_this_month` or `not_yet`, and null when the owner is on Free; `effective_role` is `viewer` for an editor whose owner is not on Family. |
| PATCH | `/v1/diaries/{id}/permissions/{userId}` | Owner only. Body `{role}`. 403 `tier_limit` (`editor`) off Family. |
| DELETE | `/v1/diaries/{id}/permissions/{userId}` | The owner removes anyone; a member removes only themself (leave). 403 `forbidden` for any other member. 204. |
| GET | `/v1/invitations/{token}` | Signed in. Preview `{diary_id, diary_name, owner_name, role, status}`, `status` `pending`, `member` or `owner` (the web page then goes straight to the diary). Errors, checked in this order: 404 `invite_not_found` (unknown token, accepted by someone else, accepted by you and then you left, or diary deleted); 403 `invite_wrong_email` with `details.masked_email` and `details.owner_name`; 410 `invite_expired` with `details.owner_name`. In both errors `owner_name` is null when the owner has no display name. Nothing about the diary is returned before the email check passes. |
| POST | `/v1/invitations/{token}/accept` | Signed in, email must match (case-insensitive). Creates the `diary_permissions` row, marks the invite accepted. 200 `{diary_id}`; the same errors as the preview; repeating it as a member is a no-op. |
| POST | `/v1/diaries/{id}/handover/decline` | The person the owner chose to receive the diary, during the 7-day grace. 204 and the diary will be deleted with the account. 404 unless the caller is the chosen recipient and the owner's deletion is pending. |
| GET | `/v1/auth/account/handover-options` | Owned live diaries with at least one active member: `[{diary_id, diary_name, members: [{user_id, name}]}]`. |
| DELETE | `/v1/auth/account` | Optional body `{handovers: {diaryId: recipientUserId}}`. Default is no hand-over (every diary is deleted). The whole request is validated first and replaces any earlier choice; 422 `invalid_handover` for a diary that is not theirs, a recipient who is not a member or is not active, or themself. The 200 response echoes `handovers` as recorded, so a client can tell when a proxy dropped the body. |

`GET /v1/diaries` and `GET /v1/diaries/{id}` return, to members only, `owner` (`{id, name, avatar}`) and `new_entries` (row 121: published since they last looked; null for the owner), to the owner only `new_comments` and `new_reactions` (row 122: by others since they last opened the diary; 0 for a kind switched off; null for editors), and to everyone `role` (`owner`, `editor`, `viewer`; the caller's effective role), `owner_name`, `people` (`{used, limit}`, owner only, null for editors; `limit` null is unlimited) and `deletion_notice` (`{owner_name, deletes_on, becomes_yours, goes_to_name}`, members only, while the owner's account deletion is pending; `goes_to_name` is who the owner chose to receive the diary, or null). Every name here is a display name, or "Someone"; never an email address (row 125).

A viewer's diary, from both, has just the fields named in `services/viewer_diary.py` (Andrew, 2026-12-24): `id`, `name`, `role`, `owner_name`, `owner`, `new_entries`, `new_photos` and `deletion_notice`. `GET /v1/diaries/{id}/scan` tells a viewer only `{"can_scan": false}`, nothing about the owner's calendar connection. A new field on `DiaryOut` stays hidden from viewers until it is added there; `tests/unit/test_viewer_diary.py` fails until someone decides.

Viewers get published entries only, in a shorter form that has just the fields named in `services/viewer_entry.py` (Andrew, 2026-12-22): no `events`, `rule_matches`, `creation_source`, `created_by`, `body_source`, `flagged_tokens`, `last_generation`, `suggestion`, `ai_status`, `self_share` or `plan`, no coordinates, and of a photo only its `id`: no `taken_at` (Andrew, 2026-12-24), file type, size, source or upload time. The photos are already in the order they were taken. A new field on `EntryOut` stays hidden from viewers until it is added there; `tests/unit/test_viewer_entry.py` fails until someone decides.

## Feed (row 121)

Entries of the diaries other people share with the caller. Own diaries are never in it, and every read goes through the caller's current memberships, so removing someone takes effect on their next load.

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/feed` | Published entries, newest published first. `?cursor=&limit=` (1 to 30, default 10). Returns `{entries, next_cursor, as_of, new_entry_ids, has_shared_diaries}`; `new_entry_ids` comes with the first page only. An entry holds its diary's name, the owner (`{id, name, avatar}`), dates, title, text, photo ids, `reactions` and `comment_count` (row 122): no places, events, AI details or drafts. 400 `invalid_cursor`. |
| POST | `/v1/feed/seen` | Body `{up_to}` (the first page's `as_of`): everything published up to then is seen. 204. |
| POST | `/v1/diaries/{id}/entries/seen` | The caller opened this diary. A member: only its entries are seen. For the owner nothing changes (row 155). 204. |
| GET | `/v1/feed/summary` | `{new_entries, new_notices, home, own_diaries}`: the header's counter, the number on the bell (row 122), where signing in lands (`/feed` for someone who owns no diary and has one shared with them, else `/diaries`) and the diaries they own. |
| GET | `/v1/people/{id}/avatar` | Someone's profile picture as `image/jpeg` (`private, no-store`). See [08-security-privacy.md](08-security-privacy.md) § Diary sharing for who can load whose; anyone else gets a 404. |

## Reactions, comments and the bell (row 122)

For everyone who can read a published entry, its owner included. A draft, an entry in the trash, or a diary the caller is not in is a 404.

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/entries/{id}/talk` | `{diary_name, reactions: [{kind, name, mine}], comments: [{id, author: {id, name, avatar}, body, created_at, can_delete}], has_earlier, as_of}`. The latest 50 comments, oldest first; `?before=` (the oldest comment shown) for earlier ones. 400 `invalid_cursor`. |
| POST | `/v1/entries/{id}/talk/seen` | Body `{up_to}` (the talk's `as_of`: the time of the newest thing it shows, only for the diary's owner): what was said on this entry up to then is seen (row 155). Anyone else: nothing is stored. 204. |
| GET | `/v1/diaries/{id}/talk/new` | `{as_of, entries: [{entry_id, diary_id, title, entry_date, entry_end_date, comments, reactions}]}`: the entries with something the owner hasn't seen, the newest thing said first. Empty for anyone else in the diary. |
| POST | `/v1/diaries/{id}/talk/seen` | Body `{up_to}` (the list's `as_of`): "Mark all as seen". 204. |
| PUT | `/v1/entries/{id}/reaction` | Body `{kind}`: `like`, `love`, `laugh`, `cry` or `yay`. One per person; another kind replaces it. Returns the reactions. 409 `display_name_required`. |
| DELETE | `/v1/entries/{id}/reaction` | Take the caller's reaction back. Returns the reactions. |
| POST | `/v1/entries/{id}/comments` | Body `{body}`, 1 to 2,000 characters of plain text. 201 with the comment. 409 `display_name_required`; 429 over 10 a minute, across entries. |
| DELETE | `/v1/entries/{id}/comments/{commentId}` | The writer or the diary's owner; 403 for another member. 204. |
| GET | `/v1/bell` | `{notices: [{kind, entry_id, entry_title, diary_id, diary_name, drafts, names, reactions, at, is_new}], as_of}`, newest first, the last 30 days, at most 50. `kind` is `comment` (on your own diary), `also_commented` (after your comment on someone else's) `reactions` (one line per entry) or `drafts` (row 128: one line per diary the caller may edit, with `drafts` new to them; no `entry_id`). `photos_deleted` (row 156): somebody else deleted `photos` of their own that were on `entries` of your diary, one line per person, diary and day, with `entry_id` when it was one entry; it goes when they are restored. Never what a comment or a draft says. |
| POST | `/v1/bell/seen` | Body `{up_to}` (the list's `as_of`): everything up to then is seen. 204. |

Names are display names, or "Someone"; never an email address. In a diary's entry list, a published entry carries `talk: {reactions, comments}` (counts).

## Entries

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/diaries/{id}/entries` | Timeline. `?status=&from=&to=&cursor=&limit=`. Visibility filtered by role. |
| POST | `/v1/diaries/{id}/entries` | Manual entry. Tier check. |
| GET | `/v1/entries/{id}` | Full entry incl. events, photos, enrichments. `child_age` is text ("3 years, 2 months") or null; it is on every entry answer and on the Feed's entries. |
| PATCH | `/v1/entries/{id}` | Edit title/body/dates, `location` (`{name, lat, lon}`, or `null` = automatic) and `tz_override` (IANA name or `null`). Editor or owner. A place, date or time zone change queues `refresh_entry_location` so weather follows. |
| POST | `/v1/entries/{id}/publish` | Draft → published. |
| POST | `/v1/entries/{id}/unpublish` | Back to draft. One a rule made never shares itself after this. |
| POST | `/v1/entries/{id}/self-share/stop` | "Keep as draft" (row 169): it never shares itself. Owner and editors. Returns `self_share`. 409 `already_shared` when it went out a moment before. |
| GET | `/v1/self-shares` | Every draft about to share itself in the diaries the caller may edit, soonest first: `{entries: [{entry_id, title, diary_id, diary_name, shares_at, people}]}`. `shares_at` is null for the first minutes. Empty for a viewer. |
| DELETE | `/v1/entries/{id}` | Soft delete; erased for good 30 days later. |
| POST | `/v1/entries/{id}/restore` | Undo soft delete; 404 once erased. `GET /v1/diaries/{id}/entries/trash` gives each entry's `erases_at`. |
| POST | `/v1/entries/{id}/regenerate` | Re-run LLM with current events. New `llm_generations` row. 409 `ai_agreement_required` (`details.yours`) until the diary's owner agrees to the AI (row 112). 60 an hour per account. |
| POST | `/v1/entries/{id}/merge` | Reserved/optional for PoC. |
| POST | `/v1/entries/{id}/photos` | Attach photos. |
| DELETE | `/v1/entries/{id}/photos/{photoId}` | Detach. |
| POST | `/v1/developer-messages` | Row 111: a message to the developers, `{body, callback_email}` → 201 `{id, created_at}`. Signed-in users; body 1–5,000 characters after trimming (422), a valid email (422); at most 3 per account in any 24 hours, then 429 `{"detail": {"code": "too_many_messages"}}`. Saves the request's IP, country (`CF-IPCountry`) and `User-Agent` with the message (row 123). Read in the admin Mailbox only. |
| POST | `/v1/geocode` | City search for the place boxes: `{q}` (2–100 chars), up to 5 results. A POST so that what is typed stays out of the access logs, which record addresses. Proxies Open-Meteo; 503 `geocoding_unavailable` when it is down. Signed-in users. |

`EntryOut` carries `location` (`{name, lat, lon, source, far}`; `lat`/`lon` are null unless the caller owns the diary; a `photo` place's `name` is its nearest town from the offline list, null until the list loads, and `far` is true when that town is more than 25 km away, row 89), `tz_override` and `can_edit`. Each of its `events` has empty `location` and `attendees` unless the caller owns the diary (S-13). `PATCH /v1/diaries/{id}` accepts `location_name` with `lat`/`lon` (both or neither) for the home place.

## Photos

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/photos` | Upload one photo. The body is the raw image bytes (not multipart); `Content-Type` is the image type or `application/octet-stream`. Returns the photo (201). `?entry_id=` names the entry it is for: it then needs room in the diary owner's photo storage, not the uploader's (404 unless the caller may edit the entry). 403 `tier_limit` (`storage`) without room. The same file the caller uploaded before is not stored again and needs no room: the answer is the photo they have, with `already_in_library: true`. 413 `size_exceeds_limit` over 50 MiB, 415 `unsupported_mime`. 1,000 per 10 minutes per account, then 429 with `Retry-After`. |
| GET | `/v1/entries/{id}/photo-storage` | Owner and editors: `{near_full, full}`, whether the diary owner's plan has room for more photos. Never how much they use. |
| GET | `/v1/plans` | Public. Each plan's `{tier, plan_name, storage_bytes}`, for the plans page. |
| GET | `/v1/photos` | The caller's own photo library, newest first. `?near=YYYY-MM-DD` sorts by closeness of the photo's date, in the person's saved time zone, to that day (photos with no date last). Each has `entries`, on how many entries the caller can open it is, and `just_us`, whether one of those is "Just for us" (row 156). `loose`: on no live entry at all, also none that the caller can't open. So `loose: false` with `entries: 0` can give away that there is one; accepted (Andrew, 2026-12-30), because otherwise tidying up would take the photo out of somebody else's diary. No page says it in words. `date_changed`: by the caller; then `own_taken_at` is what the photo itself says (null: nothing). |
| GET | `/v1/photos/{id}?kind=full\|thumb\|screen\|original` | Decrypt-and-stream the image. `full` is the default. Sent `private, no-store`: access is checked at every view, and no browser or proxy keeps a copy. |
| GET | `/v1/photos/{id}/metadata` | Photo metadata. |
| GET | `/v1/photos/{id}/copy` | The file behind the Save button: full size, for anyone who may see the photo. Without location, camera or time for everyone, the uploader too; HEIC becomes JPEG. 409 `unreadable_photo` when it can't be made. 300 per 10 minutes per account, over all photos, then 429 with `Retry-After`. |
| DELETE | `/v1/photos/{id}` | Soft delete (uploader only); can be restored until it is erased for good 30 days later. |
| POST | `/v1/photos/delete` | Row 156. `{photo_ids}`, 1 to 200 of the caller's own library: all of them (204) or 404 `not_found` and none. One deleted already keeps its day. |
| POST | `/v1/photos/date` | Row 156, step two. `{photo_ids, day, time?, time_zone?}`, 1 to 200 of the caller's own library: all of them (204) or 404 `not_found` and none. Without `time`, each keeps its time of day, and one without any gets noon. `time_zone` is the browser's; without a known one the saved zone, else UTC. 422 `bad_day` before 1826 or after tomorrow. Moves the photo among those of its entries, never an entry. |
| POST | `/v1/photos/own-date` | `{photo_ids}`, 1 to 200: back to what the photos themselves say (204); 404 as above. |
| POST | `/v1/photos/download` | Row 156, step two. `{photo_ids, time_zone?}`, 1 to 200 of the caller's own library, else 404 `not_found`: `{ticket}` for one zip file. Works once, for 5 minutes. 409 `download_running` while another of theirs is being sent. 20 per 10 minutes. |
| POST | `/v1/photos/download/file` | No sign-in: a form with `ticket`, which the browser sends itself. The ticket is in the body because addresses are logged. The answer is the zip file: the originals as uploaded, with date and place, not compressed, named by date and time in the person's zone, oldest first. One photo at a time in memory, nothing on disk, no database connection held. Photos deleted meanwhile are not in it; one that can't be read is named in `Photos left out.txt`; a store that doesn't answer breaks the download off. 410 `download_expired` for a ticket that is used, too old, or from before signing out everywhere; 409 `download_running`. The page asks from a hidden frame. |
| GET | `/v1/export?drafts=` | "Download my data" (row 159): each own diary and the other photos, divided over files of up to about 500 MB; `deletes_on` while the account is being closed, when these three still work. |
| POST | `/v1/export/sign-in-again` | `{password}` or, without a password, `{id_token}` from Google → `{proof}`, good for 15 minutes. 403 `wrong_password`, `google_failed`, `other_google_account`; ten tries in ten minutes. |
| POST | `/v1/export/ticket` | `{part, choices, proof}` → `{ticket}` for one file. 403 `sign_in_again`, 409 `download_running`, 409 `exports_busy` (two at once for everybody), 404. |
| POST | `/v1/export/file` | Form `ticket` → the zip. No sign-in; the ticket works once. 410 `download_expired`. |
| GET | `/v1/photos/{id}/entries` | The entries that one of the caller's own photos is on and that they can open, newest first: `{id, title, entry_date, entry_end_date, diary_name}`. `diary_name` is null for somebody who is only tagged. Says nothing of an entry they can't open. |
| GET | `/v1/photos/deleted` | The caller's deleted photos, newest deleted first, each with `erases_at`. `/v1/photos/deleted/{id}/thumb` is the small picture, for them only. |
| POST | `/v1/photos/restore` | `{photo_ids}`, 1 to 200. Back into the library, and onto each entry the caller can still edit that has room. `{restored, already_there, gone, left_off}`; an entry they may not know about is never counted. 403 `tier_limit` (`storage`) and none restored without room; 409 `try_again`. |
| POST | `/v1/photos/send` | `{photo_ids, friend_id}`, 1 to 20 of the caller's own: into the friend's photo inbox at once, as their own copies. `{sent, already}`. Errors as for `photo-shares` with a `friend_id`; 404 `not_found` for a photo that isn't in the library. |
| POST | `/v1/photo-entries` | `{near, words}`: up to 20 entries that take photos from the caller (diaries they own or edit, not read-only), nearest to that day first, each with `room` (null: no limit), and `diaries` for a new entry. The words go in the body: addresses are logged. |
| POST | `/v1/entries/{id}/photos` | Attach photos to an entry. `already_on_entry` says that the photo was there before. |
| DELETE | `/v1/entries/{id}/photos/{photoId}` | Detach. |

**A guest's photo** is sent to `POST /v1/public/{token}/photos` with `X-Photo-Secret`, the raw image bytes as its body, and answers 201 `{id, status}`. The guest's page also sends `X-Upload-Id`, a random UUID for each picked photo that it repeats when it sends the photo again (row 163). An id this sender has used before answers 201 with the first photo, and nothing is stored again, also when the sender, the link or the diary is full. With an empty body the id asks whether the photo arrived: that photo, or the 415 `unsupported_mime` of any empty body. 422 for an id that is not a UUID.

The old `upload-url` and `finalize` endpoints and the browser-to-MinIO upload are gone (S-7). The API reads the body itself: auth runs first, a `Content-Length` over 50 MiB is refused up front, and the cap is also enforced while the body streams in. The image is held in memory only, never written to disk, and is encrypted (per-photo key) before it reaches MinIO. Object keys are non-guessable: `{user_id}/{uuid}.enc`. **Downloads always proxied through the API** — no MinIO signed URLs for reads.

`kind`:
- `full` — the display image. For HEIC/HEIF photos this is an encrypted JPEG copy made at upload (`photos.display_s3_key`), so browsers can show it. A beat sweep makes the copy for any HEIC photo that lacks one. Never with a location or camera, for the uploader too (Andrew, 2026-12-24): pressing and holding the picture saves what is on the page.
- `thumb` — the thumbnail, falling back to the full image when there is none.
- `screen` — a smaller JPEG made for the request, for the Feed (row 121). 409 `unreadable_photo` when the stored file can't be opened as an image.
- `original` — the stored file as uploaded.

Anyone other than the uploader gets the full-size bytes with the location (GPS) removed (S-12). The uploader gets the file as stored.

### Google Photos picker (photo imports)

The parent picks photos in Google's own picker; the worker copies them into the entry. Needs the Google Photos grant (see [`05-google-oauth-integrations.md`](05-google-oauth-integrations.md)). Editors and the owner only.

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/entries/{id}/photo-imports` | Start a picker session at Google. Returns `{id, picker_uri, status}` (201). 409 `photos_not_connected`, 503 `google_unavailable` or `queue_unavailable`, 502 `google_error`. Up to 50 items per pick. One person has at most 5 picks waiting, entries and library together: a sixth ends the oldest (`expired`). |
| GET | `/v1/entries/{id}/photo-imports` | The caller's own imports into the entry that they have not dismissed, newest first. |
| POST | `/v1/photo-imports` | Row 110: start a pick into the caller's library, onto no entry (the Photos page). Same reply and errors as an entry's; up to 50 photos; 403 `tier_limit` (`storage`) when the caller's photo storage is full. |
| GET | `/v1/photo-imports` | The caller's own library imports (no entry) that they have not dismissed, newest first. |
| GET | `/v1/photo-imports/{id}` | One import: `{id, entry_id, status, added_count, already_there, skipped_videos, failed_names, over_limit, over_storage}`; `entry_id` is null for a library import; `already_there` counts picks that were already on the entry (row 113); `over_limit` counts picks the plan's photo limit left out (row 116); `over_storage` counts picks left out because the photo storage is full. |
| POST | `/v1/photo-imports/{id}/cancel` | Stop waiting for, or copying, a pick. Photos already added stay. A finished import is unchanged. |
| POST | `/v1/photo-imports/{id}/dismiss` | Hide the import's outcome from the entry or the Photos page (204). |

`status` is one of `waiting`, `copying`, `done`, `failed`, `cancelled`, `expired`, `needs_reconnect`. The Celery task `process_photo_import` polls Google, copies the picked photos in (videos are skipped and counted), attaches them to the entry and deletes the Google session.

Orphan sweeper runs every 6h via Celery beat. It deletes `photos` rows where `finalized_at IS NULL AND created_at < now() - interval '24 hours'`, any stray `tmp/` objects older than 24 hours (left from the old upload flow), and then makes missing HEIC display copies.

### Photo authorization

A caller may read photo P (any `kind`) iff one of the following is true. Built and tested (C-22, `test_shared_photos.py`).

- **(a) Uploader:** `photo.user_id = caller.id`
- **(b) Owner or editor of a diary the photo is on:** the photo is attached via `entry_photos` to an entry E where `E.deleted_at IS NULL`, the diary is not soft-deleted, and the caller owns the diary or has the `editor` role. Draft and published entries both count.
- **(c) Viewer:** same as (b), but only when `E.status = 'published'`.

Everyone but the uploader gets the location stripped. The bytes are decrypted with the uploader's key. Anyone else gets 404.

A photo stays readable by its uploader after the diary or entry it was attached to is deleted, because photos belong to the uploader's library (rule (a) does not look at diaries or entries). Everyone else loses access through that diary or entry, since rules (b) and (c) require a live entry in a live diary. A photo can be attached to entries in more than one diary, so someone may still reach it through another live diary. When a deleted diary is hard-deleted (`process_hard_deletes`, `workers/hard_delete.py`), photos linked to no other diary are deleted too, both the `photos` row and the MinIO objects (original, thumbnail and display copy).

## Rules

Every rule endpoint is owner-only (403 for anyone else, `design/code-review-2026-11.md` decision 5) and everything except the two reads is refused on a read-only diary.

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/diaries/{id}/rules` | The diary's rules, oldest first. |
| POST | `/v1/diaries/{id}/rules` | Create a rule. `{name, condition, options, enabled, source}`. `source` is `user` (the default) or `ai` (a suggestion the owner added); anything else is 422. Adding an `ai` rule with the same condition as one that is on (or off, if `enabled` is false) returns that rule. |
| GET | `/v1/diaries/{id}/rules/suggestions` | `{ready}`: whether the diary has 3 published entries made from calendar events. Sends nothing to the AI. |
| POST | `/v1/diaries/{id}/rules/suggestions` | Ask the AI for rules: `{suggestions: [{name, condition, matched_count, examples}]}`, at most 5, none saved. Can take 60 seconds. 409 `not_enough_entries`, 409 `ai_agreement_required` (the owner has not agreed to the AI, row 112; nothing loaded or sent, no try used), 429 `suggestion_limit` (5 tries per owner per UTC day), 502 `suggestions_failed`. See [04-llm-integration.md](04-llm-integration.md) § Rule suggestions. |
| GET | `/v1/rules/{id}` | One rule. |
| PATCH | `/v1/rules/{id}` | Change `name`, `condition`, `options`, `enabled` or `sharing`. |
| DELETE | `/v1/rules/{id}` | Delete the rule. |
| POST | `/v1/diaries/{id}/rules/preview` | Count the events of the last 90 days a condition would match. |
| POST | `/v1/rules/{id}/apply` | Queue "apply to past N days" (`{days}`, 1 to 365; the plan sets how far back). |
| GET | `/v1/entries/{id}/always-rule` | After a manual pick: `{title}` to ask "Always add ...?" about, or null when there is nothing to ask. |
| POST | `/v1/entries/{id}/always-rule` | Yes to that question. `{title}` is the title the owner was shown. |

**"Always add ...?"** (`services/always_rule.py`) is asked only when the entry was made by a manual pick (`creation_source = 'calendar_pick'`), has exactly one event, the event has a title, no rule that is on matches it, no rule that is off is the very rule a Yes would make (title equals that title, ignoring capitals, spacing and a one-condition group: `same_as`), and the diary is not read-only. Any other rule that is off, such as a name rule switched off, does not stop the question (Andrew, 2026-12-03, row 80). Yes makes an enabled rule: title equals that title, named "Events called <title>", `source` `auto_learned`, `per_instance` and `per_day`. It works from now on. A repeated Yes returns the same rule while it is on. If the title is not the one that would be asked about now (renamed, or covered by a rule), the answer is 409 `not_offered`. "No" sends nothing.

A rule carries three more fields:
- `sharing`: `draft`, `ask` (the default) or `auto` (row 169, [06-scan-worker.md](06-scan-worker.md) § Entries that share themselves). Set with POST and PATCH; never shown inside `options`.
- `source`: `user`, `auto_name`, `auto_learned` or `ai`. The rules page labels `auto_name` and `auto_learned` "Auto-created" and `ai` "AI-suggested". The label stays after an edit.
- `conditions_edited`: true once the owner has saved a changed condition. The settings page shows what the name rule looks for only while the diary has an enabled `auto_name` rule with this false.

A leaf's `op` is `contains`, `contains_word`, `equals` or `not_contains`. `contains_word` matches the value as whole words, so "Ann" matches "Ann's" and not "Planning". Capitals never matter, and `case_sensitive` is dropped when a rule is saved.

**Tidying.** A saved condition has each leaf value trimmed, runs of whitespace made one space, and Unicode normalised (NFC). The same tidying is applied to the event's text when matching. A leaf whose value is empty after tidying is refused with 422 (`leaf value must not be empty`).

**PATCH and `conditions_edited`.** The edit page sends `condition` every time, so the server compares it, after tidying, with the stored one. Only a different condition sets `conditions_edited`. Saving a new name, options or `enabled` alone does not.

**Event picker list.** `GET /v1/diaries/{id}/calendar-events` takes `limit` 1 to 1000 (default 50). The picker page asks for 1000, so a busy month shows all its events. `private` is true when the event is marked private in Google, in any of the diary's calendars; one without a title is left out.

**Name rule.** Creating a diary, a PATCH that sends its `subject_name` or `subject_relation` (changed or not), and restoring it make or update the diary's name rule (`services/name_rule.py`). When all is well they change nothing. See [06-scan-worker.md](06-scan-worker.md) § The name rule.

## Scan worker

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/diaries/{id}/scan` | Scan config + last status. |
| GET | `/v1/diaries/{id}/calendars` | The owner's Google calendars and which the diary reads: `{calendar, max, calendars: [{id, name, main, shared, selected, problem}]}`. Owner only. Asks Google; 503 `google_unavailable`. |
| PUT | `/v1/diaries/{id}/calendars` | `{calendar_ids}` (1 to 10): read exactly these. Owner only. 422 `calendar_unknown` for an id the owner's account doesn't have, 409 `calendar_not_connected`. Turning one on starts a scan. |
| POST | `/v1/diaries/{id}/scan/run` | On-demand scan now. Owner only: scans read the owner's Google Calendar (decision 2026-11-12, `design/code-review-2026-11.md`). |
| GET | `/v1/diaries/{id}/scan/runs` | Scan history. Owner and editors; 403 for viewers (it counts calendar events and drafts). Each run has `triggered_by` (`manual` when started from the API, `beat` when scheduled) and `entries_created`. |
| POST | `/v1/diaries/{id}/scan/backfill` | Queue backfill. `{from_date, to_date, sources}`. Owner only. `entries_created` counts only entries created during the run. If another scan holds the diary's lock, the backfill waits and retries (60 s, 5 times), then fails with "Another scan was still running. Try the backfill again in a few minutes." An event that cannot be saved, or an event in the dates that the rules cannot be run on, is skipped, and the run's note says how many ("N events couldn't be saved or checked. Run the backfill again to retry them."). |
| GET | `/v1/diaries/{id}/scan/backfill/{runId}` | Backfill job status. Owner and editors; 403 for viewers. |
| DELETE | `/v1/diaries/{id}/scan/backfill/{runId}` | Cancel backfill. |

## Notifications

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/notifications/preferences` | Current preferences. |
| PATCH | `/v1/notifications/preferences` | Update push/email toggles, quiet hours. |
| POST | `/v1/notifications/devices` | Register Expo push token. |
| DELETE | `/v1/notifications/devices/{token}` | Unregister. |
| GET | `/v1/notifications` | In-app feed. |
| POST | `/v1/notifications/{id}/read` | Mark read. |

## Admin

Gated by `users.is_admin = true`. Destructive actions require recent re-auth (must have called `POST /v1/auth/reauth` within 15 minutes). All admin actions write to `audit_log`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/admin/users` | List with tier, last-login, deletion-pending. |
| GET | `/v1/admin/users/{id}` | Full user detail. |
| PATCH | `/v1/admin/users/{id}` | Override tier, mark email verified, force logout. |
| POST | `/v1/admin/users/{id}/impersonate` | Short-lived 1-hour token to view as user. Re-auth required. Writes audit_log. Sends in-app + email notification to the impersonated user: "An admin viewed your account on [timestamp] — contact support if unexpected." |
| DELETE | `/v1/admin/users/{id}` | Force account deletion (skips grace). Re-auth required. |
| GET | `/v1/admin/diaries` | All diaries across users. |
| GET | `/v1/admin/diaries/{id}` | Diary detail incl. owner + members. |
| DELETE | `/v1/admin/diaries/{id}` | Force delete. Re-auth required. |
| GET | `/v1/admin/audit-log` | Search audit log. |
| GET | `/v1/admin/scan-jobs` | All scan jobs with status. |
| POST | `/v1/admin/scan-jobs/{diaryId}/run` | Force scan, ignore backoff. |
| GET | `/v1/admin/llm-usage` | Token usage and cost by user/day. |
| GET | `/v1/admin/system/stats` | DB sizes, photo store (Garage) usage, queue depth. |

## Breadcrumb routes (deferred — add as commented router stubs)

```python
# v1/exports — see 09-poc-scope.md
# v1/exports — see 09-poc-scope.md
# POST   /v1/diaries/{id}/export
# GET    /v1/exports/{jobId}

# v1/share — public OG-rendered shared entries
# GET    /v1/share/entry/{shareToken}    # public, SSR, noindex by default
# POST   /v1/entries/{id}/share          # mint or rotate token; revocable instantly
# DELETE /v1/entries/{id}/share

# v1/search — full-text over entries (pg_trgm or pgvector)
# GET    /v1/diaries/{id}/search?q=

```

## System / health

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | Liveness. |
| GET | `/readyz` | Readiness — Postgres, Redis, photo storage (`storage`) checks. |
| GET | `/metrics` | Prometheus exposition format. Bound to localhost or requires admin token. |
| GET | `/v1/admin/system/celery` | Admin-gated. Queue depth, worker count, oldest pending task. Re-auth not required. |

## Auth middleware checks

Every authenticated request runs middleware that:

1. Verifies the JWT signature and expiry. Returns `401 unauthorized` on failure.
2. Loads the `users` row. Returns `401 unauthorized` when the token's `sv` (0 when missing) is not the row's `session_version`: a reset, a takeover or logout-all has ended that session (PR #221). A valid access token issued before account deletion must not grant further access:
   - **Blocked** (deleted by the admin CLI, or past the 7-day deadline): `401 account_unavailable` everywhere.
   - **Pending deletion** (inside the 7-day grace): `403 account_pending_deletion` on every authenticated endpoint except `GET /v1/auth/me` and `POST /v1/auth/account/restore`. Login, `POST /v1/auth/refresh` and `POST /v1/auth/logout` do not use this check, so a pending account can log in, refresh and log out. It is 403, not 401, so the web app does not mistake it for an expired session.
3. For diary-scoped endpoints: returns `404` if `diaries.deleted_at IS NOT NULL`. Callers without any role on the diary also get `404` (existence leak prevention — both cases look the same to the caller).

## Cross-cutting concerns

- **Tier enforcement:** limits are the diary owner's plan (Free / Plus / Family, item 18). On block: HTTP 403 with `{"detail": {"code": "tier_limit", "details": {limit, current, source, required_tier, resets_on?}}}` (`source` is `diary`, `ai_draft`, `photo`, `storage` (`limit` and `current` in bytes) or `diary_read_only`; `resets_on` is on AI-draft errors). Frontend disambiguates auth-failure / role-failure / tier-failure by `code`. Where each limit is checked, and how check-then-act races are closed:
  - **Diaries** — diary create and diary restore take `pg_advisory_xact_lock(hashtext(user_id))` within the transaction, count the owner's diaries and fail at the limit.
  - **Entries** — manual entry create has no limit and no entitlement check on any plan.
  - **AI drafts** — reserved in the drafting worker (`reserve_ai_draft`), under a per-owner advisory lock, before any provider call; the reservation is released when no AI text is saved. `POST /entries/{id}/regenerate` refuses up front when none are left.
  - **Photos per entry** — photo attach locks the entry row (`SELECT … FOR UPDATE`) before counting its photos; the Google Photos import endpoint checks for room without the lock, and the import worker re-checks under the same row lock before attaching each photo.
  - **Photo storage** — the sum of the originals a person's plan carries, made each time (`app/services/storage.py`; who carries which photo: `docs/superpowers/specs/2026-12-24-photo-storage-limits-design.md`). The check that decides holds the account's row (`FOR NO KEY UPDATE`) until the photo is committed; an entry's lock comes first, never after. Guest pages answer 409 `diary_full` instead, which says nothing about the plan.
  - **Read-only diaries** — writes to a diary over the owner's diary limit return `source: diary_read_only`.
- **Scan lock vs `/scan/run`:** `POST /v1/diaries/{id}/scan/run` returns `409 scan_in_progress` with a `Retry-After` header if the `scan_lock:{diary_id}` Redis lock is already held. Never silently skips — the caller always gets a clear signal.
- **Visibility/role enforcement:** owner / editor / viewer enforced on every diary-scoped endpoint. Viewers cannot see drafts. Editors cannot delete diary or manage permissions.
- **Idempotency:** manual entry creation and on-demand scan triggers accept `Idempotency-Key` header. Implementation: Redis 24h TTL keyed on `{idempotency_key}:{sha256(request_body)}`. On match: return the original response. On key match + body-hash mismatch: return `409 idempotency_conflict`.
- **API rate limiting:** per-user budget at FastAPI layer (100 req/min), independent of Google API quota handling in worker. Auth endpoints: 10 req/min per IP on login/register/magic-link.
- **Soft delete:** `DELETE` sets `deleted_at`. Hard-delete background jobs per security doc. `restore` endpoints work within grace.
- **Webhooks:** explicitly out of scope for PoC.
- **XSS on `body_markdown`:** server-side rendered via `unified` + `remark-parse` + `remark-rehype` + `rehype-sanitize` (GitHub schema). The frontend never uses `dangerouslySetInnerHTML` with raw HTML — only with the sanitized string produced by this pipeline. `body_markdown` is stored raw; sanitization happens at render time. This preserves the source-of-truth markdown as re-renderable while ensuring no script injection reaches the browser.
- **`email_verified_at` set when:** email/password = on confirmation link click (`POST /v1/auth/email/confirm`) or a password reset; required only to accept a diary invite (row 127); magic link = on first successful `GET /v1/auth/magic-link/consume`; Google = if provider's ID token contains `email_verified: true`; Facebook = if `email_verified` field is true in the Graph API response (treat as unverified if absent — Facebook does not guarantee this field); Apple = treat as verified per Apple TOS (Apple only grants access to the email when the account is verified).
- **Email change flow:** a user changing their email via `PATCH /v1/auth/me` must complete re-auth first. Both the old and new addresses receive confirmation emails: old address gets a "your email was changed — click to revert within 24h" email; new address gets a confirmation link. New email is not active until the new-address confirmation is clicked. `email_verified_at` is set to null until the new address is confirmed.
