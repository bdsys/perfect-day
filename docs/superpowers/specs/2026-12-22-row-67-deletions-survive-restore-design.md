# Deletions survive a restore (tracker row 67)

Status: **approved by Andrew, 2026-12-23** (yes to all three decisions below). Built 2026-12-27; where the build differs from this text is at the end, under "As built".

"Andrew" marks what he decided. "Call" marks what Claude filled in and Andrew can change.

## The short version

**The problem.** If the server dies or its data is damaged, we go back to last night's copy. That copy still holds everything people deleted since. A family who deleted their account would find it back, photos and all, and nobody would tell them. A single photo or entry you deleted comes back the same way.

**What families get.** What you deleted stays deleted, even if we have to go back to an older copy: your account, a diary, an entry or a photo, including those erased for good after 30 days. If you gave your diary to someone, they still have it. If you deleted something and then changed your mind, you still have it. (Today someone who took back an account deletion could lose everything after a restore.)

**How.** The app keeps a small list of deletions: random ID numbers and dates, no names, emails or content. The list is copied to the NAS every hour it changes. A restore reads it, shows what it is about to delete again, and asks before doing it.

**The one gap left.** If the server is lost for good, a request made in its last hour or so is lost with it. That person sees the account, diary, entry or photo still there and has to delete it again. An account already erased can't come back this way. If the server still works, there is no gap.

**Three decisions, all answered yes by Andrew on 2026-12-23:**

1. **Should the same protection cover people and links?** Without it, a restore lets someone you removed back into the diary, and a link you turned off works again. *Recommended: yes, as a second step.*
2. **Add one line to the Delete account screen?** "We keep only a random number and the dates, so a restored backup can't bring your account back." *Recommended: yes. We tell you first.*
3. **After a restore, should everyone see a message?** "We had to go back to our copy from Tuesday, December 22. Anything you added or changed after that is gone. If you deleted something that day, please check it." *Recommended: yes, for two weeks, with a button to close it.*

---

## Why

`restore.sh` replaces the database and puts back the night's photos. `design/08-security-privacy.md` promises that deleted data is gone from the server after the grace period and from the backups within about 4 months. A restore breaks that without telling anyone.

## What the code does today

Checked against `origin/main` at `7c43f14`. "Tested" means a throwaway test in CI on 2026-12-22 (PR #237, since removed) that used the app's own endpoints, a real `pg_dump` and restore, and the hourly job.

| # | Finding | Evidence |
|---|---|---|
| 1 | **A restore can destroy an account its owner chose to keep.** They ask for deletion before the night and cancel after it. The restored night still says "pending", and `restore.sh` starts `worker` and `beat` straight after loading the data. The hourly job erases the account once the old deadline passes. This is worse than the row's own case, because live data is lost. | Tested: the account and its diary were erased |
| 2 | **Replaying a hand-over through today's code can destroy the diary.** If the recipient joined the diary after the night, the hard delete finds no membership, clears the choice (`handover.py`, `_skip("not_member")`) and deletes the diary with the old account. | Tested: the diary was erased. With the recipient's access put back first, it went to them |
| 3 | **`restore.sh` never runs migrations.** A night from an older release leaves the database behind the code. `20-deploy.sh` and `40-update.sh` migrate; the restore doesn't. It matters here because the list lives in a table an old night may not have. | Read, not tested |
| 4 | **Fifteen functions change this state**, across the app's endpoints, the workers and the admin tools (some with bulk updates), and database cascades change it too. `purge_smoke` deletes accounts without the hard-delete code. A record written by hand in each place would miss some. | Read. A trigger recording a deletion, a hand-over and the final erasure was tested |
| 5 | **One growing file on the NAS doesn't fit.** `age` files can't be appended to, and the NAS share has no password (Andrew's call, 2026-11-18). A single file rewritten each night could lose the whole history in one bad copy. | `deploy/nuc.md` § Backup |
| 6 | **The nightly copy is the wrong moment.** `backup-run.sh` stops at the first failure (a photo export, say) and then copies nothing, so the list would stop too. | `backup-run.sh`, `fail` |

## What changes from the row's proposal

| The row proposed | This design | Why |
|---|---|---|
| The app writes a record in the same transaction | A **database trigger** writes it | Finding 4. It also keeps recording if we roll back to the previous release, because `50-rollback.sh` leaves migrations in place |
| A record of each deletion | A record of the account's or diary's **state after each change** | "Last state wins" covers delete, cancel, decline and hand-over with one rule |
| Copied by the nightly backup | Copied **every hour it changed**, and before every nightly backup | Shrinks the gap from a day to about an hour, and doesn't depend on the big backup |
| One file, added to | **A new, complete file each time**, never overwritten | Finding 5. Any one good file is enough |
| Read the NAS file after the restore | Also read the **live database's** own list just before it is replaced | No gap when the server still works, which is the likelier restore |
| Delete again | Put the state back **before the app starts**; the existing hard delete does the erasing | Finding 1, and no second copy of the deletion code |

## Goals

1. After a production restore, every account, diary, entry and photo is in its last recorded state: active, waiting to be deleted or in the trash, gone, or (a diary) owned by whoever received it.
   - Andrew, 2026-12-22: deleted photos and trashed entries are erased for good after 30 days (being built, branch `feat/erase-after-30-days`). A restore repeats those erasures too.
2. Nothing restored is visible to anyone, and no scan or hourly job runs, until that is done.
3. Nobody loses something they chose to keep.
4. Whoever runs the restore sees what will be deleted again, by name, and can keep some of it.
5. The drill proves the list can be read, is recent, and applies.

## Non-goals

- Bringing back what was added or edited after the night. A restore loses it, as today.
- Removing one account from existing backups (`design/08`: expiry is the lever).
- Comments, reactions, answers, wishes, profile pictures and edits. See "Which deletions count".

## Anti-goals

- A second list of children's names, or anything someone could read a family from.
- A bug's deletions being repeated without a person looking.
- A restore that seems to have worked but skipped the list.

## The record

Table `deletion_records`, one row per change:

| Column | Holds |
|---|---|
| `id` | Random ID. How a restore knows which records the night already has |
| `seq` | A counter, for order. Taken while that row is locked, so changes to one of them never swap |
| `at` | When |
| `subject`, `subject_id` | `account`, `diary`, `entry` or `photo`, and its ID |
| `gone` | True when the row itself was deleted |
| `deleted_at`, `hard_delete_after` | Its deletion state after the change; both empty means active. Entries and photos have only `deleted_at` |
| `owner_user_id`, `handover_to_user_id` | Diaries only: who owns it, and who was chosen to get it |

- **When.** On any change to those columns, and on delete. Creating, sharing or editing writes nothing.
- **Entries and photos that go with their diary or account** are not listed one by one: the diary's or account's own record covers them. Otherwise deleting one account could add thousands of rows.
- **Same transaction**, so the list and the data never disagree. If the record can't be written, the deletion doesn't happen.
- **No foreign keys, on purpose.** The record has to outlive the account. It is the one thing that deleting an account does not remove.

**Is it personal data? (call)** Treat it as yes. While a backup still holds the account, its ID leads back to a person. Once the last such backup expires (about 4 months), a deleted account's ID leads nowhere. A hand-over record also names the recipient's ID, and they may still be a member; `audit_log` already keeps the same fact. So: IDs and dates only, encrypted on the NAS, never in logs.

**How long it is kept (call): for good.** The external drive can hold nights of any age, and restoring one without the list brings people back. The cost is a permanent row of random numbers and dates.

## The copies

- **What.** The whole table, as lines of text, with a header (when it was made, how many records, when recording began) and an HMAC-SHA256 seal at the end, keyed from `MASTER_SECRET`. Then encrypted with the backup key, like every backup.
- **Why a seal.** The NAS share has no password. Encryption hides the list, but a forged or cut-off list could order a deletion. A file whose seal doesn't match is refused and named.
- **Where.** `/var/backups/perfect-day/deletions/<UTC time>.jsonl.age`, and beside `nightly/` on the NAS, in `deletions/`. The retention code only touches dated folders in `nightly/`, so it never reaches these.
- **When.** Every hour if the table changed or the last NAS copy failed, and always just before the nightly backup, which shows that it works. It has its own timer and lock.
- **NAS down.** Files wait on the NUC, and the next run copies all of them.
- **Never pruned on the NAS (call).** Rough estimate: 2,000 records after a year (smoke tests, deleted photos and entries) at 250 bytes is 0.5 MB a file, and a few hundred MB a year in all. The NUC keeps the newest 40.
- **Watched.** `deletions-status.json` adds a line to the admin panel's Backups card: "Deletion list: 40 records, copied 25 min ago". A failed copy, or none for 26 hours, shows under Needs attention.

Someone on the home network could still delete these files, as with the backups. That is the limit Andrew accepted on 2026-11-18, with the external drive as the cover.

## The restore, step by step

New steps in bold.

1. Fetch the night and check it. **Fetch every list file from the NAS and the NUC, and check the seals.**
2. **If there is no good list from around that night or later, stop. Nothing has been changed.** `--without-deletion-list` goes on anyway, after typing a sentence.
3. Type the date. Safety dump. Stop the app.
4. **Save the live database's own list** beside the other files, if it can still be read. Saved first, so stopping and starting again loses nothing.
5. Replace the database. **Run migrations.** Put the photos back.
6. **Show the plan and ask:**
   ```
   Since that night:
     delete again   1 account  (Sam Example, sam@example.com: 2 diaries, 140 photos)
     hand over      "Mia's diary" to Ana Example
     keep           1 account whose owner cancelled the deletion
   Type "apply" to go on, or stop and run --finish --keep <id> to keep something.
   ```
   Names come from the restored database, go to the screen only, and are never saved.
7. **Apply**, in one transaction (next section).
8. Start the app. Smoke test.
9. **Run the existing hard delete and the 30-day erasure now**, then check that nothing marked gone is left.

**If it stops after step 5,** the app stays off (call). Today a failed restore starts it again, which would put deleted accounts back online. The message gives both ways on: `restore.sh <date> --finish` picks up at step 6, or load the safety dump back.

**Restoring *because* something was wrongly deleted** (a bug, a mistake) is why step 6 exists. `--keep` leaves that account as the night had it and writes a new record, so the next restore keeps it too.

## Applying the list

**Which records.** Those in the files whose `id` isn't in the restored table. No dates are compared, so a wrong clock can't matter. For each account, diary, entry and photo, only the newest counts. Applying the list twice does nothing the second time.

Then, in this order:

1. **Hand-overs.** A diary whose owner changed goes straight to its last owner, using the existing hand-over code but without needing the membership (finding 2). A diary passed from A to B to C goes to C.
2. **Diaries.** Gone: marked due now. Deleted: its dates go back, scanning off. Restored by its owner: active, scanning on, as the app does. A pending choice of recipient goes back too, with the recipient's view access if the night lacks it.
3. **Entries and photos.** Their `deleted_at` goes back, or is cleared if the parent took them out of the trash. That is enough for the erased ones too: their date is more than 30 days old, so the 30-day job erases the row and the file again.
4. **Accounts.** Gone: marked due now, so nobody can sign in. Waiting: its dates go back and its Google connection is removed, as when they asked. Cancelled: active.
5. **Two days' grace (call).** Nothing still waiting or in the trash is erased in the first 2 days after a restore. A long outage could otherwise run out someone's week, and a cancellation made in the lost hour couldn't be repeated.
6. **Everyone is signed out (call).** The night holds old sign-ins that people have since ended. Most phones would be signed out anyway, because their newer sign-in isn't in the night.
7. The records are added to the table, under their own IDs, and the counter moves past them.

While this runs the triggers are off for that transaction only, so it doesn't record itself. Loading the night's dump doesn't set them off either (tested).

**Photos** need nothing new. Marked due, an account goes through `hard_delete_user`: photos in someone else's diary move to its owner, and the rest go with the account's folder.

**When it can't decide.** A diary was handed to someone who signed up after the night, so they no longer exist. Deleting it would be wrong, and so would leaving it with the old owner. The diary and the old account are hidden and never erased by the hourly job, and the restore says so. `admin.sh deletions give <diary> <email>` finishes it once that person has signed up again. The admin panel lists it until then.

## Cases

| Case | Result |
|---|---|
| Deleted after the night | Deleted again |
| Asked for deletion after the night | Waiting again, same date (at least 2 days away) |
| Asked before the night, cancelled after | Active |
| Same person deleted, then signed up again with the same email | The old account goes. The new one is lost with the restore, like anything new |
| Diary deleted, then restored from the trash | Active |
| Photo or entry deleted after the night, not yet 30 days | Hidden again, with the same date |
| Photo or entry erased for good after the night | Erased again, file included |
| Entry in the trash that night, taken out later | Back in the diary. Without this, the 30-day job would erase an entry the parent rescued |
| Hand-over declined after the night | No recipient; the diary goes with the account |
| Admin deleted an account by hand | Same as the owner doing it |
| Request or cancellation in the last hour before the server was lost | Lost; the person does it again. The same goes for an account an admin erased at once with `--hard` in that hour |
| List missing, or older than the night | Stops before anything changes |
| A file is damaged or forged | Refused and named; the other files are used |
| Night from before this feature | Migrated, then the list applies. The plan says what was deleted before recording began can't be known |
| The list turns up after a restore without it | `admin.sh deletions apply` later. Anything changed since the restore is left alone and named |
| Restore stopped half-way | Run it again; applying is all or nothing |

## Which deletions count

The line (call): **what someone took away stays away. What they added or edited is lost.**

- **Step one:** accounts, diaries, hand-overs, entries and photos.
- **Step two (Andrew: yes, 2026-12-23):** people removed from a diary, links turned off, invitations cancelled. `design/00-vision.md` says only people the parent invited can see anything. The same table and triggers do it.
- **Not covered:**
  - An entry unpublished after the night is published again.
  - Comments, reactions, guests' answers, wish-list items and profile pictures come back.
  - A password changed after the night goes back to the old one. This is the most serious of these; it gets its own tracker row.

Guests' food notes and unclaimed guest photos need nothing. Their own daily and 10-minute jobs clear them again.

## The drill

After its present checks, `drill.sh` fetches the list as a real restore does, and fails if no file opens, a seal is wrong, or the newest is over 26 hours old. It then applies the list to the throwaway copy and checks that every account and diary marked gone is due or absent.

Most nights that has nothing to do, so it also rehearses: inside one transaction, undone at the end, it deletes one account and hands over one diary. It never runs the hard delete, which would call Google.

## Approaches

- **A. Trigger, full files every hour, state put back before the app starts: chosen.**
- **B. As the row proposed** (app code, one file, nightly). Fewer parts, but it has findings 4, 5 and 6 and a gap of up to a day.
- **C. No list: compare with the live database before replacing it.** Simplest, and enough when the server still works. It does nothing when the server is lost. Kept as an extra source in step 4.
- **D. Continuous database backup (WAL archiving).** Would also save what was added that day. A much bigger change on a small shared server, and restoring to an earlier moment still brings deletions back. Worth its own row if losing a day of entries ever matters.

## Weighed against the core goal

- **Private:** the main gain.
- **Less parent effort:** nobody has to notice and delete again. Cost: everyone signs in once after a restore.
- **Family sees it:** a handed-over diary stays with the person who has it.
- **True:** no effect.

## Promise to families

**Touches it, lightly.** Nothing goes to a third party and the AI gets nothing new, so no off switch is needed. What is new is that a number and dates stay after an account is deleted. Decision 2 tells people on the Delete account screen, where it happens, as Andrew chose for the contact form (row 123). That line ships before or with the recording. The privacy policy, when written, says it too.

## How we'll know it works

- Findings 1 and 2 become tests that fail on today's code and pass on the new.
- Each case above has a test with a real `pg_dump` and restore.
- **Not tried yet**, so the first task tests it before anything else: the triggers on the admin tools' bulk updates, on database cascades, on cancellations, and on entries and photos; and turning them off for one transaction. (The throwaway test for most of this didn't run, because of a fault in its own set-up.)
- On the NUC: delete a throwaway account. The panel shows the list copied within the hour, and the file is on the NAS.
- The drill passes on the newest night, and on one from before that deletion, where the plan names the throwaway account.
- A full rebuild on a second machine stays tracker row 63.

## Found along the way, not part of this

1. **Two gaps already being closed** (Andrew said yes to both on 2026-12-22): a deleted photo's file was never erased while the account existed (`feat/erase-after-30-days`), and unencrypted `pre-*.sql.gz` dumps were kept for good (`feat/prune-old-dumps`). The safety dump `restore.sh` makes should be covered by the second one.
2. **Photos added after the night stay in storage with nothing pointing to them.** The restore adds the night's photos and removes none. Deleting the account clears them, unless the account itself was created after the night.

## Docs to change with the build

`deploy/nuc-ops.md` § B7 (the check by hand goes), `deploy/nuc.md` § Backup, `design/02-data-model.md`, `design/08-security-privacy.md` (deletion flow, backup), `scripts/ADMIN_CLI.md`, tracker row 67.

## As built (2026-12-27)

The code had moved on since this was written, so these differ:

- **One migration (0069) and one PR** for every kind of record, instead of four steps. There is no `other_id`: a person's removal is recorded under the id of their access, and the invitation they came in with is recorded as gone too, or it would let them back in.
- **Erasing after 30 days exists now** and has its own clock (`trash_erasing_since`), which a restored night can turn back. What the list says was erased is erased at once after a restore, whatever that clock says. An erased entry in a trashed diary goes too.
- **Two drops are not recorded, on purpose:** the doubled Google photo that a hand-over merges, and a sent photo that is added to a diary. Both leave the same picture somewhere else, and repeating the "deletion" would take it off an entry.
- **Photos are kept in one store (restic) now.** Restoring them is unchanged; the list is applied after them.
- **A half-finished restore is remembered** in a file (`deletions/.restoring`), and deploys, rollbacks, backups and the hourly copy refuse until it is finished. `restore.sh --finish` goes on from the plan.
- **A restore done without the list is remembered** (`last_restore.ignore_before`), so a later restore doesn't delete what people have been using again since.
- **Nights from before this was built** work: their records start when the list did, and what was already deleted then was written down as a starting point.
- **An account restored by the link in the email** (PR #249) counts as not deleted: the triggers see the account's own row change, whichever screen or link did it.
- **Phone notices** need nothing: a restore ends every session, and a notice is only sent to a live one.
