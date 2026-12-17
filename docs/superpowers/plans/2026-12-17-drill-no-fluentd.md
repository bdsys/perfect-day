# Row 119: drill keeps its output local Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The restore drill's containers stop sending their output to Fluent Bit, so a drill no longer floods Docker's log buffer and raises a false "errors" alarm.

**Architecture:** `compose_p` in `scripts/nuc/drill.sh` passes `-f docker-compose.yml`, which overrides `COMPOSE_FILE` from `app.env`. The drill's containers then use Docker's default local logs, which are removed along with them.

**Tech Stack:** bash, Docker Compose, the shell test harness in `scripts/nuc/tests/`.

**Spec:** `docs/superpowers/specs/2026-12-17-drill-no-fluentd-design.md`

## Global Constraints

- Every `docker compose` call the drill makes names `docker-compose.yml` alone and never `docker-compose.nuc.yml`.
- Nothing else about the drill changes: project `perfect-day-drill`, the checks, the status file, the teardown.

## Review Focus

1. **Teardown on a failed run** (`compose_p down -v` in `teardown`) also uses `-f`. Otherwise Compose may resolve a different set of services. Test: the call log for the "NAS fetch fails" case contains `-f docker-compose.yml -p perfect-day-drill down -v`.
2. **The `docker ps --filter label=…` check** isn't a compose call, so it needs nothing. No test.
3. **A later edit that calls `docker compose` directly**, bypassing `compose_p`: the test fails on any recorded `docker compose` line without the `-f`.

---

### Task 1: drill uses the base compose file only

**Files:**
- Modify: `scripts/nuc/drill.sh:26` (`compose_p`)
- Modify: `deploy/nuc-ops.md` § B7 (one line)
- Test: `scripts/nuc/tests/drill-status.test.sh`

- [ ] **Step 1: Write the failing test.** At the end of the existing "the NAS fetch fails" case (its docker shim logs every call to `${CALLS}/docker`), add:

```bash
check "every compose call names docker-compose.yml alone" \
    bash -c '! grep "^docker compose" "$1" | grep -v -- "-f docker-compose.yml -p perfect-day-drill"' _ "${CALLS}/docker"
check "never the NUC override" bash -c '! grep -q "docker-compose.nuc.yml" "$1"' _ "${CALLS}/docker"
```

Add the same two checks to every other case in the file that runs the drill far enough to call compose.

- [ ] **Step 2: Run it and see it fail.** `bash scripts/nuc/tests/drill-status.test.sh` should show `FAIL every compose call names docker-compose.yml alone`.

- [ ] **Step 3: Implement.** Change `compose_p` to `docker compose -f docker-compose.yml -p "${PROJECT}" "$@"`, with a comment above it: `# Row 119: docker-compose.yml alone. COMPOSE_FILE in app.env also loads the NUC override, whose fluentd logging would send the drill's output (the whole photo bucket, through photos export) to Fluent Bit and fill Docker's buffer.` In `deploy/nuc-ops.md` § B7, add one sentence: the drill's containers keep their output in Docker's local logs, deleted with them (row 119).

- [ ] **Step 4: Run it and see it pass.** Run `bash scripts/nuc/tests/drill-status.test.sh`, then `make test-scripts`. Both pass with no `FAIL`.

- [ ] **Step 5: Commit.** `git commit -am "fix(drill): drill containers log locally, not to Fluent Bit (row 119)"`

### Task 2: tracker, checks, PR

- [ ] **Step 1:** Row 119 status: `built 2026-12-17 (spec …drill-no-fluentd-design.md); PR #…`. Commit.
- [ ] **Step 2:** `make test-all`, then the dev-stack check (not at the same time as row 116's runs: they share ports).
- [ ] **Step 3:** Push, open the PR, CI green. Merge and deploy on Andrew's go-ahead. Verify on the NUC that `drill.sh` uses `-f` (it reads the script from the checkout, so a deploy is enough). The real check comes at the next drill: DRILL PASSED, and no `Buffer full` lines from docker.service during it (`journalctl -u docker --since …`).
