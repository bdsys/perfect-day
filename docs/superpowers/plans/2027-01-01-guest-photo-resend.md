# Guest photo resend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:test-driven-development for every task. Steps use checkbox syntax.

**Goal:** a guest's cut-off photo arrives by itself, and only once.

**Architecture:** an `X-Upload-Id` header kept on `guest_photos`, looked up before the body is judged and again under the diary's lock. The page resends with the signed-in queue's rules.

**Tech Stack:** FastAPI, SQLAlchemy, Alembic, Next.js, Jest, Playwright.

**Spec:** `docs/superpowers/specs/2027-01-01-guest-photo-resend-design.md`

## Global Constraints

- Migration `0088`, `down_revision = "0087"`, additive, in the style of `0087_comment_replies.py`.
- Copy, exactly: "Connection lost. Sending photo 2 of 3 again…" and `UPLOAD_INTERRUPTED` from `photoUploadQueue.ts`. No code or status number ever reaches the screen.
- Reuse `RETRY_PAUSES_MS`, `RETURN_PAUSE_MS`, `UPLOAD_INTERRUPTED`, and export `isInterrupted` and `newUploadId` from `photoUploadQueue.ts`. No second copy of any of them.
- Comments say why, in plain words, like the code around them.

## Review Focus

- The first copy is still being stored when the repeat arrives.
- The repeat arrives when the sender has just used the last of 20 places.
- The link closes between the cut-off and the repeat.
- The page is left, or the component goes, while it waits: no timer or listener stays behind.
- The phone goes offline and comes back several times within one photo.

### Task 1: the server

**Files:** `apps/api/alembic/versions/0088_guest_upload_id.py` (new); `apps/api/app/models/__init__.py` (`GuestPhoto`); `apps/api/app/services/guest_photos.py` (`store_upload`); `apps/api/app/routers/v1/public.py` (`public_photo_upload`); `design/02-data-model.md` § `guest_photos`; the guest upload in `design/03-api-surface.md`. Test: `apps/api/tests/integration/test_public_guest_photos.py`.

**Interfaces, produces:** `GuestPhoto.upload_id: uuid.UUID | None`, unique index `uq_guest_photos_sender_upload` on `(sender_id, upload_id)`; `guest_photos.photo_of_upload(db, sender_id, upload_id) -> GuestPhoto | None`; `store_upload(..., upload_id: uuid.UUID | None = None) -> tuple[GuestPhoto, bool]`, the flag true when it is new.

- [ ] Write these tests and see them fail for the right reason:
  - the same id twice: both 201, same photo id, one row, the same stored objects, queued once
  - an empty body: 415 before, 201 with that photo after; nothing stored by asking
  - the repeat at the sender's cap of 20 is 201, not `sender_full`; a new id there is still refused
  - two at once with one id: one row, one object, same answer (see `test_concurrent_last_slot`)
  - another sender with the same id gets a photo of their own
  - a malformed id is 422, and no id works as today
- [ ] Implement. The lookup comes after the body is read and before `detect_mime`; the second lookup is under the lock in `store_upload`, before `_check_caps`, and deletes the object that is not needed. Queue the worker only for a new photo. Extend both docstrings.
- [ ] Run that file and `test_guest_photo_review.py`; then ruff and mypy. Commit.

### Task 2: the page

**Files:** `apps/web/src/components/GuestPhotoUpload.tsx`; `apps/web/src/lib/photoUploadQueue.ts` (two exports); `apps/web/src/lib/guestPhotoErrors.ts`. Test: `apps/web/src/components/__tests__/GuestPhotoUpload.test.tsx`.

- [ ] Write these tests, with fake timers, and see them fail:
  - a dropped connection, then an empty ask (415), then the photo again, all with one id; each picked photo has its own id
  - the answer was lost: the ask finds it and the photo is not sent again
  - offline: nothing is sent, however long, until `online`; no try is used up
  - not on screen: the same, until it is visible
  - five tries used up: `UPLOAD_INTERRUPTED` with the file's name, and the next photo gets one try
  - a photo that gets through gives the five tries back
  - a 503 without the code `busy`, and a 502, count as cut off; 415 and 413 don't
  - the status line while waiting
  - `beforeunload` is stopped while sending and not after
  - unmounting while it waits: nothing more is sent
- [ ] Implement. Commit.

### Task 3: a real browser

**Files:** `apps/web/e2e/guest-photos.spec.ts`.

- [ ] One test: `page.route` drops the answer of the first upload after the API has stored it (`route.fetch()`, then `route.abort()`); the guest sees one photo and the owner's inbox has one. Type check and lint only; the lead runs it with the full run. Commit.
