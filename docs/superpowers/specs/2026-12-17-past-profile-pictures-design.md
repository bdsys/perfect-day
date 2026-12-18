# Row 94: keep past profile pictures to pick again

Andrew, 2026-12-06: "Can profile pictures be saved so they can be picked again if
switched?" Design agreed in conversation 2026-12-17: limit (b), build approach (A).

## Why

Today a person has one picture slot (`users.avatar_s3_key`, `users.avatar_dek_ciphertext`,
or `users.avatar_icon`, never both: `ck_users_avatar_exclusive`). Uploading a new picture,
choosing an icon, or pressing "Remove" deletes the old picture from storage at once
(`apps/api/app/routers/v1/profile.py`). Switching back means finding and uploading the
picture again. Kept pictures let a parent switch back with one tap.

Vision (`design/00-vision.md`): small, but it is about not losing a family's pictures, and
not making a busy parent redo work. Promise to families: **not touched**. The pictures
stay encrypted on the NUC, seen only by their owner, and go nowhere new.

## Goals

- Every uploaded profile picture is kept until its owner deletes it. Up to **5** per person.
- Tap a kept picture to use it again. No upload, nothing copied in storage.
- Choosing an icon or the initial keeps the pictures.
- Each kept picture has its own delete (✕), which really deletes the stored object.
- With 5 kept, an upload is refused with a plain message to delete one first
  (Andrew's choice (b): nothing is ever deleted without being asked).

## Non-goals and anti-goals

- No automatic deletion of a picture, ever. That's the anti-goal (b) was chosen for.
- No sharing of profile pictures. They stay owner-only, as today (`GET /me/avatar` reads
  the key from the caller's own row).
- No editing (crop, rotate) of kept pictures.
- Anti-goal: a switch, delete, upload or rollback that leaves the profile pointing at a
  picture that's gone, or leaves a stored object nothing can reach or delete.

## Approaches (Andrew picked A)

- **A (chosen): a table of every kept picture, plus a pointer to the one in use.** "Which
  pictures do I have" and "which one am I using" each live in exactly one place, so a
  switch only moves the pointer and can't lose a picture.
- B: keep today's slot for the picture in use and a table for past ones only. Rollback-safe
  with no extra step, but every switch swaps keys between two places, where a picture can
  be lost or deleted twice.
- C: a list of keys in a JSON column on `users`. Smallest, but the database can't enforce
  the limit or cascade, and concurrent changes are harder to keep safe.

## Design

### Data

New table `user_avatars` (migration after row 116's 0042, so 0043 unless numbering moves):

| Column | Type | |
|---|---|---|
| `id` | uuid PK | |
| `user_id` | uuid NOT NULL, FK `users.id` ON DELETE CASCADE | |
| `s3_key` | text NOT NULL UNIQUE | `{user_id}/avatar/{hex}.jpg`, as today |
| `dek_ciphertext` | bytea NOT NULL | the picture's own data key, wrapped for the user, as today |
| `created_at` | timestamptz NOT NULL default now() | order of the row on screen (newest first) |
| `missing_since` | timestamptz NULL | set when storage says the file is gone; hidden while set; deleted after 7 days |

Index on `(user_id, created_at)`.

**The pointer (builder's call, explained):** the picture in use stays in
`users.avatar_s3_key` / `users.avatar_dek_ciphertext`, which equal one row of
`user_avatars`. This differs from the conversation's "point at it, drop the old columns
in a later release". Keeping the existing columns *as* the pointer means no later
column drop, and a rollback to the previous release keeps working with no step at all:
the old code reads and writes exactly those columns. `ck_users_avatar_exclusive`
(picture or icon, never both) stays as it is.

**Migration:** create the table, then copy each user's current picture into it
(`s3_key`, `dek_ciphertext`, `created_at = now()`). Downgrade drops the table. A
downgrade can't reach storage, so the objects of kept pictures not in use stay in
Garage with nothing pointing at them, until account hard delete scrubs `{user_id}/`.
Say so in the migration's docstring.

**Limit:** `AVATAR_KEEP_LIMIT = 5` in `services/avatar.py`. Enforced in the upload
endpoint under the user row lock (`_lock`), counting `user_avatars` rows. Not a DB
constraint.

### API (`apps/api/app/routers/v1/profile.py`)

- `PUT /v1/auth/me/avatar` (upload): with 5 kept, **409** `{"code": "avatar_limit",
  "details": {"limit": 5}}` before anything is stored. Otherwise as today (make the JPEG,
  store it), then under the lock: insert a `user_avatars` row, point `users` at it, clear
  the icon. **The previous picture is no longer deleted.** If the commit fails, delete
  the new object (no orphan), as today. Check the count again after taking the lock, so two
  uploads at once can't both make the 6th.
- `GET /v1/auth/me/avatars`: the kept pictures, newest first:
  `[{"id": uuid, "created_at": iso, "in_use": bool}]`. No keys in the response.
- `GET /v1/auth/me/avatars/{id}`: the JPEG of one kept picture, owner only (404 if the
  row isn't the caller's), `Cache-Control: private, no-store`, as `GET /me/avatar`.
- `PUT /v1/auth/me/avatars/{id}/use`: under the lock, point `users` at that row and clear
  the icon. Returns the profile (`UserProfile`).
- `DELETE /v1/auth/me/avatars/{id}`: **delete the object first, then the row** (builder
  check, question 3). ✕ is the one action the person reads as "really deletes", so a
  storage error must not leave the object behind with nothing pointing at it. Under the
  lock, delete the object (a missing object counts as deleted). If storage refuses,
  answer **503** and keep the row, so the person can try again. Then delete the row. If
  it was in use, the profile goes back to the initial (`avatar_s3_key`,
  `avatar_dek_ciphertext` null). Commit and return the profile. If the commit fails after
  the object is gone, the row is left pointing at a missing object, and ✕ again finishes
  it.
- `PATCH /me` with `avatar_icon` (icon or null for the initial): sets the icon and clears
  the pointer. **The picture is no longer deleted**: it stays in the row.
- `DELETE /me/avatar` ("go back to the initial"): clears the pointer and the icon, deletes
  nothing. The web stops calling it "Remove" (below).
- `GET /me/avatar` unchanged (the picture in use).
- Upload rate limit unchanged (`AVATAR_UPLOAD_LIMIT`, 20/hour). The new endpoints use the
  app's default limits.

### Rollback, and coming back from one

While the previous release runs on the new schema (a rollback), it reads and writes only
the `users` columns. So:

- An upload there deletes the replaced object. Its `user_avatars` row now points at a
  missing object.
- The new picture it stores isn't in `user_avatars`.

**Repair when the new release is back** (calls made after the builder check, following
Andrew's rules: nothing is deleted without being asked, and no phantom pictures):

1. `GET /me/avatars` (and the use/delete endpoints) first add a row for
   `users.avatar_s3_key` if it has none. Nothing is enforced: a 6th from a rollback is
   allowed, and the limit applies to the next upload.
2. **A kept picture whose stored file is gone is hidden at once and forgotten after 7
   days** (Andrew, 2026-12-17: "If the stored file can't be found we should just remove
   it. Why would we keep a phantom around?"; guard added the same day after a side review:
   a store that is reachable but empty or half filled, partway through a storage move or a
   restore that brought the database back before the photos, answers "no such object" for
   every picture, and removing on the first look would lose them all for good).
   - Only when storage answers that the object doesn't exist (`NoSuchKey`, `404`,
     `NotFound`): the row gets `missing_since = now()` (if not already set) and drops out
     of the list and the limit count. The person never sees a phantom.
   - If a later look finds the object again, `missing_since` is cleared and the picture is
     back.
   - A row missing for **7 days** (`AVATAR_MISSING_FORGET = timedelta(days=7)`) is deleted
     on the next look; if it was in use, the pointer columns are cleared in the same
     transaction and the profile shows the initial.
   - While the picture in use is missing, `GET /me/avatar` answers 404 and the header shows
     the initial; the pointer stays until the row is forgotten, so it comes back with the
     file.
   - Any other storage error (unreachable, timeout, 5xx, access denied) changes nothing and
     answers 503.
   - Looks happen when the list is read (`GET /me/avatars`, a `HEAD` per row, at most 5 plus
     hidden ones) and when one image or the picture in use is fetched.
   - Hidden rows don't count toward the limit, so after a long outage someone may briefly
     have more than 5; the limit applies to the next upload, as after a rollback.
3. **Operators:** until the owner next opens their profile, `manage.py photos verify`
   (the drill) and `manage.py photos missing` (the storage-move check) fail on such a
   row, each naming it as `avatar <user_id> <row id>`. `manage.py avatars missing` lists
   kept pictures whose object is gone; `--forget` removes them by the same rule as step 2
   (only on "no such object", whatever `missing_since` says). `deploy/nuc-ops.md` § B7
   and § B-Storage say when to run it. Never during a storage move or a restore: a whole
   store can look empty. **When moving storage or restoring, bring the photos back before
   the app goes live** (runbook line), so the 7-day clock never starts.

Rollbacks are rare, and this needs an upload or picture change during one.

### Everything else that counts avatars

- `services/backup_verify.py`:
  - `verify_photo_sample` decrypts every kept picture (from `user_avatars`), not just the one in use.
  - `referenced_keys` includes every `user_avatars.s3_key` of a not-deleted user.
  - `has_photo_or_avatar_rows` also counts `user_avatars`.
- `services/admin_ops.py` `purge_smoke`: an account with any `user_avatars` row goes
  through the full hard delete (storage scrub). Today it looks only at
  `users.avatar_s3_key`, so a smoke account with kept pictures and an icon would be
  deleted plainly and leave objects behind.
- Account hard delete (`workers/hard_delete.py`) already scrubs `{user_id}/`, which
  holds every kept picture; the table rows go by `ON DELETE CASCADE`. No change; add a
  test.
- Account hand-over (diaries moved to a recipient at deletion): profile pictures are
  personal and are never handed over. No change.
- The orphan sweep (`sweep_orphaned_photos`) touches only `tmp/`. No change.

### Web (`apps/web/src/app/profile/page.tsx`, `lib/api.ts`, `lib/auth-context.tsx`)

```
Your icon
  (current, large)   [Upload a photo]  [Use my initial]
  Your pictures  (A)(B)(C)          ← tap to use; the one in use is outlined; ✕ deletes
  [icon grid as today]
```

- The row of kept pictures under the current one, newest first, each a small round
  thumbnail fetched from `GET /me/avatars/{id}` (object URLs, revoked on unmount, as
  `avatarUrl` today). The one in use is marked (`aria-pressed`, outline).
- Tap a picture → `PUT …/use`, then `refreshUser()` so the header updates.
- ✕ on a picture → confirm ("Delete this picture? It can't be brought back."), then
  `DELETE …/{id}`.
- "Remove" becomes **"Use my initial"** (it no longer deletes anything).
- Upload with 5 kept → the message "You have 5 pictures. Delete one to upload another."
  (from the 409, `limitMessage`-style, not a generic error). The upload control stays
  enabled, so the message explains itself when tried.
- No row shown when there are no kept pictures.
- Dark mode: uses the existing theme variables only.

## Verify

- Upload A, then B: both kept, B in use. Pick A again: A is in use, nothing uploaded, B
  still kept.
- Choose an icon: both kept, icon shown. Choose the initial: both kept.
- ✕ on A: the row is gone and the object is gone from Garage. ✕ on the picture in use:
  the profile shows the initial.
- With 5 kept, an upload answers 409 `avatar_limit` and stores nothing. Two uploads at
  once at 4 kept: one succeeds, one gets 409.
- Another person can't fetch, use or delete my picture (404).
- Deleting the account leaves no `user_avatars` rows and no objects under `{user_id}/`.
- A smoke account with only kept pictures (icon in use) goes through the full hard delete.
- Backups: the drill decrypts every kept picture; `referenced_keys` lists them.
- Migration: an existing picture becomes a kept picture in use; downgrade drops the
  table.
- Rollback repair: a `users.avatar_s3_key` with no row gets one on `GET /me/avatars`.
- A row whose object is gone ("no such object") is hidden when the list or its image is
  read, comes back if the object does, and is deleted after 7 days missing (clearing the
  pointer if in use). With the store unreachable, nothing changes and the endpoint
  answers 503.
- ✕ with storage refusing: 503, the row and the object both stay.

## Left to the builder

- Exact component structure on the profile page; reuse `Avatar` for the thumbnails.
- Whether `PUT …/use` on the picture already in use is a no-op 200 (proposed: yes).
- Test file layout: extend `tests/integration/test_avatar.py` and `test_profile_api.py`.
