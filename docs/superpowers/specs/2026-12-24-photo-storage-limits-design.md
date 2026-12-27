# A photo storage limit on every plan

"Andrew" marks what he decided. "Call" marks what Claude filled in and Andrew can change.

## Why

Andrew, 2026-12-24: every plan gets a limit, so that Perfect Day doesn't become cheap photo storage. **Free 1 GB, Plus 100 GB, Family 200 GB** (Andrew). Family was first going to be 1 TB: that costs more to store than Family brings in ($6.95 per TB a month at Backblaze B2, and once more for a backup copy), and would undercut Google's 2 TB plan. GB are decimal (1 GB = 1,000,000,000 bytes), as storage is sold. Backblaze's price was read from its pricing page on 2026-12-24.

The numbers are in `PLAN_LIMITS` (`apps/api/app/services/tier.py`) and nowhere else in the code. The plans page asks the API for them.

Vision: costs nothing on "almost no effort" until someone is full, and then as little as possible. The other three tests are unaffected. **Promise to families: not touched.** Nothing new is collected or sent anywhere, and nothing is ever deleted because of a limit.

## Goals

- The server checks every way a photo comes in.
- A full plan never deletes, hides or locks anything already stored. Entries can be written, and automatic drafts go on.
- People see how much they use, in plain words, and hear about it before it is full.

## Non-goals

- Billing. Buying extra storage. A limit on text.
- Limiting profile pictures (small, at most 5 kept) or the thumbnails and copies the app makes.

## Anti-goals

- A parent losing a child's photo, or thinking they might.
- A guest learning anything about the parent's plan.

## Whose storage (call)

| A photo | Counts toward |
|---|---|
| on an entry | the diary's owner, whoever added it. An editor of a Family diary may be on Free |
| on entries of two owners' diaries | each owner, once |
| on no entry, or only on entries or diaries in the trash | the person whose library it is in |
| on an entry that the person who added it may no longer know about ("Just for us", a draft, or they left the diary) | the owner, and also that person, as if it were on no entry. Otherwise their number would change when that entry does, and give it away |
| copied to someone by "Send photos" | that person, once they have it |
| sent by a guest, waiting for the parent | nobody yet. It counts when the parent adds it |
| deleted, in its 30 days | nobody. Otherwise deleting would not make room, and nobody can open or bring back a deleted photo |

**Which bytes: the original file (call).** It is the size people see on their phone, and it doesn't change with how we store it. We carry the thumbnail and, for HEIC photos, a JPEG copy to look at.

**What the copies cost, measured 2026-12-27** (before that, the plan sizes were checked against originals only). In production all 172 photos were JPEG or PNG, none HEIC: everything stored was 1.02 times the originals. HEIC can still be uploaded, and three public sample photos gave a full-size JPEG copy (quality 90) of 1.0 to 1.4 times the HEIC. So a Family plan full of HEIC could have cost about $6.70 a month with a backup, more than the roughly $6.37 it brings in. The stored copy is therefore now at most 2560 px at quality 80: 0.35 to 0.52 times the HEIC in the same samples, about $4.30 a month at worst for Family and $2.15 for Plus. Three photos are a small sample. Looking at a photo uses this copy; **saving one still gives the full size**, made from the original. Copies stored before keep their size; there were none.

## How it is counted

A sum over the photos, made each time it is needed: there is no counter, so nothing can drift. It walks from the owner to their diaries, entries and photos on existing indexes.

**Two uploads at once:** the check that decides runs under a lock on the paying account's row, in the same transaction that adds the photo, so the second sees the first. Cheap checks without the lock come first, so a refused photo is usually not stored at all. Lock order is always entry, then account.

## Where it is checked

| Way in | Check |
|---|---|
| Upload on the Photos page | the uploader's plan |
| Upload on an entry | the diary owner's plan (`POST /v1/photos?entry_id=`) |
| Adding a library photo to an entry | the diary owner's plan, unless the photo already counts there |
| Google Photos | before the picker opens, and for each photo. The rest of the pick is counted and the notice says so |
| Guest links and party photos | when a guest sends (waiting photos included) and when the parent adds one |
| Send photos | when the link is opened. Refused, the link stays unopened, so the person can make room and try again |
| A sent photo added to someone else's diary | the diary owner's plan |

The calendar scan brings in no photos, and a draft written by the AI has none: a full plan changes nothing there. If automatic photos come with the mobile app, they go through the same check, which `ingest_photo` makes its callers answer.

A diary handed over when an account is deleted is never refused, even if its new owner ends up over.

## What people see

- **Photos page:** "You use 0.4 GB of 1 GB, about 180 photos."
- **From 90%,** there and where photos are added to an entry: "Photo storage is almost full. Nothing you already have will be deleted." An editor of someone else's diary sees the note, not the amount (a refusal's details carry the numbers, as every `tier_limit` does).
- **Full:** "Photo storage is full. Everything already here stays, and you can still write entries." The upload is refused with the usual 403 `tier_limit`, `source: "storage"`, sizes in bytes.
- **On a smaller plan and over it:** the same. Everything stays; only adding photos stops.
- **A guest:** "This diary isn't taking more photos right now.", the message a diary with many waiting photos already gives. Same code (`diary_full`), so the reply doesn't tell them apart either.
- **Someone opening a "Send photos" link without room:** "Your photo storage doesn't have room for these photos. Delete some photos you don't need, then open this link again."
- **Plans page:** a "Photo storage" row.

## Known limits

- An editor who uploads for an entry and never attaches it (only possible by hand, not in the app) keeps the photo in their own library, past their own limit. Only someone a Family owner made an editor can do that.
- Photos sent through "Send photos" are re-made on arrival, so their size can differ a little from what was checked.
- Restoring an entry or a diary from the trash can put its owner over. It is never refused.

## Migration

0068: `photo_imports.over_storage`, how many picks were left out for storage. The previous release ignores it.

## Verify

`tests/integration/test_storage_limits.py` (each row of both tables, the race, nothing hidden when over), `tests/unit/test_storage_limit.py`, the web tests, `e2e/storage.spec.ts`.
