# Photo picker by day, closed special-day groups, photo counts (row 146)

Approved by Andrew, 2026-12-28. Web only: no API, database or AI change.

## Why

Andrew, 2026-12-28: "When you go to add photos to a diary entry the photos are very difficult to use if you have more than a dozen photos." Adding photos by hand is the biggest chore left on the web, so this serves point 1 of the goal (almost no effort from the parent).

**Today:** `AddPhotos.tsx` shows the whole library as one grid with no dates. One tap attaches a photo at once, reloads the entry, and takes the photo out of the grid, so the rest move under the finger.

## What changes

1. **"From your library" on an entry**
   - Photos are grouped by day, each with its date. The entry's own day (or days) comes first, then the nearest days. Photos without a date come last, under "No date".
   - Only the entry's days show at first, or the nearest day when they have none, with a line saying so. "Show more" adds the next days, about 24 photos at a time.
   - A tap ticks a photo; another tap unticks it. Nothing moves. "Select all" ticks a day, and becomes "Clear" when all are ticked.
   - A bar that stays in view says "Add 8 photos" and adds them in one go. The entry reloads once, at the end.
   - A plan's photo limit caps the ticks: with room for 3, a fourth can't be ticked, and a note says why.
   - If one fails, the ones already added stay on the entry, the rest stay ticked, and the message says what happened.
2. **Profile → Special days:** "Everybody starts with these" and "Around the year" are open. The other groups start closed. Each heading opens and closes its group. A closed group says how many are on ("Jewish · 2 on"), or nothing when none are. What is open isn't remembered: it could hint at a family's religion.
3. **The diary page:** an entry's card shows "5 photos" beside its event count, and nothing when it has none.

## Not in this

The Photos page (`/photos`), Google's own picker, uploads from the phone, and suggesting photos automatically.

## Approaches

- **Tick, then add, grouped by day (picked).** Fixes the moving grid, the missing dates and the one-at-a-time adding.
- **Keep one tap per photo, only add dates.** Smaller, but thirty photos are still thirty taps on a moving grid.
- **A full-screen picker.** More room on a phone, but a second screen to learn. The grouped list can move into one later.

## Left to the builder

Days are the browser's days, as on `/photos` (`dateInZone`). Photos are attached one after another through the existing endpoint, which already checks the plan and storage limits and is safe to repeat.

**Promise to families:** not touched. Nothing new is stored or sent.

## Verify

- Unit tests for each point above; `make test-all`, then the dev stack check.
- In a browser at phone and desktop width, with 40 photos over 6 days: tick 8 across two days, add them, and see the entry card say "8 photos".
