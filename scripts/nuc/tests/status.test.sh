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

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "status: all passed"; else echo "status: ${FAILS} failed"; exit 1; fi
