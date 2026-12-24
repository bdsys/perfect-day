# Deleted photos and trashed entries are erased after 30 days

Status: **decided by Andrew 2026-12-22; built on `feat/erase-after-30-days`.**

"Andrew" marks what he decided. "Call" marks what Claude filled in and Andrew can change.

## Why

A photo a parent deletes is hidden at once, but its encrypted file stays in storage until the account is deleted. The app says "This cannot be undone", which sounds like the picture is gone. Entries in the trash stay for ever, while their screen already counts down to "Permanently deleted".

Andrew: a photo someone deletes is erased for good 30 days later, and the trash works the same way.

**The vision's four tests** (`design/00-vision.md`): serves *private* (deleted means deleted) and *true* (the screens say what happens). No effect on effort (nothing to do, no setting) or on what the family sees.

**Promise to families** (`design/08`): touched. How deleted data is kept changes, towards more private, so it is announced and needs no off switch. `/ai` gets "What happens to what you delete?" in this release, and nothing can be erased until 30 days after it. No new third party, and nothing new for the AI.

## Goals

1. **Photos and entries are erased 30 days after they were deleted** (Andrew), by a nightly job.
2. **What was deleted before the release gets 30 days from the release** (Andrew's brief). Nobody was told it would go.
3. **What is still in use is never erased.**
4. **A restore at the last moment wins.** A crash half-way is finished by the next run and leaves no file without a row, nor a photo row without its files that anyone can see.
5. **An erased calendar entry isn't written again** by a scan or a backfill.
6. **The screens are true.**

## Non-goals

- A trash for photos. There is no way back for a deleted photo in the app, and the message says so. The 30 days are only for asking for help: the developers can still bring it back by hand.
- Diaries (30 days) and accounts (7 days): they have their own rules.
- Taking anything out of existing backups.

## Anti-goals

- Never erase because a date is missing or unclear. The unclear case waits.
- No ids, titles or file names in the logs.
- No setting for the number of days.

## How it works

**The date.** Every way into the trash sets `deleted_at` at that moment: the app, the admin panel and CLI, a cancelled event, a merged duplicate draft. No row in the trash lacks it, because that date is what puts it there. An admin deleting something again moves the date later, never earlier.

**The release.** Migration 0063 records when it ran (`admin_status`, `trash_erasing_since`). The job erases nothing until 30 days after that. From then on, anything deleted 30 days ago or more is due. This gives everything `max(deleted_at, release) + 30 days` without a second date on any row. If the record is missing, the job writes one with today's date and waits.

**The job.** `app.workers.beat_tasks.erase_deleted`, daily at 08:20 UTC, before the nightly backup. At most 500 entries and 500 photos a night (call); the rest wait a night. It holds the hard-delete lock, so it never runs beside a diary's or an account's deletion. Each item is one transaction:

1. Lock the row. An entry's events and series claims are locked first, the order a scan and a cancellation use.
2. Look again: still deleted, still due, nothing live needs it. If not, leave it.
3. A photo: delete its files, then its row. An entry: remember its calendar events, then delete the row.

A restore takes the same lock as the job, as a diary's does. It lands first and the entry stays, or it waits and gets "not found". Unlike a diary, an overdue entry that is still there can be restored (call): nothing of it has left yet.

**The same gap in a diary's own deletion.** `hard_delete_diary` erases the photos no other diary uses, but asked that without holding them. A photo attached to another diary at that moment lost its files and its row there. It now locks the photos first and asks after, and attaching a photo asks for the same lock: it lands first and the photo stays, or it gets "not found".

**Why files go first.** Storage can't be rolled back. If the run stops between the two, the row is still there, deleted and due, and shown nowhere. The next run deletes the files again, which does no harm, and then the row. All three sizes go, also a size whose row was never updated.

**If storage is down** the run stops after 10 failures in a row. Items are taken in random order, so a few that always fail can't block the others.

**What counts as in use:**

| Use | What happens |
|---|---|
| An entry the deleted photo was on | Not a use. A deleted photo is left off every entry from the moment it's deleted |
| Photos sent to another parent | They have their own copy, a photo of their own. The sender's erasure never touches it. One still being copied is held |
| A photo in someone's "Photos sent to you" | Held (deleting one there already erases it at once) |
| A live diary's cover | Held (no screen sets one today) |
| Profile pictures, photos from guests, invitations | Files of their own, never this photo's |

**What goes with an entry:** its text, comments, reactions, calendar events, weather, AI drafts and edits, rule matches, and the import record. **What stays:** its photos, in the library of whoever added them, as when it was trashed; the month's count of AI drafts, so deleting never refunds one; the cost of each AI call, which names no entry.

**Entries of a deleted diary wait for the diary** (call). It is erased whole or restored whole. An admin's soft delete also marks every entry of a diary, and nobody threw those out. When a diary is restored, its own trash is kept at least 7 more days (call), so nothing goes that same night.

**Not written again.** The events go with the entry, so the next full read of the calendar brings them back as new. For each one we keep fingerprints (`erased_happenings`): its Google id, and its start with its title or meeting id, the way copies are recognised today. A rule that meets a match makes nothing, exactly as for an entry in the trash. The same for a series: if a rule keeps one entry for a whole series and it was thrown out, next week's lesson doesn't start it again. The parent can still pick the event by hand (call).

A fingerprint is a keyed one-way code. It holds no text and no date, can't be read back, and goes with the diary.

## On screen

- Trash: "Deleted 12/1/2026 · Erased in 12 days", then "Erased within a day". Above the list: "You can restore an entry until it's erased. After that it's gone for good. Its photos stay in the photo library."
- Deleting an entry: "Delete this entry? You can restore it for 30 days, then it's erased for good."
- Deleting a photo: "Delete this photo? It goes from your library and from every entry it's on, and you can't undo this. We erase it for good after 30 days."

## Backups

The nightly encrypted copies still hold an erased photo or entry until they expire: the newest 30 nights and one a month for 3 months, so it is gone from them within about 4 months after the erasure (`design/08` § Backup).

**After a restore from backup** the job erases again by itself what the backup has as deleted, because it goes by `deleted_at` alone. What was deleted after that backup comes back until row 67 is built; row 67 only has to put `deleted_at` back. One exception: a night from before this release has no release date, so its 30 days start again on the day of the restore.

## Approaches considered

- **An erase date on each row**, as diaries have. Every place that deletes, now and later, would have to set it, and one that forgot would keep things for ever. Row 67 would have a second date to record. Rejected.
- **Keeping the erased entry's events, blanked.** The scan refills an event it finds, so the text would come back. Rejected for fingerprints.
- **Not storing an erased event when Google sends it again.** Then the parent could never pick it by hand. Rejected.

## Verify

- `tests/integration/test_erase_deleted.py`: the 30 days and the release; every use in the table; storage failing half-way and the next run finishing; a restore that holds the lock, and one that comes too late; an event joining at that moment; scan, backfill, applying a rule, copies, moved events and series; the limit; no ids in the logs.
- `test_migration_0063.py`: up, down, up; no row touched.
- `test_photo_attach_race.py`: a photo attached to another diary just before, and just after, its own diary is erased.
- After the deploy: `sudo ./scripts/admin.sh trash erase --dry-run` (nothing due, the rest waiting), and with `--days-ahead 31` (what the first real run would take). The first real erasure is 30 days after the deploy, so there is a month to stop it. The nightly `erase_deleted` log line has the counts.
- To stop it: roll back. The previous release has no such job.
