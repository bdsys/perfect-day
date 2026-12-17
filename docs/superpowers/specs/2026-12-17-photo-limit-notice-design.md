# Row 116: say when the plan's photo limit left Google Photos picks out

Approved by Andrew 2026-12-17 (in conversation, wording included). Small change.

## Why

A Google Photos pick onto an entry stops at the plan's photo limit (`_entry_is_full`,
`apps/api/app/workers/photo_imports.py`) and ends `done`. The notice then says nothing
true about the photos that were left out:

- **Entry already full:** "No photos were picked in Google Photos." That's false.
- **Entry fills part-way:** "1 photo added from Google Photos", and the rest vanish
  without a word.

Both are rare. The Google Photos button is greyed out once an entry is full, and the
picker is capped to the entry's room (`maxItemCount`, `routers/v1/photo_imports.py`;
test `test_import_caps_picker_to_room`), so a Free parent can only pick one photo. They
need the entry to fill while the picker is open: a photo uploaded or picked in another
tab, a second pick started before the first copies, or a plan change. (Corrected
2026-12-17: the first version of this design called the part-way case common. It isn't.)

Vision (`design/00-vision.md`): a parent who barely touches the app must not be told
something false about their photos. Promise to families: **not touched**. No data goes
anywhere new.

Only the diary owner on Free can hit this: Free allows 1 photo per entry, Plus and Family
are unlimited (`services/tier.py`), and editors need Family. So the plan named in the
notice is always the reader's own.

## Approaches

- **Chosen: count the left-out picks.** When the entry is full, the worker stops
  downloading but keeps going through the rest of the pick, sorting each item as a video
  (skipped), already on this entry, or **not added**. A new count on the import carries
  the last of these.
- Not chosen: a yes/no "stopped at the limit" flag. It can't say how many, and the row
  asks for the count.
- Not chosen: work it out in the browser. The browser never sees what was picked.

## Design

- **Column** `photo_imports.over_limit` (integer, not null, server default 0), migration
  0042. Same pattern as 0040 (`already_there`): the old release ignores it, so rolling
  the app back needs no downgrade.
- **Worker** (`_copy`): reset `over_limit` with the other per-pass counts at the start of
  a pass. Where the full check now sets `done` and breaks (both places: before download,
  and the locked check after download), it instead marks the pass as full and counts the
  item as not added. Once full, each later item goes like this, with nothing
  downloaded:
  - a video counts as skipped, as today;
  - a photo already on the entry (in the library and linked) counts toward `already_there`, as today;
  - anything else counts toward `over_limit`.

  The loop still checks for a cancel on each item. It ends through the normal
  `for … else` that sets `done`. A photo downloaded just before the locked check found the
  entry full stays in the library (as today) and counts as not added.
- **API**: `PhotoImportOut.over_limit: int`. The import log line in `_set_status` gets
  `over_limit` too.
- **Web** (`importMessage`, `PhotoImportNotice.tsx`): when `over_limit > 0`, add the part
  `N not added (Free plan: 1 photo per entry)`, using `PHOTO_LIMIT_NOTE` from
  `lib/plan.ts` without its full stop, so the limit's wording lives in one place. It goes
  after "added" and "already on this entry". Examples:
  - `1 photo added from Google Photos · 2 not added (Free plan: 1 photo per entry)`
  - `1 photo not added (Free plan: 1 photo per entry)`

  `over_limit` joins the `PhotoImport` type in `lib/api.ts`.

## Verify

- Free entry with one photo; pick one different photo: `done`, added 0, over_limit 1,
  nothing downloaded; the notice names the limit, not "none picked".
- Free entry with no photo; a pick of 3 photos and a video reaches the worker (the
  test's fake picker ignores the cap, like a pick that started with more room): added 1,
  over_limit 2, skipped_videos 1.
- Free entry with one photo; pick that same photo and a new one: already_there 1,
  over_limit 1.
- Plus entry: over_limit stays 0.
- A library import (no entry): over_limit stays 0.
- Web unit tests for the two example messages.
