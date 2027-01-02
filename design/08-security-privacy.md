# Security & Privacy Design

## Our promise to families (Andrew, 2026-12-15)

**Telling people first is paused until the public launch (Andrew, 2026-12-24):** "Remove that told them rule. We're in active development I can't hold to that rule. Maybe we can try again later when we've launched." No change waits for an announcement, and nobody is asked to tell families first. Still in force: designs say whether they change how families' data is handled, `/ai` and `/privacy` are corrected in the same release as the change, a new third party receiving families' data ships with a way to turn it off, and the sign-up agreement. Google's rules for data from Google are separate and still apply (`deploy/google-production-project.md`: tell people and ask again before using it in a new way). **What the pages say (Andrew, 2026-12-27):** "just say to go look at PRs on github. One day we'll do a public release page but for now it's just gh." So `/ai`, `/privacy` and `/terms` promise nothing about telling people first; they point to the pull requests on GitHub. Asking people to agree again when a change matters (row 133) stays. Weigh telling people first again before the public launch. The rest of this section is the rule as it was agreed on 2026-12-15.

**We tell you first.** Changes to how families' data is handled, new partners and new features are announced before they take effect, on the public "What we do with AI" page (tracker row 95), which lists our AI partners, links to the project's public code and pull requests, and shows the date it last changed. Where something new needs a family's data sent to a third party, the app gives them a choice: a control to turn it off.

The AI that writes drafts and suggests rules is the product. Families agree to it once, with a required checkbox at sign-up that names what is sent and links to the page (tracker row 112).

**Live since rows 95 and 112:** the page is `/ai`, rendered from `apps/web/src/lib/aiPage.ts`, which also holds the agreement text. Its "Last changed" date is `AI_TERMS_VERSION`, kept equal in `apps/api/app/core/ai_agreement.py` by a test. Accounts agree once (`users.ai_agreed_at`); Google sign-ups and accounts from before see a one-time screen. The server makes no AI call for a diary whose owner has not agreed: drafts, rule suggestions and the admin compare tool.

**From PR #266 (Andrew, 2026-12-23)** the same box also covers the terms of service (`/terms`, `apps/web/src/lib/termsPage.ts`) and the privacy policy (`/privacy`, `apps/web/src/lib/privacyPage.ts`). An account whose `users.ai_agreement_version` is 2026-12-23 or later accepted all three; an older one accepted only the AI part.

**Asking again (row 133; Andrew's two decisions, 2026-12-24).** Only a change that matters to families asks everyone again, for example a new company receiving their data or new rules. It is marked by hand in the release: one line in `CHANGES` in `apps/api/app/core/agreement.py`, with the next number, one plain sentence, and whether it is about what the AI is sent. A typo, or a page's date moving, asks nobody.

- *Who is asked.* Whoever hasn't accepted the newest line, on every device, at their next request. They see every sentence they missed on one screen and agree once. The first line (the terms and the privacy policy) asks everyone who joined before 2026-12-23, once.
- *The server refuses too.* Every route is refused with 403 `agreement_required` unless it is on the open list: `get_current_user` checks, `get_current_user_before_agreeing` doesn't. `apps/api/tests/unit/test_agreement_routes.py` lists every route and fails when a new one is on neither list. Open: agreeing, the public pages, guest links, signing in and out, email confirmation and password reset, deleting and restoring the account, the Profile page (disconnecting Google, but not connecting it), the plan and Contact.
- *Meanwhile.* The account's diaries carry on, for the others in them too: scans and drafts go on under the terms accepted before. When the change is about what the AI is sent, nothing of a diary goes to the AI until its **owner** has accepted, whoever else is in it; what was skipped is drafted when they do.
- *What is kept.* `users.agreed_change`, and each acceptance with its time in `agreement_acceptances`, deleted with the account.
- *Failing safe.* The check reads only the account's own row. A version that can't be read counts as not accepted, and agreeing always ends the question.
- *In the same release as a new line:* run the real-visitor seed again (`deploy/nuc-ops.md` § Real-visitor check), or that check stops at the agreement.

Andrew, 2026-12-15, replacing an earlier "we ask first, for anything new" the same day: "So we can't get user's permission on every singel change or we'll never progress. I want to change the policy to us telling users first. Then we'll be sure to add in UI elements to give users a choice on whether or not their data is sent to third parties when it's needed." And on the sign-up checkbox: "make it a required agreement, AI is the product." The promise is the guiding light for every change ("so we are true to our users").

How to apply it:

- Every design says whether it touches the promise, and, if it does, what the page will say and when.
- The page is changed in the same release as the change it describes, and its date moves (before 2026-12-24: announced on the page before it ships).
- A new third party receiving families' data (a new AI company, a print partner, any outside service), or a new kind of data sent to an existing one (photos to the AI, for example), ships with a way for families to turn it off, unless it is part of what they agreed to at sign-up. The sign-up agreement covers sending to our AI partners, as listed on the page, what drafts and rule suggestions need.
- Making something more private needs no choice; it is still announced.
- **One exception so far (Andrew, 2026-12-19, row 123):** the IP, country and browser kept with a message to the developers are told on the contact form, where it happens, and not on `/ai`. That page promises families to announce changes to what the AI is sent and to who receives it, and this is neither.
- A lawyer reads the page and the sign-up agreement before the public launch: children's data has its own rules (US COPPA among them), which can require a parent's consent rather than a notice.

## Photo encryption at rest

Two-layer key hierarchy, app-level. All downloads proxied through the API (no signed URLs).

```
master_secret   = loaded at process start from a secret store (see below)
KEK for user U  = HKDF-SHA256(master_secret, salt=user_id, info="photo-kek")
DEK for photo P = random 32 bytes generated at upload time

On ingest:
  # Photos are encrypted in 1 MiB chunks; each chunk has its own AES-256-GCM tag.
  # Nonce for chunk i = HKDF-SHA256(DEK, info="chunk-nonce", salt=i.to_bytes(8, 'big'))
  for i, chunk in enumerate(photo_bytes, chunk_size=1_048_576):
    ciphertext_chunk = AES-256-GCM(key=DEK, nonce=chunk_nonce(i), plaintext=chunk)
  full_ciphertext = [chunk_count(4 bytes) || chunk_size(4 bytes) || ciphertext_chunks...]
  wrapped_DEK = AES-256-GCM(KEK, DEK)  [nonce prepended]
  Object store (Garage): store full_ciphertext at {user_id}/{photo_uuid}.enc
  Postgres: photos.dek_ciphertext = [key_version_byte || nonce || wrapped_DEK]

On download:
  GET /v1/photos/{id}
  → backend retrieves full_ciphertext from the object store
  → unwraps DEK with KEK
  → for each chunk: verify GCM tag, then stream verified plaintext to client
  (memory use is bounded to one chunk at a time regardless of photo size)
```

**Why chunked encryption:** whole-blob AES-256-GCM cannot be safely streamed — the auth tag covers the entire ciphertext and must be verified before any plaintext is emitted. On a memory-constrained host, loading the entire plaintext before sending would OOM under concurrent loads. Chunked encryption verifies and emits one chunk at a time.

**`master_secret` loading:** `master_secret` is loaded at process start from a secret store, not a plain environment variable on the same host as the data. Two supported backends:
- **Single-host (home-lab):** `sops`-encrypted secrets file unlocked by a YubiKey at boot. The decrypted value is passed to the process as an environment variable and never written to disk at runtime. This is a documented compromise — see `deploy/nuc.md`.
- **Cloud:** managed secret manager (AWS Secrets Manager, GCP Secret Manager, 1Password Connect). Production-tier deployments must use a KMS-backed KEK.

The runtime never persists the unwrapped secret to disk.

- No signed URLs: uploads and downloads both go through the API (row 43 removed the unused public endpoint).
- Thumbnails encrypted with the same DEK; served via `/v1/photos/{id}/thumbnail` with same decrypt-and-stream path.
- **A fingerprint of each uploaded photo (2026-12-27)**, so that a photo the person already has is skipped: `HMAC-SHA256(key, what_makes_a_photo(file))` (the picture, which way up, when and where; not the rest of the file, which an iPhone changes at each pick), with `key = HKDF-SHA256(master_secret, salt=user_id, info="photo-fingerprint/v1")`. A copy of the database alone doesn't show who has a given picture, and two accounts' fingerprints can't be compared. Only for files a person uploads themself: Google, guest and sent photos have none. It is in no API answer, log, telemetry or admin page; photos are inserted with `ON CONFLICT DO NOTHING`, because PostgreSQL logs the values of a refused duplicate. It goes with the photo's row, and is dropped when a photo changes owner. Said on `/privacy`. Design: `docs/superpowers/specs/2026-12-27-skip-photos-you-have-design.md`.
- Key version prefix in `dek_ciphertext` supports future master_secret rotation (re-wrap DEKs in Postgres; ciphertext in the object store unchanged).
- OAuth tokens use a **separate** `master_secret` (different secret store entry) and the same AES-256-GCM pattern.

## Hybrid deployment: secret and DEK boundaries

In hybrid mode (NUC + CX21), the key hierarchy boundaries change. This section documents what is and is not present on the CX21 cloud edge.

**Default mode (NUC reachable):**
- `master_secret` lives exclusively on the NUC (sops+YubiKey). The CX21 never holds it.
- The CX21 cannot decrypt photos on its own. For each photo download, the CX21 calls the NUC's internal DEK-unwrap RPC (`POST https://10.42.0.1:8443/internal/unwrap-dek`) over a WireGuard tunnel with mutual TLS.
- The NUC derives the per-user KEK from `master_secret`, decrypts the wrapped DEK, and returns only the raw DEK.
- The CX21 caches the DEK in process memory with a 15-minute TTL. On user logout, cached DEKs for that user are invalidated. The DEK is never written to disk on the CX21.
- OAuth token decryption still runs on the NUC (Celery worker) — no change from the NUC-only deployment.

**Escalation (operator promotes CX21 to primary):**
- The operator pastes `master_secret` into the CX21 process environment from a sops-encrypted backup stored in 1Password.
- This is a documented, accepted privacy degradation: `master_secret` is now present on a cloud VPS, not just the home-lab host.
- Recovery requires `master_secret` rotation (generate new 32-byte secret, re-wrap all `dek_ciphertext` rows) and removal of `master_secret` from the CX21 environment.
- The promotion event and recovery are both recorded in the audit log.
- See `deploy/hybrid.md` § Escalation runbook and `design/secrets.md` § Hybrid escalation for the full procedure.

**What the CX21 holds at all times (even in default mode):**
- Postgres replica password
- Cloudflare R2 access key + secret key
- WireGuard private key
- JWT verification key (public or symmetric for HMAC — used to verify tokens, not to sign them)
- mTLS client certificate (for DEK-unwrap RPC)

**What the CX21 never holds in default mode:**
- `master_secret`
- `oauth_token_secret`
- JWT signing key (CX21 verifies tokens only; the NUC FastAPI signs them)



| Token | TTL | Storage |
|---|---|---|
| Access token | 15 minutes | Memory only (browser); `expo-secure-store` (Expo) |
| Refresh token | 30 days rolling | `HttpOnly SameSite=Strict` cookie (web); `expo-secure-store` (Expo) |

Refresh token rotation: every `POST /v1/auth/refresh` issues a new token, invalidates the old one. Conflict detection: if a revoked token from a family is reused, the entire family is revoked and that sign-in ends (a family is one sign-in on one device; other devices stay signed in). Within 30 seconds of the rotation it is taken for a second request made at the same moment and gets an access token, no new cookie. Stored in `refresh_tokens` table (token_hash only, never plaintext).

**A lost answer is not reuse (2026-12-24).** A phone that loses its connection during a refresh keeps the old, now revoked token. It may exchange that token again, however much later (until the token's own 30 days are over), as long as nobody has used the one it was exchanged for. That unused token is taken back in the same step, so a family never has two live tokens.

- **How it is told apart, without a column of its own:** the taken-back token and the old token presented in its place get the same `revoked_at`. The family's last used token is the one with the newest `revoked_at`, the oldest on a tie. Only that token may be exchanged again.
- **Still theft, and still ends the family:** an old token whose successor has been used, and a taken-back token that turns up after all. So if a thief presents an old token while its owner holds the unused successor, the thief is in only until the owner's next refresh, which ends the family for both. That is the detection RFC 9700 (section 4.14.2) asks of rotation: when both use the tokens, one of them presents an invalidated one.
- **What it costs:** before this, a thief presenting such an old token (after the 30 seconds) got nothing and ended the family at once. Now they are in until the owner comes back, as with any stolen token that is still good.
- **Signing out** ends the whole family, also when the browser presents an old token.

**Signing out everywhere takes effect at once (PR #221, 2026-12-21).** Each access token carries the account's `users.session_version` as `sv`, and every request checks it against the user row it already loads. A password reset, a Google sign-in that takes over an unconfirmed account, and `POST /v1/auth/logout-all` raise the version, so every access token issued before stops working at once instead of living out its 15 minutes. The device that made the change gets new tokens and stays signed in. A token with no `sv` counts as 0, so the release signed nobody out.

Admin re-auth: `POST /v1/auth/reauth` verifies password, stores `reauth:{user_id}:{session_id}` in Redis with 15-min TTL. Destructive admin endpoints check for valid reauth key.

## Data deletion flow

### Single entries and photos (30 days, Andrew 2026-12-22)

```
Day 0:   deleted_at set. An entry goes to the trash and can be restored; its photos stay
         in the library. A photo leaves the library and every entry at once. Until day 30
         its owner, and nobody else, sees it under Recently deleted and can restore it
         (row 156): also onto its entries, where they can still edit and there is room.
Day 30:  Celery erase_deleted() (nightly, 08:20 UTC, before the backup):
           an entry with its events, comments, reactions, weather and AI records;
           a photo's files (all sizes), then its row.
```

- `deleted_at` is the only date that counts. Nothing is erased in the first 30 days after the release that brought this in (`admin_status` key `trash_erasing_since`), so older trash got its 30 days too.
- Each item is locked and looked at again just before; a restore that lands first wins. A photo's files go before its row, so a run that stops half-way is finished by the next one.
- Never erased: a photo in someone's "Photos sent to you" box or still being copied for them, a live diary's cover, and the entries of a deleted diary, which go or come back with it.
- An erased entry's calendar events leave a keyed one-way fingerprint (`erased_happenings`: no text, no date), so no scan or backfill writes the entry again. It goes with the diary.
- Backups still hold what was erased until they expire, within about 4 months (see Backup, below).
- Logs have counts only. Design: `docs/superpowers/specs/2026-12-22-erase-after-30-days-design.md`.

### Diary deletion (30-day grace)

```
Day 0:   deleted_at set, hard_delete_after = now() + 30d, scan disabled,
         confirmation email sent, shared-member notification fired.
Day 0–29: restorable via POST /v1/diaries/{id}/restore.
Day 28:  deletion_grace notification.
Day 30:  Celery process_hard_deletes():
           delete entry_photos, enrichments, events, llm_generations,
           entries, entry_edit_diffs, scan_runs, backfill_runs,
           diary_permissions, invitations, diary_calendar_filters,
           wish lists, their items, claims, invitations (parties), their
           RSVPs and public links.
           Photos deleted from the object store + photos table only if no other diary
           links them (cross-diary check: an entry_photos row on an
           entry in another diary keeps the photo).
           Hard delete diaries row. Write audit_log.
```

### Account deletion (7-day grace)

```
Day 0:   deleted_at set, hard_delete_after = now() + 7d.
         Immediately: revoke all refresh_tokens. Revoke the Google token at
         Google and delete the oauth_tokens rows, so restoring within the
         7 days needs a Google reconnect.
         Disable all scans. Email with a restore link sent, if the address is
         confirmed (row 49; § Email).
         Shared-diary members notified: "export your content now." (Not built;
         they see a notice in the app.)
Day 6:   "Last chance" email with a restore link, if the address is confirmed
         (row 49; § Email).
Day 7:   Celery process_hard_deletes():
           Hard delete all owned diaries (cascade per diary flow above).
           Delete the account's signed-in wish-list claims on other people's
           diaries (guest claims carry no account and stay with the list).
           Delete the account's signed-in RSVPs on other people's invitations
           (user_id ON DELETE CASCADE; guest RSVPs carry no account and stay
           with the invitation).
           Delete notifications, notification_preferences, social_identities,
           oauth_tokens, magic_link_tokens, refresh_tokens, email_tokens,
           email_outbox (the last two by cascade).
           Scrub the object store: delete everything under {user_id}/* prefix.
           Anonymize audit_log rows (null user_id, preserve action/timestamp).
           Hard delete users row.

Deleted in the admin panel (row 142): the same 7 days and the same erasing, but the person
can't undo it (`users.deleted_by_admin`) and gets no email. Diaries and entries are hidden at
once. Panel deletions from before 2026-12-28 have no date and stay until someone acts.
```

### Account deletion with hand-over (built 2026-11-22)

Deletion cascades (above); a hand-over is the only exception, and only by the owner's explicit choice. The default for every diary is Delete.

- **The choice.** When the owner deletes their account, `GET /v1/auth/account/handover-options` lists each owned diary that has an active member. For each one the owner picks a recipient or leaves it as Delete. `DELETE /v1/auth/account` takes `{handovers: {diary_id: user_id}}`, validates every pair before writing anything, and records the choice in `diaries.handover_to_user_id`.
- **The grace week.** The recipient sees "[Owner] is deleting their account. [Diary] becomes yours on [date]." and can **Decline** (`POST /v1/diaries/{id}/handover/decline`); the diary is then deleted with the account. Removing the recipient from the diary also clears the choice.
- **Restore.** Restoring the account clears every hand-over choice: nothing changes hands.
- **Day 7.** The hourly hard delete first moves the chosen diaries (`workers/handover.py`): the recipient becomes owner, `owned_since` is set, their membership row goes, the old owner's calendar filters, unattached events, scan cursors, pending backfills and unaccepted invites are removed, scanning is turned off (the new owner connects their own Google account), and an `audit_log` row `diary.handover` is written. If the recipient is gone, no longer a member or themself being deleted, the choice is cleared and the diary is deleted as without one.
- **Photos.** Photos stay with the diary they are in. Each photo of the departing user attached to an entry in someone else's diary moves to that diary's owner (earliest attachment wins): the DEK is re-wrapped for the new owner and the objects are copied server-side first, so a row only ever points at objects that exist. The old copies go with the `{user_id}/*` prefix scrub at the end. A Google Photos duplicate the new owner already has is merged into their copy. A photo whose original is missing from the store is not moved.
- **Retry-safe, not one transaction.** Each diary and each photo is its own step that re-checks state, so any step may fail and the next hourly run finishes the job.
- **Single-flight.** The hourly hard-delete pass holds a Postgres advisory lock for the whole pass (`hard_delete_lock`); a second pass skips. The admin CLI's hard delete waits for it. Without it, one deletion could move a photo to an account the other deletion is erasing.
- **Restore at the deadline.** Restore and the hard delete lock the same row (the diary's, or the account's) and check the deadline again under it, before the first photo leaves storage. A restore lands first and the delete stops, or it waits and is refused.
- **Sessions.** Everything that hands out or ends sessions locks the account's `users` row first, then its token rows (`lock_user`, `apps/api/app/core/auth.py`), so a sign-in or refresh can't slip past a password reset, a Google takeover or "Sign out of all devices".
- **GPS after a move.** The new owner sees the photo's GPS: the original with its EXIF, plus latitude and longitude in their photo library and `/metadata`. This follows "coordinates to the owner only": the owner of the photo changed.
- **Wrong-email refusal.** `invite_wrong_email` and `invite_expired` name the owner by display name; without one, `owner_name` is null and the page says "the person who sent it" (row 125). The owner's address is never sent, masked or not.
- A restore from backup rolls hand-overs back with everything else; the list of deletions makes them again (see Backup, below).

Cross-diary photo check: the `photos` row and its stored objects are deleted only when no entry in another diary still links the photo through `entry_photos` (`apps/api/app/workers/hard_delete.py`). The `diary_photos` table is not consulted.

## Diary sharing (built 2026-11-22)

- **Invite tokens.** Only the SHA-256 hash is stored (`invitations.token`). The raw token appears in exactly two responses: creating an invite and making a new link. It lives in the page's memory only, never in storage. A new link replaces the old token, so the old link stops working. An invite works once, for 7 days.
- **Email binding.** An invite works only for a signed-in account whose email matches `invited_email`, case-insensitive. A wrong or signed-out visitor learns nothing about the diary: not its name, not its owner. The wrong-email page shows a masked address (`m•••@example.com`).
- **Closed: unverified email (row 127, 2026-12-21).** Accepting an invite now needs a confirmed address, so someone who registers the invited address first can't accept the invite without reading that mailbox. Before, registration never checked the address (Andrew, 2026-11-20: "the risk seems low"). Signing in still works unconfirmed (Andrew, 2026-12-20).
- **Link in the URL (decided: logged).** Invite links carry the raw token in the URL path (`/invite/{token}`), so it can appear in logs. Three places record it: the proxy's access log, uvicorn's own access log (`apps/api/Dockerfile` line 18 and `docker-compose.yml` line 94 run it with access logging on), and the API's error handler (`apps/api/app/core/errors.py`, which logs `request.url.path`). It is single-use, valid 7 days and bound to the invited email. It stays in these logs unredacted (Andrew, 2026-11-23: "it's OK to log").
- **What people see.** Viewers see published entries and their photos only, with no AI badge. The API never sends them the calendar events behind an entry: titles, times, descriptions, attendees or places (Andrew, 2026-12-22). Nor does it send them the diary's settings (who it is about, writing style, home place, time zone, scanning), the state of the owner's calendar connection, or the time a photo was taken (Andrew, 2026-12-24), nor its file type, size, source or upload time: two allow lists, `services/viewer_entry.py` and `services/viewer_diary.py`, name what a viewer gets, and a unit test fails until each new field is decided. Coordinates go to the owner only. Removing a person, or a person leaving, ends access at once. While the owner's deletion is pending, other members see the chosen recipient's name (their email when the recipient has no display name) in the deletion notice.
- **Profile pictures (row 121, 2026-12-18).** People you share a diary with see your picture next to it, loaded through the API with the viewer's own sign-in, never by a public address. Announced on the `/ai` page before it shipped. Previews and screen-size copies made since then also drop a caption written inside the photo file; previews stored earlier keep theirs.
- **The owner's name, never their email (row 125, 2026-12-18).** Members and invited people see the owner's display name, or "Someone" (`member_name`): on the Diaries page, the diary, the Feed, an invite and the account-deletion notice. Sharing waits for a name: making an invite or a new link is refused (409 `display_name_required`) until the owner gives one, which the Sharing page asks for. Only the owner sees an email address in place of a missing name (`person_name`), for people they invited themself: their members, the hand-over list, and who claimed a gift or answered an invitation. Editors see "Someone" there.
- **Reactions and comments (row 122, 2026-12-18).** Everyone in a diary sees who reacted and commented, by display name; a comment also shows the writer's picture. No member is ever sent another member's email address this way: someone without a name is asked for one first, and a missing name shows as "Someone". Access is checked on each read, with the same rules as opening the diary. Comment text is stored like entry text, without encryption by the app; it never reaches an AI prompt, a log line or a third party. They are deleted with their entry, their diary and their writer's account; they stay when someone leaves, until the owner deletes them; a hand-over keeps them. Announced on the `/ai` page before it shipped (PR #210, deployed before #211).
- **What the owner has seen (row 155, 2026-12-29).** `entry_talk_views` keeps when a diary's owner last opened each entry, to mark the ones with new comments or reactions. Nobody else in the diary can see it, nothing is kept about anyone else, and it is deleted with the entry or the account. `/privacy` names it.
- **Limits and downgrade.** Enforced in the API, per diary, members plus pending invites: Free 3, Plus 10, Family unlimited; editors Family only. On a downgrade nobody loses access; an editor whose owner is not on Family acts as a viewer.

## Friends (row 147, built 2026-12-28)

Two people who agreed to pick each other by name. Design: `docs/superpowers/specs/2026-12-28-friends-design.md`; the one place that reads and writes them is `apps/api/app/services/friends.py`.

- **What it opens:** the other's name and profile picture. Never a diary, an entry or a photo: `services/entry_access.py` doesn't know about friends, and a test asks for a friend's diary and entries and gets 404.
- **How it starts:** a link that one person accepts, or accepting a diary invite (with the diary's owner, not its other members), or a diary that changes hands (its new owner and its people). There is no search for people. An unknown, used, expired or turned-off link gives one same 404, and the page says whose link it is only to somebody signed in.
- **The link** is `/s/friend-{token}`: 7 days, one person, hash for lookup and ciphertext to copy it again. It starts with `/s/` so that every rule below for sent photos (logs, `Referer`, search engines, Cloudflare's beacon) covers it. The API takes the token in a request body, never in a path.
- **Email addresses:** the Sharing page shows the owner the address of somebody they invited by email themself. For a friend picked by name, and for somebody a diary's owner before them invited, the API sends `null`.
  - **Known, not changed by row 147:** after a diary changes hands, somebody without a name whom the old owner invited still shows as their email address to the new owner in three places: the Delete account page's list of people, wish list claims and answers to an invitation (`person_name`). A friend picked by name can't show there: picking needs a name, and a name can't be emptied.
  - **Accepted limit:** an owner who guesses a friend's address right and sends it an invite is told that person already has access.
- **Picking needs a name.** Somebody who became a friend by a diary invite may not have filled one in. Two of them would both read "Someone", so they can't be picked until they have (409 `friend_has_no_name`).
- **Removing:** either side, at any time, and the other isn't told. A diary that changes hands doesn't add a removed friend again; only a new link or diary invite does. **Whoever removes ends the other's access to the diaries they keep** (Andrew, 2026-12-28), those in the trash and unanswered email invites too; a box on the question lets them keep it. What the other shared the other way stays, until that is left. Copies stay: saved photos, and sent photos already opened. Pages open to anyone with the link (wish lists, invitations) aren't tied to a person, so they stay open; the question before removing somebody names those sent to them by name and offers new links, unticked, because everybody else with the old link needs the new one (Andrew, 2026-12-28). A restored backup doesn't bring a removed friend or an ended link back (`services/taken_back.py`). A removed pair is known by a hash of its two ids, because a backup from before migration 0077 gets the same pair in another row.
- **Sending by name (release 2):** an entry's photos, a wish list or an invitation. Each send checks that they are friends now and holds that row, so removing the friend at the same moment ends it. Photos are copied into the friend's photo inbox at once and can't be taken back; the owner hears when an editor sends them to somebody outside the diary, also when the entry or the editor is gone by then. The entry is held while they are sent, so one made "Just for us" at that moment isn't. What is in the friend's box already isn't copied twice. Being told about a page (`friend_sends`) gives no access: the bell looks up the page's link each time, only while the sender may still edit the diary, and opens it as a full page load, so the token stays out of browser telemetry. A friend without room is only "no room" to the sender, not why.
- **Kept out of** AI prompts, telemetry, email and the admin panel. Who is a friend of whom is never in a request's address, so it isn't in the logs; a person's id is, as before, when their picture is loaded.
- **Promise to families:** touched only in that a friend sees your name and picture, by your own choice. `/privacy` § Friends says it.

## Tagged friends (row 148, built 2026-12-28)

A tag opens one entry to somebody who isn't in its diary. Design: `docs/superpowers/specs/2026-12-28-tagging-design.md`. Every write of `entry_tags` is in `services/tags.py`; who may read by one is `entry_access.tagged_in`.

- **What it opens:** the entry, its photos and saved copies, its reactions and comments, and the pictures of the people named there. Only while the entry is `published` and nothing around it is in the trash.
- **What it doesn't:** everything else answers as to a stranger. `tests/integration/test_tag_opens_one_entry.py` asks every address of the API before and after a tag; one that starts to answer fails the test until it is listed.
- **What they are sent** is an allow list, `services/tagged_entry.py`: no diary name or id, child's age, events, exact places or AI details.
- **Who tags:** the owner and editors, each from their own friends, at most 10 an entry. The owner hears in the bell when an editor tags somebody from outside.
- **What ends one:** the owner, an editor or the tagged person takes it off; whoever keeps the diary or made the tag removes the friend (unless they let them keep what was shared); being removed from the diary, or leaving it. A restored backup doesn't bring it back (`taken_back.py`, kind `entry_tag`).
- **Copies stay:** photos they saved.
- **Kept out of** AI prompts, telemetry, email, the admin panel and request addresses. A friend's name in the text is part of the text, which is sent when somebody asks the AI for a new version of it.

## Tokens in logs (built 2026-11-24)

Two kinds of token ride in a URL path. They get opposite rulings because they differ in how long and how widely they work.

| | Diary invite (`/invite/{token}`, `/v1/invitations/{token}`) | Link-only page (`/p/{token}`, `/v1/public/{token}/...`) |
|---|---|---|
| Lifetime | One use, 7 days | Months |
| Who can use it | One invited email | Anyone who has the link |
| In logs | Logged unredacted (Andrew, 2026-11-23) | Redacted |

A link-only token left in a log would be a working key for months, so none of the five places that record paths keeps it:

- Caddy's access log rewrites `/p/{token}`, `/s/{token}` (a link that sends photos, row 72, or adds a friend, row 147) and `/v1/public/{token}` to `.../[redacted]` (query string included), and the token in the `/s/` page's sign-in links (`/login?next=%2Fs%2F{token}`, `/register?…`) to `next=%2Fs%2F[redacted]`, and drops the `Referer`, `X-Rsvp-Secret`, `X-Claim-Secret` and `X-Photo-Secret` headers (Caddy's access log would otherwise record request headers). The first is in case a browser ignores `no-referrer`; the other three carry a guest's secret. Both of Caddy's loggers, the access log and its own error logger, use this filter. (`/s/` and `next=` were added on 2026-12-05, after a review of row 74 found the sent-photos link logged in full; before that date the live logs hold those tokens, each good until its photos are opened or for 7 days.) Cookies and `Authorization` are left out by Caddy itself (`log_credentials` is off by default).
  - **Closed 2026-12-28:** the `Next-Url` header, which Next.js adds to requests made from a page, held the same tokens unmasked. Both Caddy logs now leave it out. The stored logs began on 2026-12-17 and held 6 different links this way: 2 `/s/`, 2 `/invite/`, 1 `/confirm/`, 1 `/reset/`.
- uvicorn's access log goes through `PublicTokenAccessFilter` (`apps/api/app/core/redact.py`).
- `RequestIDMiddleware` binds the redacted path into every structlog line.
- The unhandled-exception handler logs the redacted path.
- slowapi's "ratelimit ... exceeded at endpoint" warning: the public limiter counts per route (`key_style="endpoint"`), so it names the view function, not the URL; the app-wide limiter still counts per URL, and `PublicTokenArgsFilter` on the `slowapi` logger redacts its path.

**What people type never goes in an address either.** Caddy's and uvicorn's access logs record the query string, so a search sends its words in the body of a POST: entry search (`POST /v1/diaries/{id}/entries/search`) and the town typed in a place box (`POST /v1/geocode`, 2026-12-24; before that it was in the address, and in these logs, for as long as they are kept).

A guest's RSVP secret is kept out of all of them by design. It is in the URL fragment (`/p/{token}#rsvp=<secret>`), which a browser never sends to a server. It travels in the `X-Rsvp-Secret` header on `/v1/public/{token}/rsvp`, which Caddy deletes from both of its logs and which nothing in the API logs. A wish-list claim's `X-Claim-Secret` header and a photo sender's `X-Photo-Secret` header (fragment `#photos=<secret>`) are treated the same way. None is in a path or a query string. Each is stored only as a SHA-256 hash.

`scripts/nuc/tests/edge-client-ip.test.sh`, `apps/api/tests/unit/test_redact.py` and `apps/api/tests/integration/test_public_rate_limit.py` check each place.

## Kept container logs (tracker row 74, built 2026-12-05)

A deploy or rollback replaces the app containers, and their Docker logs went with them. `scripts/nuc/lib/keep-logs.sh` now copies the logs of `api`, `web`, `worker`, `beat`, `edge` (Caddy) and `admin` to `/var/log/perfect-day/containers/<UTC time>-<deploy|rollback>/<service>.log.gz` first.

- **What they hold.** The same lines as the live logs: request lines with visitors' IP addresses (Caddy's access log), ids in the API's structured logs, and the admin panel's requests. Link tokens (`/p/`, `/s/`, `/v1/public/`, and `?next=` sign-in links to them), the `X-*-Secret` headers and `Referer` are redacted before they reach the logs (§ Tokens in logs), and Caddy leaves out cookies and `Authorization` by default; a diary invite token can appear, and it works for 7 days at most, less than a copy is kept.
- **Who can read them.** Root on the NUC only: the folder is `0700`, each file `0600`.
- **How long.** 14 days, and at most 1 GB in all (oldest deleted first; the newest copy is always kept). Each deploy or rollback prunes; nothing else does, so with no deploy for weeks the last copies stay until the next one.
- **Not in the backups.** The nightly backup takes the database, the photos and `/etc/perfect-day/`, not `/var/log/perfect-day/`.
- **Not covered.** A container replaced another way (a hand-run `docker compose up`) loses its log as before; a reboot keeps them. Postgres, Redis and Garage are not replaced by a deploy unless their settings change, and are not copied.

## Collected logs (tracker row 115, built 2026-12-17)

The admin panel's Logs page and its Needs attention box read a logs database on the NUC. Design: `docs/superpowers/specs/2026-12-16-admin-logs-design.md`.

- **What is collected.** Every line our containers print (api, worker, beat, web, admin, edge, postgres, redis, garage, cloudflare-ddns), sent by Docker's `fluentd` log driver to Fluent Bit (`logs` service, `deploy/fluent-bit/`), and the NUC's own lines that are ours: the kernel, Perfect Day's systemd units, and Docker's and containerd's warnings and worse. Everything else on the shared NUC is dropped by the filter (`perfect-day.lua`) before it is stored. The lines are the ones described in § Kept container logs: request lines with visitors' IP addresses, ids in the API's structured logs; tokens are redacted before they reach any log (§ Tokens in logs).
- **Where.** The `perfectday_logs` database on the NUC's PostgreSQL, apart from the app's database. Nothing leaves the NUC: Fluent Bit is the only writer and the admin panel the only reader. It does not touch the promise to families: no family data goes to anyone new.
- **Who can read them.** Three database accounts, one job each: `pd_log_writer` inserts (Fluent Bit), `pd_log_reader` selects (the admin panel, home network only, admins only), `pd_log_pruner` selects and deletes (the worker's nightly prune). Their passwords are in `app.env`; the `logs` container gets only the writer's. The app's own database account is the server's superuser (as before), so it could read them too.
- **How long.** `LOG_RETENTION_DAYS` in `app.env`, 90 by default (Andrew, 2026-12-16); whole days; a value below 1 is refused and 90 kept. The worker deletes older lines every night at 04:30 UTC. About 2–3 GB at 90 days.
- **Not in the journal.** App lines go from Docker straight to Fluent Bit; they are never written to the NUC's journal, which keeps months and which the `adm` group reads without sudo. `docker logs` still works from Docker's local cache (root only, 3 × 10 MB per container, deleted with the container).
- **Not in the backups.** The nightly backup dumps the app's database only (`$POSTGRES_DB`), not `perfectday_logs`.
- **Dev and CI** collect nothing: the production-only `docker-compose.nuc.yml` is never loaded there.
- **Log rules (row 117).** On the admin panel's Log rules page Andrew chooses lines not to count or not to keep. A "Don't keep" rule is written to a file Fluent Bit rereads every minute, and matching lines are dropped before they are stored; lines already stored are deleted within 15 minutes. The starting rules drop the kernel's firewall lines (they hold home network devices' addresses and hardware ids, about 4,300 a day) and two other programs' AppArmor denials, so fewer lines are kept than before. "Don't count" rules keep the line but leave it out of the home page's error count. A rule's text is in the app's database (`log_rules`, admin only); the audit log records each change without it.

## Performance data (row 81, 2026-12-21)

Design: `docs/superpowers/specs/2026-12-21-row-81-performance-monitoring-design.md`. Announced on the public `/ai` page ("Who else gets anything?") before it ships; this describes what will be sent once row 81's collector is on, not that it is on.

- **What is sent to Grafana Cloud.**
  - Service name, version and environment, and one fixed host id, `pd-nuc-1`, which names the NUC so Grafana's Application Observability counts one machine (2026-12-23).
  - Span names: the HTTP method and the route template (`GET /v1/diaries/{diary_id}`), never the real path, the query string or any id.
  - HTTP status and duration.
  - Database calls: the database system, the operation and the table, and the query text with every value replaced by `?`. The text is dropped entirely when it can't be cleaned. Normalized SQL text (with no values) does leave the NUC.
  - Redis: the command name only, and only a known Redis command; any other first word is dropped. A SQL statement that can't be cleaned keeps its leading word only if it is a SQL command.
  - Each library's own name and version (`opentelemetry.instrumentation.fastapi`, `next.js`); any other instrumentation name becomes `other`, and none keeps attributes.
  - Outside calls: the host (Google, Open-Meteo, the AI providers, the email service, storage), the status and, for storage, the operation and region.
  - Background jobs: the task name, the queue, the outcome and the duration.
  - Photo uploads: how many tries, by whether an account or a guest sent them and how they ended (stored, cut off, error, refused). No person, diary, link, size or photo (2026-12-30).
  - Errors: the exception type only, never the message.
  - The NUC's processor, memory, swap, disk and memory-pressure numbers, and each app's own process memory and processor time. No per-container or network numbers: the collector has no Docker access and does not share the NUC's network.
  - Server metrics from the database, Caddy and Garage. Families nothing reads are dropped in the collector (request and response body sizes, Garage's internal timings, per-table database counters; design 2026-12-23).
- **Outside checks (2026-12-23).** Grafana's Synthetic Monitoring probes (Oregon, Northern Virginia) load the public home page and the API's `/readyz` every two minutes and record whether they answered and how fast. They sign in to nothing and read no diary.
- **Deploy marks (2026-12-23).** Each deploy and rollback sends Grafana one annotation: the commit id, the commit or pull-request title and the times, so the dashboards show when a change shipped. Nothing of a family's. The NUC's key for it can only write annotations (`deploy/grafana/README.md` § Deploy marks).
- **What is never sent.** Diary text, names, emails, addresses, places, entry or comment text, calendar titles, IP addresses, user agents; user, diary or entry ids, link secrets, error messages, query strings, SQL values, object keys, coordinates; request and response headers and bodies; task arguments and results. Of an error only `exception.type` is kept; the message, stack trace and span status description are dropped (the row 78 rule).
- **Two layers keep it so.** In the app, an allowlist: only named attributes are kept on a span or metric, so a new field is not exported by accident. In the collector, a delete list: it removes the attributes named in the privacy rules (full URLs and paths, query strings, client IPs, user agents, headers, exception messages and stack traces, task arguments, object keys) before anything leaves the NUC. The API's `/healthz`, `/readyz` and `/metrics`, the web's `/healthz` (the admin panel's check), beat's admin heartbeat task and the admin service are left out. PostgreSQL's per-table row counts are not collected (they would tell how many accounts there are), and a request's own `server.address` (the NUC's LAN address, from home) is dropped.
- **Off unless set.** No exporter and no network call unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Dev, CI and tests never set it. Export never blocks a request or a task.
- **Who reads it.** Andrew, and Claude through a Grafana service account named `claude-readonly`. Despite the name it has the Admin role (Andrew, 2026-12-21: "the key in the MCP is full admin"); the Grafana connector itself runs with writes off, and Claude writes dashboards and alerting only through `scripts/grafana/apply.py` (Andrew, 2026-12-23). The write key (an access policy token with `metrics:write` and `traces:write` only) is in `/etc/perfect-day/grafana.env` (root, mode 600), read only by the `telemetry` service, never in `app.env`. The nightly encrypted NAS backup of `/etc/perfect-day/` holds copies until they age out, so turning telemetry off includes revoking the token in Grafana (`deploy/nuc-ops.md` § B-Telemetry).
- **How long.** Grafana Cloud's free plan keeps metrics, traces and logs 14 days (pricing page, read 2026-12-23).
- **No off switch.** It is not families' data, so no per-family switch is offered (Andrew, 2026-12-21). The promise to families still holds: it is announced on `/ai` first, and `AI_TERMS_VERSION` moves to the deploy day (2026-12-22).
- **Browsers: Cloudflare Web Analytics.** Cloudflare measures page speed in the browser, without cookies, and records no query strings. A Configuration Rule on the zone `andrewlass.com` (phase `http_config_settings`, the zone's only configuration rule) sets `disable_rum: true` for host `perfectday.andrewlass.com` when the path starts with `/p/`, `/s/`, `/invite/`, `/confirm/` or `/reset/`, so no beacon is sent from a page with a secret in its path. Created 2026-12-21 with Andrew's approval and checked live: the beacon is absent on those paths and present on `/login`, `/diaries` and `/unsubscribe`. The rule only works on a fresh page load, so the app reaches these pages by a full page load after sign-in (`SECRET_PATH` in `apps/web/src/lib/nextPath.ts`). Expression and check: `deploy/cloudflare.md`.

## Containers and the host (built 2026-12-05 and 06)

- **The app runs unprivileged.** The API image ends with `USER app` (uid/gid 10001), so the API,
  worker, beat and the admin CLI's one-off container are not root (tracker row 46, PR #122).
  The admin panel stays root: it reads root-only status files (`0600`) from the host. Ruling:
  a panel compromise is root in its container; the panel answers on the home network only.
- **The checkout stays readable.** The image copies the NUC's checkout, so the deploy,
  first-deploy and rollback scripts set `umask 022` before git writes it (PR #128). Files with
  secrets set their own modes: `app.env` 640/600, the status folder 700/600, kept logs 700/600.
  Dumps take `umask 077` inside their own command.
- **Kernel crash dumps.** Ubuntu's kdump is on: a kernel panic saves kernel memory to
  `/var/crash/<time>/`, and the dump file is readable by every local user on this shared box.
  `makedumpfile -d 31` leaves out user-process pages (where the app's keys live), but kernel
  memory still holds network buffers and other kernel data. Delete a dump you don't need; the
  2026-12-06 crash test's was deleted. Moving dumps to a root-only folder is not done (it
  changes host-wide kdump settings).

## Link-only pages: data inventory (wish lists, built 2026-11-24)

- **What is stored.** Wish lists (name, date, an optional link to a list kept elsewhere), their items (name, store link, note), and claims. A claim made by a guest who is not signed in holds the name the guest typed. A claim made by a signed-in person is linked to their account.
- **Link tokens.** Each public link stores the SHA-256 hash of its token, used to look the link up, and the token itself as AES-GCM ciphertext, so the owner can see and copy the link again. The raw token exists in plain text only in the response that shows it to the owner and in the link itself.
- **Claim secrets.** A guest's un-claim secret (kept in their browser) is stored only as a hash.
- **Who sees what.** Anyone with the link sees lists and items, and for each item only "taken" (or a count for "as many as you like" items), never who. The owner and editors see every claim with its name.
- **Deletion.** Diary hard delete removes the diary's lists, items, claims and public links. Deleting a claimer's account removes their signed-in claims. Guest claims carry no account, so only the list's deletion (or a parent releasing the claim) removes them.
- **Logs and edge.** Tokens stay out of Caddy's, uvicorn's and the API's logs (above). The FortiGate and Cloudflare are reviewed by hand before each deploy: `deploy/cloudflare.md` and `deploy/nuc.md` § Public pages.

## Link-only pages: data inventory (invitations and RSVPs, built 2026-12-01)

- **What is stored.** Invitations (called parties inside the code): title, date, start and end time, place, a note, an "RSVP by" date, "no gifts", and an optional attached wish list. RSVPs: the name a guest typed (or the signed-in person's account), the answer (Yes, No or Maybe), adults, children, and a food note of up to 500 characters.
- **Link tokens.** Same as wish lists: SHA-256 hash for lookup, AES-GCM ciphertext so the owner can copy the link again.
- **RSVP secrets.** A guest's secret, which lets them change or delete their own answer, is stored only as a SHA-256 hash. It is shown once, when the answer is made, and lives in the guest's browser and their private link.
- **Food notes.** Free text, so possibly health information (an allergy). The daily job `app.workers.beat_tasks.clear_old_food_notes` (12:30 UTC) clears a note 30 days after the party, by the diary's local date. Names, answers and headcounts stay until the parent deletes the invitation. Backups made before the clear still hold the note and expire within about 4 months (see Backup, below).
- **Who sees what.** Anyone with the link sees the invitation and how many are coming, never another guest's name, answer or note. The owner and editors see every RSVP with name and food note, and can remove any of them. The page never shows the diary's name, the child's name, entries or photos.
- **Deletion.** Diary hard delete removes the diary's invitations and RSVPs. Account deletion removes the account's signed-in RSVPs (`party_rsvps.user_id` ON DELETE CASCADE). Deleting an invitation removes its RSVPs. Deleting a wish list does not delete an invitation it was attached to: the invitation just stops showing a list (`parties.wish_list_id` ON DELETE SET NULL). A guest can delete their own answer with their secret at any time while the link works.
- **Poll answers (invitation questions).** The owner and editors can add up to 10 questions to an invitation (pick one, pick any, or short answer; up to 10 choices each) in `party_questions` and `party_question_choices`. A guest or family member answers only when they say Yes or Maybe, and answering No clears their answers. What they pick or type is stored in `party_poll_answers`, tied to their RSVP. A short answer is free text of up to 500 characters, so it could hold anything a guest chooses to write. Only the owner and editors see answers. Other guests, family viewers and the public page never do. Short answers are kept with the invitation until it is deleted: they are not swept at 30 days like food notes (the spec's call 8). Answers go by database cascade with their question, choice, RSVP, invitation or diary. So account deletion removes them through the diary, and removes a signed-in member's own answers with their RSVP.
- **Logs and edge.** As for wish lists. The new request shapes are in the edge checklists: `deploy/cloudflare.md` and `deploy/nuc.md` § Public pages.
- **Address and calendar (row 107, 2026-12-14).** An invitation can hold a street address beside the place (`parties.address`, up to 300 characters; invitations made before have none). Anyone with the link sees it, as they see the place; a cancelled invitation shows neither. "Get directions" opens Google Maps with the place and address; "Add to Google Calendar" opens Google Calendar's new-event form with the title, the start and end, the place and address, the note and the invitation's link; "Add to calendar" downloads a calendar file (`/p/{token}/calendar.ics`, served by the web app, `no-store`, `noindex`) holding the same. Both outside links carry `rel="noreferrer"` (the page itself is already `no-referrer`), so neither Google service is sent the page's address. **The calendar entry holds the invitation's link (Andrew, 2026-12-14):** whoever can see that guest's calendar can open the invitation, and if the guest uses Perfect Day, their own diary's scan reads the event, but the link is removed before anything goes to the AI or into a draft (§ What goes to the AI). The guest's calendar keeps its own copy: a later change to the party does not reach it, so the entry says the invitation always has the latest details. The file's `UID` is a hash of the link token, never the token. Caddy's log filter already redacts `/p/{token}/calendar.ics` (it matches `/p/` followed by the token).

## Link-only pages: data inventory (guest photos and "Ask for photos", built 2026-12-01)

- **What is stored.** Photo senders: the name a guest typed (1 to 60 characters; the page asks for a name only, and the app does not check that it is not an email address) and which invitation or photo request it was for. Guest photos: a re-encoded copy of each picture, a thumbnail, and the time the picture was taken when it says. Photo requests: a day and an expiry (the link works for 7 days). Photo requests use public links like wish lists and invitations (same token storage).
- **What is not kept.** The re-encoded copy is a JPEG at most 4096 px on the long side, with no EXIF, XMP or colour profile. So it holds no location, no camera make or model and no author. The taken-at time is read from the original before it is stripped. The original upload is deleted as soon as the copy is made, or when the picture is refused.
- **Encryption.** Each guest photo has its own data key, wrapped with the diary's id as salt. The upload, the full copy and the thumbnail are each encrypted under their own key purpose (`PURPOSE_UPLOAD`, `PURPOSE_FULL`, `PURPOSE_THUMB`), so no two objects share a key and nonce. Objects are under `guest/{diary_id}/` in the store. The store only holds ciphertext.
- **Sender secrets.** A sender's secret, which lets them see and delete the photos they sent, is stored only as a SHA-256 hash, and works only with its own link. It is shown once. It lives in the guest's browser and their private link, in the URL fragment (`/p/{token}#photos=<secret>`), and travels only in the `X-Photo-Secret` header, which Caddy deletes from both of its logs. It is in no path or query string.
- **Who sees what.** The owner and editors see every waiting photo with the sender's name. Viewers do not. A guest sees only the photos they sent, never another sender's name or photos, and never the diary's name, the child's name, entries or diary photos.
- **Retention.** A photo nobody adds is deleted 30 days after it was sent, whatever its state (the beat job `sweep_guest_photos`, every 10 minutes: objects first, then rows). Managers see a banner on the diary page while photos wait, with the date the first goes (Andrew, 2026-12-01): the diary's local date at the moment the sweep deletes it, so a clock change cannot make it a day late. A photo whose decode fails (not a picture we can use) is marked failed at once and its upload deleted. A decode that starts and never finishes (the worker killed, say for memory) is tried again by the sweep; after 3 such starts the photo is marked failed and its upload deleted. Senders left with no photos are deleted after 30 days. Backups made before a deletion still hold the photo and expire within about 4 months (see Backup, below).
- **Adding a photo.** "Add to diary" copies the picture into the diary as an ordinary photo (same encryption and rules as any upload, no location), then deletes the guest copy. From then on the diary's own rules apply.
- **Deletion.** A guest can delete a photo they sent until it is added. A manager can delete any. Diary hard delete removes the diary's senders, photos, photo requests and the whole `guest/{diary_id}/` prefix; a storage error stops the delete, so the hourly job retries it. Deleting an invitation or turning off a photo request keeps its waiting photos (marked "From a deleted invitation") until added, deleted or 30 days.
- **Abuse limits.** Strangers can upload, so: 50 MB a file, photos only (the type is sniffed from the bytes); 20 per sender, 200 per link, 500 waiting per diary; 200 uploads an hour per IP, and the same for making a sender (a "busy" 503 does not count); at most 3 uploads held in memory per API process, each checked for a live link and its sender's secret before its body is read, and given 5 minutes for the body to arrive (408 after that); one re-encode at a time across all workers (Redis lock, which expires after 10 minutes if a worker dies). A non-JPEG over 60 MP, a progressive or multi-scan JPEG over 72 million samples (24 MP RGB, 18 MP CMYK), and any lossless JPEG (which no phone or camera makes, and which cannot be decoded at reduced scale) are refused from the header before any decode. Baseline JPEGs are decoded at reduced scale. Measured worst-case peaks, one at a time: about 644 MB (60 MP PNG with alpha), 450 MB (a baseline JPEG just under 8192 px square that cannot be reduced), 230 to 270 MB (a progressive JPEG at the cap).
- **Logs and edge.** As for wish lists. The new request shapes (a body up to 50 MB, `X-Photo-Secret`) are in the edge checklists: `deploy/cloudflare.md` and `deploy/nuc.md` § Public pages.

## Photo places are named on the NUC (row 89, 2026-12-15)

A photo's GPS becomes a town name ("Everett, Washington (From a photo)") from an offline copy of GeoNames' town list kept in Postgres (`app/services/places.py`). The lookup reads only the database: no photo location leaves the house. The list is downloaded from `download.geonames.org` when the API image is built and again once it is older than `PLACE_LIST_MAX_AGE_DAYS`; the download is the same public file for everyone and sends nothing about families. The town name is shown to everyone who can read the entry (it is no more exact than an event's place); exact coordinates still go to the diary owner only. An entry's place name is not part of what goes to the AI (below). Promise to families: not touched.

The weather lookup sends Open-Meteo the date and the entry's place as coordinates rounded to 2 decimals, about 1 km (`_coordinate` in `app/workers/open_meteo.py`, tracker row 114), so the exact spot a photo was taken never leaves Perfect Day. The cost: Open-Meteo adjusts temperature to the height of the point it is sent and some forecast models are 1 to 2 km fine, so on a hillside or at a grid edge the weather can differ slightly from the exact spot's (<https://open-meteo.com/en/docs>). Promise to families: only sends less; `/ai` says so.

## Messages to the developers (row 111, 2026-12-15; row 123, 2026-12-19)

Signed-in families write to the developers from "Contact the developers" (`/contact`, linked from the footer when signed in and from the profile). A message and its callback email stay in Perfect Day's database (`developer_messages`), are read only in the admin panel's Mailbox (home network only), and are answered by email from pd@bdsys.net, outside Perfect Day. They are never sent to the AI, never shown to any user, and never logged: the API logs only the message's id and length. They are deleted with the account (ON DELETE CASCADE). At most 3 per account in any 24 hours. Marking one done is audited without its text.

**Who wrote (row 123).** For troubleshooting without writing back, a message keeps the sender's IP address, country (Cloudflare's `CF-IPCountry`; no lookup service) and browser (`User-Agent`, first 300 characters). The Mailbox also looks up, when it opens, the sender's name, plan, Google Calendar connection, diary and entry counts, shares each way and each own diary's last scan; that is not stored with the message. All of it is seen only in the admin panel, and never sent to the AI or written to the audit log or the API's own line about the message. (The edge's access log holds every visitor's IP anyway, § Collected logs. The admin panel's Requests by IP page lists one address's requests from it, without headers or anything after a path's `?`, and keeps the address out of its own web address.) A nightly job (`app.workers.beat_tasks.clear_old_message_ips`) clears the IP after `LOG_RETENTION_DAYS` (90), as long as the server logs it is matched against. Andrew can delete a message for good from the Mailbox; the audit log keeps only that it happened and the message's id. Cleared IPs and deleted messages stay in the encrypted backups for up to about 3 more months (30 nightly and 3 monthly are kept).

Promise to families: touched, though nothing leaves Perfect Day. The contact form says, above Send: "We'll see your account details, browser, country and IP address with this message, to help us fix problems."

## Email (row 127, built 2026-12-21)

How it works: [07-notifications.md](07-notifications.md) § Email. What it means for families' data:

- **Who receives what.** Resend, and Amazon SES, which delivers some of its mail, receive the recipient's address, the subject and the body: a link, counts, and the display name of the person who keeps a diary they follow. Never a diary's name, an entry, a photo or a child's name. Resend keeps each email 30 days, in the US, with no setting to turn that off (<https://resend.com/security/gdpr.md>).
- **Promise to families: touched.** Resend is a new third party, so `/ai` named it ("Who sends our email?") before the release, and the page's date moved to 2026-12-21. Confirm and reset emails go only when someone asks for them, and the restore email only when they delete their account (added to `/ai` with row 49). The round-up can be turned off in Profile and from every round-up. The email before an entry shares itself (row 169) goes only to a diary's owner and editors, holds a count, a time and a link, and is turned off the same two ways.
- **Link tokens.** Confirm and reset links carry a random token; only its hash is stored (`email_tokens`). Single use; a confirm link lasts 7 days, a reset link 1 hour, and a new one voids the older unused ones. An email that holds such a link has its body cleared once it is sent or fails.
- **Restore link (row 49).** Deleting an account emails its confirmed address a link that undoes the deletion. It is stored and cleared like the other link tokens, works once, and stops at the account's `hard_delete_after`; restoring either way, or deleting again, voids it. The last-chance email the day before carries a second link; the first keeps working, because its email says so, and restoring ends both. Forgot password sends the first email again with a link of its own (at most 3 emails an hour, resets included); it ends no earlier link, so a stranger typing the address can't break one, and it doesn't replace the last-chance email. Opening it changes nothing (mail scanners open links): the page's button restores. It signs nobody in and ends access tokens from before the deletion. It can't undo an admin's block. An unconfirmed address gets none, because it may be a stranger's: that owner restores by signing in. The email holds a date and the link, never a name or a diary. The path `/restore/{token}` is redacted like `/reset/` (Caddy, telemetry), and Cloudflare's Web Analytics is kept off it.
- **Taking an account back.** A password reset, or a Google sign-in for an address held by an *unconfirmed* password account, ends every session of that account at once (refresh tokens revoked, session version raised, as described under the token table above), voids every unused link and confirms the address. A Google sign-in for a confirmed account, an admin account or a blocked one still gets `409 link_required`. Andrew, 2026-12-20: a takeover keeps the account's diary access; revisit if it ever becomes a problem (the place to change it is `app/services/email/claim.py`).
- **No account lookup.** `POST /v1/auth/password/forgot` answers the same whether the address has a password account, a Google-only account, one waiting to be deleted, a blocked one or none. Each answer is held until 0.3 s have passed, so its time doesn't tell either (`FORGOT_TAKES`).
- **Unsubscribe links** carry the person's id and an HMAC of it (a key derived from `MASTER_SECRET`), so they work without signing in and can't be made for someone else. `GET` changes nothing; only `POST` turns the round-up off. The access log redacts the link's query.
- **Kept here.** `email_outbox` keeps other bodies 7 days after sending and rows 30 days, and both go with the account. Test addresses (`example.com` and the like) are never sent.

## The child's birth date (2026-12-23)

Design: `docs/superpowers/specs/2026-12-22-child-age-design.md`. Optional, added by the owner in a diary's settings; a diary about a child only.

- **Kept** in `diaries.birth_date`, in our database and its encrypted backups, without extra encryption by the app, like the child's name. Deleted when the owner clears it, when the diary stops being about a child, and with the diary or the account. A hand-over gives it to the new owner.
- **Birthdays among the special days (row 140).** The owner and editors are offered an entry on the child's birthday, and an editor so learns its day; they are never sent the birth date. The title of such an entry, beside its date, gives the birth date away, so the AI isn't sent it until somebody rewrites it (`entries.title_kept_from_ai`).
- **Who gets it.** The owner only. Editors, viewers and the Feed get each entry's age as text. That text can give the birthday away ("1st birthday today"): it is meant for family, not a secret kept from them.
- **Never** sent to the AI (pinned, below), a third party, an email, a log line or telemetry.
- Announced on `/ai` and in `/privacy` with the release that adds it.

## What goes to the AI

**Pinned:** `apps/api/tests/unit/test_ai_input_is_pinned.py` fills every field an event, a diary, an entry and the weather can carry with a marker and lists exactly which reach the AI, for each draft mode and for rule suggestions. If that list changes, the public page (`/ai`, `apps/web/src/lib/aiPage.ts`) and the agreement change with it, before the change ships (§ Our promise to families). Nothing is sent for a diary whose owner has not agreed (row 112).

- **Which calendars** (row 76): the owner's main Google calendar, and others only if the owner ticks them in diary settings. A calendar that isn't ticked is never read. Unticking one deletes what was read from it, except the events of an entry; the card says so before saving. Only the owner sees their calendars' names; logs hold neither names nor ids (an id is often an email address).
- **Events marked private in Google** (Andrew, 2026-12-22) make no entry by themselves and aren't sent, unless a person picks one or asks for a new version of an entry that has one (`services/private_events.py`). The same holds for one stored before the mark was kept, until Google has told, and for its copies in other calendars (design: `docs/superpowers/specs/2026-12-22-private-events-design.md`).
- **Shared without a press of Publish (row 169):** only entries of a rule the owner set to "Share automatically", to the people Publish would reach. Never one with an event marked private, or that may be, and never to somebody tagged from outside the diary ([06-scan-worker.md](06-scan-worker.md) § Entries that share themselves). Nothing new goes to a third party.
- **Drafts:** an entry's calendar events, its weather, and the text being polished ([04-llm-integration.md](04-llm-integration.md)).
- **Never sent:** the child's birth date and the ages worked out from it. Email addresses typed into an event's title, place or notes (row 112; `strip_for_ai`, drafts and rule suggestions; attendees' addresses were never sent). Guests who had declined the invitation when the draft was made, by name or in the count of guests without a name; the other guests are sent as invited, not as having been there ([04-llm-integration.md](04-llm-integration.md) § Prompt structure). A declined guest's name still goes when it is typed into the title, place or notes. Perfect Day's own private links (`/p/`, `/s/` and `/invite/` on the web host) in an event's title, place or notes, removed before drafts, the fallback draft and rule suggestions (`app/services/private_links.py`, row 107, Andrew 2026-12-14). A guest's calendar entry for an invitation carries its link; without this, a guest who keeps a Perfect Day diary would send it to the AI, which could copy it into a draft their family sees. Other links stay.
- **Rule suggestions:** only when the owner taps "Generate rules with AI", and the page says so first: titles and places of events behind published entries. Nothing else, and nothing that comes back is stored unless the owner adds it.
- **Which AI (row 28, optional, switched):** Anthropic, then Google's Gemini when Anthropic fails. When the admin panel's gateway switch is on, the same text first goes to Andrew's own LiteLLM router on the same NUC and from there to a model on his laptop, over his private tailnet: no vendor sees it. Perfect Day accepts only replies made by a laptop model (it checks LiteLLM's model list every 10 minutes, forbids LiteLLM's own fallbacks on every request, and checks each reply's model id); a reply from any other model is thrown away and turns the switch off. LiteLLM's usage log there keeps routing and token counts, no prompt text. Ships off; [04-llm-integration.md](04-llm-integration.md) § Local AI gateway.

## Download my data (row 159, 2026-12-30)

Design: `docs/superpowers/specs/2026-12-30-data-export-design.md`. What is in it is decided in one place, `apps/api/app/services/export/contents.py`; `coverage.py` lists every other table and column with the reason it stays out, and a unit test fails until a new one is decided.

- **Whose:** the diaries they own, whole; from diaries shared with them only their own photos, and their own comments on entries they can open now. A comment on any other entry would tell that it still exists.
- **Somebody else's photo** is the clean copy that Save gives. Neither the data, the file's name nor the date in the zip says when or where it was taken.
- **"Open this.html"** in each diary's zip is made from the same `EntryX` as the data, so it can't say more. Autoescaped template, no script (also forbidden in the page itself), nothing fetched from a website.
- **Never:** another person's email address, the guests of a calendar event, a party guest's food note, a key, a hash or a link that opens something, a photo's fingerprint.
- **The way out:** a ticket that works once, for five minutes, for one file, sent in a form and never in an address; "Sign out of all devices" ends it. The zip is made while it is sent, one photo at a time in memory, never on disk.
- **Who can:** also an account in its last 7 days and one that hasn't agreed to the newest terms (`get_current_user_within_grace`), on `/export` alone. Not an account deleted in the admin panel.
- **Afterwards:** an `audit_log` row `data.export` without what was chosen, and at most one email a day if the address is confirmed.
- **First, sign in again** (Andrew, 2026-12-30): the password, or Google for somebody without one. The page holds the proof for 15 minutes; signing out everywhere ends it (`services/signed_in_again.py`). The 200-photo download on the Photos page doesn't ask.
- **Load:** one download for each person and two of these for everybody at a time. A slow or paused one gives its place back after ten minutes and goes on.

## GDPR/CCPA posture

| Item | PoC status | Pre-public action required |
|---|---|---|
| Right to erasure | ✅ Covered by deletion flow | — |
| Right to access/portability | ✅ "Download my data" (row 159; § Download my data) | — |
| Consent for photo processing | ❌ Not built | Explicit consent UI; document lawful basis |
| Children's data (COPPA/GDPR Art.8) | ℹ️ Parent-operator model; child is not a user | Legal review before public launch |
| Privacy policy | ❌ Not written | Required before public launch |
| DPAs with vendors | ❌ Not executed | Anthropic, Google, Resend, Expo each need a DPA for GDPR |
| Data residency | ℹ️ Single-host only for PoC | EU public launch needs EU data residency |
| Breach notification | ❌ No runbook | 72-hour GDPR requirement; runbook + contact email needed |

## Auth endpoints rate limiting

- `/auth/login`, `/auth/register`, `/auth/magic-link/request`: 10 req/min per IP.
- Magic link: max 3 requests per email per 10 minutes.
- Email (row 127): "Send again" for a confirm link, at most 1 a minute and 5 a day per account (the sign-up's email counts); password reset emails, at most 3 an hour per account. `/auth/email/*`, `/auth/password/*` and `/email/unsubscribe` share the auth limit per IP.
- **"Per IP" means the visitor's address** (tracker row 71, 2026-11-23). Cloudflare puts it in `CF-Connecting-IP`; Caddy believes that header only from the FortiGate (`FORTIGATE_LAN_IP`, the NUC's default gateway) and passes exactly that address on in `X-Forwarded-For`; uvicorn believes `X-Forwarded-For` only from Docker's networks (`FORWARDED_ALLOW_IPS`). Until then every visitor shared one limit. It only holds while the FortiGate accepts nothing but Cloudflare's addresses (tracker row 40): a direct connection to the WAN IP could otherwise set `CF-Connecting-IP` itself.

## Magic link tokens

32-byte random (URL-safe base64). Hash-only storage in `magic_link_tokens`. 15-min TTL. Single-use (`consumed_at` set on first use). The `email` field is lowercased on insert (`LOWER(email)`) — `citext` handles case-insensitive comparison, but storing in canonical lowercase prevents display inconsistencies in the admin UI.

## CSRF

`HttpOnly SameSite=Strict` cookie on refresh tokens. Custom `Authorization` header on API calls (not form-submittable). No additional CSRF token needed for the API in general.

**`/v1/auth/refresh` CSRF protection:** this endpoint accepts the refresh token from the HttpOnly cookie without an Authorization header. The `SameSite=Strict` attribute prevents cross-origin POSTs from including the cookie, which is the primary defense. As an additional layer, the endpoint also validates an `Origin` header check — requests must originate from `perfectday.andrewlass.com` or `perfectday-api.andrewlass.com`. Requests with an absent or mismatched Origin header (that are not from the same origin) are rejected with `403 forbidden_origin`. This defense-in-depth covers browsers that do not yet fully enforce SameSite=Strict.

**Connecting Google (Calendar, Photos):** the callback is a plain GET from Google, so it has its own protection: an HMAC-signed `state` with a single-use nonce (Redis, 10 minutes), a `__Host-` cookie that ties the flow to the browser that started it, and PKCE with S256 (row 129, live 2026-12-23), so a stolen authorization code is useless without the verifier kept on our server. Steps: [`05-google-oauth-integrations.md`](05-google-oauth-integrations.md) § Calendar/Photos grant flow.

## Browser protections (row 160)

Every answer of the web app (`next.config.js`) and the API (`app/middleware/browser_headers.py`) carries:

- `Content-Security-Policy: frame-ancestors 'none'` and `X-Frame-Options: DENY`: no site, ours included, may show our pages inside its own. A party, wish list or shared photos page needs no sign-in, so the `SameSite=Strict` cookie does not protect it from that.
- `X-Content-Type-Options: nosniff`: browsers use the file type we send and don't guess.

The one exception: a redirect from `next.config.js` (`/shared`) carries none. Browsers apply the rules to the page it leads to.

The admin panel has its own set (`app/admin/netlock.py`). Not done: limiting which scripts can run (step 2 of row 160, report-only first) and `Strict-Transport-Security`, which needs its own decision because it is slow to undo.

## Object store access controls (Garage)

- Dedicated app service account. No public buckets.
- Non-guessable object keys: `{user_id}/{uuid}.enc`.
- No client-side read access. All reads proxied through the API.
- Uploads go through the API, which reads the body itself (`03-api-surface.md`, S-7); there are no signed PUT URLs. `perfectday-media.andrewlass.com` has a DNS record but no route. (The earlier plan, signed PUTs to a PUT-only media host, was dropped with S-7.)

## Backup

Celery beat task daily:

1. `pg_dump` is **encrypted with `age`** using a backup public key before it leaves the host. The corresponding private key is stored **separately from `master_secret`** — ideally on a different device or in a different secret store managed by a different operator. Without this separation, anyone who obtains both the backup bucket and `master_secret` can decrypt every historical photo and OAuth token.
2. (Superseded: backups are the nightly encrypted NAS copies of tracker row 36; see `deploy/nuc.md` § Backup.)

**Deleted data and backups.** A backup holds everything as it was that night, keys included, so a deleted account stays recoverable from older backups until they expire. Backups keep the newest 30 nights plus one per month for 3 months (Andrew, 2026-11-20), so deleted data leaves the backups within about 4 months. The unencrypted database dumps made by hand before a deploy are deleted by the nightly job once they are over 30 days old (Andrew, 2026-12-22), except the newest 3, which stay whatever their age: with no new dumps for months, those 3 could outlast the 4 months. They never leave the NUC. Removing one account from an existing backup is not done; expiry is the lever. Since 2026-12-24 the photos of all nights share one encrypted store that holds each photo once: an erased photo's data is removed from it, on the server and the NAS, when the last night that held it expires, so the 4 months still hold.

**Deletions survive a restore (row 67, Andrew 2026-12-23).** A restored night holds everything deleted after it. So database triggers write every change to `deletion_records`: an account, diary, entry or photo deleted, restored, handed over or erased, and a person, link or invitation removed.

- **What it holds:** random ids, dates and the kind of thing. Never a name, address or word of a diary. It has no foreign keys on purpose: it is the one thing that outlasts an erased account. The ids match nothing once the account has left the backups. Kept for good, because an old night can be restored years later; the Delete account screen and `/privacy` say so.
- **Where:** in the database, and copied every hour it changed to encrypted, sealed (HMAC, keyed from `MASTER_SECRET`) files on the server and the NAS. The NAS has no password, so a file that was changed is refused; a deleted one is covered by the others.
- **At a restore** the app stays off until the last recorded state of each thing is put back, in one transaction. Then everyone is signed out, and what had been erased for good is erased again.
- **An account restored in time, in the app or by the link in the email, is not deleted by a restore:** its last recorded state is "active".
- **Small things too (row 141):** a second list, `taken_back_records`, holds a comment, reaction, wish, wish list, claim, party, question, guest's answer, guest's photo, profile picture, rule or message to us that was deleted, a photo taken off an entry, a Google connection ended, a calendar, scanning or the weekly email turned off, a birth date or home place removed, a party cancelled, an invitation's link replaced, an entry unpublished or changed to "Just for us", and an editor made a viewer. For the last three a restore only ever makes something narrower than it was that night. The database keeps these records 130 days, longer than any nightly backup lives, except the newest one of a setting; the files on the NAS keep all of them. What is on the list and what isn't, with the reasons: [`2026-12-27-restore-gaps-design.md`](../docs/superpowers/specs/2026-12-27-restore-gaps-design.md).
- **A password changed after the night:** the list holds only that it changed, never a hash. The restored one is replaced with one nobody knows, so neither the old nor the new password works and the person uses "Forgot password" or Google. That also works for an address that isn't confirmed yet: the reset link confirms it.
- **What is left:** if the server is lost for good, deletions from its last hour or so. Not covered: text that was edited is as it was.

Backup destinations and operator-separation specifics are deployment concerns — see [`deploy/nuc.md`](../deploy/nuc.md) and `deploy/cloud.md`. This is irreplaceable family data.

## Subscription tier downgrade

When a user's tier is downgraded (by the operator via admin, or by expiry of a paid plan):

- Diaries over the new tier limit become **read-only**: scan disabled, new entries blocked, existing entries and photos still readable.
- Selection: diaries sorted by `created_at ASC` — the oldest diary stays active; newest over-limit diaries are downgraded.
- The user is shown a banner: "You have [N] diaries over your plan limit. Delete [N] diaries to restore scanning."
- **Photo storage over the new plan's limit:** every photo stays, opens and saves as before, entries can be written and automatic drafts go on. Only adding photos stops, until there is room again. Counting and checks: `docs/superpowers/specs/2026-12-24-photo-storage-limits-design.md`.
- No data is deleted on downgrade. The user can restore access by upgrading or by deleting diaries to get back under the limit.
- This behaviour is communicated in the plan-change confirmation screen before the downgrade is applied.

**GIFs in comments (row 149).** They come from KLIPY, asked by each person's own browser, after a search or when a GIF comes near the screen (row 158; for whoever turned off Show GIFs automatically in Profile, only after a tap on Show GIF); its rules forbid going through our server. It gets the search words, the GIF's short name, the internet address and the browser: no referrer, no cookies, no id for a person. A comment keeps the GIF's plain short name, without the ending in search results that stands for the search. The key is readable by signed-in people. **Promise to families: touched**; `/ai` and `/privacy` name KLIPY in the same release, and Show GIFs automatically in Profile is each person's off switch (Andrew, 2026-12-30; from 2026-12-28 until then every GIF waited for a tap).

**Email delivery note (Resend free plan):** 100 emails a day and 3,000 a month (<https://resend.com/pricing.md>, checked 2026-12-20); the app holds round-ups past 90 a day. Terms change: review yearly. The move when it matters is Cloudflare Email Service or Amazon SES ([dns-and-email.md](dns-and-email.md) § Outbound mail provider).
