#!/usr/bin/env bash
# Tests for scripts/run-script-tests.sh, which runs the *.test.sh files side by side:
# a failure must never be lost, and "no tests found" must never look like a pass.
# Usage: bash scripts/tests/run-script-tests.test.sh
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RUN="${ROOT}/scripts/run-script-tests.sh"
WORK="$(mktemp -d)"; trap 'rm -rf "${WORK}"' EXIT
FAILS=0
unset SCRIPT_TEST_JOBS  # set by whoever runs this file; each case below picks its own
check() { # check <description> <expected> <actual>
    if [ "$2" = "$3" ]; then echo "  ok   $1"; else echo "  FAIL $1 (expected '$2', got '$3')"; FAILS=$((FAILS + 1)); fi
}
has() { case "$1" in *"$2"*) echo yes ;; *) echo no ;; esac; }
run() { # run <args...>: sets OUT and CODE
    CODE=0; OUT="$(bash "${RUN}" "$@" 2>&1)" || CODE=$?
}

mkdir -p "${WORK}/good" "${WORK}/bad" "${WORK}/empty"
echo 'echo "good one ran"' > "${WORK}/good/a.test.sh"
echo 'echo "good two ran"' > "${WORK}/good/b.test.sh"
echo 'echo "not a test"; exit 1' > "${WORK}/good/helper.sh"
echo 'echo "why it broke" >&2; exit 3' > "${WORK}/bad/c.test.sh"
echo 'set -e; false; echo "unreachable"' > "${WORK}/bad/d.test.sh"

run "${WORK}/good"
check "all passing: exit 0" 0 "${CODE}"
check "shows each test's output" "yes yes" "$(has "${OUT}" "good one ran") $(has "${OUT}" "good two ran")"
check "runs only *.test.sh files" no "$(has "${OUT}" "not a test")"
check "says how many ran" yes "$(has "${OUT}" "All 2 script tests passed")"

run "${WORK}/good" "${WORK}/bad"
check "any failing: exit 1" 1 "${CODE}"
check "shows the failing test's error output" yes "$(has "${OUT}" "why it broke")"
check "names every failing test at the end" "yes yes" \
    "$(has "${OUT##*FAILED}" "c.test.sh") $(has "${OUT##*FAILED}" "d.test.sh")"
check "the passing tests still ran" yes "$(has "${OUT}" "good two ran")"

run "${WORK}/empty"
check "no tests found: exit 1" 1 "${CODE}"
run "${WORK}/good" "${WORK}/no-such-folder"
check "a missing folder: exit 1" 1 "${CODE}"

# Side by side: each waits for the other to start, so one at a time would time out.
mkdir -p "${WORK}/pair"
for n in 1 2; do
    cat > "${WORK}/pair/p${n}.test.sh" <<PAIR
touch "${WORK}/started-${n}"
for _ in \$(seq 1 50); do [ -e "${WORK}/started-$((3 - n))" ] && exit 0; sleep 0.1; done
exit 1
PAIR
done
run "${WORK}/pair"
check "two tests run at the same time" 0 "${CODE}"
rm -f "${WORK}"/started-*
SCRIPT_TEST_JOBS=1 run "${WORK}/pair"
check "SCRIPT_TEST_JOBS=1 runs one at a time" 1 "${CODE}"

# A test marked "# run-alone:" never overlaps another, and still counts.
rm -f "${WORK}"/started-*
sed -i.bak '1s/^/# run-alone: depends on real seconds\n/' "${WORK}/pair/p2.test.sh"
run "${WORK}/pair"
check "a run-alone test does not overlap the others" 1 "${CODE}"
mkdir -p "${WORK}/alone"
printf '# run-alone: test\nexit 4\n' > "${WORK}/alone/e.test.sh"
run "${WORK}/good" "${WORK}/alone"
check "a failing run-alone test: exit 1" 1 "${CODE}"
check "  ...and is named" yes "$(has "${OUT##*FAILED}" "e.test.sh")"
check "  ...and the others still ran" yes "$(has "${OUT}" "good two ran")"

echo
if [ "${FAILS}" -eq 0 ]; then echo "All script-runner tests passed."; else echo "${FAILS} failed."; exit 1; fi
