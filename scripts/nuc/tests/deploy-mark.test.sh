#!/usr/bin/env bash
# Tests for scripts/nuc/lib/deploy-mark.sh: each deploy and rollback leaves a mark on the
# Grafana dashboards (an annotation; Andrew, 2026-12-23), and a deploy never fails
# because of it. curl is a PATH shim that records its arguments and what it read on
# standard input. Usage: bash scripts/nuc/tests/deploy-mark.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB="${HERE}/../lib/deploy-mark.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

mkdir -p "${WORK}/bin"
cat > "${WORK}/bin/curl" <<'SHIM'
#!/usr/bin/env bash
printf '%s\n' "$@" > "${CURL_ARGS}"
cat > "${CURL_STDIN}"
[ -n "${CURL_FAIL:-}" ] && exit 7
printf '%s' "${CURL_CODE:-200}"
SHIM
chmod +x "${WORK}/bin/curl"
export PATH="${WORK}/bin:${PATH}"
export CURL_ARGS="${WORK}/args" CURL_STDIN="${WORK}/stdin"
TOKEN="glsa_test-only-$RANDOM$RANDOM"

# A checkout with an ordinary commit and a GitHub merge commit.
REPO="${WORK}/repo"
git -c init.defaultBranch=main init -q "${REPO}"
git -C "${REPO}" -c user.name=t -c user.email=t@example.test commit -q --allow-empty -m "fix(logs): stderr stream"
PLAIN="$(git -C "${REPO}" rev-parse HEAD)"
git -C "${REPO}" -c user.name=t -c user.email=t@example.test commit -q --allow-empty \
    -m "Merge pull request #261 from bdsys/fix/row-131" -m "Row 131: tracebacks stay whole"
MERGE="$(git -C "${REPO}" rev-parse HEAD)"

export PD_DEPLOY_MARK_ENV="${WORK}/mark.env"
# shellcheck source=../lib/deploy-mark.sh
source "${LIB}"
cd "${REPO}"

echo "not_set_up"
rm -f "${CURL_ARGS}"
RC=0; OUT="$(deploy_mark deploy "${PLAIN}" 1000 2>&1)" || RC=$?
check "returns 0 without the settings file" test "${RC}" -eq 0
check "sends nothing" test ! -e "${CURL_ARGS}"
check "says it is not set up" grep -q "not set up" <<<"${OUT}"

printf 'GRAFANA_URL=https://stack.grafana.example.test/\nGRAFANA_MARK_TOKEN=%s\n' "${TOKEN}" > "${PD_DEPLOY_MARK_ENV}"

echo "deploy"
RC=0; OUT="$(deploy_mark deploy "${MERGE}" 1798000000000 2>&1)" || RC=$?
check "returns 0" test "${RC}" -eq 0
check "posts to the annotations API" grep -qx "https://stack.grafana.example.test/api/annotations" "${CURL_ARGS}"
check "the key is never on the command line" bash -c "! grep -q '${TOKEN}' '${CURL_ARGS}'"
check "the key goes in a header read from standard input" grep -qx "Authorization: Bearer ${TOKEN}" "${CURL_STDIN}"
check "the header is read from standard input" grep -qx -- "@-" "${CURL_ARGS}"
check "has a time limit" grep -qx -- "--max-time" "${CURL_ARGS}"
J="$(sed -n '/^{/p' "${CURL_ARGS}")"
check "tagged perfect-day and deploy" test "$(jq -c .tags <<<"${J}")" = '["perfect-day","deploy"]'
check "names the commit and the pull request's title" \
    test "$(jq -r .text <<<"${J}")" = "Deploy ${MERGE:0:7}: Row 131: tracebacks stay whole (#261)"
check "starts at the time given (ms)" test "$(jq .time <<<"${J}")" = 1798000000000
check "ends now, after the start" test "$(jq '.timeEnd > .time' <<<"${J}")" = true
check "says it was sent" grep -q "sent" <<<"${OUT}"

echo "plain_commit"
deploy_mark deploy "${PLAIN}" 1798000000000 >/dev/null 2>&1
J="$(sed -n '/^{/p' "${CURL_ARGS}")"
check "an ordinary commit uses its subject" test "$(jq -r .text <<<"${J}")" = "Deploy ${PLAIN:0:7}: fix(logs): stderr stream"

echo "kinds"
for kind in deploy-failed rollback rollback-failed; do
    deploy_mark "${kind}" "${PLAIN}" 1798000000000 >/dev/null 2>&1
    J="$(sed -n '/^{/p' "${CURL_ARGS}")"
    check "${kind} is tagged perfect-day and ${kind}" test "$(jq -c .tags <<<"${J}")" = "[\"perfect-day\",\"${kind}\"]"
done
J="$(sed -n '/^{/p' "${CURL_ARGS}")"
check "a failed rollback says so" test "$(jq -r .text <<<"${J}")" = "Failed rollback to ${PLAIN:0:7}: fix(logs): stderr stream"
RC=0; deploy_mark sideways "${PLAIN}" 1798000000000 >/dev/null 2>&1 || RC=$?
check "an unknown kind sends nothing and still returns 0" test "${RC}" -eq 0

echo "no_start_time"
deploy_mark deploy "${PLAIN}" "" >/dev/null 2>&1
J="$(sed -n '/^{/p' "${CURL_ARGS}")"
check "without a start time the mark is a moment" test "$(jq '.time == .timeEnd' <<<"${J}")" = true

echo "grafana_down"
export CURL_FAIL=1
RC=0; OUT="$(deploy_mark deploy "${PLAIN}" 1798000000000 2>&1)" || RC=$?
check "returns 0 when Grafana does not answer" test "${RC}" -eq 0
check "says it was not sent" grep -q "not sent" <<<"${OUT}"
unset CURL_FAIL
export CURL_CODE=401
RC=0; OUT="$(deploy_mark deploy "${PLAIN}" 1798000000000 2>&1)" || RC=$?
check "returns 0 on a refusal" test "${RC}" -eq 0
check "says which answer" grep -q "HTTP 401" <<<"${OUT}"
check "never prints the key" bash -c "! grep -q '${TOKEN}' <<<'${OUT}'"
unset CURL_CODE

echo "not_https"
printf 'GRAFANA_URL=http://stack.grafana.example.test\nGRAFANA_MARK_TOKEN=%s\n' "${TOKEN}" > "${PD_DEPLOY_MARK_ENV}"
rm -f "${CURL_ARGS}"
RC=0; deploy_mark deploy "${PLAIN}" 1798000000000 >/dev/null 2>&1 || RC=$?
check "refuses a plain-http address, returns 0" test "${RC}" -eq 0
check "and sends nothing" test ! -e "${CURL_ARGS}"

echo "not_a_commit"
printf 'GRAFANA_URL=https://stack.grafana.example.test\nGRAFANA_MARK_TOKEN=%s\n' "${TOKEN}" > "${PD_DEPLOY_MARK_ENV}"
RC=0; deploy_mark deploy "" 1798000000000 >/dev/null 2>&1 || RC=$?
check "an empty commit still returns 0" test "${RC}" -eq 0

if [ "${FAILS}" -gt 0 ]; then echo "deploy-mark: ${FAILS} failed"; exit 1; fi
echo "deploy-mark: all passed"
