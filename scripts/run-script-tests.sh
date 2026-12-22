#!/usr/bin/env bash
# Runs every *.test.sh in the given folders, several at a time (tracker row 130).
# Each test's output is kept apart and printed whole; any failure, a test that left no
# result, a missing folder, or no tests at all exits 1.
# A test here must not use a fixed host port, container name or folder: others run beside it.
# Usage: scripts/run-script-tests.sh <folder>...    SCRIPT_TEST_JOBS=1 runs one at a time.
set -euo pipefail
JOBS="${SCRIPT_TEST_JOBS:-4}"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

TESTS=()
for dir in "$@"; do
    [ -d "${dir}" ] || { echo "run-script-tests: no such folder: ${dir}" >&2; exit 1; }
    for t in "${dir}"/*.test.sh; do
        [ -e "${t}" ] && TESTS+=("${t}")
    done
done
[ "${#TESTS[@]}" -gt 0 ] || { echo "run-script-tests: no *.test.sh found in: $*" >&2; exit 1; }

# One job: <index> <test>. Its exit code goes in a file; the job itself always succeeds,
# so xargs carries on and every test runs.
# shellcheck disable=SC2016  # expanded by the inner bash
JOB='code=0; bash "$2" > "$0/$1.log" 2>&1 < /dev/null || code=$?
echo "${code}" > "$0/$1.code"; echo "   finished (exit ${code}): $2"'
echo "Running ${#TESTS[@]} script tests, ${JOBS} at a time"
for i in "${!TESTS[@]}"; do printf '%s\0%s\0' "${i}" "${TESTS[$i]}"; done \
    | xargs -0 -n 2 -P "${JOBS}" bash -c "${JOB}" "${WORK}" || true

FAILED=()
for i in "${!TESTS[@]}"; do
    echo "== ${TESTS[$i]}"
    cat "${WORK}/${i}.log" 2>/dev/null || true
    code="$(cat "${WORK}/${i}.code" 2>/dev/null || echo "no result")"
    [ "${code}" = "0" ] || FAILED+=("${TESTS[$i]} (exit ${code})")
done
echo
if [ "${#FAILED[@]}" -gt 0 ]; then
    echo "FAILED: ${#FAILED[@]} of ${#TESTS[@]} script tests"
    printf '  %s\n' "${FAILED[@]}"
    exit 1
fi
echo "All ${#TESTS[@]} script tests passed."
