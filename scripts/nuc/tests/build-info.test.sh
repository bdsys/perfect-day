#!/usr/bin/env bash
# Row 99: the deploy stamps the commit and build time into the web image, in the runner
# stage's last step (so `next build` stays cached), and the footer reads them at request time.
# Usage: bash scripts/nuc/tests/build-info.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${HERE}/../../.."
FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

DF="${ROOT}/apps/web/Dockerfile"
UPDATE="${ROOT}/scripts/nuc/40-update.sh"
COMPOSE="${ROOT}/docker-compose.yml"

echo "Dockerfile: the stamp is in the runner stage, after the build"
runner_has() { awk '/^FROM .* AS runner/{r=1} r' "${DF}" | grep -qE "$1"; }
check "runner takes BUILD_SHA" runner_has '^ARG BUILD_SHA='
check "runner takes BUILD_TIME" runner_has '^ARG BUILD_TIME='
check "runner sets PD_BUILD_SHA and PD_BUILD_TIME" runner_has 'PD_BUILD_SHA=\$\{BUILD_SHA\}.*|PD_BUILD_TIME=\$\{BUILD_TIME\}'
check "the builder stage doesn't take them (next build stays cached)" bash -c "! awk '/^FROM .* AS runner/{exit} 1' '${DF}' | grep -q 'BUILD_SHA'"

echo "compose passes them to the web build"
check "BUILD_SHA build arg" bash -c "web_build() { awk '/^  web:/{w=1} w && /^  [a-z-]+:\$/ && !/^  web:/{exit} w' '${COMPOSE}'; }; web_build | grep -qF 'BUILD_SHA: \${BUILD_SHA:-}'"
check "BUILD_TIME build arg" bash -c "web_build() { awk '/^  web:/{w=1} w && /^  [a-z-]+:\$/ && !/^  web:/{exit} w' '${COMPOSE}'; }; web_build | grep -qF 'BUILD_TIME: \${BUILD_TIME:-}'"

echo "Row 81: the API image carries the commit too, in its last step"
API_DF="${ROOT}/apps/api/Dockerfile"
check "API image takes BUILD_SHA after the code" bash -c "awk '/^COPY \\. \\./{c=1} c' '${API_DF}' | grep -qE '^ARG BUILD_SHA='"
check "API image sets PD_BUILD_SHA" grep -qE '^ENV PD_BUILD_SHA=\$\{BUILD_SHA\}' "${API_DF}"

echo "40-update.sh sets them before building"
before_build() { awk -v pat="$1" 'index($0, pat){f=1} /docker compose --profile nuc build/{exit !f}' "${UPDATE}"; }
check "exports BUILD_SHA from the new commit" before_build 'export BUILD_SHA="${NEW_SHA}"'
check "exports BUILD_TIME in UTC" before_build 'export BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"'

if [ "${FAILS}" -ne 0 ]; then echo "${FAILS} failed"; exit 1; fi
echo "all passed"
