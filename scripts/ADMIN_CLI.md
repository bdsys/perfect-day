# Admin CLI

A command-line tool for managing Perfect Day data directly in the database, on a dev machine or on the NUC.

## Where it runs

- **Dev machine with the local venv** (`make bootstrap`): runs there and reads `DATABASE_URL_SYNC` from `apps/api/.env`. Needs Postgres up (`make infra` or `make up`).
- **The NUC** (or any machine without the venv): runs in a one-off API container (`docker compose run --rm --no-deps`, with `scripts/` mounted read-only) and reads `DATABASE_URL_SYNC` from the container's environment. On the NUC, use `sudo`, because `/etc/perfect-day/app.env` is readable only by root:
  ```bash
  cd /opt/perfect-day
  sudo ./scripts/admin.sh users set-tier --email you@example.com --tier family
  ```
  **On the NUC this changes production data.** Deletes still ask you to type `yes`. Take a database dump first for anything bigger than a tier change (`deploy/nuc-ops.md`).

The wrapper (`admin.sh`) picks the mode automatically.

## The admin panel does the same in a browser

Since tracker row 62 there is also a web panel with the same user, diary and entry actions, plus health cards (backups, storage, site, scans and AI, people). It runs as its own `admin` service, home network only:

- **On the NUC:** `http://<NUC address>:8081`, from a device on the home network. Nothing from the internet reaches port 8081 (the FortiGate forwards only 443). Runbook: `deploy/nuc-ops.md` § B-Admin.
- **On a dev machine:** `make up`, `make migrate`, then `http://localhost:8081`. The cards for backups, drill and deploys say they can't read their files there; that's expected (`deploy/dev-status/` stands in for the NUC's status folder and stays empty).

Sign-in needs an **admin account**, made only with `users make-admin` (below). An admin account can't sign in to the public site, and a normal account can't sign in to the panel. Every panel action is written to the audit log.

## Usage

```bash
./scripts/admin.sh <group> <command> [options]
```

Run `./scripts/admin.sh --help` or `./scripts/admin.sh <group> --help` for full option listings.

## Soft vs hard delete

All `delete` commands are **soft delete by default** — they set `deleted_at` on the row(s) but the data stays in the DB. **`users delete` is the exception (row 142):** the account closes at once and the hourly job erases it after 7 days, photos included, as when people delete their own. The person can't undo it and gets no email. An account that is already deleted is refused; `--hard` erases it now.

Pass `--hard` for **permanent deletion**. Both modes show what will be affected and require typing `yes`.

A hard delete of a user or a diary runs the app's own deletion (`apps/api/app/workers/hard_delete.py`), the same as the hourly job after the 7-day grace: it removes the stored photos (and, for a user, the avatar) from storage and revokes Google access, not just the database rows. A diary's photos that another diary still uses are kept. The row is marked due first, so if storage fails part-way the command says so and the worker's hourly job finishes the delete. `entries delete --hard` removes the entry only; its photos stay in the user's photo library, as in the app (tracker row 51).

To completely reset your local DB instead, run `make down -v` followed by `make infra && make migrate`.

---

## Users

### List all users
```bash
./scripts/admin.sh users list
```

### Create a user
```bash
./scripts/admin.sh users create --email alice@example.com --password secret123 --tier free
./scripts/admin.sh users create --email admin@example.com --password secret123 --tier family --admin
```

Tiers: `free` | `plus` | `family`

### Make an admin account (for the admin panel)
```bash
./scripts/admin.sh users make-admin --email you@example.com        # dev machine
sudo ./scripts/admin.sh users make-admin --email you@example.com   # on the NUC
```

Asks for the password twice, hidden, and never takes it on the command line (it would land in shell history). At least 12 characters. The account is an admin from the start and can't use the public site; use a different email from your normal account. The panel itself can't make admins.

### Change a user's tier
```bash
./scripts/admin.sh users set-tier --email alice@example.com --tier plus
```

### Delete a user
```bash
# Soft delete (cascades deleted_at to all their diaries and entries)
./scripts/admin.sh users delete --email alice@example.com

# Hard delete (diaries, entries, photos in storage, the avatar, Google access, everything)
./scripts/admin.sh users delete --email alice@example.com --hard
```

### Delete every smoke-test account
```bash
./scripts/admin.sh users purge-smoke
```

Permanently deletes every user whose email is exactly `smoke+<digits>@example.com` or `smoke2+<digits>@example.com` (the accounts `scripts/smoke-test.sh` registers), with their diaries and entries. It does not ask for `yes`: the smoke test runs it unattended when it exits (on a `localhost` URL, or on the NUC with `SMOKE_CLEANUP=1`, which `40-update.sh` sets).

---

## Diaries

### List diaries for a user
```bash
./scripts/admin.sh diaries list --email alice@example.com
```

### Create a diary
```bash
./scripts/admin.sh diaries create --email alice@example.com --name "Baby's First Year"
./scripts/admin.sh diaries create --email alice@example.com --name "Family Journal" --timezone "America/Los_Angeles"
```

Default timezone: `UTC`. A `scan_job` row is created automatically (matches API behavior).

### Delete a diary
```bash
# Soft delete (also cascades deleted_at to all entries in the diary)
./scripts/admin.sh diaries delete --diary-id <uuid>

# Hard delete
./scripts/admin.sh diaries delete --diary-id <uuid> --hard
```

---

## Entries

### List entries in a diary
```bash
./scripts/admin.sh entries list --diary-id <uuid>
```

Shows all entries including soft-deleted ones (marked `[deleted]`).

### Create a draft entry
```bash
./scripts/admin.sh entries create --diary-id <uuid> --date 2026-01-15 --title "First steps" --body "She took her first steps today."
```

`--title` and `--body` are optional. Date must be `YYYY-MM-DD` format. Always created with `status=draft`, `body_source=fallback`.

### Delete an entry
```bash
./scripts/admin.sh entries delete --entry-id <uuid>
./scripts/admin.sh entries delete --entry-id <uuid> --hard
```

---

## Trash

```bash
# How much is due now, held or waiting. Counts only; changes nothing.
./scripts/admin.sh trash erase --dry-run
# The same as if it were 31 days later: what the coming runs will take
./scripts/admin.sh trash erase --dry-run --days-ahead 31
# Do now what the worker does every night at 08:20 UTC
./scripts/admin.sh trash erase
```

Photos and entries deleted 30 days ago or more are erased for good (`design/08-security-privacy.md` § Data deletion flow). `held` counts those old enough but kept, such as the entries of a deleted diary.

---

## Deletions (row 67)

```bash
# Diaries a restore could not give to their new owner, because that account came later
./scripts/admin.sh deletions held
# Give one to them, once they have signed up again
./scripts/admin.sh deletions give <diary id> <email>
```

The others (`export`, `check`, `plan`, `apply`, `finish`, `rehearse`) are for the scripts: `restore.sh`, `drill.sh` and `deletions-copy.sh`. Don't run them by hand; `plan` prints names. See `deploy/nuc-ops.md` § B7.

---

## Local AI (row 28)

### Is the local model good enough yet?
```bash
./scripts/admin.sh llm compare              # the 10 most recently drafted entries
./scripts/admin.sh llm compare --limit 25 --summary
```

Runs the local model behind the gateway on recent entries, one at a time (up to 90 s each), with the same JSON and fact checks a real draft gets, and prints each entry's PASS or FAIL, its time, and (without `--summary`) the local draft next to the stored one. It always builds the plain events-only draft: the stored text may have been edited by the parent, so it is labelled that way. It ends with `passed N of M, median Xs`.

It writes nothing, uses no AI draft from anyone's month, and never calls Claude or Gemini. It works whether the admin panel's switch is on or off. It refuses when the gateway is not set up, and when the gateway's `perfect-day` group is not laptop-only (it runs the 10-minute check first and sends nothing unless that passes). Setup: `deploy/nuc-ops.md` § B-LocalAI.

---

## Web firewall (row 161)

```bash
# What CrowdSec matched: the admin panel's Web firewall page, as text. NUC only.
./scripts/admin.sh firewall [--since 24h|7d|30d] [--json]
```

## How it works

`admin.sh` checks for `apps/api/.venv/bin/python`:
- **Found** → runs `scripts/manage.py` via the local venv (used with `make infra`)
- **Not found** → runs `docker compose exec api python /workspace/scripts/manage.py` (used with `make up`)
- **`llm …` without a venv** → runs inside the running `perfect-day-api-1` container (copies `manage.py` in, runs it, removes it), because that container is the one joined to llm-hub's gateway network; a one-off container can't reach the gateway. It refuses when that container isn't running.

`manage.py` reads `DATABASE_URL_SYNC` from `apps/api/.env` and opens a synchronous SQLAlchemy session. It imports models from `apps/api/app/models/` directly so the schema is always in sync with the ORM.
