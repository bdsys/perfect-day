# Small things stay deleted after a restore too (tracker row 141)

Follows `2026-12-22-row-67-deletions-survive-restore-design.md`. "Andrew" marks what he decided. "Call" marks what Claude filled in and Andrew can change.

## The short version

**The problem.** If we have to go back to an older backup, row 67 deletes accounts, diaries, entries, photos, people and links again. It doesn't cover the rest: a comment you deleted comes back, a wish you removed is on the list again, and your old password works again, even if you changed it because somebody knew it.

**What families get.** What you deleted, turned off or took back stays that way. If you changed your password after that backup, neither the old nor the new one works: you choose another with "Forgot password".

**How.** The same way as row 67: database triggers write random ids, dates and the kind of thing to a list outside the backup, and a restore repeats the list before the app starts.

## Why

Andrew said yes to "anything people deleted stays deleted" (2026-12-23). `/privacy` had to say that a deleted comment and an old password come back. The password matters most: it lets someone in.

## Goals

1. After a restore, everything a person deleted or took back since that night is gone again, if it is marked "covered" below.
2. A password, a Google connection or an invitation link that was replaced after the night lets nobody in.
3. Nobody loses something they made or used again since. Applying twice changes nothing.
4. Old list files, nights from before this change, and an older release after a rollback all still work.
5. The list doesn't grow without limit.

## Non-goals

- Bringing back what was written, edited or added after the night. A restore loses it, as before.
- An entry changed to "Just for us" or unpublished, and an editor made a viewer: Andrew has an open question on those (question 50). The design leaves room for them, see "Later".

## Anti-goals

- A password hash, a token, a name, an address or a word somebody wrote in the list, which is kept outside the database for good.
- A list so long that the hourly copy fills the NAS.
- A restore that fails half-way because the list has a kind of thing the running release doesn't know.

## What is covered

Everything a person can delete, turn off or replace, from every model.

| Thing | Covered | After the restore |
|---|---|---|
| **Password** changed or reset, or replaced by Google sign-in | yes | Neither password works; Forgot password, or Google |
| **Google connection** (calendar, photos) disconnected | yes | Disconnected; its tokens are gone |
| **Google sign-in** unlinked | yes | Unlinked. No screen does this today; the trigger is ready |
| **Invitation given a new link** | yes | No link works; it shows as expired and the owner makes a new one |
| **Calendar turned off**, the main one included | yes | Off, and its events that are in no entry are forgotten. If the calendar chosen instead is lost with the restore, the diary reads none until the owner picks one |
| **Scanning turned off** for a diary | yes | Off |
| **Weekly round-up email** turned off | yes | Off. People who unsubscribed must not be mailed again |
| **Birth date** or **home place** removed from a diary | yes | Removed |
| **Comment**, **reaction** | yes | Gone |
| **Photo taken off an entry** (not deleted) | yes | Off the entry: a parent may have hidden it from the family |
| **Wish list**, **wish**, "I'll get this" | yes | Gone |
| **Party**, **question**, **guest's answer** (it can hold a child's allergies) | yes | Gone |
| **Party cancelled** | yes | Cancelled. Guests must not see it as on |
| **Guest's photo** declined by the parent or taken back by the guest | yes | Gone, file included |
| **Profile picture** deleted | yes | Gone, file included |
| **Profile picture** swapped for another, an icon or the initial | yes | The initial shows: the family sees the picture in use. The old one stays among the pictures its owner keeps |
| **Rule** deleted | yes | Gone |
| **Message to us** deleted in the admin Mailbox | yes | Gone |
| Received photo deleted | already (row 67, as a photo) | |
| Link for photo requests and sent photos turned off | already (row 67, as a link) | |
| Email address changed | no | The app has no way to change it. Whoever builds one adds a kind: the old address must not get a password reset |
| Phone notices turned off | no need | A restore ends every session, and a notice only goes to a live one |
| Bell switches, muted diaries | no | Nothing leaves the app and nobody else sees anything |
| Rule switched off, backfill cancelled | no | At worst some drafts that only the owner and editors see |
| AI suggestion dismissed | no | Only editors see it; dismiss it again |
| Unused reset link voided | no | It lives 1 hour |
| Food notes, old guest photos, senders' IP addresses | no need | Their daily jobs clear them again |
| Words, dates, places or choices edited away inside something that stays | no | An edit; as the night had it |
| Wish list or party unpublished | link only (row 67) | Members see it again. Goes with question 50 |

## The password

**The list says only "the password of account X changed", and when.** After a restore to before that, the account gets the hash of a random secret nobody ever sees. (call)

- Not `NULL`: "Forgot password" answers an account without a password with "you sign in with Google", which would be a dead end.
- A real hash, so no code needs a special case and an older release handles it too.
- **Email not confirmed that night:** nobody is locked out. A password only changes through the reset link or by a Google sign-in taking the account over, and both prove the address. "Forgot password" mails that address and confirms it again. A Google takeover works again too, because the account is once more an unconfirmed one with a password.
- **An admin account** can't use "Forgot password". No screen changes an admin's password, so this needs a change by hand in the database; then `manage.py` makes a new admin.
- The plan names these people on the screen, so whoever restores can tell them.

## How

**A second table, `taken_back_records`:** `id`, `seq`, `at`, `subject`, `subject_id`, `state`. `state` is `gone` or `back`. The newest `seq` of a thing counts, and only `gone` does something. `back` (a reaction given again, a calendar turned on again) stops an older `gone`; it is written only where a `gone` was, so everyday use writes nothing.

Why not more kinds in `deletion_records`: its CHECK refuses unknown kinds, so an older release restoring an older night would fail on the new ones with the app off. And those rows are kept for good; these needn't be.

- **No CHECK on `subject`, on purpose.** A release keeps records of a kind it doesn't know and does nothing with them.
- **Things without an id** (a reaction, a photo on an entry) use `md5(entry id + the other id)`, which is as meaningless as the ids it is made from.
- **What goes along with something bigger is not listed.** Cascades are left out by `pg_trigger_depth()`, and the app's own `perfectday.cascading` covers the rest. The same goes for a profile picture whose file was lost: nobody deleted it, and an older backup may still have it. The hand-over's merge of a doubled Google photo now sets it before it drops links, or a restore would take the picture off the entry.

**The file.** The header line of a list file gets `taken_back`: its records. An older release ignores keys it doesn't know, so it reads the same file and repeats what it always did. Files from before this have no such key and count as an empty list.

**The restore** needs no new step. `plan` and `apply` do both lists, in the same transaction. `finish` erases the files of guests' photos and profile pictures. `--keep <kind>` (for example `--keep comment`) leaves one kind as the night had it, for a restore done because a bug deleted them.

**Size (call).** Records older than 130 days are deleted daily: the oldest nightly backup is about 3 months old. The newest record of each account or diary setting (password, Google, calendars, scanning, round-up, birth date, home place) stays for good; there are only a few per family. The date of the newest deleted record is kept in `admin_status`, so an old file can't bring back a `gone` whose `back` was never written. An older night from the external drive is still put right, because the NAS keeps every list file. Rough estimate: 10 records a day is 1,300 records, 0.2 MB a file, some 600 MB a year on the NAS with 10 copies a day. If a file passes 5 MB, copy only what is new each hour and everything once a day.

**An old night, from before this:** migration `0073` makes the table there. Changes between that night and the day this went live can't be known, except switches that were off on that day: those are written down as the starting point.

## Approaches weighed

- **A. Second table, extra key in the same file: chosen.**
- **B. More kinds in `deletion_records`.** Less code. Breaks an older release at the worst moment, and keeps every reaction for good.
- **C. A `deleted_at` on each small thing.** Then the app has to hide them everywhere, and they really stay in the database. It also does nothing after a restore.
- **D. Password: keep the new hash in the list** so the new password goes on working. Refused: a hash can be guessed at offline, and the list is kept for good.
- **E. Password: everyone chooses a new one after any restore.** Simplest and safe, but it punishes everybody for the few who changed theirs.

## Weighed against the core goal

- **Private:** the gain. **Less effort:** nobody deletes twice; cost: whoever changed their password chooses one again. **Family sees it, true:** no effect.

**Promise to families: touched, lightly.** The list gets more kinds, still only random numbers and dates, and nothing goes to a third party. `/privacy` says so in the same release.

## Later: question 50

`state` is text so that these fit. Each needs one trigger that writes the new state (`just_us`, `draft`, `viewer`), one entry in `KINDS` (`services/taken_back.py`) that puts it back, one test, and the sentence on `/privacy`. No new table, file format or restore step.

## Verify

- Triggers: each way the app deletes one of these writes one record; everyday use, cascades and a hand-over write none.
- Real dump, changes, real restore, then the list: every covered kind in one go (changed in the database), then comments, reactions, pictures, scanning, passwords and links through the app's own endpoints, and a second apply that changes nothing.
- The drill rehearses a made-up deleted comment and changed password, and fails if anything on the list still shows.
- The old password fails, the new one fails, Forgot password works, for a confirmed account and for one that Google took over.
- A list file from before this, a file with an unknown kind, and the lines an older release reads.
- The daily clean-up, then a restore with old files: nothing that is in use goes.
- Migration up, down, and up again on a database with data.
- Live: the drill after the deploy; then a throwaway account with one comment deleted and one password reset after a night, and a drill of that night.
