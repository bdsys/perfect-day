# Row 67: deletions survive a restore, Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After a production restore, every account, diary, entry and photo is back in its last recorded state before anyone can use the app.

**Architecture:** Postgres triggers write each change of deletion state or ownership to `deletion_records`, in the same transaction. A host timer copies the whole table, sealed and encrypted, to a new file on the NAS each hour it changed. `restore.sh` joins those files with the live table, migrates the restored database, applies the newest state per subject in one transaction before the app starts, and then runs the existing hard delete and the 30-day erasure.

**Tech Stack:** PostgreSQL 16 triggers, Alembic, SQLAlchemy 2 async, click (`scripts/manage.py`), bash, age, rsync, systemd.

**Spec:** `docs/superpowers/specs/2026-12-22-row-67-deletions-survive-restore-design.md`. **Approved by Andrew on 2026-12-23, all three decisions yes.** Within it, Task 4's line on the Delete account screen needs decision 2, Task 11 decision 1, and Task 12 decision 3.

**Built 2026-12-27**, in one PR. The spec's "As built" section says where it differs from the steps below.

**Depends on:** `feat/erase-after-30-days` merged first. This plan assumes its job picks entries and photos by `deleted_at` older than 30 days. Check that when starting; if it uses another column, record and restore that column too.

## Global Constraints

- `deletion_records` holds IDs, dates and flags only. No name, email or title, in the table, the files, the status file or any log.
- No foreign key from `deletion_records`. It is the one thing an account's deletion leaves behind; say so in the model's docstring.
- Erasing stays in `workers/hard_delete.py`, `workers/handover.py` and the 30-day job. Nothing here deletes a diary, entry, photo or object itself.
- `api`, `worker` and `beat` never run on a restored database before the list is applied.
- List files are never overwritten, and never deleted from the NAS.
- The drill and `restore.sh --into` never run the hard delete (it calls Google).
- Every `docker compose` call for the drill names `docker-compose.yml` alone (row 119).
- Migrations: the lead assigns the number.

## Review Focus

1. **Order in `restore.sh`:** migrate, import photos, plan, apply, then `up`. A failure after the drop must not start the app.
2. **Set difference by `id`**, never by date. The night's rows and the files overlap heavily.
3. **Newest per subject by `seq`**, over the missing records only.
4. **Hand-over without a membership row** (spec finding 2), and to someone the night doesn't have.
5. **The two-day grace** covers everything waiting in the restored database, not only what is in the list, and never what the list says is gone.
6. **The trigger must not fire during apply**, and must fire again in the next transaction on the same connection (`SET LOCAL`).
7. **Entries and photos that go with their diary or account write no rows**, but one erased by itself always does.

## Releases

| PR | Tasks | Safe alone because |
|---|---|---|
| 1. Record and copy | 1–4 | Only writes. Ship first: the list is worth nothing until it has been recording |
| 2. Apply on restore, and the drill | 5–10 | The running app doesn't change, apart from a split function in `handover.py` |
| 3. People and links | 11 | Extends the same table |
| 4. The message after a restore | 12 | Needs PR 2 |

---

## PR 1: record and copy

### Task 1: table and triggers

**Files:** Create `apps/api/alembic/versions/00NN_deletion_records.py`; modify `apps/api/app/models/__init__.py`, `apps/api/app/workers/hard_delete.py`; test `apps/api/tests/integration/test_deletion_records.py`, `test_migration_00NN.py`; add the table to `truncate_tables` in `tests/integration/conftest.py`.

- [ ] **Step 1: Failing tests**, through the real endpoints and `admin_ops`, one per path. Read the rows by `seq`:
  - sign-up, new diary, invite, accept, edit, publish, upload: no rows
  - delete account with a hand-over; decline; remove the chosen member; restore account
  - delete and restore a diary
  - delete and restore an entry; delete a photo; a duplicate draft the scan puts in the trash
  - the 30-day job erasing an entry and a photo: `gone`, with the old `deleted_at`
  - hard delete with and without a hand-over: account `gone`; diary shows the new owner, or `gone`; no rows for the diary's entries and photos (use 20 entries with photos)
  - `soft_delete_user`, `mark_user_for_hard_delete`, `soft_delete_diary`, `mark_diary_for_hard_delete`, `soft_delete_entry`, `hard_delete_entry`, `purge_smoke`
  - raw `DELETE FROM users` of a chosen recipient: the `ON DELETE SET NULL` on the diary is recorded
  - a rolled-back delete leaves no row
  - with `SET LOCAL perfectday.replaying = 'on'`: no row; the next transaction records again
- [ ] **Step 2: Run, see them fail** (no such table).
- [ ] **Step 3: Migration.** The account and diary functions and triggers ran in the design's prototype and recorded a deletion, a hand-over and the final erasure. The replay switch, bulk updates, cascades, and everything for entries and photos have not run yet:

```sql
CREATE TABLE deletion_records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  seq bigint GENERATED BY DEFAULT AS IDENTITY,
  at timestamptz NOT NULL DEFAULT clock_timestamp(),
  subject text NOT NULL,
  subject_id uuid NOT NULL,
  gone boolean NOT NULL,
  deleted_at timestamptz,
  hard_delete_after timestamptz,
  owner_user_id uuid,
  handover_to_user_id uuid,
  CONSTRAINT ck_deletion_records_subject
    CHECK (subject IN ('account', 'diary', 'entry', 'photo'))
);
CREATE INDEX ix_deletion_records_subject ON deletion_records (subject, subject_id, seq);

CREATE FUNCTION record_account_deletion() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
  IF current_setting('perfectday.replaying', true) = 'on' THEN RETURN NULL; END IF;
  IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
  INSERT INTO deletion_records (subject, subject_id, gone, deleted_at, hard_delete_after)
  VALUES ('account', r.id, TG_OP = 'DELETE', r.deleted_at, r.hard_delete_after);
  RETURN NULL;
END $$;

CREATE FUNCTION record_diary_deletion() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
  IF current_setting('perfectday.replaying', true) = 'on' THEN RETURN NULL; END IF;
  IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
  INSERT INTO deletion_records (subject, subject_id, gone, deleted_at, hard_delete_after,
                                owner_user_id, handover_to_user_id)
  VALUES ('diary', r.id, TG_OP = 'DELETE', r.deleted_at, r.hard_delete_after,
          r.owner_user_id, r.handover_to_user_id);
  RETURN NULL;
END $$;

-- Entries and photos. TG_ARGV[0] is 'entry' or 'photo'. hard_delete.py sets
-- perfectday.cascading for the ones that go with their diary or account.
CREATE FUNCTION record_item_deletion() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
  IF current_setting('perfectday.replaying', true) = 'on'
     OR (TG_OP = 'DELETE' AND current_setting('perfectday.cascading', true) = 'on')
  THEN RETURN NULL; END IF;
  IF TG_OP = 'DELETE' THEN r := OLD; ELSE r := NEW; END IF;
  INSERT INTO deletion_records (subject, subject_id, gone, deleted_at)
  VALUES (TG_ARGV[0], r.id, TG_OP = 'DELETE', r.deleted_at);
  RETURN NULL;
END $$;

CREATE TRIGGER trg_users_deletion_record
  AFTER UPDATE OF deleted_at, hard_delete_after ON users FOR EACH ROW
  WHEN ((OLD.deleted_at, OLD.hard_delete_after)
        IS DISTINCT FROM (NEW.deleted_at, NEW.hard_delete_after))
  EXECUTE FUNCTION record_account_deletion();
CREATE TRIGGER trg_users_gone_record
  AFTER DELETE ON users FOR EACH ROW EXECUTE FUNCTION record_account_deletion();
CREATE TRIGGER trg_diaries_deletion_record
  AFTER UPDATE OF deleted_at, hard_delete_after, owner_user_id, handover_to_user_id
  ON diaries FOR EACH ROW
  WHEN ((OLD.deleted_at, OLD.hard_delete_after, OLD.owner_user_id, OLD.handover_to_user_id)
        IS DISTINCT FROM
        (NEW.deleted_at, NEW.hard_delete_after, NEW.owner_user_id, NEW.handover_to_user_id))
  EXECUTE FUNCTION record_diary_deletion();
CREATE TRIGGER trg_diaries_gone_record
  AFTER DELETE ON diaries FOR EACH ROW EXECUTE FUNCTION record_diary_deletion();
CREATE TRIGGER trg_entries_deletion_record
  AFTER UPDATE OF deleted_at ON entries FOR EACH ROW
  WHEN (OLD.deleted_at IS DISTINCT FROM NEW.deleted_at)
  EXECUTE FUNCTION record_item_deletion('entry');
CREATE TRIGGER trg_entries_gone_record
  AFTER DELETE ON entries FOR EACH ROW EXECUTE FUNCTION record_item_deletion('entry');
CREATE TRIGGER trg_photos_deletion_record
  AFTER UPDATE OF deleted_at ON photos FOR EACH ROW
  WHEN (OLD.deleted_at IS DISTINCT FROM NEW.deleted_at)
  EXECUTE FUNCTION record_item_deletion('photo');
CREATE TRIGGER trg_photos_gone_record
  AFTER DELETE ON photos FOR EACH ROW EXECUTE FUNCTION record_item_deletion('photo');
```

  Then record what is already known: one row for each account and diary with a deletion date or a chosen recipient today, one for each entry and photo with a `deleted_at`, and one `gone` diary row for each `audit_log` `diary.hard_delete` whose diary no longer exists. The date recording began goes in `admin_status`. The downgrade drops all of it.
- [ ] **Step 4:** `hard_delete_diary` and the last transaction of `hard_delete_user` start with `SET LOCAL perfectday.cascading = 'on'`. Never the 30-day job, nor the merge of a duplicate Google photo in `handover.py` (its row must be recorded).
- [ ] **Step 5: Run, see them pass.** Test upgrade, downgrade, upgrade on a database with rows. Read the SQL (`alembic upgrade --sql`).
- [ ] **Step 6: Commit.**

### Task 2: the sealed file

**Files:** Create `apps/api/app/services/deletion_records.py`; modify `scripts/manage.py` (group `deletions`); test `apps/api/tests/unit/test_deletion_file.py`, `tests/integration/test_manage_cli.py`.

**Interfaces:**

```python
@dataclass(frozen=True)
class DeletionRecord: ...   # the table's columns, typed

@dataclass(frozen=True)
class Snapshot:
    made_at: datetime
    recording_since: datetime
    records: list[DeletionRecord]

def write_snapshot(records, *, recording_since, made_at, out: BinaryIO) -> int: ...
def read_snapshots(inp: BinaryIO) -> list[Snapshot]: ...   # several files, one after another
class BadSnapshot(ValueError): ...   # says which file and why, never its content
```

- Header line `{"kind":"deletion-records","v":1,"made_at":…,"recording_since":…}`, one JSON line per record, last line `{"end":true,"records":N,"hmac":"<hex>"}`. The HMAC-SHA256 covers every byte before the last line. Key: `HKDF(SHA256, length=32, salt=None, info=b"deletion-records/v1")` over `MASTER_SECRET`, as `core/photo_crypto.derive_kek` does.
- CLI: `deletions export` (table to stdout, count to stderr as JSON), `deletions check` (files on stdin; prints newest `made_at` and the count, exit 1 if any is bad).

- [ ] **Step 1: Failing tests:** round trip; empty table; cut off after any line; one byte changed; a record removed with the count fixed up; wrong `MASTER_SECRET`; unknown `v`. Compare seals with `hmac.compare_digest`.
- [ ] **Step 2: Run, see them fail. Step 3: Implement. Step 4: Pass. Step 5: Commit.**

### Task 3: copy it every hour

**Files:** Create `scripts/nuc/deletions-copy.sh`; modify `scripts/nuc/lib/backup.sh`, `backup-run.sh`, `30-backup.sh`; test `scripts/nuc/tests/deletions-copy.test.sh`, `backup.test.sh`, `install-backup.test.sh`.

- `lib/backup.sh`: `PD_DELETIONS="${PD_BACKUP_ROOT}/deletions"`, `PD_DELETIONS_LOCK`, and `PD_NAS_DELETIONS_URL`, made from `PD_NAS_URL` with its last folder replaced by `deletions/`.
- `deletions-copy.sh [--always]`:
  1. take `PD_DELETIONS_LOCK`; exit 75 if held
  2. one `psql`: `select count(*), coalesce(max(seq),0) from deletion_records`. Same as last time, last copy fine, and no `--always`: update the status and stop
  3. `pd_compose_local_logs run --rm --no-deps -T … api python /scripts/manage.py deletions export | age -R "${PD_PUB}"` to a `.partial`; decrypt and `deletions check`; then `mv` to `<UTC>.jsonl.age`
  4. make the parent folder as `backup_sync_nas` does, then `rsync -a --ignore-existing` the folder; never `--delete`
  5. keep the newest 40 on the NUC, and only remove files already copied
  6. write `deletions-status.json`: `last_attempt`, `result` (`ok`, `nas_failed`, `failed`), `error`, `records`, `last_copy`
- `backup-run.sh` calls it with `--always` before the dump. Its failure is logged and never stops the backup.
- `30-backup.sh` installs `perfect-day-deletions.timer`: `OnCalendar=*-*-* *:20:00`, `Persistent=true`.

- [ ] **Step 1: Failing shell tests:** unchanged makes no file; changed makes one; `--always` always does; NAS down keeps the file, says `nas_failed`, and the next run copies both; an existing NAS file is never replaced; `backup_prune_local` and the NAS retention leave `deletions/` alone; a held lock exits 75; `backup-run.sh` still succeeds when this fails; file mode 600.
- [ ] **Step 2: Run, see them fail. Step 3: Implement. Step 4: Pass (`make test-scripts`). Step 5: Commit.**

### Task 4: panel, the family's line, runbook

- [ ] `app/admin/cards.py` `backups_card`: the "Deletion list" line, and a finding when the last copy failed or none for 26 hours. Tests beside the present card tests.
- [ ] (Decision 2: yes.) `apps/web/src/app/profile/page.tsx`, under "Your diaries, entries and photos are deleted after 7 days…": "We keep only a random number and the dates, so a restored backup can't bring your account back." Jest test for the text; check at 360 px, light and dark.
- [ ] `deploy/nuc-ops.md` § B7: the new timer and the status file. Keep the check by hand until PR 2.
- [ ] After deploy, the lead on the NUC: `sudo ./scripts/nuc/30-backup.sh` (an existing key is kept and not shown), then `sudo systemctl start perfect-day-deletions.service`. Check the status file and list `rsync://192.168.1.112/Backups/perfect-day/deletions/`. Delete a throwaway account and see the count rise.

---

## PR 2: apply on restore

### Task 5: work out what to do

**Files:** `apps/api/app/services/deletion_records.py`; test `apps/api/tests/unit/test_deletion_plan.py`.

```python
def missing_records(files: list[DeletionRecord], table_ids: set[uuid.UUID]) -> list[DeletionRecord]: ...
def last_states(missing: list[DeletionRecord]) -> dict[tuple[str, uuid.UUID], DeletionRecord]: ...
def changed_since(states, table: list[DeletionRecord], file_ids: set[uuid.UUID]) -> set[tuple[str, uuid.UUID]]: ...
```

`last_states` keeps the highest `seq` per subject. `changed_since` is for a list applied late: a subject with a table record that no file has was changed after the restore, so leave it alone and report it.

- [ ] Pure functions, tested first: overlap with the night; the same record in several files; delete, cancel, delete; A to B to C; order by `seq` when `at` runs backwards; nothing missing.

### Task 6: hand over without a membership

**Files:** `apps/api/app/workers/handover.py`; test `test_handover.py`.

- [ ] Split `_transfer_one` after its checks: `async def give_diary(db, diary, recipient_id) -> None` does everything from the recipient's creation lock down, and deletes the recipient's permission row if there is one. `_transfer_one` keeps its other locks and checks and calls it. The present tests pass unchanged; one new test calls `give_diary` for someone who isn't a member.

### Task 7: apply

**Files:** `apps/api/app/services/deletion_records.py`, `scripts/manage.py`; test `apps/api/tests/integration/test_deletion_replay.py`.

```python
async def plan(db, files: list[Snapshot], keep: set[uuid.UUID]) -> Plan: ...
async def apply(db, plan: Plan, *, after_restore: bool) -> Applied: ...
```

One transaction, under `hard_delete_lock(wait=True)`, starting with `SET LOCAL perfectday.replaying = 'on'`:

1. diaries whose owner differs, new owner exists: `give_diary`. New owner missing: **hold** the diary and its present owner (`deleted_at` set, `hard_delete_after` null; the hourly job ignores that, and `deletion_state` says `blocked`)
2. diaries: `gone` → `deleted_at = coalesce(deleted_at, at)`, `hard_delete_after = least(at, now())`, scanning off. Otherwise copy the three columns; scanning on only when a deleted diary becomes active. A chosen recipient without a permission row gets `viewer`; a missing recipient means hold
3. entries and photos: set `deleted_at` to the record's. `gone` with an empty or recent `deleted_at` (an admin's `entries delete --hard`): `now() - interval '31 days'`, so the 30-day job takes it
4. accounts: as diaries, except that held ones stay held. Waiting: delete its `oauth_tokens` rows
5. `after_restore` only, for whatever the list doesn't mark gone: waiting accounts and diaries get `hard_delete_after = greatest(hard_delete_after, now() + interval '2 days')`; trashed entries and photos get `deleted_at = greatest(deleted_at, now() - interval '28 days')`; revoke every live `refresh_tokens` row
6. insert the missing records with their own `id`, `seq` and `at`; for kept and held subjects also a new record of the state they now have
7. `setval` the counter to the highest `seq`

CLI, with the files on stdin: `deletions plan [--keep ID]…` (JSON counts to stdout, names to stderr), `deletions apply [--keep ID]… [--after-restore]`, `deletions finish` (one hard-delete pass, waiting for the lock, then the 30-day job; exit 1 naming the IDs if anything `gone` is left; queue `refresh_diary_locations` for diaries whose photos changed), `deletions held`, `deletions give <diary> <email>`.

- [ ] **Step 1: Failing tests.** A helper takes a real `pg_dump` in the test container and restores it (`DROP DATABASE … WITH (FORCE)`, create, `psql`). Call `sync_engine.dispose()` after each restore: the drop kills its pooled connections, and the prototype's teardown failed on that. The prototype is in the history of PR #237 (`test_zz_proto_row67.py`). One test per row of the spec's Cases table, each ending in one hourly pass and one 30-day pass with the clock past the deadlines. These first, because they fail on today's code:
  - `test_a_cancelled_deletion_survives_a_restore`
  - `test_a_diary_given_to_a_later_member_survives_a_restore`
  - `test_an_entry_taken_out_of_the_trash_survives_a_restore` (needs the 30-day job)
  - `test_an_erased_photo_is_erased_again`: the row and all its objects, after `photos import` put them back

  Also: photos readable by the last owner after A to B to C, and nothing left under A's folder; apply twice changes nothing; an error half-way leaves the database as it was; `--keep` survives a second restore; held accounts survive the hourly pass; a password sign-in works after the sign-out; no email or name in captured logs.
- [ ] **Step 2: Run, see them fail. Step 3: Implement. Step 4: Pass. Step 5: Commit.**

### Task 8: `restore.sh`

**Files:** `scripts/nuc/restore.sh`; test `scripts/nuc/tests/restore.test.sh`.

- [ ] **Step 1: Failing shell tests** (the harness logs each step to `calls/order`):
  - order: `dump stop export drop restore migrate import plan apply up smoke finish`
  - no good list, or newest `made_at` earlier than one hour before the night's `started`: exit 1, no Docker call that changes anything; `--without-deletion-list` plus the typed sentence goes on
  - one bad file among good ones: named, the others used
  - the live export fails: warn, go on with the files
  - a failure in migrate, import, plan or apply, or any answer but `apply`: **no `up`**; the message names `--finish` and the safety dump commands, which now end with `up -d`
  - `--finish` starts at the plan and passes `--keep` through
  - a failure before the drop still starts the app
  - `PD_DELETIONS_LOCK` is held throughout, so the hourly copy can't run in the middle
  - `--into` and `--config-only`: none of this
- [ ] **Step 2: Implement.** Migrate with `pd_compose run --rm --no-deps api alembic upgrade head`. Decrypt every file from the NAS and `${PD_DELETIONS}` into one stream. The live export goes to a new sealed file in `${PD_DELETIONS}` before the drop.
- [ ] **Step 3: Pass. Step 4: Commit.**

### Task 9: the drill

**Files:** `scripts/nuc/drill.sh`, `scripts/manage.py` (`deletions rehearse`); test `scripts/nuc/tests/drill-status.test.sh`, `restore.test.sh`.

- [ ] After the present counts and `photos verify`: migrate the drill database; fetch the list from the NAS; fail on none, a bad seal, or older than 26 hours; `deletions apply`; check that nothing `gone` is active; `deletions rehearse`. Never `finish`.
- [ ] `rehearse`: in one transaction, make records that the oldest account and the newest photo are gone and that the account's diary went to another account, apply them, check, and roll back. With fewer than two accounts, leave out the hand-over.
- [ ] The run finishes with only postgres and the store running, as today.

### Task 10: docs, and proof on the NUC

- [ ] `deploy/nuc-ops.md` § B7: replace "A restore brings deleted accounts back" and its check by hand. Rebuild steps: with the external drive, copy `deletions/` too. `nuc.md` § Backup, `design/02`, `design/08`, `scripts/ADMIN_CLI.md`.
- [ ] `make test-all`, then the dev-stack check, never at the same time.
- [ ] After deploy, the lead: `drill.sh` on the newest night, then on a night from before PR 1's throwaway account was deleted. That run must report it as deleted again. Production is not restored to prove this.

---

## PR 3 (decision 1: yes)

### Task 11: people, links, invitations

- [ ] Migration: more subjects (`member`, `link`, `invitation`), and `other_id` for the member's account. Triggers: `diary_permissions` delete; `public_links` update of `revoked_at` and delete; `invitations` delete. None under `perfectday.cascading`.
- [ ] In the replay: delete the permission or the invitation, set `revoked_at`.
- [ ] A member removed and invited again after the night stays out (the safe side), and the plan says so. A diary's recipient, whose permission goes in a hand-over, is not a removal: the diary's own record covers them.

## PR 4 (decision 3: yes)

### Task 12: the message after a restore

- [ ] `restore.sh` passes the night to `deletions apply`, which stores it in `admin_status`. `GET /v1/auth/me` returns `restored_from` (a date) for 14 days, to accounts that existed that night. The web app shows the agreed text until it is closed on that device. No email.
- [ ] Jest and API tests; 360 px, light and dark.
