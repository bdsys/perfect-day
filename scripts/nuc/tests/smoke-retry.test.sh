#!/usr/bin/env bash
# Tests for scripts/nuc/lib/smoke.sh: the deploy's smoke test shows why a check failed, and
# one failure right after a restart is tried again once (2026-12-06: PR #138's deploy failed
# 16/17 on its first /healthz just after the edge proxy was recreated, then passed 17/17 by
# hand, and the reason was hidden because the deploy sent the smoke test's errors to /dev/null).
# Usage: bash scripts/nuc/tests/smoke-retry.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB="${HERE}/../lib/smoke.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

# A fake smoke test: fails the first $FAIL_TIMES runs (counted in a file), printing its reason
# to stderr as the real one does; records each run's arguments and SMOKE_CLEANUP.
cat > "${WORK}/smoke" <<'FAKE'
#!/usr/bin/env bash
n=$(( $(cat "${COUNT}" 2>/dev/null || echo 0) + 1 )); echo "${n}" > "${COUNT}"
echo "run ${n} $* cleanup=${SMOKE_CLEANUP:-}" >> "${CALLS}"
echo "  ✓ GET /readyz (HTTP 200)"
if [ "${n}" -le "${FAIL_TIMES}" ]; then
    echo "  ✗ GET /healthz — expected HTTP 200, got HTTP 502" >&2
    echo "=== Results: 16 passed, 1 failed ==="; exit 1
fi
echo "=== Results: 17 passed, 0 failed ==="
FAKE
chmod +x "${WORK}/smoke"

# shellcheck source=../lib/smoke.sh
source "${LIB}"
export SMOKE_RETRY_SECONDS=0
try() { # try <fail times>: run it, keep output and status
    export COUNT="${WORK}/count" CALLS="${WORK}/calls" FAIL_TIMES="$1"
    rm -f "${COUNT}" "${CALLS}"
    RC=0; OUT="$(run_smoke "${WORK}/smoke" https://api.example 2>&1)" || RC=$?
}

echo "passes first time"
try 0
check "succeeds" test "${RC}" -eq 0
check "runs once" test "$(wc -l < "${WORK}/calls")" -eq 1
check "passes the URL and deletes its accounts" grep -qxF "run 1 https://api.example cleanup=1" "${WORK}/calls"

echo "one failure, then a pass: tried again once, succeeds"
try 1
check "succeeds" test "${RC}" -eq 0
check "runs twice" test "$(wc -l < "${WORK}/calls")" -eq 2
check "shows why the first try failed" grep -qF "got HTTP 502" <<<"${OUT}"
check "says it is trying again" grep -qi "again" <<<"${OUT}"

echo "fails twice: the deploy fails"
try 2
check "fails" test "${RC}" -ne 0
check "runs twice, no more" test "$(wc -l < "${WORK}/calls")" -eq 2
check "shows the reason" grep -qF "got HTTP 502" <<<"${OUT}"

echo "deploy uses it, and no longer hides the reason"
UPDATE="${HERE}/../40-update.sh"
check "40-update.sh sources the helper" grep -q 'lib/smoke.sh' "${UPDATE}"
check "40-update.sh calls run_smoke" grep -q 'run_smoke "${SMOKE_SCRIPT}"' "${UPDATE}"
check "40-update.sh no longer sends smoke errors to /dev/null" bash -c "! grep -q 'SMOKE_SCRIPT}\" .*2>/dev/null' '${UPDATE}'"

if [ "${FAILS}" -ne 0 ]; then echo "${FAILS} failed"; exit 1; fi
echo "all passed"
