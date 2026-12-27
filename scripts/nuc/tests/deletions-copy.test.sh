#!/usr/bin/env bash
# Tests for scripts/nuc/deletions-copy.sh, the hourly copy of the list of deletions
# (tracker row 67). docker, rsync and age are PATH shims; the "NAS" is a local folder.
# Usage: bash scripts/nuc/tests/deletions-copy.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COPY="${HERE}/../deletions-copy.sh"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

setup() {
    WORK="$(mktemp -d "${TOP}/w.XXXX")"
    mkdir -p "${WORK}/bin" "${WORK}/etc" "${WORK}/backups" "${WORK}/log" "${WORK}/deploy" "${WORK}/nas" "${WORK}/calls"
    echo PUBLIC > "${WORK}/etc/backup.pub"; echo PRIVATE > "${WORK}/etc/backup.key"
    printf '#!/usr/bin/env bash\ncat\n' > "${WORK}/bin/age"
    cat > "${WORK}/bin/docker" <<'SHIM'
#!/usr/bin/env bash
echo "docker $*" >> "${CALLS}/docker"
case "$*" in
    *"from deletion_records"*) [ -n "${DB_FAIL:-}" ] && exit 1; echo "${TABLE:-3|7|0|0}" ;;
    *"deletions export"*) echo "list"; [ -n "${EXPORT_FAIL:-}" ] && { echo "boom" >&2; exit 1; }; echo '{"records": 3}' >&2 ;;
    *"deletions check"*) cat >/dev/null; [ -n "${CHECK_FAIL:-}" ] && exit 1; echo '{"good": 1, "bad": 0, "newest": "x", "records": 3}' ;;
esac
SHIM
    # rsync onto the local folder, with the two flags that matter here.
    cat > "${WORK}/bin/rsync" <<'SHIM'
#!/usr/bin/env bash
echo "rsync $*" >> "${CALLS}/rsync"
[ -n "${NAS_DOWN:-}" ] && exit 10
src="${*: -2:1}"; dst="${*: -1}"; dst="${dst/rsync:\/\/nas.invalid\//${NAS}/}"
mkdir -p "${dst}"
for f in "${src}"*; do [ -f "${f}" ] && { [ -e "${dst}$(basename "${f}")" ] || cp "${f}" "${dst}"; }; done
exit 0
SHIM
    chmod +x "${WORK}/bin/"*
    export PATH="${WORK}/bin:${PATH}" CALLS="${WORK}/calls" NAS="${WORK}/nas" \
        PD_BACKUP_ROOT="${WORK}/backups" PD_ETC="${WORK}/etc" PD_LOG_DIR="${WORK}/log" \
        PD_DEPLOY_DIR="${WORK}/deploy" PD_LOCK="${WORK}/backup.lock" \
        PD_NAS_URL="rsync://nas.invalid/Backups/perfect-day/nightly/"
    unset TABLE DB_FAIL EXPORT_FAIL CHECK_FAIL NAS_DOWN PD_DELETIONS_LOCK
    HEREDIR="${WORK}/backups/deletions"; NASDIR="${NAS}/Backups/perfect-day/deletions"
}
run() { RC=0; OUT="$(bash "${COPY}" "$@" 2>&1)" || RC=$?; }
again() { sleep 1.1; run "$@"; }   # file names are to the second
status() { jq -r "$1" "${PD_LOG_DIR}/status/deletions-status.json"; }
files() { find "$1" -name '*.jsonl.age' 2>/dev/null | wc -l; }

echo "the first copy"
setup; run
check "exits 0" test "${RC}" -eq 0
check "one file here, one on the NAS" test "$(files "${HEREDIR}")/$(files "${NASDIR}")" = 1/1
check "private" bash -c '[ "$(stat -c %a "$1"/*.jsonl.age)" = 600 ]' _ "${HEREDIR}"
check "status ok, 3 records, a time" \
    test "$(status '[.result, .records, .error, (.last_copy | type)] | join(",")')" = "ok,3,,string"
check "the export stays out of the log database" \
    bash -c '! grep "manage.py deletions" "$1" | grep -qv -- "compose -f docker-compose.yml "' _ "${CALLS}/docker"
check "rsync never deletes, and never replaces a file" \
    bash -c '! grep -q -- "--delete" "$1" && grep -q -- "--ignore-existing" "$1"' _ "${CALLS}/rsync"

echo "an hour later, nothing changed"
WAS="$(status .last_copy)"; again
check "exits 0, no new file" test "${RC}/$(files "${HEREDIR}")" = 0/1
check "last_copy stays, last_attempt moves" bash -c '[ "$1" = "$2" ] && [ "$3" != "$2" ]' _ "$(status .last_copy)" "${WAS}" "$(status .last_attempt)"
again --always
check "--always makes one all the same" test "$(files "${NASDIR}")" = 2
export TABLE="4|8|0|0"; again
check "a change makes one" test "$(files "${NASDIR}")" = 3
export TABLE="4|8|1|1"; again
check "a small thing taken back too (row 141)" test "$(files "${NASDIR}")" = 4
check "which it asks the database for" grep -q "from taken_back_records" "${CALLS}/docker"

echo "the NAS is away"
setup; export NAS_DOWN=1; run
check "exits 2, and keeps the file" test "${RC}/$(files "${HEREDIR}")" = 2/1
check "says so" test "$(status .result)/$(status .last_copy)" = nas_failed/null
unset NAS_DOWN; again
check "next time all of them go, though nothing changed" test "${RC}/$(files "${NASDIR}")" = 0/2

echo "what can fail before there is a file"
for case in DB_FAIL EXPORT_FAIL CHECK_FAIL; do
    setup; export "${case}=1"; run
    check "${case}: exits 1, no file, nothing half-made" \
        bash -c '[ "$1" = 1 ] && [ -z "$(ls -A "$2")" ]' _ "${RC}" "${HEREDIR}"
    check "${case}: status failed, with a reason" test "$(status '.result + "," + (.error | type)')" = "failed,string"
done

echo "the server keeps the newest 40, the NAS all"
setup; mkdir -p "${HEREDIR}"
for i in $(seq 10 55); do echo old > "${HEREDIR}/202601${i}T000000Z.jsonl.age"; done
echo other > "${HEREDIR}/notes.txt"
export NAS_DOWN=1; run
check "none removed while the NAS hasn't got them" test "$(files "${HEREDIR}")" = 47
unset NAS_DOWN; again
check "40 here" test "$(files "${HEREDIR}")" = 40
check "48 there" test "$(files "${NASDIR}")" = 48
check "the oldest went, other files did not" \
    bash -c '[ ! -e "$1/20260110T000000Z.jsonl.age" ] && [ -e "$1/notes.txt" ]' _ "${HEREDIR}"

echo "a restore is running, or stopped half-way"
setup; exec 6>"${WORK}/backup-deletions.lock"; flock -n 6; run; exec 6>&-
check "exits 75 while it holds the lock" test "${RC}" -eq 75
mkdir -p "${HEREDIR}"; echo 2026-11-18 > "${HEREDIR}/.restoring"; run
check "a half-restored database is not copied" test "${RC}/$(files "${HEREDIR}")" = 1/0
check "says how to finish it" grep -q "2026-11-18 --finish" <<<"$(status .error)"

echo "retention of the nights leaves the lists alone"
setup; run
( source "${HERE}/../lib/backup.sh"; mkdir -p "${PD_NIGHTLY}/2020-01-01"; for i in $(seq 1 31); do mkdir -p "${PD_NIGHTLY}/2026-10-$(printf %02d "${i}")"; done
  backup_prune_local 2026-11-18; backup_prune_dumps "$(date +%s)" ) >/dev/null
check "still there" test "$(files "${HEREDIR}")" = 1

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "deletions-copy: all passed"; else echo "deletions-copy: ${FAILS} failed"; exit 1; fi
