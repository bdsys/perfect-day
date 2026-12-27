#!/usr/bin/env bash
# scripts/nuc/deletions-copy.sh — copy the list of deletions to the NAS (tracker row 67).
# Run every hour by perfect-day-deletions.timer (installed by 30-backup.sh), and by
# backup-run.sh before each backup with --always. By hand:
#   sudo systemctl start perfect-day-deletions.service
#
# Without --always it makes a new file only if the list changed or the last copy failed.
# Files made while the NAS was away go with the next copy that works.
# Result: /var/log/perfect-day/status/deletions-status.json, on the admin panel's Backups
# card. Exit codes: 0 ok, 1 no new file, 2 kept here but the NAS copy failed, 75 another
# copy or a restore is running.
set -euo pipefail
umask 077

# shellcheck source=lib/backup.sh
source "$(dirname "$(readlink -f "$0")")/lib/backup.sh"

ALWAYS=0
[ "${1:-}" = "--always" ] && ALWAYS=1
STATUS="${PD_STATUS_DIR}/deletions-status.json"

mkdir -p "${PD_DELETIONS}"
status_dir_prepare
exec 7>"${PD_DELETIONS_LOCK}"
if ! flock -n 7; then
    echo "a copy of the list of deletions or a restore is already running" >&2
    exit 75
fi

PREV="$(jq -c . "${STATUS}" 2>/dev/null || true)"
[ -n "${PREV}" ] || PREV='{}'
MARK=""

# finish <result> <error> <exit code>
finish() {
    status_write_json deletions-status.json "$(jq -n --argjson prev "${PREV}" --arg now "$(date -u +%FT%TZ)" \
        --arg result "$1" --arg error "$2" --arg mark "${MARK}" --arg records "${DELETIONS_RECORDS:-}" \
        '{last_attempt: $now, result: $result, error: (if $error == "" then null else $error end),
          records: (if $records == "" then ($prev.records // 0) else ($records|tonumber) end),
          last_copy: (if $result == "ok" and $records != "" then $now else $prev.last_copy end),
          mark: (if $result == "ok" then $mark else null end)}')"
    [ -z "$2" ] || echo "deletions-copy: $2" >&2
    exit "$3"
}

[ ! -e "${PD_RESTORING}" ] || finish failed \
    "the restore of $(cat "${PD_RESTORING}") was not finished: sudo ${PD_DEPLOY_DIR}/scripts/nuc/restore.sh $(cat "${PD_RESTORING}") --finish" 1

# Read before the export: what is deleted in between is copied again next time.
MARK="$(pd_compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "select count(*), coalesce(max(seq), 0), (select count(*) from taken_back_records), (select coalesce(max(seq), 0) from taken_back_records) from deletion_records"' </dev/null)" \
    || finish failed "could not read the list from the database" 1
if [ "${ALWAYS}" = 0 ] && [ "$(jq -r '.mark // ""' <<<"${PREV}")" = "${MARK}" ]; then
    finish ok "" 0
fi

deletions_save || finish failed "${DELETIONS_ERROR}" 1
rc=0
deletions_send || rc=$?
[ "${rc}" -eq 0 ] || finish nas_failed "NAS copy failed (rsync exit ${rc}); the list is kept on the server" 2
finish ok "" 0
