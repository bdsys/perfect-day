# Row 119: the restore drill's containers keep their output local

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
- `scripts/nuc/tests/drill-status.test.sh` (docker is a PATH shim recording calls): every
  `docker compose` call the drill makes carries `-f docker-compose.yml` and never names
  `docker-compose.nuc.yml`.
- `deploy/nuc-ops.md` § B7: one line saying the drill's containers keep their output
  local.

## Verify

- `make test-all` (runs the NUC script tests).
- On the NUC, at the next drill: `DRILL PASSED`, no "Buffer full" lines from docker.service
  during the run, and Needs attention stays clear.
