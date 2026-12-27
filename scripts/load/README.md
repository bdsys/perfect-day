# Load test (tracker row 135 item 6)

How many people at once the API can serve before it gets slow (95th percentile over 1 s) or
starts failing. A one-off, run by hand on a laptop: there is no dashboard for it.

**Andrew, 2026-12-27: don't run it yet.** It was built and tested without sending any load;
the first run waits for his go-ahead.

## What it never does

- **Never the NUC.** `visit.js` refuses any target but `http://127.0.0.1:<port>` or
  `http://localhost:<port>`, and `run.py` refuses to start on the NUC.
- **Never the dev stack.** `run.py` starts its own Postgres, Redis and Garage containers and
  its own API on a random port, and they are gone when it ends. k6 runs on this machine, not
  in a container: with Docker Desktop, a container's 127.0.0.1 is Docker's own machine, so it
  could never reach the API. Nothing uses ports 3000, 8000 or 5432, and the dev database is
  untouched.
- **No family data, no Google, no AI.** It seeds made-up accounts `load-<n>@example.com`
  with random bytes for photos. The worker doesn't run, so nothing is drafted.

## Running it

It takes the machine for about 12 minutes per visits run (setup, 10 minutes of load, the
findings) and needs about 4 GB free. Ask the other sessions first and run it through
`.worktrees/.autorun/heavy.sh`.

```bash
apps/api/.venv/bin/python scripts/load/run.py --out /tmp/load-visits --scenario visits
apps/api/.venv/bin/python scripts/load/run.py --out /tmp/load-sign-ins --scenario sign-ins
# Slower, like the NUC: --cpu gives the API that percent of one core (needs systemd --user)
apps/api/.venv/bin/python scripts/load/run.py --out /tmp/load-visits-capped --cpu 40
```

`--peak` (default 30) and `--minutes` (default 10) change the ramp; `--users` (default 30)
is how many accounts to seed. `--out` must be a new folder.

The first run downloads k6 2.4.0 (31 MB) into `~/.cache/perfect-day/k6/` and refuses it
unless its checksum is the one pinned in `run.py` (from the release's checksums file). Before
any load, one request to `/healthz` checks the API answers; if not, it stops.

## What a visit is

`visit.js`, one person: sign in the first time and refresh after that, then home, their
diary, an entry and its 6 photos, with 3 s between pages, once a minute. The calls are
production's own, from Grafana's 7-day route counts on 2026-12-27.

The `sign-ins` scenario is everyone signing in at the same moment, once. Signing in is the
heaviest call: argon2 takes about 64 MB and real processor time for each one.

## The findings

`DIR/findings.md` (also printed):

- each step's 95th percentile;
- at how many people the API was first **slow** (a 30-second window's p95 over 1 s), first
  had **errors** (no answer or a 5xx) over 1% of requests, first had over 1% **rate-limited**
  (429), or **finished nothing** for 75 s (longer than a person's minute between visits);
- any other answer that isn't 2xx (a 401, a 404) is listed as **unexpected**, and the run
  fails: it means the test itself is wrong, not the API. It also fails if k6's output has no
  requests, no people count or no step tags;
- the API's peak memory and processor time per request.

Also in `DIR`: `points.json` (k6's raw points), `api.csv` (memory and processor once a
second) and `accounts.json`.

**Caveats:** a laptop is not the NUC (`--cpu` is a stand-in); the web server is left out
(its pages are drawn in the browser, so the API does the work); one API process, as in
production; both rate limits are lifted in the throwaway API, because they count per
address (and per path) and every k6 person comes from 127.0.0.1, while each family member
has their own.

Tests: `apps/api/tests/unit/test_load_findings.py`, `apps/api/tests/integration/test_load_seed.py`,
`scripts/tests/load-visit.test.sh`.
