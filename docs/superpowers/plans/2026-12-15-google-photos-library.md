# Google Photos on the Photos page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Google Photos button next to "Upload photos" on `/photos` that copies picks into the library, attached to no entry, with the same experience as picking from an entry.

**Architecture:** One import, which may belong to no entry: `photo_imports.entry_id` becomes nullable; new `POST`/`GET /v1/photo-imports` start and list library imports; the worker skips every entry step when `entry_id` is null. The web reuses `GooglePhotosPick`, `PhotoImportNotice` and `/google-photos/open`, each taught an "no entry means library" mode.

**Tech Stack:** FastAPI, async SQLAlchemy, Alembic, Celery worker, Next.js 16, Jest, pytest with testcontainers.

**Spec:** `docs/superpowers/specs/2026-12-15-google-photos-library-design.md`

## Global Constraints

- Pick size for a library import: `MAX_PICK` (50). No plan limit is checked or counted for a library import.
- Errors from `POST /v1/photo-imports` are the entry route's: `photos_not_connected` 409, `google_photos_not_enabled` 503, `google_unavailable` 503, `google_error` 502, `queue_unavailable` 503.
- Responses never carry Google tokens or media URLs (as today).
- The button on `/photos` sits right next to "Upload photos" (Andrew). Label: "Add from Google Photos" (Claude's call).
- Not connected: "Connect Google Photos", returning to `/photos`.
- Existing entry imports behave exactly as before.

## Review Focus

1. **Picking photos already in the library:** no second copy, and the result must not say "No photos were picked". A library import counts a pick already in the library as added (it is in the library, which is what was asked). Test in Task 2.
2. **Entry and library lists stay apart:** `GET /v1/entries/{id}/photo-imports` never returns a library import, and `GET /v1/photo-imports` never returns an entry import. Test in Task 1.
3. **Another user's library import:** not listed, not readable, not cancellable (404). Test in Task 1.
4. **Free plan:** a library import of 3 photos on Free copies all 3 (the per-entry cap does not apply). Test in Task 2.
5. **`/google-photos/open?library=1`** must not say "This link doesn't say which entry". Test in Task 3.

---

### Task 1: Library imports in the API

**Files:**
- Create: `apps/api/alembic/versions/0036_library_photo_imports.py` (revision `"0036"`, down `"0035"`: `entry_id` nullable; downgrade deletes rows with null `entry_id`, then sets NOT NULL)
- Modify: `apps/api/app/models/__init__.py` (`PhotoImport.entry_id: Mapped[uuid.UUID | None]`, `nullable=True`)
- Modify: `apps/api/app/routers/v1/photo_imports.py`
- Test: `apps/api/tests/integration/test_photo_imports.py`

**Interfaces:**
- Produces: `POST /v1/photo-imports` → 201 `PhotoImportCreated`; `GET /v1/photo-imports` → `list[PhotoImportOut]` (caller's own, `entry_id IS NULL`, not dismissed, newest first); `PhotoImportOut.entry_id: uuid.UUID | None`.
- Internal: `async def _start_import(user: User, db: AsyncSession, entry_id: uuid.UUID | None, max_items: int) -> PhotoImportCreated` holds everything from `_picker_access_token` to the return, shared by both create routes.

- [ ] **Step 1: Write the failing tests** (helper `_connected_user(client, db_session, prefix, tier="free")` registers, sets the tier, calls `_connect_photos`, returns auth)

```python
async def test_library_import_starts_without_an_entry(client, db_session):
    auth = await _connected_user(client, db_session, "pi-lib-create")
    fake = FakeGoogle()
    with _google(fake), patch("app.workers.tasks.process_photo_import.apply_async") as queued:
        r = await client.post("/v1/photo-imports", headers=auth)
    assert r.status_code == 201, r.text
    assert set(r.json()) == {"id", "picker_uri", "status"}
    assert fake.max_items == [50]
    queued.assert_called_once()
    row = await _import_row(db_session, r.json()["id"])
    assert row.entry_id is None and row.status == "waiting"

async def test_library_import_not_connected_returns_409(client, db_session): ...  # register only; 409 photos_not_connected

async def test_library_and_entry_import_lists_stay_apart(client, db_session):
    # one entry import (_start) and one library import (POST /v1/photo-imports) for the same user
    # GET /v1/photo-imports -> only the library one, entry_id None
    # GET /v1/entries/{id}/photo-imports -> only the entry one

async def test_library_import_is_private_to_its_user(client, db_session):
    # user B: GET /v1/photo-imports -> []; GET, cancel, dismiss on A's import id -> 404
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/api && pytest tests/integration/test_photo_imports.py -k "library" -v`
Expected: FAIL (404 on `POST /v1/photo-imports`)

- [ ] **Step 3: Implement** the migration, the model change, `_start_import`, both new routes, and `PhotoImportOut.entry_id` optional. The entry route keeps its checks (`_get_entry_or_404` with `require_editor`, `ensure_diary_writable`, `ensure_photo_room`, room) and passes `min(MAX_PICK, room)`; the library route passes `MAX_PICK`. Module docstring: "onto an entry, or into the library (row 110)".

- [ ] **Step 4: Run the file**

Run: `cd apps/api && pytest tests/integration/test_photo_imports.py tests/integration/test_photo_imports_schema.py -v`
Expected: all pass, the 33 existing tests unchanged.

- [ ] **Step 5: Commit** `feat(api): Google Photos imports into the library, with no entry (row 110)`

### Task 2: The worker copies library imports

**Files:**
- Modify: `apps/api/app/workers/photo_imports.py` (copy pass, around lines 240-345)
- Test: `apps/api/tests/integration/test_photo_imports.py`

**Interfaces:**
- Consumes: Task 1's null `entry_id`.

- [ ] **Step 1: Write the failing tests**

```python
async def test_library_import_copies_into_library_only(client, db_session):
    # Free plan, 3 photos + 1 video picked via a library import; _run_worker
    # row.status == "done", row.added_count == 3, row.skipped_videos == 1
    # 3 Photo rows for the user with source "google_photos"; no EntryPhoto rows at all
    # location mock (from _run_worker) not called

async def test_library_import_counts_a_photo_already_in_the_library(client, db_session):
    # run one library import of item A; then a second library import picking A and B
    # second: added_count == 2, fake.downloads lists A once in total, the user has 2 photos

async def test_library_import_cancel_keeps_copied_photos(client, db_session):
    # on_download cancels after the first item; status "cancelled", 1 photo in the library
```

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/api && pytest tests/integration/test_photo_imports.py -k "library_import_copies or already_in_the_library or library_import_cancel" -v`
Expected: FAIL (the worker calls `_get_entry_or_404(None, …)` and marks the import failed)

- [ ] **Step 3: Implement** in the copy pass: `library = imp.entry_id is None`. When `library`: skip `_get_entry_or_404`, both `_entry_is_full` checks, `_can_still_edit`, `_attach`; count `imp.added_count += 1` for every photo now in the library (new copy or `_library_photo` hit); skip `queue_location_refresh`. Entry imports unchanged. Module docstring: "…onto an entry, or only into the library (row 110)".

- [ ] **Step 4: Run the import tests**

Run: `cd apps/api && pytest tests/integration/test_photo_imports.py tests/integration/test_photo_import_sweep.py -v`
Expected: all pass.

- [ ] **Step 5: Commit** `feat(worker): library imports skip the entry steps (row 110)`

### Task 3: The Photos page picks from Google Photos

**Files:**
- Modify: `apps/web/src/lib/api.ts` (`PhotoImport.entry_id: string | null`; `photoImports.createForLibrary()`, `photoImports.listForLibrary()`)
- Modify: `apps/web/src/components/GooglePhotosPick.tsx`
- Modify: `apps/web/src/components/PhotoImportNotice.tsx`
- Modify: `apps/web/src/app/google-photos/open/page.tsx`
- Modify: `apps/web/src/app/photos/page.tsx`
- Test: `apps/web/src/components/__tests__/GooglePhotosPick.test.tsx`, `apps/web/src/components/__tests__/PhotoImportNotice.test.tsx`, `apps/web/src/app/google-photos/open/__tests__/page.test.tsx`, `apps/web/src/app/photos/__tests__/page.test.tsx`

**Interfaces:**
- Consumes: Task 1's routes.
- Produces:
  - `api.photoImports.createForLibrary(): Promise<{ id: string; picker_uri: string; status: PhotoImportStatus }>` → `POST /v1/photo-imports`
  - `api.photoImports.listForLibrary(): Promise<PhotoImport[]>` → `GET /v1/photo-imports`
  - `pickerOpenPath(entryId?: string): string`: no id → `/google-photos/open?library=1`
  - `GooglePhotosPick` props: `entry?: Entry` (absent = library); everything else unchanged
  - `PhotoImportNotice` props: `entryId?: string` (absent = library)

- [ ] **Step 1: Write the failing tests**
  - `GooglePhotosPick` without `entry`: the button reads "Add from Google Photos"; a click calls `window.open("/google-photos/open?library=1", "_blank", "noopener")`; not connected → "Connect Google Photos" calls `getGoogleAuthUrl("photos", "/photos")`.
  - `PhotoImportNotice` without `entryId`: polls `listForLibrary`, never `listForEntry`; "Reconnect Google Photos" returns to `/photos`.
  - Open page with `?library=1`: calls `createForLibrary`, replaces the location with `<picker_uri>/autoclose`, never shows "doesn't say which entry"; neither `entry` nor `library` → today's message. The 409 message reads "Google Photos isn't connected yet. Close this tab and use Connect Google Photos." (both modes).
  - Photos page: "Add from Google Photos" is the element right after "Upload photos" (same parent); when the notice reports finished, `photos.listForUser` is called again.
  - Existing entry-mode tests stay as they are.

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/web && npx jest src/components/__tests__/GooglePhotosPick.test.tsx src/components/__tests__/PhotoImportNotice.test.tsx src/app/google-photos/open src/app/photos`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement.** In `GooglePhotosPick` and `PhotoImportNotice`, the return path for connect and reconnect is `/entries/${id}` with an entry, else `/photos`. On `/photos`: the two buttons in one row; `PhotoImportNotice` below them with `refreshKey`, `watching` and `onFinished` (reload the library) wired as the entry page wires them (`apps/web/src/app/entries/[entryId]/page.tsx`, `noticeKey`, `pickerOpening`, `importInFlight`).

- [ ] **Step 4: Run the web suite**

Run: `cd apps/web && npx jest && npx tsc --noEmit && npm run lint`
Expected: all pass.

- [ ] **Step 5: Commit** `feat(web): "Add from Google Photos" on the Photos page (row 110)`

### Task 4: Docs, full checks, ship

**Files:**
- Modify: `design/` doc that describes Google Photos imports (find with `grep -rln "photo_imports\|Photos Picker" design/`): one paragraph on library imports.
- Modify: `POC_PHASE2_TODO.md` row 110 status.

- [ ] **Step 1:** Update the docs; commit `docs: library imports (row 110)`.
- [ ] **Step 2:** `make test-all` in the main checkout, detached at this branch's head. Expected: "All checks passed."
- [ ] **Step 3:** Dev-stack check after it: `make up`, `make migrate` (expect `0035 -> 0036`), `make down`, `make up`, `make test-smoke` (17 passed), `make down`.
- [ ] **Step 4:** PR; CI 12/12; merge (Andrew's standing "merge and ship").
- [ ] **Step 5:** Production: dump the database first (`sudo sh -c 'umask 077; …'` into `/var/backups/perfect-day/`), then `40-update.sh`; expect migration `0035 -> 0036` and smoke 17/17; no errors in api and worker logs.
- [ ] **Step 6:** Andrew's phone checks (spec § Verify): from `/photos` on iPhone Safari and Chrome, pick 3 photos and 1 video; 3 appear in the library, "1 video skipped" shows; the same pick from an entry still lands on the entry; picking a photo already in the library makes no second copy.
