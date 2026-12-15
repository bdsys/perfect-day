# Google Photos on the Photos page (tracker row 110)

Status: design approved by Andrew 2026-12-15. Small change.

## Intent

Andrew, 2026-12-15: "Sometimes I go in and want to add photos to the photos page instead of from a diary entry. So just make the experience the same so users can do it from either route."

The Photos page (`/photos`) is the user's photo library: it belongs to the user, not to a diary. Today it only uploads from the phone ("Upload photos", row 104). Google Photos can be picked only from an entry's "Add photos" panel, and the picked photos land on that entry. Core goal ("barely touched"): photos already in Google Photos reach the diary without first downloading them to the phone.

## Promise to families

Does not touch it: photos come in from the Google Photos account the family connected themselves; nothing goes anywhere new.

## Goals

- A **Google Photos** button right next to "Upload photos" on the Photos page (Andrew: "put the Google Photos button right next to Upload photos").
- The same experience as from an entry: the same Google picker, the same "Connect Google Photos" step when not connected, the same progress while copying, the same handling of videos and failures, the same way to cancel a pick still waiting.
- Photos picked here land in the library, attached to no entry. They are added to entries later the usual way, from an entry's "Add photos" → "From your library".

## Non-goals

- No automatic placing of library photos on the entry of the day they were taken.
- No change to picking from an entry.

## Anti-goals

- A second import path that drifts from the first (different limits, different fixes for iPhone browsers).

## Approaches

1. **Chosen: one import, which may belong to no entry.** `photo_imports.entry_id` becomes nullable; a library import runs the same worker and skips the attach step. One picker, one copy job, one sweep of abandoned picks, one set of iPhone fixes.
2. A separate library-only import (new table, new endpoints): duplicates everything above and drifts. Rejected.
3. A hidden placeholder entry to receive the photos: muddies what an entry is and hits the Free plan's per-entry cap. Rejected.

## Design

- **Migration:** `photo_imports.entry_id` nullable. Existing rows unchanged.
- **API:**
  - `POST /v1/photo-imports` (no entry) starts a library import. Same Google checks and errors as `POST /v1/entries/{entry_id}/photo-imports` (`photos_not_connected` 409, `google_photos_not_enabled` 503, `google_unavailable` 503, `google_error` 502).
  - Pick size: `MAX_PICK` (50), as for an entry on an unlimited plan. The library has no cap today (`POST /v1/photos` counts nothing), so a library import counts nothing either; the per-entry cap still applies when a library photo is later added to an entry.
  - A way to list the user's own library imports in progress (builder's call on the path, e.g. `GET /v1/photo-imports?library=true`); get, cancel and dismiss work as today, by import id, checked against the import's user.
- **Worker** (`app/workers/photo_imports.py`): when `entry_id` is null, skip the entry checks (`_get_entry_or_404`, `_entry_is_full`, `_can_still_edit`), the attach and `queue_location_refresh`. Videos skipped and failed names are recorded as today. A Google item already in the library (the existing `external_id` match) is not copied again.
- **Web:** on `/photos`, the button next to "Upload photos" opens the picker through `/google-photos/open` without `entry`; afterwards it returns to `/photos`. The Photos page shows the import's progress and result the way an entry does (`GooglePhotosPick`), and the new photos appear in the library when the copy finishes. Not connected: the same "Connect Google Photos" step, returning to `/photos`.
- **Account deletion:** library imports are deleted with the account, like entry imports.

## Verify

- From `/photos`, pick 3 photos and 1 video in Google: 3 photos appear in the library, attached to no entry; "1 video skipped" shows.
- The same pick from an entry still lands on the entry.
- Not connected: the button leads to Connect Google Photos and back to `/photos`.
- Picking a photo already in the library does not make a second copy.
- On a real iPhone, Safari and Chrome: the picker opens and returns, as in rows 50 and 14.1.

## Left to the builder

Endpoint paths, component reuse between the entry panel and the Photos page, the migration number.
