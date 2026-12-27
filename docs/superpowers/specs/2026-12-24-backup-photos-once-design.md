# Back up each photo once

"Andrew" marks what he decided. "Call" marks what Claude filled in and Andrew can change.

## Why

Every night `backup-run.sh` writes a full copy of every photo and keeps 30 nights plus 3 monthly ones, on the server and again on the NAS. So 1 GB of photos takes about 35 GB of the server's own disk, and about 8.5 GB of photos would fill it (measured 2026-12-24). Every plan is getting a photo allowance far above that (Andrew, 2026-12-24).

A stored photo never changes: it is encrypted, written, and later perhaps deleted. A night only needs the photos that are new.

Vision: serves "almost no effort" (nobody has to watch a disk) and protects the family's only copy. No effect on the other tests. **Promise to families: not touched.** Nothing goes to anyone new, and the sentences about backups on `/ai` and `/privacy` ("about 4 more months", "within about 4 months") stay true.

## Goals

- 1 GB of photos takes about 1 GB in the backups, however many nights are kept.
- Any kept night restores completely, with the same command as today.
- A damaged or missing backup file is noticed the same night, on the server and on the NAS.
- What was erased for good leaves the backups when the last night holding it expires, as today.

## Non-goals

- The database and the server config: small, and they stay one encrypted file per night.
- A cloud copy. A password on the NAS.
- Making the external drive's copy smaller by itself: it follows the NAS.

## Anti-goals

- One damaged file quietly spoiling every night that shares it.
- A rebuilt server trimming or replacing the NAS's history.
- A night with no backup at all because the new photo store has a problem.

## Constraints

- The NAS offers rsync without a password: no SSH, nothing can run there.
- Everything is encrypted on the server before it is written, and opens with the backup key already in the password manager.
- Nights made before this change stay restorable until they expire (about 4 months).

## Approaches

| | For | Against |
|---|---|---|
| **1. restic for the photos (chosen)** | Built for this since 2014: stores each piece once, encrypts, verifies, and removes old data safely even if interrupted. Several active maintainers, releases through November 2026, BSD licence, and in Ubuntu's own packages, so security fixes arrive by themselves | A second tool and format beside `age` |
| 2. Our own script: an `age` file per photo and a list per night | Plain files; `age` alone restores them | 200-odd lines that only we would ever maintain, in the one place where a bug loses a child's photos: deciding which files no night needs any more |
| 3. Borg | Same idea, equally old | One main maintainer, and version 2, still in beta, needs a new repository format |
| 4. Hard links between nights | Tiny change | The nightly tar is one encrypted file that differs every night, so there is nothing to link; links don't survive the copy to every NAS or drive |

Andrew prefers what will be maintained for years to the smallest change, which decides between 1 and 2.

## The design

**On disk.** `nightly/YYYY-MM-DD/` keeps the database, the config and `manifest.json`. The photos go into one restic repository, `photos/`, beside `nightly/`, on the server and on the NAS. The manifest names the night's snapshot. Keeping the database and config out of restic is deliberate (call): they still restore with `age` alone whatever happens to the photo store.

**The key.** restic's password is the existing backup key's secret line. Nothing new to save (call).

**A night:**

1. Dump the database. Stream the same photo tar as today into restic, which stores only what it doesn't have.
2. **Read back every backup file** (`restic check --read-data`), all nights' photos included. Then read tonight's tar out again and count its photos against the export.
3. Copy to the NAS: photos first, then the night's folder, so a night on the NAS always has its photos. The photo copy compares contents, not only size and date: a file damaged on the NAS is replaced from the copy just checked, and the result says so.
4. Apply the keep rule (unchanged). Snapshots of nights that neither the server nor the NAS keeps are dropped, and their data removed with no slack (`--max-unused 0`; restic's default would leave up to 5% of erased data behind). Check again, and only then delete on the NAS.

**If the photo store has any problem** (restic missing, a damaged file, a different repository on the NAS), that night copies every photo in full into its own folder, exactly as before this change, leaves the photo store and the NAS's copy alone, and ends as `warning` with the reason (call). So there is always a complete backup, and somebody is told.

**A rebuilt server** finds no photo store of its own and takes over the NAS's before its first backup. If it can't reach the NAS to look, it makes a full copy instead of starting a second store.

**Restore and drill.** `restore.sh` and `drill.sh` read the manifest and take the photos from the snapshot, or from `photos.tar.age` for older nights. `--from-nas` fetches the photo store too. The drill also reads back every file of the NAS's photo store.

**Erased photos.** A photo's data goes when the last night that held it expires: at most 30 nights plus 3 monthly ones, the same rule as before.

## Known limits

- Every night reads all backup files twice: seconds today, and roughly 20 minutes at 100 GB (an estimate, not measured on the server). The time limit goes from 15 minutes to 2 hours. Past a few hundred GB the check should move to a slice each night.
- While the NAS can't be reached, nothing is dropped from the photo store. That shows as a failed copy every day.
- Shared files mean damage reaches more than one night. The nightly read, the NAS copy and the full copy on trouble are the cover.
- The disk empties gradually: the old full nights expire over 30 days, the last monthly one after about 3 months.

## Verify

- `scripts/nuc/tests/backup-photos.test.sh`, with real restic, age and rsync: growth over several nights, restoring an early night, erasure at expiry, damage on the server and on the NAS, a rebuilt server, another repository on the NAS, the fallback, the wrong key.
- `backup.test.sh` and `restore.test.sh`: every existing promise, and nights from before the change.
- On the server: the first night and a drill (`deploy/nuc-ops.md` § B7).
