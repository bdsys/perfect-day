#!/usr/bin/env bash
# Tests for the nightly backup (scripts/nuc/backup-run.sh, lib/backup.sh), tracker row 36.
# docker, rsync, age, restic and df are PATH shims that log their arguments, so this runs
# anywhere with bash, tar, gzip, jq and flock, and never touches /var, /etc or Docker.
# The photo store with the real restic: backup-photos.test.sh.
# Usage: bash scripts/nuc/tests/backup.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN="${HERE}/../backup-run.sh"
LIB="${HERE}/../lib/backup.sh"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

# A fresh world: shims on PATH, fake /etc/perfect-day, empty backup root.
setup() {
    WORK="$(mktemp -d "${TOP}/w.XXXX")"
    mkdir -p "${WORK}/bin" "${WORK}/etc/perfect-day" "${WORK}/backups" "${WORK}/log" \
        "${WORK}/deploy" "${WORK}/objects" "${WORK}/calls"
    echo "MASTER_SECRET=test" > "${WORK}/etc/perfect-day/app.env"
    echo "PUBLIC" > "${WORK}/etc/perfect-day/backup.pub"
    echo "AGE-SECRET-KEY-1TEST" > "${WORK}/etc/perfect-day/backup.key"
    printf 'one' > "${WORK}/objects/a.bin"
    printf 'two!' > "${WORK}/objects/b.bin"

    # age: "encrypts" and "decrypts" as cat; logs whether it was -R or -d.
    cat > "${WORK}/bin/age" <<'EOF'
#!/usr/bin/env bash
echo "age $*" >> "${CALLS}/age"
if [ "$1" = "-d" ]; then
    n=$(( $(cat "${CALLS}/age.n" 2>/dev/null || echo 0) + 1 )); echo "${n}" > "${CALLS}/age.n"
    cat
    [ "${AGE_FAIL_NTH:-0}" = "${n}" ] && exit 1
    exit 0
fi
cat
EOF
    # docker: pg_dump, psql row counts and photos export, each failable by env.
    cat > "${WORK}/bin/docker" <<'EOF'
#!/usr/bin/env bash
echo "docker $*" >> "${CALLS}/docker"
args="$*"
case "${args}" in
    *pg_dump*)
        [ -n "${FAIL_PGDUMP:-}" ] && { echo "pg_dump: connection refused" >&2; exit 1; }
        [ -n "${SLEEP_PGDUMP:-}" ] && sleep "${SLEEP_PGDUMP}"
        printf -- '-- dump\nCREATE TABLE t();\n'
        [ -z "${TRUNCATED_DUMP:-}" ] && printf -- '--\n-- PostgreSQL database dump complete\n--\n\n\\unrestrict abc\n'
        exit 0 ;;
    *psql*) echo "1|2|3|4"; exit 0 ;;
    *"photos export"*)
        echo "Container perfect-day-api-run Creating" >&2
        tar -C "${OBJECTS}" -cf - a.bin b.bin
        echo "{\"objects\": ${EXPORT_COUNT:-2}, \"bytes\": 7}" >&2
        exit 0 ;;
esac
exit 0
EOF
    # rsync: logs its args; RSYNC_EXIT makes it fail like an unreachable NAS.
    cat > "${WORK}/bin/rsync" <<'EOF'
#!/usr/bin/env bash
echo "rsync $*" >> "${CALLS}/rsync"
[ "${RSYNC_EXIT:-0}" != 0 ] && exit "${RSYNC_EXIT}"
if [[ " $* " == *" --list-only "* ]]; then
    echo "drwx------ 4096 2026/11/18 02:17:00 ."
    for n in ${NAS_LIST:-}; do echo "drwx------ 4096 2026/11/18 02:17:00 ${n}"; done
fi
exit 0
EOF
    # restic: a store that keeps each night's tar whole. RESTIC_FAIL names a command that fails.
    cat > "${WORK}/bin/restic" <<'EOF'
#!/usr/bin/env bash
echo "restic $*" >> "${CALLS}/restic"
[ "${RESTIC_PASSWORD}" = "AGE-SECRET-KEY-1TEST" ] || exit 12
repo="$3"; cmd="$4"; shift 4
[ "${RESTIC_FAIL:-}" = "${cmd}" ] && { echo "restic: ${cmd} failed" >&2; exit 1; }
case "${cmd}" in
    init) mkdir -p "${repo}/data"; echo "repo $$" > "${repo}/config" ;;
    backup)
        cat > "${repo}/new"; id="$(cat "${repo}/new" <(date +%N) | sha256sum | cut -d' ' -f1)"
        mv "${repo}/new" "${repo}/data/${id}"
        [[ "$*" =~ night:[0-9-]+ ]]; echo "${BASH_REMATCH[0]}" > "${repo}/data/${id}.tag"
        echo "{\"message_type\":\"summary\",\"data_added\":7,\"snapshot_id\":\"${id}\"}" ;;
    dump) cat "${repo}/data/$3" ;;
    snapshots)
        for t in "${repo}"/data/*.tag; do
            [ -e "${t}" ] && jq -n --arg id "$(basename "${t}" .tag)" --arg t "$(cat "${t}")" '{id: $id, tags: [$t]}'
        done | jq -s . ;;
    forget) for id in "$@"; do [[ "${id}" =~ ^[0-9a-f]{64}$ ]] && rm "${repo}/data/${id}" "${repo}/data/${id}.tag"; done ;;
esac
exit 0
EOF
    # df -Pk: reports FREE_KB available.
    cat > "${WORK}/bin/df" <<'EOF'
#!/usr/bin/env bash
echo "Filesystem 1024-blocks Used Available Capacity Mounted"
echo "/dev/x 100000000 1 ${FREE_KB:-50000000} 1% /"
EOF
    # The list of deletions has its own tests (deletions-copy.test.sh).
    printf '#!/usr/bin/env bash\necho "$* dump:$(grep -c pg_dump "${CALLS}/docker")" >> "${CALLS}/deletions"\nexit "${DELETIONS_EXIT:-0}"\n' \
        > "${WORK}/bin/deletions-copy"
    chmod +x "${WORK}/bin/"*

    export PATH="${WORK}/bin:${PATH}" CALLS="${WORK}/calls" OBJECTS="${WORK}/objects"
    export PD_BACKUP_ROOT="${WORK}/backups" PD_ETC="${WORK}/etc/perfect-day" \
        PD_LOG_DIR="${WORK}/log" PD_DEPLOY_DIR="${WORK}/deploy" \
        PD_NAS_URL="rsync://nas.invalid/Backups/perfect-day/nightly/" \
        PD_LOCK="${WORK}/backup.lock" TODAY="2026-11-18" PD_DELETIONS_COPY="${WORK}/bin/deletions-copy"
    unset FAIL_PGDUMP TRUNCATED_DUMP EXPORT_COUNT RESTIC_FAIL RSYNC_EXIT FREE_KB NAS_LIST AGE_FAIL_NTH SLEEP_PGDUMP
    touch "${CALLS}/docker" "${CALLS}/rsync" "${CALLS}/age" "${CALLS}/restic"
}

status() { jq -r "$1" "${PD_LOG_DIR}/status/backup-status.json"; }
old_nights() { # old_nights <name...>: good-looking nights from earlier runs
    local n; for n in "$@"; do mkdir -p "${PD_BACKUP_ROOT}/nightly/${n}"; echo old > "${PD_BACKUP_ROOT}/nightly/${n}/manifest.json"; done
}

# ── retention ────────────────────────────────────────────────────────────────
echo "retention: 400 days of nightly folders"
setup
# shellcheck source=../lib/backup.sh
source "${LIB}"
NAMES=()
d="2025-10-15"
while [[ "${d}" < "2026-11-19" ]]; do NAMES+=("${d}"); d=$(date -d "${d} +1 day" +%F); done
KEPT="$(backup_keep_list 2026-11-18 "${NAMES[@]}")"
# Andrew, 2026-11-20: 3 monthly copies, not 12, so a deleted account's data leaves
# the backups within about 4 months.
EXPECTED="$( { for m in 2026-09 2026-10; do echo "${m}-01"; done
    d="2026-10-20"; while [[ "${d}" < "2026-11-19" ]]; do echo "${d}"; d=$(date -d "${d} +1 day" +%F); done; } | sort)"
check "keeps the newest 30 plus the first of each of the last 3 months (32 folders)" test "${KEPT}" = "${EXPECTED}"
check "32 folders kept" test "$(wc -l <<<"${KEPT}")" -eq 32
check "nothing older than 3 months is kept" bash -c '! grep -q "^2026-08\|^2026-0[1-7]\|^2025" <<<"$1"' _ "${KEPT}"

echo "retention: first run"
check "a single folder is kept" test "$(backup_keep_list 2026-11-18 2026-11-18)" = "2026-11-18"
check "ignores names that are not dates" test "$(backup_keep_list 2026-11-18 2026-11-18 .2026-11-17.partial notes)" = "2026-11-18"

# ── a good run ───────────────────────────────────────────────────────────────
echo "run: a good night"
setup
old_nights 2026-11-16 2026-11-17
RC=0; OUT=$(bash "${RUN}" 2>&1) || RC=$?
NIGHT="${PD_BACKUP_ROOT}/nightly/2026-11-18"
check "exits 0" test "${RC}" -eq 0
check "writes the two encrypted files and the manifest" \
    test -f "${NIGHT}/db.sql.gz.age" -a -f "${NIGHT}/config.tar.age" -a -f "${NIGHT}/manifest.json"
check "the photos go into the photo store, not the night" test ! -e "${NIGHT}/photos.tar.age"
check "the manifest names their snapshot" test -f "${PD_BACKUP_ROOT}/photos/data/$(jq -r .photos.snapshot "${NIGHT}/manifest.json")"
check "every photo file is read back before anything goes to the NAS" grep -q "check --read-data" "${CALLS}/restic"
check "the photo store goes to the NAS before the night" \
    bash -c '[ "$(grep -n -- "--checksum .*/photos/ " "$1" | cut -d: -f1)" -lt "$(grep -n "/nightly/ rsync" "$1" | head -n 1 | cut -d: -f1)" ]' _ "${CALLS}/rsync"
check "the key is never on a command line" bash -c '! grep -rq "AGE-SECRET" "$1"' _ "${CALLS}"
check "leaves no .partial behind" test -z "$(find "${PD_BACKUP_ROOT}" -name '*.partial*')"
check "encrypts with the public key" grep -q -- "-R ${PD_ETC}/backup.pub" "${CALLS}/age"
check "manifest counts the objects" test "$(jq -r .objects "${NIGHT}/manifest.json")" -eq 2
check "manifest has row counts" test "$(jq -r .rows.photos "${NIGHT}/manifest.json")" -eq 4
check "manifest has a sha256 per file" test "$(jq -r '.files["db.sql.gz.age"].sha256' "${NIGHT}/manifest.json")" = "$(sha256sum "${NIGHT}/db.sql.gz.age" | cut -d' ' -f1)"
check "copies nightly/ to the NAS" grep -q -- "-a --timeout=60 ${PD_BACKUP_ROOT}/nightly/ ${PD_NAS_URL}" "${CALLS}/rsync"
check "the copy itself never deletes" bash -c '! grep -- "${1}/nightly/ " "$2" | grep -q -- "--delete"' _ "${PD_BACKUP_ROOT}" "${CALLS}/rsync"
check "an empty NAS needs no nights deleted" bash -c '! grep -q -- "--delete .*nightly/$" "$1"' _ "${CALLS}/rsync"
check "rsync has a timeout" grep -q -- "--timeout=60" "${CALLS}/rsync"
check "status_json_fields: every field is there" \
    bash -c 'jq -e "has(\"last_attempt\") and has(\"last_local_success\") and has(\"last_nas_success\") and has(\"result\") and has(\"error\") and has(\"night\") and has(\"sizes\")" "$1" >/dev/null' _ "${PD_LOG_DIR}/status/backup-status.json"
check "status says ok" test "$(status .result)" = "ok"
check "status night" test "$(status .night)" = "2026-11-18"
check "the numbers Grafana alerts on say ok (row 134)" grep -qx "pd_backup_ok 1" "${PD_LOG_DIR}/metrics/perfect-day.prom"
check "logs to backup.log" grep -q "2026-11-18" "${PD_LOG_DIR}/backup.log"
check "files are private (umask 077)" test "$(stat -c %a "${NIGHT}/db.sql.gz.age")" = "600"
# Row 119: the photo export streams the whole bucket through a one-off container's
# output. It loads docker-compose.yml alone, so that container keeps Docker's local log
# and the stream never reaches Fluent Bit (the NUC override's fluentd driver).
check "the photo export loads docker-compose.yml alone" \
    bash -c 'grep "photos export" "$1" | grep -q -- "^docker compose -f docker-compose.yml --profile nuc run "' _ "${CALLS}/docker"
check "the database dump keeps the production files" \
    bash -c 'grep "pg_dump" "$1" | grep -q -- "^docker compose --profile nuc exec "' _ "${CALLS}/docker"

echo "config backup"
TAR_LIST="$(tar -tf "${NIGHT}/config.tar.age")"
check "contains app.env" grep -qx "${PD_ETC#/}/app.env" <<<"${TAR_LIST}"
check "config_tar_excludes_backup_key" bash -c '! grep -q "backup.key" <<<"$1"' _ "${TAR_LIST}"

# ── verify rejects bad nights ───────────────────────────────────────────────
echo "verify_rejects_truncated_dump"
setup; old_nights 2026-11-17
export TRUNCATED_DUMP=1
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "no night folder for today" test ! -e "${PD_BACKUP_ROOT}/nightly/2026-11-18"
check "status failed and says why" bash -c '[ "$(jq -r .result "$1")" = failed ] && jq -r .error "$1" | grep -qi dump' _ "${PD_LOG_DIR}/status/backup-status.json"
check "and the numbers say not ok" grep -qx "pd_backup_ok 0" "${PD_LOG_DIR}/metrics/perfect-day.prom"

echo "verify_rejects_object_count_mismatch"
setup; export EXPORT_COUNT=3
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "no night folder" test ! -e "${PD_BACKUP_ROOT}/nightly/2026-11-18"
check "says the counts differ" bash -c 'jq -r .error "$1" | grep -q "has 2 objects, the export reported 3"' _ "${PD_LOG_DIR}/status/backup-status.json"

echo "verify_rejects_config_without_app_env"
setup; rm "${PD_ETC}/app.env"
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "says app.env is missing" bash -c 'jq -r .error "$1" | grep -q "no app.env"' _ "${PD_LOG_DIR}/status/backup-status.json"

# ── failures never delete ───────────────────────────────────────────────────
echo "failed_run_prunes_nothing"
setup
for i in $(seq 1 40); do old_nights "$(date -d "2026-11-18 -${i} day" +%F)"; done
BEFORE=$(ls "${PD_BACKUP_ROOT}/nightly" | wc -l)
export FAIL_PGDUMP=1
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "every old folder is still there" test "$(ls "${PD_BACKUP_ROOT}/nightly" | wc -l)" -eq "${BEFORE}"
check "rsync never ran" test ! -s "${CALLS}/rsync"
check "result failed" test "$(status .result)" = "failed"

echo "nas_unreachable_keeps_local_and_fails"
setup
echo '{"last_nas_success":"2026-11-17T02:17:00Z"}' > "${PD_LOG_DIR}/backup-status.json"
old_nights 2026-11-17
export RSYNC_EXIT=10
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 2" test "${RC}" -eq 2
check "tonight's folder is kept" test -f "${PD_BACKUP_ROOT}/nightly/2026-11-18/manifest.json"
check "result nas_failed" test "$(status .result)" = "nas_failed"
check "last_local_success is set" test "$(status .last_local_success)" != "null"
check "last_nas_success unchanged" test "$(status .last_nas_success)" = "2026-11-17T02:17:00Z"

echo "rebuilt_machine_keeps_nas_history"
setup
# The NAS holds 60 nights from the old machine; the rebuilt one has only 2.
d="2026-09-18"; NAS_LIST=""
while [[ "${d}" < "2026-11-17" ]]; do NAS_LIST="${NAS_LIST} ${d}"; d=$(date -d "${d} +1 day" +%F); done
export NAS_LIST
old_nights 2026-11-17
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
DEL="$(grep -- "--delete .*nightly/$" "${CALLS}/rsync" || true)"
check "exits 0" test "${RC}" -eq 0
check "deletes an old nightly the rule drops (2026-09-19)" grep -qF -- "--include=/2026-09-19/***" <<<"${DEL}"
check "keeps September's monthly (2026-09-18)" bash -c '! grep -q -- "/2026-09-18/" <<<"$1"' _ "${DEL}"
check "keeps October's monthly (2026-10-01)" bash -c '! grep -q -- "/2026-10-01/" <<<"$1"' _ "${DEL}"
check "keeps the newest NAS nights (2026-11-16)" bash -c '! grep -q -- "/2026-11-16/" <<<"$1"' _ "${DEL}"
check "the delete is limited to named folders" grep -qF -- "--exclude=*" <<<"${DEL}"
check "every --delete call under nightly/ names its folders" bash -c '! grep -- "--delete" "$1" | grep "nightly/$" | grep -qv -- "--include="' _ "${CALLS}/rsync"
check "the only other one is the photo store's own" bash -c '! grep -- "--delete" "$1" | grep -v "nightly/$" | grep -qv -- "--delete-after .*/photos/ rsync://nas.invalid/Backups/perfect-day/photos/$"' _ "${CALLS}/rsync"

echo "tiny_local_set_never_deletes_on_nas"
setup
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "first run exits 0" test "${RC}" -eq 0
check "rsync ran" test -s "${CALLS}/rsync"
check "without deleting a night" bash -c '! grep -q -- "--delete .*nightly/$" "$1"' _ "${CALLS}/rsync"

echo "NAS listing fails: nothing is deleted"
setup; old_nights 2026-11-17
printf '#!/usr/bin/env bash\necho "rsync $*" >> "${CALLS}/rsync"\n[[ " $* " == *" --list-only "* ]] && exit 10\nexit 0\n' > "${WORK}/bin/rsync"
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 2" test "${RC}" -eq 2
check "no delete attempted" bash -c '! grep -q -- "--delete" "$1"' _ "${CALLS}/rsync"

# ── concurrency, reruns, disk ───────────────────────────────────────────────
echo "lock_held_exits_75"
setup
exec 7>"${PD_LOCK}"; flock -n 7
RC=0; OUT=$(bash "${RUN}" 2>&1) || RC=$?
exec 7>&-
check "exits 75" test "${RC}" -eq 75
check "says already running" grep -qi "already running" <<<"${OUT}"
check "did nothing" test ! -s "${CALLS}/docker"

echo "same_day_rerun_replaces_atomically"
setup
old_nights 2026-11-17 2026-11-18
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 0" test "${RC}" -eq 0
check "today's folder is the new one" test -f "${PD_BACKUP_ROOT}/nightly/2026-11-18/db.sql.gz.age"
check "the old manifest was replaced" bash -c '! grep -qx old "$1"' _ "${PD_BACKUP_ROOT}/nightly/2026-11-18/manifest.json"
check "nothing half-made is left" test -z "$(find "${PD_BACKUP_ROOT}/nightly" -maxdepth 1 -name '.*')"

echo "low_disk_refuses"
setup; export FREE_KB=1048576
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "never dumped" bash -c '! grep -q pg_dump "$1"' _ "${CALLS}/docker"
check "error mentions disk" bash -c 'jq -r .error "$1" | grep -qi disk' _ "${PD_LOG_DIR}/status/backup-status.json"

echo "nas_parent_created_first"
setup
bash "${RUN}" >/dev/null 2>&1
check "makes Backups/perfect-day/ on the NAS before copying" \
    bash -c 'head -n 1 "$1" | grep -q -- " rsync://nas.invalid/Backups/perfect-day/$"' _ "${CALLS}/rsync"

echo "a photo store that can't be used: the night copies every photo in full"
for what in init unlock backup check; do
    setup; export RESTIC_FAIL="${what}"
    RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
    check "${what} fails: exits 5, warning" test "${RC},$(status .result)" = "5,warning"
    check "${what} fails: a full copy, on the NAS too" bash -c '[ -f "$1/photos.tar.age" ] && grep -q "nightly/ rsync://nas" "$2"' _ "${PD_BACKUP_ROOT}/nightly/2026-11-18" "${CALLS}/rsync"
    check "${what} fails: the NAS's photo store is left alone" bash -c '! grep -q "/photos/ rsync://" "$1"' _ "${CALLS}/rsync"
    check "${what} fails: no snapshot is dropped" bash -c '! grep -q " forget " "$1"' _ "${CALLS}/restic"
    check "${what} fails: the NAS copy counts" test "$(status .last_nas_success)" != null
done
echo "clearing expired photos fails: tonight is good, and the NAS keeps everything"
setup; bash "${RUN}" >/dev/null 2>&1; : > "${CALLS}/rsync"
rm -rf "${PD_BACKUP_ROOT}/nightly/2026-11-18"
export TODAY=2026-11-19 RESTIC_FAIL=forget
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 5, warning" test "${RC},$(status .result)" = "5,warning"
check "says what" grep -q "clearing expired nights" <<<"$(status .error)"
check "nothing deleted from the NAS's photo store" bash -c '! grep -q -- "--delete-after" "$1"' _ "${CALLS}/rsync"

echo "photos_decrypt_failure_detected"
setup
export RESTIC_FAIL=init AGE_FAIL_NTH=3   # verify decrypts db twice (key check, marker), then photos
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "no night kept" test ! -e "${PD_BACKUP_ROOT}/nightly/2026-11-18"
check "says the photo backup is unreadable" bash -c 'jq -r .error "$1" | grep -qi "photo backup"' _ "${PD_LOG_DIR}/status/backup-status.json"

echo "term_writes_failed_status"
setup
echo '{"result":"ok","last_attempt":"2026-11-17T02:17:00Z"}' > "${PD_LOG_DIR}/backup-status.json"
export SLEEP_PGDUMP=5
setsid bash "${RUN}" >/dev/null 2>&1 &
PID=$!
sleep 1
kill -TERM -- "-${PID}" 2>/dev/null || true
wait "${PID}" 2>/dev/null || true
check "status no longer says ok" test "$(status .result)" = "failed"
check "says it was stopped" bash -c 'jq -r .error "$1" | grep -qi "stopped"' _ "${PD_LOG_DIR}/status/backup-status.json"
check "no half-made night left" test -z "$(find "${PD_BACKUP_ROOT}/nightly" -mindepth 1 -maxdepth 1)"

echo "clock_in_past_keeps_everything"
setup
for i in $(seq 1 40); do old_nights "$(date -d "2026-11-18 -${i} day" +%F)"; done
export NAS_LIST="2025-12-01 2026-01-01 2026-06-01"
export TODAY="2026-03-01"
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 4 (warning)" test "${RC}" -eq 4
check "every old night is kept" test "$(find "${PD_BACKUP_ROOT}/nightly" -mindepth 1 -maxdepth 1 -name '2026-1*' | wc -l)" -eq 40
check "tonight's backup is kept" test -f "${PD_BACKUP_ROOT}/nightly/2026-03-01/manifest.json"
check "still copied to the NAS" grep -q -- "nightly/ rsync://nas.invalid" "${CALLS}/rsync"
check "nothing deleted on the NAS" bash -c '! grep -q -- "--delete" "$1"' _ "${CALLS}/rsync"
check "result warning, says the clock" bash -c '[ "$(jq -r .result "$1")" = warning ] && jq -r .error "$1" | grep -qi clock' _ "${PD_LOG_DIR}/status/backup-status.json"

echo "clock_far_future_keeps_everything"
setup
for i in $(seq 1 40); do old_nights "$(date -d "2026-11-18 -${i} day" +%F)"; done
export TODAY="2027-06-01"
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 4 (warning)" test "${RC}" -eq 4
check "every old night is kept" test "$(find "${PD_BACKUP_ROOT}/nightly" -mindepth 1 -maxdepth 1 -name '2026-1*' | wc -l)" -eq 40

echo "ten_day_gap_still_prunes"
setup
for i in $(seq 10 55); do old_nights "$(date -d "2026-11-18 -${i} day" +%F)"; done
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 0" test "${RC}" -eq 0
check "an old non-monthly night is pruned (2026-10-02)" test ! -e "${PD_BACKUP_ROOT}/nightly/2026-10-02"

echo "retention applied after a good run"
setup
for i in $(seq 1 45); do old_nights "$(date -d "2026-11-18 -${i} day" +%F)"; done
bash "${RUN}" >/dev/null 2>&1
check "the oldest non-monthly folder is gone" test ! -e "${PD_BACKUP_ROOT}/nightly/2026-10-05"
check "the earliest October folder stays as the monthly" test -d "${PD_BACKUP_ROOT}/nightly/2026-10-04"
check "30 newest kept" test -d "${PD_BACKUP_ROOT}/nightly/2026-10-20"

echo "status records nas_nights (row 62)"
setup
old_nights 2026-11-16 2026-11-17
# After the copy the NAS lists 2026-06-01 and the 30 nights 2026-10-20..2026-11-18.
# Retention keeps the newest 30 and drops 2026-06-01 (outside the 3 monthly copies).
d="2026-10-20"; NAS_LIST="2026-06-01"
while [[ "${d}" < "2026-11-19" ]]; do NAS_LIST="${NAS_LIST} ${d}"; d=$(date -d "${d} +1 day" +%F); done
export NAS_LIST
bash "${RUN}" >/dev/null 2>&1
check "one NAS folder was dropped" grep -q -- "--include=/2026-06-01/" "${CALLS}/rsync"
check "nas_nights is 30" test "$(status .nas_nights)" = 30
check "the old status path links into the folder" test -L "${PD_LOG_DIR}/backup-status.json"
echo "a NAS failure keeps the last nas_nights"
export RSYNC_EXIT=10
bash "${RUN}" >/dev/null 2>&1 || true
check "nas_nights still 30" test "$(status .nas_nights)" = 30
unset RSYNC_EXIT
echo "a wrong clock (--no-delete) counts what the NAS listed"
setup
old_nights 2026-11-16 2026-11-17
export NAS_LIST="2025-12-01 2026-01-01 2026-06-01 2026-11-17"
export TODAY="2026-03-01"
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 4 (warning)" test "${RC}" -eq 4
check "nas_nights is 4" test "$(status .nas_nights)" = 4

# ── hand-made dumps (pre-*.sql.gz, pre-*.dump) ──────────────────────────────
NOW_S=1800000000   # a fixed "now", so the 30-day boundary is exact
DAY=86400
dump_aged() { # dump_aged <seconds before NOW_S> <name>
    echo x > "${PD_BACKUP_ROOT}/$2"; touch -d "@$((NOW_S - $1))" "${PD_BACKUP_ROOT}/$2"
}
newest_three() { # three fresh dumps, so the "keep the newest 3" rule is not what saves a file
    dump_aged 60 pre-new1.sql.gz; dump_aged 61 pre-new2.sql.gz; dump_aged 62 pre-new3.dump
}
there() { [ -e "${PD_BACKUP_ROOT}/$1" ] || [ -L "${PD_BACKUP_ROOT}/$1" ]; }
gone() { ! there "$1"; }
# setup() leaves earlier worlds' bin folders on PATH, so take a one-off shim away after use.
unshim() { /bin/rm -f "${WORK}/bin/$1"; hash -r; }
prune() { # prune: runs backup_prune_dumps at NOW_S, in a fresh shell; output in OUT, code in RC
    RC=0
    OUT="$(bash -c 'set -euo pipefail; source "$1"; backup_prune_dumps "$2" || rc=$?
        echo "deleted=${DUMPS_DELETED} error=${DUMPS_ERROR}"; exit "${rc:-0}"' _ "${LIB}" "${NOW_S}" 2>&1)" || RC=$?
}

echo "dumps: the 30-day boundary"
setup; newest_three
dump_aged $((30 * DAY + 1)) pre-over.sql.gz
dump_aged $((30 * DAY + 1)) pre-over.dump
dump_aged $((30 * DAY)) pre-exact.sql.gz
dump_aged $((30 * DAY - 1)) pre-under.sql.gz
prune
check "exits 0" test "${RC}" -eq 0
check "30 days and a second: deleted (.sql.gz)" gone pre-over.sql.gz
check "30 days and a second: deleted (.dump)" gone pre-over.dump
check "exactly 30 days: kept" there pre-exact.sql.gz
check "a second under 30 days: kept" there pre-under.sql.gz
check "logs the count" grep -q "deleted 2 " <<<"${OUT}"
check "logs the names" bash -c 'grep -q "pre-over.sql.gz" <<<"$1" && grep -q "pre-over.dump" <<<"$1"' _ "${OUT}"
check "reports 2 and no error" grep -qx "deleted=2 error=" <<<"${OUT}"

echo "dumps: the newest 3 stay whatever their age"
setup
for i in 1 2 3 4 5; do dump_aged $(((100 + i) * DAY)) "pre-old${i}.sql.gz"; done
prune
check "the newest 3 of 5 old ones are kept" bash -c 'cd "$1" && [ -e pre-old1.sql.gz ] && [ -e pre-old2.sql.gz ] && [ -e pre-old3.sql.gz ]' _ "${PD_BACKUP_ROOT}"
check "the other two are deleted" bash -c 'cd "$1" && [ ! -e pre-old4.sql.gz ] && [ ! -e pre-old5.sql.gz ]' _ "${PD_BACKUP_ROOT}"
prune
check "a second run deletes nothing more" grep -qx "deleted=0 error=" <<<"${OUT}"

echo "dumps: restore.sh's safety dumps follow the same rule"
setup; newest_three
dump_aged $((31 * DAY)) pre-restore-20261101-120000.sql.gz
dump_aged $((29 * DAY)) pre-restore-20261103-120000.sql.gz
prune
check "an old safety dump is deleted" gone pre-restore-20261101-120000.sql.gz
check "a recent one is kept" there pre-restore-20261103-120000.sql.gz

echo "dumps: odd names"
setup; newest_three
NL=$'pre-new\nline.sql.gz'
dump_aged $((40 * DAY)) "pre-with two  spaces.sql.gz"
dump_aged $((40 * DAY)) "pre-*.sql.gz"
dump_aged $((40 * DAY)) "${NL}"
dump_aged $((40 * DAY)) "with"
prune
check "a name with spaces is deleted" gone "pre-with two  spaces.sql.gz"
check "a name with a star is deleted" gone "pre-*.sql.gz"
check "a name with a newline is deleted" gone "${NL}"
check "a file named like one word of it is kept" there "with"
check "the star did not take the fresh dumps" there pre-new1.sql.gz
check "the names are on one log line" test "$(grep -c "deleted 3 " <<<"${OUT}")$(grep -c "^line" <<<"${OUT}")" = 10

echo "dumps: everything else in the folder stays"
setup; newest_three
mkdir -p "${PD_BACKUP_ROOT}/nightly/2026-01-01" "${PD_BACKUP_ROOT}/sub" "${PD_BACKUP_ROOT}/pre-folder.dump"
OTHERS=(app.env.pre-row127 users-before-restore.txt backup-status.json pre-notes.txt pre-x.sql.gz.age
    pre-x.sql.gz.bak xpre-y.sql.gz PRE-x.sql.gz pre.sql.gz sub/pre-in.sql.gz nightly/pre-in.sql.gz
    nightly/2026-01-01/pre-in.dump pre-folder.dump/pre-in.dump)
for n in "${OTHERS[@]}"; do dump_aged $((90 * DAY)) "${n}"; done
dump_aged $((90 * DAY)) target.txt
ln -s target.txt "${PD_BACKUP_ROOT}/pre-link.sql.gz"
ln -s nowhere "${PD_BACKUP_ROOT}/pre-dangling.dump"
touch -h -d "@$((NOW_S - 90 * DAY))" "${PD_BACKUP_ROOT}/pre-link.sql.gz" "${PD_BACKUP_ROOT}/pre-dangling.dump"
touch -d "@$((NOW_S - 90 * DAY))" "${PD_BACKUP_ROOT}/pre-folder.dump"
prune
check "exits 0" test "${RC}" -eq 0
for n in "${OTHERS[@]}"; do check "kept: ${n}" there "${n}"; done
check "a symlink is kept" test -L "${PD_BACKUP_ROOT}/pre-link.sql.gz"
check "and what it points at" there target.txt
check "a dangling symlink is kept" test -L "${PD_BACKUP_ROOT}/pre-dangling.dump"
check "deleted nothing" grep -qx "deleted=0 error=" <<<"${OUT}"

echo "dumps: symlinks don't use up the newest 3"
setup
for i in 1 2 3 4; do dump_aged $(((40 + i) * DAY)) "pre-old${i}.sql.gz"; done
for i in 1 2 3; do ln -s target.txt "${PD_BACKUP_ROOT}/pre-link${i}.sql.gz"; done
prune
check "3 real dumps are left" test "$(find "${PD_BACKUP_ROOT}" -maxdepth 1 -type f -name 'pre-*' | wc -l)" -eq 3

echo "dumps: an empty folder"
setup
prune
check "exits 0" test "${RC}" -eq 0
check "deleted nothing" grep -qx "deleted=0 error=" <<<"${OUT}"

echo "dumps: one that can't be deleted doesn't stop the others"
setup; newest_three
dump_aged $((40 * DAY)) pre-stuck.sql.gz
dump_aged $((41 * DAY)) pre-goes.sql.gz
rm_shim() { # an rm that refuses pre-stuck.sql.gz
    printf '#!/usr/bin/env bash\n[[ "$*" == *pre-stuck* ]] && { echo "rm: Operation not permitted" >&2; exit 1; }\nexec %s "$@"\n' \
        "$(PATH=/usr/bin:/bin command -v rm)" > "${WORK}/bin/rm"; chmod +x "${WORK}/bin/rm"
}
rm_shim
prune
check "returns 1" test "${RC}" -eq 1
check "the other is deleted" gone pre-goes.sql.gz
check "the error names the stuck one" bash -c 'grep "^deleted=1 error=" <<<"$1" | grep -q "pre-stuck.sql.gz"' _ "${OUT}"
unshim rm

echo "dumps: an unreadable folder is an error, not \"nothing to do\""
setup
printf '#!/usr/bin/env bash\necho "find: Permission denied" >&2\nexit 1\n' > "${WORK}/bin/find"; chmod +x "${WORK}/bin/find"
prune
check "returns 1" test "${RC}" -eq 1
check "says it could not list them" grep -q "deleted=0 error=could not list" <<<"${OUT}"
unshim find

# The nightly run around it. These ages are from the real clock, as backup-run.sh's are.
real_dumps() { # three fresh dumps and one 31 days old
    NOW_S="$(date +%s)"; newest_three; dump_aged $((31 * DAY)) pre-old.sql.gz
}

echo "dumps: a good night prunes them"
setup; real_dumps
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 0" test "${RC}" -eq 0
check "the old dump is gone" gone pre-old.sql.gz
check "the fresh ones stay" there pre-new1.sql.gz
check "backup.log has the count and the name" grep -q "deleted 1 .*pre-old.sql.gz" "${PD_LOG_DIR}/backup.log"
check "status: ok, 1 deleted, no error" test "$(status '[.result, .error, .dumps.deleted, .dumps.error] | map(tostring) | join(",")')" = "ok,null,1,null"
check "status: when" bash -c '[[ "$1" == 20*Z ]]' _ "$(status .dumps.checked_at)"

echo "dumps: a failed backup deletes none"
setup; real_dumps
export FAIL_PGDUMP=1
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 1" test "${RC}" -eq 1
check "the old dump is kept" there pre-old.sql.gz

echo "dumps: a failed NAS copy deletes none"
setup; real_dumps
export RSYNC_EXIT=10
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 2" test "${RC}" -eq 2
check "the old dump is kept" there pre-old.sql.gz

echo "dumps: a clock that looks wrong deletes none"
setup; real_dumps; old_nights 2026-11-17
export TODAY="2027-06-01"
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 4" test "${RC}" -eq 4
check "the old dump is kept" there pre-old.sql.gz

echo "dumps: a pruning failure shows, and the backup still counts as good"
setup; real_dumps
dump_aged $((31 * DAY)) pre-stuck.sql.gz
rm_shim
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "exits 0" test "${RC}" -eq 0
check "result ok, no backup error" test "$(status '[.result, .error] | map(tostring) | join(",")')" = "ok,null"
check "the NAS copy counts" test "$(status .last_nas_success)" != null
check "status says which dump" bash -c '[[ "$1" == *pre-stuck.sql.gz* ]]' _ "$(status .dumps.error)"
check "backup.log has a warning" grep -q "WARNING: .*pre-stuck.sql.gz" "${PD_LOG_DIR}/backup.log"
echo "dumps: a failed night after that keeps the note"
export FAIL_PGDUMP=1
bash "${RUN}" >/dev/null 2>&1 || true
check "result failed" test "$(status .result)" = failed
check "the dump error is still there" bash -c '[[ "$1" == *pre-stuck.sql.gz* ]]' _ "$(status .dumps.error)"
echo "dumps: the next good prune clears it"
unset FAIL_PGDUMP
unshim rm
bash "${RUN}" >/dev/null 2>&1
check "the error is gone" test "$(status .dumps.error)" = null
check "so is the dump" gone pre-stuck.sql.gz

echo "dumps: a run stopped while pruning keeps the good result"
setup; real_dumps
printf '#!/usr/bin/env bash\n[[ "$*" == *pre-old* ]] && { touch "${CALLS}/pruning"; sleep 5; }\nexec %s "$@"\n' \
    "$(PATH=/usr/bin:/bin command -v rm)" > "${WORK}/bin/rm"; chmod +x "${WORK}/bin/rm"
setsid bash "${RUN}" >/dev/null 2>&1 &
PID=$!
for _ in $(seq 1 150); do [ -e "${CALLS}/pruning" ] && break; sleep 0.1; done
check "it got as far as pruning" test -e "${CALLS}/pruning"
kill -TERM -- "-${PID}" 2>/dev/null || true
wait "${PID}" 2>/dev/null || true
check "result ok" test "$(status .result)" = ok
unshim rm

echo "the list of deletions is copied first, and never stops the backup (row 67)"
setup
export DELETIONS_EXIT=2
RC=0; OUT="$(bash "${RUN}" 2>&1)" || RC=$?
check "always, and before the dump" grep -qx -- "--always dump:0" "${CALLS}/deletions"
check "exits 0 all the same" test "${RC}/$(status .result)" = 0/ok
check "says so in the log" grep -q "WARNING: the list of deletions was not copied (exit 2)" <<<"${OUT}"
unset DELETIONS_EXIT

echo "a restore that was not finished is not backed up (row 67)"
setup
mkdir -p "${PD_BACKUP_ROOT}/deletions"; echo 2026-11-17 > "${PD_BACKUP_ROOT}/deletions/.restoring"
RC=0; bash "${RUN}" >/dev/null 2>&1 || RC=$?
check "fails before the dump" test "${RC}" -eq 1 -a ! -s "${CALLS}/docker"
check "status says why" grep -q "restore of 2026-11-17 was not finished" <<<"$(status .error)"

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "backup: all passed"; else echo "backup: ${FAILS} failed"; exit 1; fi
