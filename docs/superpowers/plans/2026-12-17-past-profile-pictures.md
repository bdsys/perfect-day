# Row 94: keep past profile pictures Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every uploaded profile picture is kept (up to 5) and can be picked again, icon/initial choices keep them, and only ✕ deletes one.

**Architecture:** A new `user_avatars` table lists every kept picture. The existing `users.avatar_s3_key` / `avatar_dek_ciphertext` columns stay as the pointer to the one in use, so a rollback needs nothing. New owner-only endpoints list, show, use and delete kept pictures. A row whose object storage reports as gone is removed when read. Backups, the drill, the smoke purge and a new `manage.py avatars missing` count kept pictures.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, boto3 (Garage), pytest + testcontainers; Next.js, Jest.

**Spec:** `docs/superpowers/specs/2026-12-17-past-profile-pictures-design.md`

## Global Constraints

- `AVATAR_KEEP_LIMIT = 5` (`apps/api/app/services/avatar.py`). A 6th upload: **409** `{"detail": {"code": "avatar_limit", "details": {"limit": 5}}}`, nothing stored.
- A row whose object storage answers **does not exist** (`NoSuchKey`, `404`, `NotFound`) is **hidden** (`missing_since = now()`), comes back if the object is found again, and is **deleted after 7 days missing** (`AVATAR_MISSING_FORGET = timedelta(days=7)`). Any other storage error changes nothing and answers **503**. Hidden rows are not listed and not counted toward the limit.
- ✕ deletes the object **first**, then the row. Storage refusing → 503, row kept.
- Owner only: another person's row id answers **404**. Responses never carry object keys.
- Images: `Cache-Control: private, no-store`, `image/jpeg`, as `GET /me/avatar` today.
- Web copy, exact:
  - limit: `You have 5 pictures. Delete one to upload another.`
  - confirm: `Delete this picture? It can't be brought back.`
- Migration: after row 116's `0042`, so **`0043`**, `down_revision = "0042"`. Rebase this branch on `main` once row 116 merges, before Task 1.
- The previous release must run unchanged on the new schema (no column dropped or renamed).
- Promise to families: not touched.

## Review Focus

1. **Two requests at once** (two tabs: upload + upload at 4 kept; ✕ + use on the same picture): every change takes the user row lock (`_lock`), and the count is checked after it. Test in Task 2: two concurrent uploads at 4 kept → one 200, one 409.
2. **The picture in use is deleted (✕) or found gone:** the pointer columns are cleared in the same transaction, the profile says `initial`, and `GET /me/avatar` answers 404. Tests in Task 2.
3. **A row left by a rollback:** `users.avatar_s3_key` with no row gets one on `GET /me/avatars`, even past the limit. Test in Task 2.
4. **Storage unreachable while listing:** the list endpoint answers 503 and removes nothing (a store briefly down must not wipe the list). Test in Task 2.
5. **Icon chosen, kept pictures only:** a smoke account in that state still gets the full hard delete (storage scrub). Test in Task 3.

---

### Task 1: table, model, migration, storage helper

**Files:**
- Create: `apps/api/alembic/versions/0043_user_avatars.py`
- Modify: `apps/api/app/models/__init__.py` (new `UserAvatar`, after `User`)
- Modify: `apps/api/app/services/avatar.py` (`AVATAR_KEEP_LIMIT`, `avatar_object_gone`)
- Test: `apps/api/tests/integration/test_migration_0043.py`, `apps/api/tests/integration/test_avatar.py`

**Interfaces:**
- Produces:
  - `UserAvatar(id: uuid, user_id: uuid, s3_key: str, dek_ciphertext: bytes, created_at: datetime, missing_since: datetime | None)`, `__tablename__ = "user_avatars"`;
  - `AVATAR_KEEP_LIMIT: int = 5`; `AVATAR_MISSING_FORGET = timedelta(days=7)`;
  - `avatar_object_gone(s3_key: str) -> bool`: True only when storage says the object doesn't exist. It raises `botocore.exceptions.ClientError` / `EndpointConnectionError` for anything else.

- [ ] **Step 1: Failing tests**
  - `test_migration_0043.py`, following `test_migration_0035.py`'s scratch-database pattern. Seed at `0042` two users: one with a picture (`avatar_s3_key`, `avatar_dek_ciphertext`) and one with an icon. Upgrade to `0043`.
    - Assert: one `user_avatars` row, for the first user only, with the same key and the same dek.
    - Downgrade to `0042`: the table is gone and the users' columns are untouched.
  - In `test_avatar.py`:
    - `test_avatar_object_gone_true_for_missing_key`: a key never stored → True.
    - `test_avatar_object_gone_false_for_stored_key`.
    - `test_avatar_object_gone_raises_on_other_errors`: monkeypatch the S3 client's `head_object` to raise `ClientError` with code `"503"` → raises.
- [ ] **Step 2: Run, see them fail.** `cd apps/api && .venv/bin/pytest tests/integration/test_migration_0043.py tests/integration/test_avatar.py -q -k "0043 or object_gone"`. Expected: no revision 0043, and an import error for `avatar_object_gone`.
- [ ] **Step 3: Implement.**
  - **Migration:**
    - Table columns as in the spec: `id` uuid PK with `gen_random_uuid()` default; `user_id` FK `users.id` ON DELETE CASCADE; `s3_key` text unique; `dek_ciphertext` bytea; `created_at` timestamptz default now(); `missing_since` timestamptz null. Index `ix_user_avatars_user_created` on `(user_id, created_at)`.
    - Copy rows with `INSERT … SELECT id, avatar_s3_key, avatar_dek_ciphertext, now() FROM users WHERE avatar_s3_key IS NOT NULL AND avatar_dek_ciphertext IS NOT NULL`.
    - The docstring says a downgrade can't reach storage, so the objects of kept pictures not in use stay until hard delete scrubs `{user_id}/`.
  - **Model:** matching the table, with a `User.kept_avatars` relationship only if Task 2 needs it (it doesn't: query by `user_id`).
  - **`avatar_object_gone`:** uses `head_object` and returns True on codes `("404", "NoSuchKey", "NotFound")`. It mirrors `head_object_size` in `services/photos.py` but re-raises everything else.
- [ ] **Step 4: Run again: pass.** Same command.
- [ ] **Step 5: Commit** `feat(avatars): user_avatars table for kept profile pictures (row 94)`.

### Task 2: the API

**Files:**
- Modify: `apps/api/app/routers/v1/profile.py`
- Test: `apps/api/tests/integration/test_avatar.py` (rewrite the 4 tests that assert deletion; add the new ones)

**Interfaces:**
- Consumes: `UserAvatar`, `AVATAR_KEEP_LIMIT`, `avatar_object_gone` (Task 1).
- Produces the HTTP API (all under `/v1/auth`):
  - `PUT /me/avatar` → `UserProfile`; 409 `avatar_limit`.
  - `GET /me/avatars` → `list[KeptAvatarOut]`, where `KeptAvatarOut = {id: uuid, created_at: datetime, in_use: bool}`, newest first.
  - `GET /me/avatars/{id}` → JPEG.
  - `PUT /me/avatars/{id}/use` → `UserProfile`.
  - `DELETE /me/avatars/{id}` → `UserProfile`.
  - `PATCH /me {avatar_icon}` and `DELETE /me/avatar` no longer delete objects.

- [ ] **Step 1: Failing tests.** Change and add, in `test_avatar.py`:
  - `test_replace_deletes_previous_object` → **`test_replace_keeps_previous_picture`**: after two uploads, both keys are in storage and in `user_avatars`; the second is in use.
  - `test_choosing_icon_deletes_photo_object` → **`test_choosing_icon_keeps_pictures`**: the object and the row stay; the profile is `{"kind": "icon", "name": "cat"}`; `GET /me/avatar` → 404.
  - `test_delete_avatar` → **`test_use_initial_keeps_pictures`**: `DELETE /me/avatar` → profile `initial`; the object and the row stay.
  - `test_old_object_delete_failure_still_saves` → delete it: nothing is deleted on replace any more.
  - `test_list_newest_first_with_in_use`: upload A, B → `[B in_use, A]`, and no `s3_key` in the JSON.
  - `test_use_switches_without_upload`: `PUT …/{A}/use` → profile `photo`; `users.avatar_s3_key == A`; the object count is unchanged. Using A again → 200, no change.
  - `test_kept_image_is_jpeg_owner_only`: the owner gets 200 `image/jpeg` with `private, no-store`; another user gets 404 for the same id; a random uuid gets 404.
  - `test_hidden_rows_do_not_count_toward_limit`: 5 kept, hide one → a new upload → 200.
  - `test_sixth_upload_is_409_and_stores_nothing`: insert 5 rows (via the API), then a 6th → 409 `avatar_limit`, `limit == 5`, and the object count is unchanged.
  - `test_two_uploads_at_four_one_wins`: 4 kept, `asyncio.gather` two uploads → status codes `{200, 409}`, 5 rows.
  - `test_delete_removes_object_then_row`: ✕ on A (not in use) → the A object is gone, the A row is gone, and B is still in use.
  - `test_delete_in_use_goes_to_initial`: ✕ on B (in use) → profile `initial`; pointer columns null.
  - `test_delete_storage_refusing_is_503_and_keeps_row`: monkeypatch `avatar_service.delete_object` to raise `RuntimeError` → 503; the row and the pointer are unchanged.
  - `test_list_hides_row_whose_object_is_gone`: delete A's object straight from the bucket, then `GET /me/avatars` → only B; A's row still exists with `missing_since` set.
  - `test_hidden_row_comes_back_when_object_returns`: hide A as above, put the same ciphertext back under A's key → `GET /me/avatars` lists A again, `missing_since` null.
  - `test_row_missing_seven_days_is_forgotten`: hide A, set `missing_since` to now − 8 days → `GET /me/avatars` deletes A's row. At now − 6 days it stays hidden.
  - `test_whole_store_empty_loses_nothing_for_a_week`: delete every object of the user from the bucket → list is empty, every row still exists, the pointer is unchanged; `GET /me/avatar` → 404.
  - `test_gone_in_use_picture_hidden_then_forgotten`: delete B's object (in use) → list lacks B, `GET /me/avatar` 404, pointer unchanged; set `missing_since` to now − 8 days → `GET /me/avatars` deletes B's row and `GET /me` is `initial`.
  - `test_gone_in_use_picture_on_get_avatar_marks_hidden`: delete B's object (in use), `GET /me/avatar` → 404 and B's row has `missing_since` set.
  - `test_list_storage_down_is_503_and_removes_nothing`: monkeypatch `avatar_object_gone` to raise `EndpointConnectionError(endpoint_url="x")` → 503; rows unchanged.
  - `test_rollback_pointer_without_row_gets_a_row`: with 5 kept, set `users.avatar_s3_key`/`dek` directly to a freshly `store_avatar`ed key → `GET /me/avatars` lists 6, the new one in use.
- [ ] **Step 2: Run, see them fail.** `.venv/bin/pytest tests/integration/test_avatar.py -q`. Expected: the new endpoints 404/405, and the deletion assertions inverted.
- [ ] **Step 3: Implement** in `profile.py`:
  - `async def _reconcile(db, user) -> None` (after `_lock`): adds a row for a pointer with none, then for each row checks `avatar_object_gone` (in the executor): gone → set `missing_since` if null, and if it is older than `AVATAR_MISSING_FORGET` delete the row (clearing the pointer if in use); found → clear `missing_since`. Lists and counts use only rows with `missing_since IS NULL`. Storage errors propagate, and the routes map them to `HTTPException(503, "storage_unavailable")`.
  - The list, use and delete routes call `_lock` then `_reconcile` first.
  - `GET /me/avatars/{id}`: load the row by `id` **and** `user_id`. On `NoSuchKey`, mark the row as for the list (set `missing_since`, or forget if past 7 days), commit, then 404.
  - `GET /me/avatar`: on `NoSuchKey`, apply the same marking to the in-use row, then 404.
  - Upload: storing happens outside the lock (it is slow). So: count once before storing (a fast 409, nothing stored), store, then take the lock and count again. If the limit was reached meanwhile, delete the new object and answer 409.
  - ✕: under the lock, `delete_object` (missing counts as deleted; any exception → 503, nothing changed), then delete the row, clear the pointer if in use, commit.
  - `PATCH /me` icon and `DELETE /me/avatar`: stop setting `old_key` (no object deletion). Keep `_commit_then_delete` only where something is still deleted, or remove it if unused.
- [ ] **Step 4: Run again: pass**, plus `tests/integration/test_profile_api.py` and `test_profile_columns.py`.
- [ ] **Step 5: Commit** `feat(avatars): list, use and delete kept profile pictures (row 94)`.

### Task 3: backups, drill, smoke purge, operator command

**Files:**
- Modify: `apps/api/app/services/backup_verify.py`, `apps/api/app/services/admin_ops.py`, `scripts/manage.py`
- Modify: `deploy/nuc-ops.md` (§ B7 and § B-Storage: one paragraph on `manage.py avatars missing`)
- Test: `apps/api/tests/integration/test_backup_verify.py`, `test_admin_ops.py`, `test_manage_cli.py`, `test_hard_delete_photos.py`

**Interfaces:**
- Consumes: `UserAvatar`, `avatar_object_gone` (Task 1).
- Produces:
  - `kept_avatar_rows_gone(db: Session) -> list[tuple[uuid.UUID, uuid.UUID]]`, returning `(user_id, row_id)` pairs, in `backup_verify.py`;
  - CLI `manage.py avatars missing [--forget]`.

- [ ] **Step 1: Failing tests**
  - `test_backup_verify.py`:
    - `test_verify_decrypts_every_kept_picture`: two kept, one in use → `checked` counts both.
    - `test_referenced_keys_include_kept_pictures`.
    - `test_has_rows_counts_kept_pictures_only` (icon in use, one kept → True).
  - `test_admin_ops.py`: `test_purge_smoke_full_delete_with_kept_pictures_only`: smoke account with an icon and one kept → returned in the full list.
  - `test_hard_delete_photos.py`: `test_hard_delete_removes_every_kept_picture`: two kept → no objects under `{user_id}/avatar/`, and no `user_avatars` rows.
  - `test_manage_cli.py`:
    - `test_avatars_missing_lists_and_exits_1` (one row's object removed from the bucket → prints `missing=1` and `avatar <user_id> <row_id>`, exit 1);
    - `test_avatars_missing_forget_removes_only_gone_rows` (exit 0 after; the other row stays; the pointer cleared if it was in use; `missing_since` ignored: the operator has looked).
- [ ] **Step 2: Run, see them fail.** `.venv/bin/pytest tests/integration/test_backup_verify.py tests/integration/test_admin_ops.py tests/integration/test_hard_delete_photos.py tests/integration/test_manage_cli.py -q -k "kept or avatars_missing"`.
- [ ] **Step 3: Implement.**
  - `verify_photo_sample` iterates `user_avatars` (joined to not-deleted users), not `users.avatar_s3_key`. Failures are named `avatar <user_id> <row_id>: <reason>`.
  - `referenced_keys` adds `user_avatars.s3_key` for not-deleted users.
  - `has_photo_or_avatar_rows` checks `user_avatars`.
  - `purge_smoke` adds `exists().where(UserAvatar.user_id == User.id)` to the full-delete test.
  - The `avatars missing` command group follows `photos missing`'s style: never print whole keys.
  - Runbook: say to run `avatars missing` when a drill or storage move fails on `avatar …`, **never** during a storage move or restore, and that a storage move or restore must bring the photos back **before** the app goes live (§ B-Storage, § B7).
- [ ] **Step 4: Run again: pass.**
- [ ] **Step 5: Commit** `feat(avatars): backups, drill, smoke purge and avatars missing count kept pictures (row 94)`.

### Task 4: the profile screen

**Files:**
- Modify: `apps/web/src/lib/api.ts` (types and calls), `apps/web/src/app/profile/page.tsx`, `apps/web/src/app/globals.css` (thumbnail row; theme variables only)
- Test: `apps/web/src/app/profile/__tests__/page.test.tsx`

**Interfaces:**
- Consumes: Task 2's HTTP API.
- Produces:
  - `type KeptAvatar = { id: string; created_at: string; in_use: boolean }`
  - `api.auth.keptAvatars(): Promise<KeptAvatar[]>`
  - `api.auth.keptAvatar(id): Promise<Blob>`
  - `api.auth.useKeptAvatar(id): Promise<UserProfile>`
  - `api.auth.deleteKeptAvatar(id): Promise<UserProfile>`

- [ ] **Step 1: Failing tests** (mocks as in the file):
  - `shows kept pictures, the one in use pressed`: two kept → two buttons named `Use this picture` (the in-use one has `aria-pressed="true"`).
  - `tap a kept picture uses it`: → `useKeptAvatar(id)`, then `refreshUser`.
  - `✕ asks, then deletes`: `window.confirm` mocked true; the button named `Delete this picture` → confirm text exactly `Delete this picture? It can't be brought back.`, then `deleteKeptAvatar(id)`, then the list reloads. If confirm is false → not called.
  - `sixth upload explains the limit`: `uploadAvatar` rejects `ApiError` 409 code `avatar_limit` → text `You have 5 pictures. Delete one to upload another.`
  - `no row when nothing is kept`: an empty list → no `Use this picture` buttons.
- [ ] **Step 2: Run, see them fail.** `cd apps/web && npx jest src/app/profile`.
- [ ] **Step 3: Implement.**
  - Load the list on mount and after every upload, use, delete and icon change.
  - Each thumbnail gets an object URL from `keptAvatar(id)`. Revoke them on change and unmount.
  - A thumbnail whose fetch fails (404) reloads the list, because the server has already removed the row.
  - Reuse the `Avatar` component at 48 px.
  - `iconErrorMessage` handles `avatar_limit`.
- [ ] **Step 4: Run again: pass.** `npx jest src/app/profile`, then `make typecheck` and `make lint`.
- [ ] **Step 5: Commit** `feat(web): pick a kept profile picture again, or delete it (row 94)`.

### Task 5: docs, full checks, PR

- [ ] **Step 1:** Update the docs, then commit (`docs(avatars): row 94`):
  - `design/02-data-model.md`: the `user_avatars` table, and the pointer note on `users`.
  - `design/03-api-surface.md`: the five routes and the changed behaviour of `PATCH /me` and `DELETE /me/avatar`.
  - `design/08-security-privacy.md`, wherever avatars are described: kept pictures are owner only and encrypted per picture.
  - Tracker row 94: built.
- [ ] **Step 2:** `make test-all`. Expected: "All checks passed."
- [ ] **Step 3:** The dev-stack check: `make up`, `make migrate` (reaches 0043), `make down`, `make up`, `make test-smoke`, `make down`.
- [ ] **Step 4:** One fresh whole-branch review, then fix what it finds.
- [ ] **Step 5:** PR → CI green → merge → backup (`umask 077`) → `40-update.sh`. Then check on the NUC:
  - `user_avatars` holds each existing picture;
  - Andrew's profile still shows his picture;
  - `manage.py photos verify` passes.
