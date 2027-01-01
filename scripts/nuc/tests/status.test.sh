#!/usr/bin/env bash
# Tests for scripts/nuc/lib/status.sh: the status folder the admin panel reads
# (tracker row 62). Temp dirs only; `ip` is a PATH shim.
# Usage: bash scripts/nuc/tests/status.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB="${HERE}/../lib/status.sh"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

setup() {
    WORK="$(mktemp -d "${TOP}/w.XXXX")"
    mkdir -p "${WORK}/log" "${WORK}/bin"
    export PD_LOG_DIR="${WORK}/log"
    # shellcheck source=../lib/status.sh
    source "${LIB}"
}

echo "prepare moves an old file and links it"
setup
echo '{"result":"ok","last_nas_success":"2026-12-01T11:00:00Z"}' > "${PD_LOG_DIR}/backup-status.json"
status_dir_prepare
check "the folder exists" test -d "${PD_LOG_DIR}/status"
check "the folder is 0700" test "$(stat -c %a "${PD_LOG_DIR}/status")" = 700
check "the old file is inside it" test -f "${PD_LOG_DIR}/status/backup-status.json" -a ! -L "${PD_LOG_DIR}/status/backup-status.json"
check "the old path is a symlink" test -L "${PD_LOG_DIR}/backup-status.json"
check "the link is relative" test "$(readlink "${PD_LOG_DIR}/backup-status.json")" = "status/backup-status.json"
check "jq reads through it" test "$(jq -r .result "${PD_LOG_DIR}/backup-status.json")" = ok

echo "prepare twice is harmless"
status_dir_prepare
status_dir_prepare
check "still a link" test -L "${PD_LOG_DIR}/backup-status.json"
check "the content is kept" test "$(jq -r .last_nas_success "${PD_LOG_DIR}/status/backup-status.json")" = "2026-12-01T11:00:00Z"
check "no stray files" test "$(ls -A "${PD_LOG_DIR}/status")" = "backup-status.json"

echo "prepare on a fresh machine"
setup
status_dir_prepare
check "the link exists before any backup ran" test -L "${PD_LOG_DIR}/backup-status.json"
check "the folder is empty" test -z "$(ls -A "${PD_LOG_DIR}/status")"

echo "prepare tightens a folder docker made"
setup
mkdir -m 0755 "${PD_LOG_DIR}/status"
status_dir_prepare
check "now 0700" test "$(stat -c %a "${PD_LOG_DIR}/status")" = 700

echo "write_json refuses bad json"
setup
status_dir_prepare
RC=0; status_write_json drill-status.json '{"result": ' 2>/dev/null || RC=$?
check "fails" test "${RC}" -ne 0
check "writes nothing" test ! -e "${PD_LOG_DIR}/status/drill-status.json"
check "leaves no temp file" test -z "$(ls -A "${PD_LOG_DIR}/status")"

echo "write_json is atomic and 0600"
status_write_json drill-status.json '{"result":"passed"}'
check "written" test "$(jq -r .result "${PD_LOG_DIR}/status/drill-status.json")" = passed
check "mode 0600" test "$(stat -c %a "${PD_LOG_DIR}/status/drill-status.json")" = 600
status_write_json drill-status.json '{"result":"failed"}'
check "replaced" test "$(jq -r .result "${PD_LOG_DIR}/status/drill-status.json")" = failed
check "only the one file" test "$(ls -A "${PD_LOG_DIR}/status")" = "drill-status.json"

echo "lan subnet from a fake ip"
setup
cat > "${WORK}/bin/ip" <<'SHIM'
#!/usr/bin/env bash
case "$*" in
    "route show default") echo "default via 10.20.30.1 dev eth9 proto dhcp src 10.20.30.40 metric 100" ;;
    "-o -4 addr show dev eth9") echo "2: eth9    inet 10.20.30.40/24 brd 10.20.30.255 scope global dynamic eth9\\       valid_lft 86000sec preferred_lft 86000sec" ;;
    *) exit 1 ;;
esac
SHIM
chmod +x "${WORK}/bin/ip"
check "the subnet" test "$(PATH="${WORK}/bin:${PATH}" pd_lan_subnet)" = "10.20.30.0/24"
check "the address" test "$(PATH="${WORK}/bin:${PATH}" pd_lan_ip)" = "10.20.30.40"

echo "lan subnet with no default route"
printf '#!/usr/bin/env bash\nexit 0\n' > "${WORK}/bin/ip"
RC=0; OUT="$(PATH="${WORK}/bin:${PATH}" pd_lan_subnet)" || RC=$?
check "fails" test "${RC}" -ne 0
check "prints nothing" test -z "${OUT}"

PROM() { cat "${PD_LOG_DIR}/metrics/perfect-day.prom"; }
has() { PROM | grep -qx "$1"; }
lacks() { PROM >/dev/null 2>&1 && ! PROM | grep -q "^$1"; }

echo "metrics: every status write refreshes the numbers Grafana alerts on"
setup
status_dir_prepare
status_write_json backup-status.json '{"last_attempt":"2026-12-23T11:01:21Z","result":"ok","error":null,"last_local_success":"2026-12-23T11:01:21Z","last_nas_success":"2026-12-23T11:01:21Z"}'
status_write_json deploy-status.json '{"commit":"4ef8282","finished_at":"2026-12-23T21:36:09Z","result":"ok"}'
check "the file exists" test -f "${PD_LOG_DIR}/metrics/perfect-day.prom"
check "readable by the collector's user (0644)" test "$(stat -c %a "${PD_LOG_DIR}/metrics/perfect-day.prom")" = 644
check "in a folder it can open (0755)" test "$(stat -c %a "${PD_LOG_DIR}/metrics")" = 755
check "the status folder stays root-only" test "$(stat -c %a "${PD_LOG_DIR}/status")" = 700
check "backup ok" has "pd_backup_ok 1"
check "last NAS copy" has "pd_backup_last_nas_success_timestamp_seconds 1798023681"
check "last local copy" has "pd_backup_last_local_success_timestamp_seconds 1798023681"
check "last attempt" has "pd_backup_last_attempt_timestamp_seconds 1798023681"
check "deploy ok" has "pd_deploy_ok 1"
check "deploy finished" has "pd_deploy_finished_timestamp_seconds 1798061769"
check "no commit, error or other text" bash -c 'test -f "$1" && ! grep -vE "^(# TYPE pd_[a-z_]+ gauge|pd_[a-z_]+ [0-9]+)$" "$1"' _ "${PD_LOG_DIR}/metrics/perfect-day.prom"

echo "metrics: failures and missing times"
setup
status_write_json backup-status.json '{"last_attempt":"2026-12-23T11:01:21Z","result":"nas_failed","error":"NAS copy failed (rsync exit 23)","last_local_success":"2026-12-23T11:01:21Z","last_nas_success":null}'
status_write_json deploy-status.json '{"commit":"","finished_at":"2026-12-23T21:36:09Z","result":"failed"}'
check "backup not ok" has "pd_backup_ok 0"
check "no NAS time when there was never a copy" lacks "pd_backup_last_nas_success_timestamp_seconds"
check "deploy not ok" has "pd_deploy_ok 0"
check "the error text stays out" bash -c 'test -f "$1" && ! grep -q rsync "$1"' _ "${PD_LOG_DIR}/metrics/perfect-day.prom"
status_write_json backup-status.json '{"result":"warning","last_nas_success":"2026-12-23T11:01:21Z"}'
check "a warning is not ok" has "pd_backup_ok 0"

echo "metrics: a broken or missing file costs only its own numbers"
setup
mkdir -p "${PD_LOG_DIR}/status"
echo 'not json' > "${PD_LOG_DIR}/status/backup-status.json"
status_write_json deploy-status.json '{"finished_at":"2026-12-23T21:36:09Z","result":"ok"}'
check "deploy numbers written" has "pd_deploy_ok 1"
check "no backup numbers" lacks "pd_backup_"
rm -f "${PD_LOG_DIR}/status/backup-status.json"
status_write_json deploy-status.json '{"finished_at":"2026-12-23T21:36:09Z","result":"failed"}'
check "still written with no backup file" has "pd_deploy_ok 0"

echo "metrics: never fail the status write"
setup
mkdir -p "${PD_LOG_DIR}/status"
: > "${PD_LOG_DIR}/metrics"  # a file where the folder should be
RC=0; status_write_json deploy-status.json '{"result":"ok"}' 2>/dev/null || RC=$?
check "the status write still succeeds" test "${RC}" -eq 0
check "and the status file is there" test "$(jq -r .result "${PD_LOG_DIR}/status/deploy-status.json")" = ok
check "no leftover temp files" test -z "$(find "${PD_LOG_DIR}" -name '.perfect-day.prom.*')"

echo "a rollback adds the commit it went back to (row 172)"
setup
status_dir_prepare
status_write_json deploy-status.json '{"commit":"new","finished_at":"2026-12-23T21:36:09Z","result":"failed"}'
status_mark_rollback old
DEPLOY="${PD_LOG_DIR}/status/deploy-status.json"
check "the commit" test "$(jq -r .rolled_back_to "${DEPLOY}")" = old
check "the time, in UTC" bash -c 'jq -r .rolled_back_at "$1" | grep -qE "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z$"' _ "${DEPLOY}"
check "the deploy's own result stays" test "$(jq -r '"\(.commit) \(.result)"' "${DEPLOY}")" = "new failed"
check "still root-only" test "$(stat -c %a "${DEPLOY}")" = 600
rm "${DEPLOY}"
RC=0; status_mark_rollback old 2>/dev/null || RC=$?
check "no file: never fails" test "${RC}" -eq 0
check "no file: makes none" test ! -e "${DEPLOY}"
echo '{' > "${DEPLOY}"
RC=0; status_mark_rollback old 2>/dev/null || RC=$?
check "a broken file: never fails" test "${RC}" -eq 0
check "50-rollback.sh calls it once it is back up" bash -c 'grep -A3 "last-deployed-sha\"$" "$1" | grep -q "status_mark_rollback \"\${PREV_SHA}\""' _ "${HERE}/../50-rollback.sh"

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "status: all passed"; else echo "status: ${FAILS} failed"; exit 1; fi
