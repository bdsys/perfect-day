# Photo picker by day: implementation plan (row 146)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Make adding library photos to an entry quick with a big library; close the lesser-used special-day groups; show photo counts on entry cards.

**Architecture:** Web only. Grouping by day is a pure function in its own file. The library half of `AddPhotos.tsx` moves to `LibraryPicker.tsx`, which holds the ticks and adds through the existing `api.photos.attachToEntry`.

**Tech stack:** Next.js, React, Jest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-28-photo-picker-days-design.md`

## Global constraints

- No API, database or AI change; no new dependency.
- Days are the browser's days: `dateInZone` from `lib/date.ts`.
- Copy: "Select all", "Clear", "Show more", "Add 1 photo" / "Add 8 photos", "No date".
- What is open on Special days is never stored.

## Review focus

1. **A double tap on "Add 8 photos":** adds once. (Task 1)
2. **A ticked photo was deleted on another device:** it is skipped and leaves the grid; the others are added. (Task 1)
3. **A photo taken late in the evening:** listed under the day it was here, not in UTC. (Task 1)
4. **The room shrinks while photos are ticked** (one was uploaded): never more sent than fit. (Task 1)
5. **The entry spans several days:** all of its days show first. (Task 1)

## Task 1: Pick library photos by day

**Files:** create `apps/web/src/lib/photoDays.ts`, `apps/web/src/components/LibraryPicker.tsx` and a test for each; modify `AddPhotos.tsx`, its test, `globals.css`, `e2e/photo-upload.spec.ts`.

**Interfaces:**
- `interface PhotoDay { day: string | null; photos: Photo[] }`
- `photoDays(photos: Photo[], start: string, end: string | null): PhotoDay[]`: nearest to the entry first, the earlier day on a tie, no date last; within a day, oldest first.
- `daysAtFirst(days: PhotoDay[], start: string, end: string | null): number`: how many are the entry's own, or 1 when none are.
- `showMore(days: PhotoDay[], shown: number): number`: enough further days for 24 more photos, or all.
- `LibraryPicker({ entry, photos, room, onChanged }: { entry: Entry; photos: Photo[]; room: number | null; onChanged: (e: Entry) => void })`

- [ ] Write the failing tests: order, tie, no date, evening photo, several days, paging; ticking doesn't attach or move anything; "Select all"/"Clear"; the cap and its note (`PHOTO_LIMIT_NOTE`); one reload after adding 3; double tap; a failure part-way keeps the rest ticked and says "Added 1 of 3. …"; `photo_not_found` is skipped.
- [ ] Run `npx jest photoDays LibraryPicker AddPhotos`: they fail because the modules don't exist.
- [ ] Implement. Ticks are `aria-pressed` buttons. The bar is `position: sticky; bottom: 0`. `AddPhotos` gives the picker a `key` of the entry's dates, so a changed date starts afresh.
- [ ] Run them again: all pass. Commit.

## Task 2: Special-day groups that open and close

**Files:** `apps/web/src/app/profile/special-days/page.tsx`, its test, `globals.css`, `e2e/special-days.spec.ts` (Diwali and Purim are now in closed groups).

- [ ] Failing tests: the two named groups are open and "Jewish" is closed (`aria-expanded`); a tap opens it; closed with 2 on reads "Jewish · 2 on"; closed with none on reads "Jewish"; ticks survive closing and opening.
- [ ] Implement as a button inside the `h2`, with the days not rendered while closed. Run, commit.

## Task 3: Photo count on the entry card

**Files:** `apps/web/src/app/diaries/[diaryId]/page.tsx`, its test.

- [ ] Failing tests: 5 photos reads "• 5 photos"; 1 reads "• 1 photo"; none reads nothing.
- [ ] Implement from `entry.photos.length`. Run, commit.

## Verify the whole

- [ ] `make test-all`, then `make up`, `make migrate`, `make down`, `make up`, `make test-smoke`, `make down`. Only when no other session is using the dev stack.
- [ ] In a browser, at 360 px and desktop width: the spec's check with 40 photos over 6 days.
- [ ] Review of the whole branch, PR, CI green. Merge and deploy only after the running release is done.
