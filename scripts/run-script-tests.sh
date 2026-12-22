#!/usr/bin/env bash
# Runs every *.test.sh in the given folders, several at a time (tracker row 130).
# Each test's output is kept apart and printed whole; any failure, a test that left no
# result, a missing folder, or no tests at all exits 1.
# A test here must not use a fixed host port, container name or folder: others run beside it.
# One that depends on real seconds says so on a line starting "# run-alone:"; those run
# first, one at a time, because a busy machine changes their result.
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
list() { # list <alone|together>: the index and path of each such test, NUL-separated
    local i kind
    for i in "${!TESTS[@]}"; do
        kind=together; if grep -q '^# run-alone:' "${TESTS[$i]}"; then kind=alone; fi
        if [ "${kind}" = "$1" ]; then printf '%s\0%s\0' "${i}" "${TESTS[$i]}"; fi
    done
}
run_list() { # run_list <alone|together> <how many at a time>
    list "$1" > "${WORK}/list"
    [ -s "${WORK}/list" ] || return 0
    xargs -0 -n 2 -P "$2" bash -c "${JOB}" "${WORK}" < "${WORK}/list" || true
}
echo "Running ${#TESTS[@]} script tests, ${JOBS} at a time (run-alone ones first)"
run_list alone 1
run_list together "${JOBS}"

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
