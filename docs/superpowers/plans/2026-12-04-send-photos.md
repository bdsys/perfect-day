# Send Photos to Another Parent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A diary's owner or editor sends up to 20 photos from an entry to one other parent through a sign-in-first link. The photos land, re-made without location, in that parent's "Shared with you" box. From there they can be downloaded, deleted, or added to a diary.

**Architecture:**
- A `photo_shares` row (with its items) sits behind a `public_links` row of a new kind, `photo_share`.
- A signed-in claim locks the share, checks that it is still valid, and makes one `received_photos` row per photo still on the entry. It then queues a Celery copy job per row.
- The job decrypts the sender's original, re-makes it with `reencode_guest_photo` (falling back to the display copy), and stores it with `ingest_photo` as a `Photo` owned by the recipient (`source='shared'`).
- Adding to a diary makes the diary owner's copy, as `guest_photos.add_to_entry` does.

**Tech Stack:** FastAPI, SQLAlchemy 2 async, Alembic, Celery with Redis, Pillow, Next.js (App Router), Jest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-04-send-photos-design.md`

## Global Constraints

- **Copy, verbatim:**
  - signed out: "{name} sent you {n} photos. To see them, please sign in. We keep children's photos private." (`{n}` = 1 gives "1 photo");
  - after a claim, to anyone: "These photos were already opened.";
  - dead link: "This link isn't working any more.";
  - the sender's own link: "This is your link. Send it to the person you want to have these photos.";
  - partial: "{k} of {n} photos; the sender removed {n-k}.";
  - none left: "These photos aren't available any more.";
  - box full: "Your Shared with you box is full. Add or delete some photos first.";
  - sender's status: "Not opened yet", "Opened by {name} on {d MMM}".
- **Limits:** 20 photos per link. Open share links at once: Free 3, Plus 20, Family 20, on the diary owner's plan, counted across the owner's diaries. At most 500 photos in one account's Shared-with-you box (rows in `processing` or `ready`).
- **Life:** a link works for 7 days from creation and for one claim. It stops if it is turned off, if the entry or diary is deleted, if the diary owner is being deleted or is blocked, or if the sender is being deleted or is blocked, is no longer the owner or an editor, or is an editor while the owner is not on `family`.
- **Who can send:** the owner and editors (the same check as photo requests, `_require_manager`). Viewers can't.
- **Before sign-in, nothing else is shown:** no image, thumbnail, entry text, diary name or place. Only the sender's display name (`ensure_owner_display_name` pattern), the count and the state.
- **The copy:** re-made with no EXIF, XMP or GPS; `lat`/`lon` NULL; `taken_at` kept; encrypted with its own DEK under the recipient.
- **Re-encodes** run under the existing Redis lock `guest-photo-reencode`, one at a time.
- **Logs:** ids, counts and error classes only (row 78).
- **Migration:** `0030_photo_shares`. `diary_photos` is deprecated: don't write to it.

## Review Focus

1. Two accounts claim the same link at the same moment: exactly one gets the photos, and the other sees "already opened". (Task 3 test.)
2. A ticked photo is taken off the entry, or deleted, before the link is opened: it isn't sent, and the partial count is right. (Task 3 test.)
3. The sender's original carries GPS EXIF: the recipient's copy has no GPS in its bytes, and `lat`/`lon` are NULL. (Task 4 test.)
4. An editor who made a link is removed from the diary, or the owner drops from Family: the link is dead. (Task 3 test.)
5. The recipient's box holds 500 photos: the claim is refused, and the link stays unclaimed for later. (Task 3 test.)

---

### Task 1: Tables, limits and kinds

**Files:**
- Create: `apps/api/alembic/versions/0030_photo_shares.py`
- Modify:
  - `apps/api/app/models/__init__.py` (new `PhotoShare`, `PhotoShareItem`, `ReceivedPhoto`; `PublicLink` kind check; `Photo` source check);
  - `apps/api/app/services/public_links.py` (`LinkKind`);
  - `apps/api/app/services/tier.py` (`LimitSource` `"photo_share"`, `PlanLimits.open_photo_shares`);
  - `apps/api/app/services/photo_ingest.py` (`source` Literal gains `"shared"`);
  - `COMPETITION.md` (a row for open share links per plan).
- Test: `apps/api/tests/integration/test_migration_0030.py`, `apps/api/tests/unit/test_tier.py` (add a case)

**Interfaces:**
- Produces:
  - `PhotoShare`: `id`, `diary_id` (CASCADE), `entry_id` (SET NULL), `created_by_user_id` (SET NULL), `expires_at`, `claimed_by_user_id` (SET NULL), `claimed_at`, timestamps.
  - `PhotoShareItem`: `share_id` (CASCADE) and `photo_id` (SET NULL), with PK `(share_id, position)`; `position` is an int.
  - `ReceivedPhoto`: `id`, `user_id` (CASCADE), `share_id` (SET NULL), `source_photo_id` (SET NULL), `photo_id` (CASCADE, nullable while processing), `from_name`, `status` ∈ `processing`|`ready`|`failed`, `attempts` int (default 0), `received_at`.
  - Indexes: `ix_received_photos_user_id_status`, `ix_photo_shares_diary_id`.
  - `PLAN_LIMITS[t].open_photo_shares`: free 3, plus 20, family 20.

- [ ] **Step 1: Write the failing tests.**
  - `test_migration_0030.py::test_upgrade_creates_share_tables_and_downgrade_is_clean`: follow `test_migration_0026.py`. Assert that the three tables exist, that `public_links` accepts kind `photo_share`, and that `photos` accepts source `shared`. After the downgrade, the tables are gone and the old checks are back.
  - `test_tier.py`: `assert [PLAN_LIMITS[t].open_photo_shares for t in ("free","plus","family")] == [3, 20, 20]`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_migration_0030.py tests/unit/test_tier.py -q`. Expected: FAIL (no migration, no attribute).
- [ ] **Step 3: Implement** the models, the migration, and the Literal and limit changes. Add the `COMPETITION.md` row next to the photo-request row.
- [ ] **Step 4: Run** the Step 2 command, plus `tests/integration/test_migration_0026.py tests/integration/test_migration_0029.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(shares): tables, link kind, photo source and plan limits (row 72)`.

### Task 2: Sending: make, list and turn off share links

**Files:**
- Create: `apps/api/app/services/photo_shares.py`, `apps/api/app/routers/v1/photo_shares.py`; register the router in `app/main.py` with prefix `/v1`.
- Test: `apps/api/tests/integration/test_photo_shares_send.py`

**Interfaces:**
- Consumes: Task 1 models; `create_link`, `revoke_links`, `link_token`, `ensure_owner_display_name` (`services/public_links.py`); `ensure_diary_writable`.
- Produces:
  - `POST /v1/entries/{entry_id}/photo-shares`, body `{"photo_ids": [uuid, ...]}` (1–20, distinct, each attached to this entry through `entry_photos`, none deleted). Returns 201 `PhotoShareOut`.
  - `GET /v1/entries/{entry_id}/photo-shares` → `list[PhotoShareOut]`: links made in the last 7 days, newest first, opened ones included.
  - `DELETE /v1/photo-shares/{share_id}` → 204 (`revoke_links` kind `photo_share`).
  - `PhotoShareOut`: `id`, `url_token: str | None` (None once it is opened or turned off), `photo_count`, `expires_at`, `state` ∈ `open`|`opened`|`off`|`expired`, `opened_by_name: str | None`, `opened_at`.
  - `async def ensure_photo_share_allowed(db, diary: Diary, now: datetime) -> None`: raises the tier 403 (`LimitSource "photo_share"`) when the owner's open, unexpired, unclaimed links across their diaries are at `open_photo_shares`.
  - `async def sender_can_send(db, share: PhotoShare) -> bool`: Task 3 uses it. It is true when the creator's account is active (`deletion_state == "active"`, not blocked) and the creator is the diary owner, or an editor while the owner's tier is `family`.

- [ ] **Step 1: Write the failing tests** in `test_photo_shares_send.py`, using the `register`, `make_shared_diary`, `invite` and `accept` helpers, and `make_photo`/`make_entry_photo`:
  - `test_owner_sends_two_photos_and_gets_a_link`: 201, `state == "open"`, `photo_count == 2`, and a `public_links` row of kind `photo_share`.
  - `test_editor_on_family_can_send` / `test_viewer_cannot_send` (403).
  - `test_a_photo_not_on_the_entry_is_refused` (422 `photo_not_on_entry`); `test_twenty_one_photos_are_refused` (422); `test_no_photos_is_refused` (422).
  - `test_free_owner_has_three_open_links`: the fourth gives 403 with `detail.limit == "photo_share"`. Turning one off allows another.
  - `test_turning_off_hides_the_token`: `state == "off"`, `url_token is None`.
  - `test_list_shows_opened_by_name`: set `claimed_by_user_id` and `claimed_at` directly. Then `state == "opened"` and `opened_by_name` equals the claimer's display name.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_photo_shares_send.py -q`. Expected: FAIL (404 routes).
- [ ] **Step 3: Implement** the service and router as in the Interfaces. Follow `routers/v1/photo_requests.py` for role checks, `ensure_owner_display_name` and link creation.
- [ ] **Step 4: Run** the Step 2 command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(shares): send photos from an entry through a one-person link (row 72)`.

### Task 3: The link page's data and the claim

**Files:**
- Modify: `apps/api/app/routers/v1/public.py` (`read_public_page` handles kind `photo_share`), `apps/api/app/services/photo_shares.py`, `apps/api/app/routers/v1/photo_shares.py`
- Test: `apps/api/tests/integration/test_photo_shares_claim.py`

**Interfaces:**
- Consumes: `sender_can_send` (Task 2).
- Produces:
  - `GET /v1/public/{token}` for a share: `{"kind": "photo_share", "photo_share": {"shared_by": str, "photo_count": int, "state": "open"|"opened"}}`. This has the public rate limit and headers. A dead share (expired, off, entry deleted, sender can't send) answers 404 `link_inactive`, like every other dead link.
  - `POST /v1/photo-shares/claim`, body `{"token": str}`, signed in. The token goes in the body so it never appears in an access-log path. Returns 200 `{"received": k, "of": n}`. The errors:
    - 404 `link_inactive`;
    - 409 `already_opened`;
    - 409 `own_link` (the caller made it);
    - 409 `nothing_left` (k == 0, and nothing is claimed);
    - 409 `box_full` (the caller's processing and ready rows plus k would pass 500; nothing is claimed).
  - On success: the share row is locked (`with_for_update`), `claimed_by_user_id` and `claimed_at` are set, and one `ReceivedPhoto(status="processing", from_name=<sender display name>, source_photo_id=…)` is added per item still on the entry and not deleted. After commit, `queue_shared_photo(received_id)` is called for each.
  - `queue_shared_photo(received_photo_id)` (Task 4). In this task, patch it in tests.

- [ ] **Step 1: Write the failing tests** in `test_photo_shares_claim.py`:
  - `test_signed_out_page_shows_name_count_and_nothing_else`: the JSON keys are exactly `{"kind","photo_share"}` and `{"shared_by","photo_count","state"}`.
  - `test_first_account_gets_the_photos`: 200 `{"received": 2, "of": 2}`, two `processing` rows for the claimer, and the queue called twice.
  - `test_a_second_account_sees_already_opened`: 409 `already_opened`. The public page shows `state == "opened"`.
  - `test_two_claims_at_once_give_the_photos_to_one`: two `asyncio.gather` claims from different users on separate sessions. Exactly one 200 and one 409, and only one user has rows. (Review Focus 1.)
  - `test_the_sender_cannot_claim_their_own_link` (409 `own_link`; still claimable after).
  - `test_a_photo_taken_off_the_entry_is_not_sent` and `test_a_deleted_photo_is_not_sent`: `{"received": 1, "of": 2}`. (Review Focus 2.)
  - `test_none_left_claims_nothing`: 409 `nothing_left`, and `claimed_at` is still None.
  - `test_a_deleted_entry_kills_the_link` (404 on page and claim).
  - `test_an_expired_link_is_dead` (set `expires_at` in the past).
  - `test_a_removed_editors_link_is_dead` and `test_an_editors_link_dies_when_the_owner_leaves_family`. (Review Focus 4.)
  - `test_a_full_box_refuses_and_leaves_the_link_open`: insert 499 `ready` rows for the claimer and send 2. That gives 409 `box_full`, `claimed_at` None, and the claim works after deleting 10 rows. (Review Focus 5.)
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_photo_shares_claim.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `async def claim_share(db, token: str, user: User) -> tuple[int, int, list[uuid.UUID]]` in `photo_shares.py`, plus the route and the public-page branch.
- [ ] **Step 4: Run** the Step 2 command and `tests/integration/test_public_links.py tests/integration/test_public_rate_limit.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(shares): sign-in-first link page and one-person claim (row 72)`.

### Task 4: Making the recipient's copy

**Files:**
- Create: `apps/api/app/workers/shared_photos.py`
- Modify:
  - `apps/api/app/workers/beat_tasks.py` (`sweep_guest_photos` also calls `sweep_received_photos`);
  - `apps/api/app/workers/celery_app.py` (task routing/imports, if the module list needs it);
  - `apps/api/app/services/photo_shares.py` (`sweep_received_photos`).
- Test: `apps/api/tests/integration/test_shared_photo_copy.py`

**Interfaces:**
- Produces:
  - `queue_shared_photo(received_photo_id: uuid.UUID | str) -> None`.
  - The Celery task `app.workers.shared_photos.copy_shared_photo`, which runs `async def copy_shared_photo_now(received_photo_id: uuid.UUID) -> None`. It takes the lock `REENCODE_LOCK_KEY` from `workers/guest_photos.py` (`ReencodeBusy` → retry in 5 s, as there).
  - The copy:
    1. Load the source `Photo`. Decrypt its original with `unwrap_dek(photo.dek_ciphertext, photo.user_id)` and `decrypt_stream(..., PURPOSE_FULL)`.
    2. `reencode_guest_photo(data)`. On `UnsupportedPhoto`/`ValueError`, fall back to the decrypted display copy (`PURPOSE_DISPLAY`), also passed through `reencode_guest_photo`.
    3. `ingest_photo(db, owner=recipient, data=jpeg, source="shared", taken_at_fallback=<source taken_at>)`, then set the row's `photo_id` and `status="ready"`.
    4. A source photo that is gone or doesn't decrypt → `status="failed"`.
  - `async def sweep_received_photos(db, now=None) -> dict[str, int]`: re-queue `processing` rows older than 15 minutes with `attempts < 3`, and mark the rest `failed`.

- [ ] **Step 1: Write the failing tests:**
  - `test_copy_belongs_to_the_recipient_and_has_no_location`: the source made with `make_photo` from a JPEG carrying GPS EXIF (build it with Pillow's `piexif`-free `Image.Exif()` GPS IFD). After `copy_shared_photo_now`: the row is `ready`, `Photo.user_id == recipient.id`, `source == "shared"`, `lat is None and lon is None`, and the decrypted bytes have no GPS IFD (`Image.open(...).getexif().get_ifd(0x8825) == {}`). (Review Focus 3.)
  - `test_taken_at_is_kept`.
  - `test_a_missing_source_marks_failed`.
  - `test_an_unsupported_original_falls_back_to_the_display_copy` (patch `reencode_guest_photo` to raise once).
  - `test_the_sweep_requeues_stuck_rows_then_gives_up`.
  - `test_deleting_the_senders_photo_later_keeps_the_copy`: after `ready`, soft-delete the source and hard-delete its row. The recipient's `Photo` and row remain.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_shared_photo_copy.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the worker and the sweep step, following `workers/guest_photos.py` (`_count_attempt`, the lock, `_Unusable`).
- [ ] **Step 4: Run** the Step 2 command and `tests/integration/test_guest_photo_review.py tests/unit/test_worker_imports_smoke.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(shares): make the recipient's own copy without location (row 72)`.

### Task 5: Shared with you: list, delete, add to a diary

**Files:**
- Modify:
  - `apps/api/app/services/photo_shares.py`, `apps/api/app/routers/v1/photo_shares.py`;
  - `apps/api/app/routers/v1/photos.py`: `GET /v1/photos` leaves out photos that have a `received_photos` row.
- Test: `apps/api/tests/integration/test_shared_with_you.py`

**Interfaces:**
- Produces:
  - `GET /v1/received-photos` → `list[ReceivedPhotoOut]` (`id`, `status`, `from_name`, `received_at`, `photo_id`, `taken_at`), newest first, the caller's only. Images come through the existing `GET /v1/photos/{photo_id}?kind=thumb|full`, since the recipient owns the photo.
  - `DELETE /v1/received-photos/{id}` → 204. Deletes the recipient's `Photo` (the same soft-delete and object path as `DELETE /v1/photos/{id}`) and the row.
  - `POST /v1/received-photos/{id}/add`, body `{"diary_id": uuid, "entry_id": uuid | null, "entry_date": date | null}` (exactly one). The caller must be the owner or an editor of the diary, and the diary must be writable.
    - It makes the diary owner's copy with `ingest_photo(owner=<diary owner>, data=<recipient's display bytes>, source="shared")` after `ensure_photo_room(db, entry.id, owner)`.
    - It attaches the copy through `entry_photos`, then deletes the recipient's photo and row.
    - Returns `{"entry_id": …, "photo_id": …}`.
    - 409 `not_ready` unless the row is `ready`.

- [ ] **Step 1: Write the failing tests:**
  - `test_list_shows_only_my_photos`.
  - `test_received_photos_are_not_in_the_library`.
  - `test_delete_removes_my_copy`.
  - `test_add_to_my_entry_makes_the_diary_owners_copy`: on a diary where the recipient is an editor and the owner is on Family, the new photo's `user_id` is the owner, it is attached to the entry, and the row is gone.
  - `test_add_to_a_new_entry_for_a_day`.
  - `test_add_respects_photos_per_entry_on_free` (403 `photo` limit).
  - `test_a_viewer_cannot_add`.
  - `test_deleting_my_account_deletes_my_received_photos`: use the account hard-delete helper (`mark_due_for_hard_delete`, then the purge job).
- [ ] **Step 2: Run** `.venv/bin/pytest tests/integration/test_shared_with_you.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the Step 2 command and `tests/integration/test_photos*.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(shares): Shared with you, and adding a photo to a diary (row 72)`.

### Task 6: The web

**Files:**
- Create:
  - `apps/web/src/app/s/[token]/page.tsx` (client component);
  - `apps/web/src/app/s/[token]/layout.tsx` (server). It exports `metadata = { title: 'Perfect Day', robots: { index: false, follow: false }, referrer: 'no-referrer' }`, since a client page can't export metadata. Chat-app previews get no name or count.
  - `apps/web/src/app/shared/page.tsx` (Shared with you);
  - `apps/web/src/components/SendPhotos.tsx` (used on the entry page).
- Modify:
  - `apps/web/src/lib/api.ts` (types and calls for Tasks 2, 3 and 5; `publicApi` gains the `photo_share` kind);
  - `apps/web/src/app/entries/[entryId]/page.tsx` (owner and editor see "Send photos");
  - `apps/web/src/components/AppHeader.tsx` (menu item "Shared with you" → `/shared`).
- Test:
  - `apps/web/src/app/s/__tests__/page.test.tsx`;
  - `apps/web/src/app/shared/__tests__/page.test.tsx`;
  - `apps/web/src/components/__tests__/SendPhotos.test.tsx`;
  - `AppHeader.test.tsx` (the new item).

**Interfaces:**
- Consumes: the API in Tasks 2, 3 and 5.
- `/s/[token]`:
  - **Signed out:** the Global Constraints copy, with links `Sign in` → `/login?next=/s/{token}` and `Create an account` → `/register?next=/s/{token}`. The metadata comes from the layout above.
  - **Signed in:** it POSTs the claim on load, then sends a 200 to `/shared` with the partial message when `received < of`, and shows the copy for each error code.
- `/shared`: a grid of thumbnails, each with "Download", "Delete", and "Add to a diary" (a diary picker of diaries the user can edit, then entry for that day or "New entry for that day"). A `processing` item shows "Getting ready…".
- `SendPhotos`: a "Send photos" button opens a tick-list of the entry's photos (20 at most), then "Make link" and a copyable URL `${origin}/s/${url_token}`. Each sent link shows its status line and a "Turn off" button while it is open.

- [ ] **Step 1: Write the failing Jest tests:**
  - **`/s`:**
    - `signed_out_shows_name_count_and_sign_in`: the text is exact and no `img` appears.
    - `signed_in_claims_and_goes_to_shared`.
    - `already_opened_text`, `own_link_text`, `inactive_text`, `box_full_text`.
    - `one_photo_is_singular`.
  - **`/shared`:** `lists_and_deletes`, `add_to_a_diary_sends_entry_or_date`, `processing_shows_getting_ready`.
  - **`SendPhotos`:** `more_than_twenty_cannot_be_ticked`, `makes_link_and_shows_copy_url`, `shows_opened_by`, `turn_off`.
  - **`AppHeader`:** `has_shared_with_you`.
- [ ] **Step 2: Run** `cd apps/web && npx jest src/app/s src/app/shared src/components/__tests__/SendPhotos.test.tsx src/components/__tests__/AppHeader.test.tsx`. Expected: FAIL.
- [ ] **Step 3: Implement.** Follow `app/invite/[token]/page.tsx` for the sign-in-then-act pattern, and the guest-photos review page for the add step.
- [ ] **Step 4: Run** the Step 2 command, then `npx tsc --noEmit -p . && npx eslint src`. Expected: PASS, no errors.
- [ ] **Step 5: Commit** `feat(web): send photos, the sign-in-first link page, and Shared with you (row 72)`.

### Task 7: End to end, and the written record

**Files:**
- Create: `apps/web/e2e/send-photos.spec.ts`
- Modify:
  - `design/00-vision.md`: the second goal in Andrew's words ("We should make an attempt to keep them in our ecosystem by having it live in their account"), and the share link added to point 3's link-only pages (sign in first, one person, nothing shown before sign-in);
  - `POC_PHASE2_TODO.md`: row 72 says "built on `feat/row-72-send-photos`, not deployed".

- [ ] **Step 1: Write the e2e spec** `send-photos.spec.ts`. Follow `guest-photos.spec.ts` for seeding a photo on an entry.
  1. The owner sends 2 photos and copies the link.
  2. A fresh browser context opens it and sees the sign-in copy and no `img`.
  3. That context registers through the link, lands on `/shared`, and sees 2 items once they are ready.
  4. A third context, registered and opening the link, sees "These photos were already opened."
  5. The owner's entry shows "Opened by".
- [ ] **Step 2: Run** `/tmp/claude-1000/s/122652508866/scratchpad/e2e.sh e2e/send-photos.spec.ts` (the session's e2e helper, which mirrors `make test-e2e` for one spec). Expected: PASS. This is the acceptance test of Tasks 2–6 together. A failure is a bug in them: debug it, don't loosen the spec.
- [ ] **Step 3: Edit** the vision page and the tracker as above.
- [ ] **Step 4: Run** `git diff --check` and the Step 2 command. Expected: no output, then PASS.
- [ ] **Step 5: Commit** `test(e2e): send photos end to end; docs: vision and tracker for row 72`.
