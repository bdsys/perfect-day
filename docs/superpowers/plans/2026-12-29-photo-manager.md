# Photo manager, step 1: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans, inline, one review of the whole branch at the end. Steps are checkboxes.

**Goal:** the Photos page shows the library by day, and does things to several photos at once: delete and restore, add to an entry, send to a friend.

**Architecture:** new routes in one router (`photo_library.py`) over one service (`photo_library.py`); the picker's day group becomes a shared component. One migration: a share without a diary.

**Spec:** `docs/superpowers/specs/2026-12-29-photo-manager-design.md` (approved 2026-12-29)

## Global Constraints
- The day a photo belongs to is the one it was here, not in UTC. Newest day first, "No date" last.
- Delete: all or none, at most 200. Send: at most 20, friends by name only. Erased after 30 days, by the same job.
- Another person's photo answers like one that doesn't exist. An entry hidden from somebody changes nothing they are told: no count, no "just for us".
- What somebody searches for never goes in an address. No photo id, name or entry in a log line.
- `/privacy` changes in the same release. No AI, no new company.
- Copy: "Delete 5 photos? 3 of them are on entries, and come off those too. You can restore them for 30 days."

## Review Focus
1. A scroll that starts on a photo selects nothing, and a long press doesn't also open it.
2. A photo deleted or erased in another tab while it is ticked here: the rest still works, and it says so.
3. Restoring while the nightly erasing runs: restored whole or gone, never a row without its file.
4. Two requests at once: restoring twice, or restoring and adding, can't pass the plan's limits.
5. A photo on an entry that became "Just for us" and is hidden from its uploader: neither the counts nor the warning give that away.

## Tasks

### 1. A deleted photo gives its place back (live bug)
Files: `services/photo_limits.py`, `tests/integration/test_photo_limits.py`
- [ ] Test (seen failing 2026-12-29: 403): Free, one photo on an entry; delete it; another one is accepted, 201.
- [ ] `_attached` counts live photos only.

### 2. The library says what a photo is on; delete several
Files: `services/photo_library.py`, `routers/v1/photo_library.py`, `routers/v1/photos.py`, `main.py`; `tests/integration/test_photo_library.py`
- Produces: `LibraryPhotoOut(PhotoOut)` with `entries: int`, `just_us: bool`; `POST /v1/photos/delete {photo_ids}` 204.
- [ ] Tests: counts only live entries this person may see; hidden "Just for us" → 0 and false; three deleted at once; one of somebody else's → 404 and none deleted; 201 ids → 422; a box photo → 404; each entry's place is worked out again once.
- [ ] Single delete uses the same function, except for box photos.

### 3. Recently deleted, and restoring
Files: as 2, `services/erasing.py` (only read)
- Produces: `GET /v1/photos/deleted` → `DeletedPhotoOut(PhotoOut)` with `erases_at`; `GET /v1/photos/deleted/{id}/thumb`; `POST /v1/photos/restore {photo_ids}` → `{restored, already_there, gone, left_off}`.
- [ ] Tests: only the owner lists, sees and restores; back on its entry; off an entry they can't edit any more, or that is full (`left_off`); an entry in the trash keeps its link; no storage room → 403 `tier_limit`, none restored; same photo uploaded again → `already_there`, one copy; erased → `gone`; twice at once → once; a restore of a backup keeps it restored (`test_deletion_replay.py`).
- [ ] Rows are locked in id order, and looked at again under the lock, as the erasing job does.

### 4. Entries to add to
- Produces: `POST /v1/photo-entries {near, words}` → up to 20 of `{id, title, entry_date, entry_end_date, diary_id, diary_name, room}`, nearest day first.
- [ ] Tests: only diaries they can edit and that aren't read-only; never the trash; words find a title; `room` 0 on a full Free entry.
- Adding uses `POST /v1/entries/{id}/photos`, one at a time, as the picker does.

### 5. Send from the library
Files: migration `0083_library_shares.py` (`photo_shares.diary_id` nullable), `models`, `services/photo_shares.py`, `design/02`
- Produces: `POST /v1/photos/send {photo_ids, friend_id}` → `{sent, already}`.
- [ ] Tests: arrives in the box without place; not a friend → 409 as today; no name → as today; 21 → 422; box or storage full → `friend_box_full`; sent twice → `already`; somebody else's → 404; the diary's owner gets no "photos sent" line; the friend's bell says "photos"; erasing the sender's diary leaves the friend's copy; `sender_name` without a diary.
- [ ] The release before this one, on the new table: its send, claim and bell still answer (checked by running its code against the migrated database).

### 6. The page
Files: `components/PhotoDayGroup.tsx` (from `LibraryPicker`), `lib/photoDays.ts` (`libraryDays`), `lib/useLongPress.ts`, `components/LibraryGrid.tsx`, `app/photos/page.tsx`, `globals.css`
- [ ] Tests: newest first, "No date" last; tap opens; long press (500 ms, under 10 px) and right click select and don't open; a scroll doesn't; "Select", "Cancel", Esc; whole day; × gone; `LibraryPicker`'s tests pass unchanged.

### 7. Delete and restore on the page
Files: `components/DeletePhotos.tsx`, `app/photos/deleted/page.tsx`
- [ ] Tests: the three wordings (none, some, all on entries); one photo; days left; what restoring says for each of the four numbers; nothing there yet.

### 8. Add and send on the page
Files: `components/AddToEntry.tsx`, `components/SendFromLibrary.tsx`
- [ ] Tests: "New entry on December 14"; partly added says so and keeps the rest ticked; the can't-be-taken-back line before sending; the "just for" line; more than 20 ticked; no friends yet.

### 9. Pages, guards, browser test
- [ ] `/privacy`: a deleted photo can be restored for 30 days; photos can be sent from the library. Agreement routes, `BODIES`, design/02, 03 and 08, tracker.
- [ ] `e2e/photo-manager.spec.ts`: 40 photos over 6 days on a phone-sized screen, each action once, by keyboard too, no sideways scroll.
- [ ] Whole-branch review; fixes test first; pull request; GitHub's checks with browser tests.

## Before release
GitHub green; the full local run and restart check (asks Andrew first); pictures at phone and desktop size; Andrew's yes. After: the live check from the design with test accounts, and Andrew's long press on real phones.
