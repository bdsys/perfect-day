# Old hand-made database dumps delete themselves

## Why

Before a deploy that changes the database, a dump is made by hand into `/var/backups/perfect-day/`. Each is an unencrypted copy of every family's data, and nothing removed them (a deferred finding of PR #91). Andrew decided on 2026-12-22 that those older than 30 days are deleted, on a recurring basis.

Vision: serves "private and deliberate" (fewer readable copies of a child's life) and "almost no effort" (nobody has to remember). No effect on the other two tests. Promise to families: not touched; no data goes anywhere new, and deleted data leaves the NUC sooner.

## Goals

- Dumps over 30 days old go, every night, without anyone doing anything (Andrew).
- Nothing else in that folder is ever deleted.
- A clean-up problem is seen, and never makes a good backup look failed.

## Non-goals

- Encrypting the dumps, or copying them to the NAS.
- `/etc/perfect-day.pre-restore-*`, `app.env.bak-*` and other leftovers outside the folder.

## Anti-goals

- Deleting the only good copy: after a failed night, or because a clock is wrong.

## Constraints

- **Which:** regular files directly in the folder named `pre-*.sql.gz` or `pre-*.dump`, modified more than 30 days ago to the second. The newest 3 of them stay whatever their age.
- **When:** last in the nightly run, only if its result is `ok`. A failed NAS copy also deletes nothing (call): the dumps may then be the newest complete copy besides the NUC's own nights. So does the clock check that already guards the nights.
- **`pre-restore-*.sql.gz`** from `restore.sh` follows the same rule and counts towards the 3 (call). It is the same unencrypted copy, and after 30 days of new entries nobody would load it back.
- **Reporting:** `backup.log` has the count and names; `backup-status.json` gets `dumps: {checked_at, deleted, error}`; an error is a warning on the admin panel's Backups card (call). `result` and the exit code don't change. The good result is written before the clean-up starts, so even a run killed during it stays `ok`.
- **Known limits:** the newest 3 can outlast the "about 4 months" in `design/08-security-privacy.md` if no dump is made for that long. A clock that is wrong by up to 35 days passes the existing clock check, so it could delete dumps early, as it could nights; the newest 3 still stay.

## Approaches

1. **In the nightly job (chosen).** It already knows whether the night was good, holds the lock that keeps deploys out, and reports to the admin panel. A deploy brings it: the systemd unit runs the script from the checkout.
2. A second systemd timer, or `systemd-tmpfiles`. Neither knows whether the backup succeeded or can keep the newest 3, and both need a setup step on the NUC.

## Verify

- `bash scripts/nuc/tests/backup.test.sh`: the 30-day boundary to the second, the newest 3, names with spaces, a star and a newline, symlinks, other files, an empty folder, a dump that can't be deleted, failed, NAS-failed and wrong-clock nights, a run stopped during the clean-up.
- On the NUC, the morning after the deploy: `jq '.result, .dumps' /var/log/perfect-day/status/backup-status.json`.
