# Row 119: the restore drill's and the backup's export containers keep their output local

Approved by Andrew 2026-12-17 (in conversation: "can you do 119 fix too", after the fix
was described). Small change.

## Why

The drill's object check (`manage.py photos export | tar -tvf -`, `scripts/nuc/drill.sh`)
runs in a one-off app container. On the NUC, `COMPOSE_FILE` in `app.env` loads
`docker-compose.nuc.yml`, so that container logs through Docker's fluentd driver. Its
output is the whole photo bucket as stored (ciphertext). That filled Docker's
10,000-line buffer in 18 s, and Docker wrote 6,063 "Buffer full" errors that showed as a
red "errors in the last hour" on the admin home page for an hour (2026-12-17 06:20 UTC).
Nothing was kept, and the drill passed. Row 120 plans to widen that count to 24 hours,
which would make the false alarm last a day.

Vision: the admin home page must show real problems only, or real ones get ignored.
Promise to families: **not touched**.

**Widened 2026-12-17, after the final review.** Two more places did the same thing:

- The drill's postgres, store and import containers are created by `restore.sh --into`,
  which had its own `compose_p` without `-f`.
- The nightly backup's `photos export` (`backup_make_night`, `scripts/nuc/lib/backup.sh`)
  streams the whole bucket through a one-off api container too. On the NUC, the
  2026-12-17 11:00 UTC backup, the first since row 115, wrote 5,799 "Buffer full" lines
  to docker.service. The tracker had said the backup was not affected. That was wrong.

Both now load `docker-compose.yml` alone: `restore.sh --into` in its `compose_p`, and the
backup's export through `pd_compose_local_logs`. Production's own restore keeps the
override, because its `up -d api worker beat` must keep their fluentd logging. Checked
read-only on the NUC (Compose v5.8.1): with `-f docker-compose.yml` the project name is
still `perfect-day` and no service has the fluentd driver.

## Approaches

- **Chosen: the drill's compose calls name `docker-compose.yml` alone** (`docker compose
  -f docker-compose.yml -p perfect-day-drill …` in `compose_p`). `-f` overrides
  `COMPOSE_FILE`. The drill's containers then use Docker's default local log files, which
  are deleted with the containers (`down -v`, `run --rm`). The drill needs nothing from
  the NUC override: it runs postgres, the store and one-off api containers, and none of
  them use the logs database.
- Not chosen: send the export's output to a file instead of a pipe. Only the export would
  be fixed: the drill's postgres and store would still log to Fluent Bit under the live
  service names.
- Not chosen: a "Don't keep" log rule. That only hides the lines after they arrive. It
  doesn't stop Docker's buffer filling up, and the "Buffer full" errors would still come.

## Design

- `scripts/nuc/drill.sh`: `compose_p` adds `-f docker-compose.yml`. A comment says why.
- `scripts/nuc/restore.sh`: the `--into` branch's `compose_p` adds `-f docker-compose.yml`.
  The production branch keeps `pd_compose`.
- `scripts/nuc/lib/backup.sh`: `pd_compose_local_logs` (`-f docker-compose.yml --profile
  nuc`), used only for the photo export's `run`. Never for `up`.
- Tests: `backup.test.sh` (the export loads the base file alone, the dump doesn't),
  `restore.test.sh` (`--into` calls load the base file alone, production never uses
  `-f`).
- `scripts/nuc/tests/drill-status.test.sh` (docker is a PATH shim recording calls): every
  `docker compose` call the drill makes carries `-f docker-compose.yml` and never names
  `docker-compose.nuc.yml`.
- `deploy/nuc-ops.md` § B7: one line saying the drill's containers keep their output
  local.

## Verify

- `make test-all` (runs the NUC script tests).
- On the NUC, at the next drill: `DRILL PASSED`, no "Buffer full" lines from docker.service
  during the run, and Needs attention stays clear.
- On the NUC, after the next nightly backup (11:00 UTC): backup `ok`, and no "Buffer
  full" lines from docker.service around it.
