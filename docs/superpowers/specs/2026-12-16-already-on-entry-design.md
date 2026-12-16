# "Already on this entry" for Google Photos picks (tracker row 113)

Andrew approved this short design on 2026-12-16 ("yes, build it yourself and add the row").

## Why

Picking photos in Google Photos for an entry, when every photo picked is already on it, ends with "No photos were picked in Google Photos." That's wrong: photos were picked. The worker counts only photos it newly attaches (`_attach` returns False for one already there, `apps/api/app/workers/photo_imports.py`), so `added_count` is 0 and `importMessage` (`apps/web/src/components/PhotoImportNotice.tsx`) falls back to "none picked". On a Free entry (one photo) that is already full, the same pick ends early through the full check and reads the same way. It serves the core goal's "barely touched" (design/00-vision.md): the app should say what happened.

**Promise to families:** not touched. Nothing new leaves Perfect Day.

## Approaches

1. **A counter on the import, `already_there`** (chosen). One integer column, set by the worker, shown by the notice.
2. Work it out in the web app by comparing the entry's photos with the pick. Rejected: the web app doesn't know what was picked.
3. Reword the fallback ("Nothing new was added"). Rejected: vaguer, and still wrong for a pick of nothing.

## The design

- Migration 0040: `photo_imports.already_there integer not null default 0`. The previous release ignores it, so a rollback needs no downgrade.
- The worker, entry imports only: a pick whose photo is already in the library and already on the entry counts as already there. This is checked before the full-entry check, so a full entry still counts it.
- A re-delivered copy (Celery acks late, so a restarted worker runs the pass again) must not count photos this same import attached on the first pass. `added_count` is never reset for entry imports, so the worker counts the picks on the entry in this pass (`on_entry`, new links and existing ones together) and sets `already_there = max(0, on_entry - added_count)`. This can only undercount, never overcount.
- Library imports (Photos page) don't change: a photo already in the library already counts as added there.
- API: `PhotoImportOut.already_there: int`. Web type and message: "N photo(s) was/were already on this entry", joined with the other parts by " · ". "No photos were picked in Google Photos." stays only when every count is 0 and nothing failed.

## Non-goals

- A full entry where new photos are refused still says "No photos were picked". That's tracker row 116.

## Verification

- Integration tests written first, seen failing: every pick already there (added 0, already 2); a mixed pick (1 and 1); a redelivered copy (no false "already there"); a full Free entry with the pick already on it (already 1). The API JSON carries `already_there`.
- Web tests: the message for already there alone, mixed, and nothing picked.
- `make test-all`, the dev-stack check (migration 0039 to 0040), CI, deploy. Andrew's check: pick the same photo twice on one entry.
