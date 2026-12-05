#!/usr/bin/env bash
# Tests for keep_container_logs (scripts/nuc/lib/keep-logs.sh, tracker row 74): before a
# deploy or rollback replaces the containers, their logs are copied to the NUC, readable
# by root only, and copies past the age or size limit are deleted. A fake `docker` on
# PATH stands in for the real one. Temp files only.
# Usage: bash scripts/nuc/tests/keep-logs.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

mkdir -p "${WORK}/bin"
cat > "${WORK}/bin/docker" <<'SH'
#!/usr/bin/env bash
# docker compose --profile nuc ps -q <svc>  -> an id for running services
# docker logs --timestamps <id>             -> a line on stdout and one on stderr
if [ "$1" = compose ]; then
    svc="${!#}"
    case " ${FAKE_RUNNING} " in *" ${svc} "*) echo "cid-${svc}" ;; esac
    exit 0
fi
if [ "$1" = logs ]; then
    [ -n "${FAKE_LOGS_FAIL:-}" ] && exit 1
    echo "2026-12-05T20:00:00Z out line from ${!#}"
    echo "2026-12-05T20:00:01Z err line from ${!#}" >&2
    exit 0
fi
exit 0
SH
chmod +x "${WORK}/bin/docker"
export PATH="${WORK}/bin:${PATH}"
export PD_KEPT_LOGS_DIR="${WORK}/kept"
export FAKE_RUNNING="api worker edge"

# shellcheck source=../lib/keep-logs.sh
source "${HERE}/../lib/keep-logs.sh"

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

keep_container_logs deploy >/dev/null
copy="$(find "${PD_KEPT_LOGS_DIR}" -mindepth 1 -maxdepth 1 -type d | head -1)"
check "one copy folder named for the reason" bash -c "[[ '${copy}' == *-deploy ]]"
check "running services are copied" test -s "${copy}/api.log.gz" -a -s "${copy}/worker.log.gz" -a -s "${copy}/edge.log.gz"
check "services not running are skipped" test ! -e "${copy}/beat.log.gz"
check "the copy runs at low priority" grep -q "nice -n 10 ionice -c3 docker logs" "${HERE}/../lib/keep-logs.sh"
check "stdout and stderr are both kept" bash -c "zcat '${copy}/api.log.gz' | grep -q 'out line' && zcat '${copy}/api.log.gz' | grep -q 'err line'"
check "the folder is root-only (700)" test "$(stat -c %a "${PD_KEPT_LOGS_DIR}")" = 700
check "the copy folder is 700" test "$(stat -c %a "${copy}")" = 700
check "the files are 600" test "$(stat -c %a "${copy}/api.log.gz")" = 600

# Age: a copy older than the limit goes, a newer one stays.
mkdir -p "${PD_KEPT_LOGS_DIR}/20261101T000000Z-deploy" "${PD_KEPT_LOGS_DIR}/20261204T000000Z-deploy"
touch -d '20 days ago' "${PD_KEPT_LOGS_DIR}/20261101T000000Z-deploy"
touch -d '1 day ago' "${PD_KEPT_LOGS_DIR}/20261204T000000Z-deploy"
keep_container_logs rollback >/dev/null
check "a copy past ${PD_KEPT_LOGS_DAYS:-14} days is deleted" test ! -e "${PD_KEPT_LOGS_DIR}/20261101T000000Z-deploy"
check "a recent copy stays" test -d "${PD_KEPT_LOGS_DIR}/20261204T000000Z-deploy"
check "the rollback copy is there" bash -c "ls -d '${PD_KEPT_LOGS_DIR}'/*-rollback >/dev/null"

# Size: past the cap, the oldest copies go first, the newest is always kept.
mkdir -p "${PD_KEPT_LOGS_DIR}/20261203T000000Z-deploy"
head -c 300000 /dev/urandom > "${PD_KEPT_LOGS_DIR}/20261203T000000Z-deploy/api.log.gz"
touch -d '2 days ago' "${PD_KEPT_LOGS_DIR}/20261203T000000Z-deploy"
PD_KEPT_LOGS_MAX_KB=200 keep_container_logs deploy >/dev/null
check "past the size cap the oldest copy is deleted" test ! -e "${PD_KEPT_LOGS_DIR}/20261203T000000Z-deploy"
newest="$(ls -1 "${PD_KEPT_LOGS_DIR}" | sort | tail -1)"
check "the newest copy is kept" test -s "${PD_KEPT_LOGS_DIR}/${newest}/api.log.gz"

# Never stops a deploy: docker logs failing still returns 0 and says so.
out="$(FAKE_LOGS_FAIL=1 keep_container_logs deploy 2>&1)"; rc=$?
check "a failed copy returns 0" test "${rc}" = 0
warned() { grep -qi warning <<<"${out}"; }
check "a failed copy warns" warned
# Nor does an unwritable folder.
PD_KEPT_LOGS_DIR=/proc/nope keep_container_logs deploy >/dev/null 2>&1; rc=$?
check "an unwritable folder returns 0" test "${rc}" = 0

# A folder given with a trailing slash still never loses its newest copy to the size cap.
SLASHED="${WORK}/slashed/"
PD_KEPT_LOGS_DIR="${SLASHED}" PD_KEPT_LOGS_MAX_KB=1 keep_container_logs deploy >/dev/null
check "with a trailing slash the newest copy is kept" \
    bash -c "ls '${SLASHED}'*-deploy/api.log.gz >/dev/null 2>&1"

# A copy that cannot be deleted ends the pruning; it does not end the deploy.
mkdir -p "${WORK}/stuck/20261101T000000Z-deploy"
cat > "${WORK}/bin/rm" <<'SH'
#!/usr/bin/env bash
case "$*" in *20261101T000000Z-deploy*) exit 1 ;; esac
exec /bin/rm "$@"
SH
chmod +x "${WORK}/bin/rm"
rc=0
PD_KEPT_LOGS_DIR="${WORK}/stuck" PD_KEPT_LOGS_MAX_KB=1 bash -c \
    'set -euo pipefail; source "$1"; keep_container_logs deploy; echo reached-the-end' \
    _ "${HERE}/../lib/keep-logs.sh" > "${WORK}/stuck.out" 2>&1 || rc=$?
check "an undeletable old copy does not stop a set -e script" test "${rc}" = 0
check "  ...which carries on after it" grep -q reached-the-end "${WORK}/stuck.out"
/bin/rm -f "${WORK}/bin/rm"

# Wired in: each script keeps the logs before the first line that replaces a container.
first_line() { grep -n -m1 -- "$2" "$1" | cut -d: -f1; }
before() { # before <file> <earlier pattern> <later pattern>
    local a b; a="$(first_line "$1" "$2")"; b="$(first_line "$1" "$3")"
    [ -n "${a}" ] && [ -n "${b}" ] && [ "${a}" -lt "${b}" ]
}
NUC="${HERE}/.."
check "40-update.sh keeps logs before stopping the worker" \
    before "${NUC}/40-update.sh" "^keep_container_logs deploy || true" "stop worker beat"
check "50-rollback.sh keeps logs before recreating the services" \
    before "${NUC}/50-rollback.sh" "^keep_container_logs rollback || true" "up -d --no-deps --force-recreate"

if [ "${FAILS}" -gt 0 ]; then echo "keep-logs: ${FAILS} failed"; exit 1; fi
echo "keep-logs: all passed"
