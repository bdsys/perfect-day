# Photo manager, step two, first release: plan

**Spec:** `docs/superpowers/specs/2026-12-30-photo-manager-step-2-design.md`. Built in one session by its author, test first; one fresh review of the whole branch at the end. Downloading is the second release and isn't here.

**Goal:** filters, details, changing dates, and speed for large libraries on `/photos`.

## Calls made while planning
- The page says which day a photo is on in the browser's time zone, so the browser sends its zone with a new date. Without one, or with one we don't know: `photo_zone`.
- **Differs from the design:** no line "Also on an entry you can't open". Step one's rule (`services/photo_library.py`) is that an entry somebody may not know about is never mentioned, and that line would tell a viewer about a "Just for us" entry. Without an entry to show, the text is always "Not on an entry you can open." The filter still leaves such photos out, as approved.
- A time is only offered for one photo. If only the day is changed, the seconds stay.

## Tasks
1. **Migration 0085, model:** `photos.own_taken_at timestamptz null`, `photos.date_changed boolean not null default false`. `taken_at` stays the date everything uses.
2. **Server, `services/photo_library.py` and its router:**
   - `GET /v1/photos`: also `loose` (on no live entry), `date_changed`, `own_taken_at`.
   - `POST /v1/photos/date {photo_ids, day, time?, time_zone?}`: 204; 404 `not_found` and none; 422 `bad_day` before 1826 or after tomorrow.
   - `POST /v1/photos/own-date {photo_ids}`: 204, 404.
   - `GET /v1/photos/{id}/entries`: the entries that this person can open.
   - An entry's place needs no second look: it keeps the photo it came from, whatever the order (`_photo_place`).
3. **Web, filters:** `PhotoLibrary` with All, Not on an entry, No date.
4. **Web, `ChangeDate`:** in the bar and in Details.
5. **Web, `PhotoDetails`** in `PhotoLightbox`, only from the library. The arrow keys, swipes and Escape belong to what has the focus.
6. **Web, speed and printing:** a day is redrawn only if its own ticks changed; at most 100 photos print, from the month on screen.
7. Browser test, API and data model docs, measured tick with 1,000 photos, review.

## Review focus
- Midnight, a clock change, and a browser zone other than the saved one: the photo is on the day that was picked.
- A date changed twice, then the camera's put back: the camera's, not the first change.
- A filter that empties while the photo is open or ticked.
- An entry that somebody may not know about: never named, counted or hinted at.
- Ctrl+P must not wait for pictures that aren't going to print.
