# Row 135 item 6: one-off load test, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A repeatable k6 load test that tells us roughly how many people at once the API can
serve before it slows (p95 over 1 s) or starts failing, built now and **run only when Andrew
says so**.

**Architecture:** `scripts/load/visit.js` (k6) plays one family member's visit, built from
production's real request mix: sign in once, then home, a diary, an entry and its photos,
once a minute. `scripts/load/run.py` (Python, the same pattern as
`scripts/bench/photo_burst.py`) starts throwaway Postgres and Garage containers and the API
on a random port, optionally capped to a share of one core, seeds made-up accounts, runs the
`grafana/k6` container against it, samples the API's memory and processor time, and turns
k6's raw points into a short findings table.

**Tech Stack:** k6 (container `grafana/k6`, pinned), Python 3.12 with testcontainers, pytest.

**Spec:** `docs/superpowers/specs/2026-12-23-row-135-telemetry-next-steps-design.md` § 6 (and
§ Verification, § Left to the builder). Andrew 2026-12-27: "yeah sure but let's not load
test on the laptop yet."

## Global Constraints

- **Nothing in this plan sends load anywhere until Andrew says go.** Tasks 1 to 3 build and
  test without sending a single request to a running API from k6. Task 4 (the run and the
  write-up) starts only after Andrew's explicit go-ahead in the conversation.
- **Never the NUC** (spec): the script refuses any target but `http://127.0.0.1:<port>` or
  `http://localhost:<port>`; the harness refuses to start on the NUC.
- 1 to 30 people at once over 10 minutes (spec). Slow means p95 over 1 s (spec).
- Made-up data only: `load-<n>@example.com` accounts, random bytes for photos, in throwaway
  containers that are gone after the run. No family data, no Google, no AI (no worker runs).
- No dashboard (spec: a one-off, not a live number). The write-up says so.
- Promise to families: not touched (nothing about a family is read or sent anywhere).
- Before merge: `make test-all`, then the dev-stack check (CLAUDE.md), through
  `.worktrees/.autorun/heavy.sh` with `TEST_WORKERS=2`; ask the backlog session before
  merging.

## Decisions made here (Claude's calls, for Andrew to check)

1. **Throwaway containers, not the dev stack** (the spec says "the dev stack"). The dev stack
   shares ports 3000/8000/5432 with the other session's checks, and seeding 30 accounts would
   litter Andrew's dev database. `photo_burst.py` already runs the API this way. Cost if
   wrong: the numbers leave out the Next.js server; its pages are browser-drawn ("use
   client"), so on the NUC the API does the work and the web server mostly sends files.
2. **The request mix is production's,** from Grafana's 7-day route counts on 2026-12-27:
   photos 1,547, feed summary 1,502, refresh 1,470, then the diary/entry/account calls a page
   load makes (~700 each). Each step below lists its calls.
3. **Each person signs in once, then refreshes each visit,** as families do (707 sign-ins a
   week, mostly the browser check, against 1,470 refreshes). A separate scenario signs in
   30 times at once, because argon2 (time 3, memory 64 MiB, parallelism 4: checked
   2026-12-27) makes sign-in the heaviest call: 30 at once is about 1.9 GB.
4. **The sign-in limit is raised in the throwaway API** (`RATE_LIMIT_AUTH=1000/minute`): every
   k6 user comes from 127.0.0.1, unlike families. The per-person limit (100/minute) stays as
   in production; one visit a minute is about 25 requests, so a 429 is a real finding and is
   counted on its own line.
5. **Windows of 30 s; "errors start" means more than 1% failed in a window.** The spec names
   only the 1 s p95.
6. **The tool merges before the run; the write-up is a later docs PR** (the spec says one PR
   per item). The tool can't run by itself, and holding the PR open for days would rot it.
7. **`photo_burst.py` is not changed.** The harness imports its `start_api`, `cpu_seconds`,
   `KEY` and `SECRET` and repeats its 15 lines of Garage setup: photo_burst has no tests, so
   refactoring it can't be proven safe.

## Review Focus

1. Someone runs it at production by mistake (a typo'd `BASE`): the script must refuse before
   sending anything. Task 2's test.
2. A burst of 429s reads as "the NUC ran out": 429s must be counted apart from other errors.
   Task 1's test.
3. A 30-second window where nothing finished (everything stuck) must not read as fast.
   Task 1's test.
4. A seeded photo the seeded account can't open (wrong owner or key) would make every photo
   step a 404 and look like an error point. Task 3's test.
5. Ctrl-C mid-run leaves the API process or containers behind. The harness stops the API's
   process group and leaves the containers to testcontainers' context managers; reviewer
   checks this by reading (no test: it needs a real interrupt).

---

### Task 1: Reading k6's points into findings

**Files:**
- Create: `scripts/load/findings.py`
- Test: `apps/api/tests/unit/test_load_findings.py` (loads the module by path, as
  `test_grafana_alerting.py` loads `scripts/grafana/apply.py`)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Point: t: float; vus: int; ms: float; status: int; step: str`
  - `@dataclass(frozen=True) class Findings: slow_at_vus: int | None; errors_at_vus: int | None; stalled_at_vus: int | None; p95_by_step: dict[str, float]; requests: int; errors: int; rate_limited: int`
  - `read_k6_json(path: Path) -> tuple[list[Point], list[tuple[float, int]]]`: k6 `--out json`
    lines. The first list: `http_req_duration` Points (`data.value` ms, `data.tags.status`,
    `data.tags.step`), each given the latest `vus` Point at or before its time (0 before the
    first). The second: every `vus` Point as `(t, people)`, so a window where nothing
    finished still has a people count.
  - `analyse(points: list[Point], vus_by_time: list[tuple[float, int]], window_s: int = 30, slow_ms: float = 1000, error_share: float = 0.01) -> Findings`
  - `markdown(f: Findings) -> str`: a table, one row per step, then the three "at N people"
    lines ("not reached" when None).
- An error is status 0 or ≥ 500, or 429; `rate_limited` counts the 429s on their own (they are
  in `errors` too). A window's people count is the highest `vus` in it.

- [ ] **Step 1: Write the failing tests**

```python
def test_slow_point_is_first_window_over_one_second(): ...
    # windows 0-30 s at 5 people all 200 ms; 30-60 s at 12 people, 95th percentile 1,400 ms
    assert analyse(points).slow_at_vus == 12

def test_errors_start_needs_more_than_one_percent(): ...
    # 1 failure in 200 requests (0.5%) at 10 people: not reached; 3 in 100 at 20 people
    assert analyse(points).errors_at_vus == 20

def test_rate_limited_counted_apart(): ...
    f = analyse([...three 429s, ten 200s...])
    assert (f.rate_limited, f.errors) == (3, 3)

def test_window_with_nothing_finished_is_stalled_not_fast(): ...
    # requests in 0-30 s and 60-90 s, none in 30-60 s while vus Points say 25 people
    f = analyse(points)
    assert f.stalled_at_vus == 25 and f.slow_at_vus is None

def test_read_k6_json_joins_people_count(tmp_path): ...
    # vus 3 at t0, a request at t0+1 s, vus 7 at t0+2 s, a request at t0+3 s
    points, vus_by_time = read_k6_json(path)
    assert [p.vus for p in points] == [3, 7] and [v for _, v in vus_by_time] == [3, 7]

def test_markdown_says_not_reached(): ...
    assert "Slow (p95 over 1 s) at: not reached" in markdown(Findings(None, None, None, {}, 0, 0, 0))
```

The `analyse` tests pass both lists; "stalled" is the first window after the first request
where `vus_by_time` shows people but no request finished.

- [ ] **Step 2: Run them to see them fail**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_load_findings.py -q`
Expected: FAIL (`scripts/load/findings.py` not found)

- [ ] **Step 3: Implement `scripts/load/findings.py`** (standard library only; p95 by the
  nearest-rank method, the same one `photo_burst.percentile_ms` uses)

- [ ] **Step 4: Run them to see them pass**

Run: `cd apps/api && .venv/bin/pytest tests/unit/test_load_findings.py -q && .venv/bin/ruff check tests/unit/test_load_findings.py ../../scripts/load/findings.py`
Expected: 6 passed; ruff clean

- [ ] **Step 5: Commit** `feat(load): read k6 points into findings (row 135 item 6)`

### Task 2: The visit script

**Files:**
- Create: `scripts/load/visit.js`
- Test: `scripts/tests/load-visit.test.sh` (runs in `make test-scripts`; uses
  `docker run --rm grafana/k6:<tag> inspect`, which runs the script's setup code and prints its
  options **without sending any request**)

**Interfaces:**
- Consumes: the accounts file from Task 3, `ACCOUNTS=/out/accounts.json`: a JSON list of
  `{email, password, diary_id, entry_ids: [str], photo_ids: [str]}`.
- Env: `BASE` (required), `PEAK` (default 30), `MINUTES` (default 10), `SCENARIO`
  (`visits` default, or `sign-ins`).
- Every request carries `tags: {step: <name>}` with step one of `sign-in`, `refresh`, `home`,
  `diary`, `entry`, `photo`.

**What a visit does** (each person, once a minute: the iteration sleeps out the rest of its
60 s; a 3 s pause between pages):
- First iteration only: `POST /v1/auth/login` (step `sign-in`). Later iterations:
  `POST /v1/auth/refresh` (step `refresh`) with header `Origin: http://localhost:3000` and
  the latest `refresh_token` cookie sent explicitly through the request's `cookies` param:
  the API marks it Secure, so k6 won't send it over http by itself. Read the new cookie from
  each reply's `cookies.refresh_token`.
- `home`: `GET /v1/auth/me`, `/v1/auth/me/plan`, `/v1/integrations`, `/v1/feed/summary`,
  `/v1/diaries`.
- `diary`: `GET /v1/diaries/{d}`, `/v1/diaries/{d}/entries`, `/v1/diaries/{d}/entries/ai-status`,
  `/v1/diaries/{d}/scan`, `/v1/diaries/{d}/coming-up`, `/v1/diaries/{d}/on-this-day`, then
  `POST /v1/diaries/{d}/entries/seen`.
- `entry` (a random entry of the account's): `GET /v1/entries/{e}`,
  `/v1/entries/{e}/photo-imports`, `/v1/entries/{e}/talk`, `/v1/entries/{e}/photo-shares`.
- `photo`: that entry's photos, `GET /v1/photos/{p}?kind=thumb`, 6 at once with
  `http.batch` (the web app's thumbnail queue).
- `SCENARIO=visits`: executor `ramping-vus`, stages `[{duration: (MINUTES-1)+'m', target: PEAK},
  {duration: '1m', target: PEAK}]`, person N uses account `(N-1) % accounts.length`.
- `SCENARIO=sign-ins`: executor `per-vu-iterations`, `vus: PEAK`, `iterations: 1`: everyone
  signs in at the same moment, nothing else.
- No k6 thresholds: findings come from Task 1, not from k6 passing or failing.
- Image: pin `grafana/k6` to the current release tag when building (not `latest`) and name it
  in the file's header comment and in the test.

- [ ] **Step 1: Write the failing test** `scripts/tests/load-visit.test.sh`: with a two-account
  file in a temp dir, assert
  - `inspect` with `-e BASE=http://127.0.0.1:8123` exits 0 and its JSON shows the
    `visits` scenario as `ramping-vus` whose stage targets end at 30 and whose durations add
    up to 10 minutes;
  - `-e SCENARIO=sign-ins` shows `per-vu-iterations` with `vus` 30;
  - `inspect` exits non-zero and prints `refusing` for each of
    `https://perfectday-api.andrewlass.com`, `http://192.168.1.116:8000`, an empty `BASE`.
- [ ] **Step 2: Run it to see it fail**: `bash scripts/tests/load-visit.test.sh`. Expected:
  FAIL (no `scripts/load/visit.js`)
- [ ] **Step 3: Write `scripts/load/visit.js`** as specified above; the refusal is a `throw`
  in the init code, before `options` is used.
- [ ] **Step 4: Run it to see it pass**: same command. Expected: PASS, and no request sent
  (inspect has no target to reach: the base is a closed port).
- [ ] **Step 5: Commit** `feat(load): the k6 visit script, local targets only (row 135 item 6)`

### Task 3: The harness

**Files:**
- Create: `scripts/load/run.py`, `scripts/load/README.md` (how to run it, what it never does)
- Test: `apps/api/tests/integration/test_load_seed.py` (uses the integration fixtures
  `db_session`, `client`, `photos_bucket`)
- Test: `apps/api/tests/unit/test_load_findings.py` (adds the NUC refusal test)

**Interfaces:**
- Consumes: Task 1's `read_k6_json`, `analyse`, `markdown`; Task 2's `visit.js` and its env
  and accounts file; from `scripts/bench/photo_burst.py` (imported by path, unchanged):
  `start_api(api_dir, env, cpu) -> (Popen, port)`, `cpu_seconds(pid) -> float`, `KEY`,
  `SECRET`.
- Produces:
  - `async def seed_accounts(db: AsyncSession, users: int, entries: int = 10, photos: int = 6, size: int = 37_000) -> list[dict]`:
    per account, a user `load-<n>@example.com` with password `LOAD_PASSWORD`
    (`"load-test-only-not-secret"`, hashed with `app.core.security.hash_password`;
    `email_verified_at` and `ai_agreed_at` set to now and `ai_agreement_version` to the API's
    current `app.core.ai_agreement.AI_TERMS_VERSION`, so no page is blocked), one diary,
    `entries` published entries, `photos` photos per entry (random bytes, encrypted and
    stored the way `photo_burst.seed` does). Returns the accounts-file rows.
  - `refuse_on_nuc() -> None`: `SystemExit("refusing: this is the NUC")` when
    `/opt/perfect-day/scripts/nuc` exists.
  - CLI: `apps/api/.venv/bin/python scripts/load/run.py --out DIR [--peak 30] [--minutes 10]
    [--users 30] [--cpu 0] [--scenario visits|sign-ins]`. It: refuses on the NUC; starts
    Postgres `postgres:16-alpine` and Garage (image from `docker-compose.yml`, as
    photo_burst); migrates; seeds; writes `DIR/accounts.json`; starts the API with
    photo_burst's env plus `RATE_LIMIT_AUTH=1000/minute`; samples the API's resident memory
    (`/proc/<pid>/status` VmRSS) and `cpu_seconds` once a second into `DIR/api.csv`; runs
    `docker run --rm --network host -v DIR:/out -v scripts/load:/s grafana/k6:<tag> run
    -e BASE=http://127.0.0.1:<port> -e PEAK -e MINUTES -e SCENARIO -e ACCOUNTS=/out/accounts.json
    --out json=/out/points.json /s/visit.js`; stops the API's process group in a `finally`;
    writes `DIR/findings.md` (Task 1's `markdown`, plus peak memory in MB and processor
    seconds per request) and prints it.

- [ ] **Step 1: Write the failing tests**

```python
# integration
async def test_seeded_account_signs_in_and_opens_its_photo(db_session, client, photos_bucket):
    [acct] = await seed_accounts(db_session, users=1, entries=1, photos=1, size=100)
    r = await client.post("/v1/auth/login", json={"email": acct["email"], "password": LOAD_PASSWORD})
    assert r.status_code == 200
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await client.get(f"/v1/diaries/{acct['diary_id']}/entries", headers=h)).status_code == 200
    assert (await client.get(f"/v1/photos/{acct['photo_ids'][0]}?kind=thumb", headers=h)).status_code == 200

async def test_seeded_accounts_are_made_up(db_session):
    accts = await seed_accounts(db_session, users=3, entries=1, photos=1, size=10)
    assert [a["email"] for a in accts] == ["load-1@example.com", "load-2@example.com", "load-3@example.com"]

# unit
def test_harness_refuses_on_the_nuc(tmp_path, monkeypatch): ...
    # point the NUC marker path at tmp_path/opt/perfect-day/scripts/nuc (module constant NUC_MARKER)
    with pytest.raises(SystemExit, match="refusing"):
        refuse_on_nuc()
```

- [ ] **Step 2: Run them to see them fail**: `cd apps/api && .venv/bin/pytest
  tests/integration/test_load_seed.py tests/unit/test_load_findings.py -q`. Expected: FAIL
  (`scripts/load/run.py` not found)
- [ ] **Step 3: Implement `scripts/load/run.py` and `scripts/load/README.md`** (README: the
  command, that it never runs against the NUC or the dev stack, how long it takes, what the
  findings mean; app imports inside functions, as photo_burst does, so the module loads
  without the API on the path)
- [ ] **Step 4: Run them to see them pass**, then `python scripts/load/run.py --help`.
  Expected: 2 passed (integration) and 7 passed (unit: Task 1's 6 and the refusal);
  `--help` prints the flags. **Do not run the
  harness itself.**
- [ ] **Step 5: Commit** `feat(load): throwaway-stack harness and seeding (row 135 item 6)`

Then the checks before merge (Global Constraints), the final review, the PR, and ask the
backlog session before merging. No deploy: nothing here runs on the NUC.

### Task 4: The run and the write-up (**only after Andrew says go**)

**Files:**
- Create: `docs/load-test.md`
- Modify: `POC_PHASE2_TODO.md` (row 135 item 6 done)

- [ ] **Step 1: Ask the other sessions for the PC** (it takes the machine for about 25
  minutes; run through `heavy.sh`), and check free memory (`free -m`): stop if under 4 GB.
- [ ] **Step 2: A stand-in for the NUC's speed.** Time 20 `hash_password` calls on the laptop
  and, read-only, in the NUC's running api container
  (`docker exec perfect-day-api-1 python -c ...`, about 2 s of one core). `--cpu` for the
  capped runs = 100 × laptop time ÷ NUC time, rounded to 5.
- [ ] **Step 3: Four runs:** `--scenario sign-ins` and `--scenario visits`, each uncapped and
  with that `--cpu`. Expected: each writes `findings.md`; none touches the dev stack (`docker
  ps` shows only the throwaway containers during, none after).
- [ ] **Step 4: Write `docs/load-test.md`**: the four findings tables; the API's peak memory
  against the NUC's free memory today (`free -m` on the NUC, read-only); what to watch
  (sign-in memory); the caveats (a laptop is not the NUC, the cap is a stand-in, the web
  server is left out, the request mix is from one week, no dashboard because it's a one-off);
  and the exact commands to rerun it.
- [ ] **Step 5: Docs PR** (CI only; ask the backlog session before merging). Mark item 6 done.

## Verification (spec § Verification, item 6)

- The write-up exists, with the command to rerun it (Task 4).
- Before that: Tasks 1 to 3's tests pass, `make test-all` and the dev-stack check pass, and
  `docker ps` shows nothing left over by the tests.
