#!/usr/bin/env bash
# drill.sh writes drill-status.json for the admin panel on every way out (tracker
# row 62): a failure it names, and a run stopped part-way. rsync and docker are PATH
# shims; nothing is restored and nothing touches Docker, /var or /etc.
# Usage: bash scripts/nuc/tests/drill-status.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DRILL="${HERE}/../drill.sh"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

setup() { # setup <rsync shim body>
    WORK="$(mktemp -d "${TOP}/w.XXXX")"
    mkdir -p "${WORK}/bin" "${WORK}/etc" "${WORK}/log" "${WORK}/backups" "${WORK}/deploy" "${WORK}/calls"
    printf '#!/usr/bin/env bash\necho "docker $*" >> "${CALLS}/docker"\nexit 0\n' > "${WORK}/bin/docker"
    printf '#!/usr/bin/env bash\necho "rsync $*" >> "${CALLS}/rsync"\n%s\n' "$1" > "${WORK}/bin/rsync"
    chmod +x "${WORK}/bin/"*
    export PATH="${WORK}/bin:${PATH}" CALLS="${WORK}/calls" \
        PD_BACKUP_ROOT="${WORK}/backups" PD_ETC="${WORK}/etc" PD_LOG_DIR="${WORK}/log" \
        PD_DEPLOY_DIR="${WORK}/deploy" PD_NAS_URL="rsync://nas.invalid/Backups/perfect-day/nightly/"
    STATUS="${WORK}/log/status/drill-status.json"
}

# Row 119: the drill's containers keep their output in Docker's local logs. Every
# compose call names docker-compose.yml alone; COMPOSE_FILE in app.env would otherwise
# add docker-compose.nuc.yml, whose fluentd logging sent the drill's photo export to
# Fluent Bit and filled Docker's buffer.
check_local_logs() {
    check "every compose call names docker-compose.yml alone" \
        bash -c '! grep "^docker compose" "$1" | grep -qv -- "^docker compose -f docker-compose.yml -p perfect-day-drill "' _ "${CALLS}/docker"
    check "never the NUC override" bash -c '! grep -q "docker-compose.nuc.yml" "$1"' _ "${CALLS}/docker"
}

echo "the NAS fetch fails"
setup 'exit 10'
RC=0; bash "${DRILL}" 2026-12-01 >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "status failed" test "$(jq -r .result "${STATUS}")" = failed
check "names the night" test "$(jq -r .night "${STATUS}")" = 2026-12-01
check "says why" bash -c 'jq -r ".reasons[0]" "$1" | grep -q "could not fetch 2026-12-01"' _ "${STATUS}"
check "finished_at is a UTC time" bash -c 'jq -r .finished_at "$1" | grep -qE "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z$"' _ "${STATUS}"
check "mode 0600" test "$(stat -c %a "${STATUS}")" = 600
check "the throwaway project was still removed" grep -q "perfect-day-drill down -v" "${CALLS}/docker"
check_local_logs

echo "no nights on the NAS"
setup 'exit 0'
RC=0; bash "${DRILL}" >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "status failed, says no nights" bash -c '[ "$(jq -r .result "$1")" = failed ] && jq -r ".reasons[0]" "$1" | grep -q "no nights found"' _ "${STATUS}"

echo "stopped part-way (SIGTERM during the fetch)"
setup 'kill -TERM "${PPID}"; sleep 0.2; exit 0'
RC=0; bash "${DRILL}" 2026-12-01 >/dev/null 2>&1 || RC=$?
check "exits non-zero" test "${RC}" -ne 0
check "status failed" test "$(jq -r .result "${STATUS}")" = failed
check "reason: stopped before finishing" test "$(jq -c .reasons "${STATUS}")" = '["stopped before finishing"]'
check "the throwaway project was still removed" grep -q "perfect-day-drill down -v" "${CALLS}/docker"
check_local_logs

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "drill-status: all passed"; else echo "drill-status: ${FAILS} failed"; exit 1; fi
