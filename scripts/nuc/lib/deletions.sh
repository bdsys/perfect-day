#!/usr/bin/env bash
# The list of deletions a restore is put right with (tracker row 67). Sourced by
# lib/backup.sh; used by deletions-copy.sh, restore.sh and drill.sh.
# Design: docs/superpowers/specs/2026-12-22-row-67-deletions-survive-restore-design.md
#
# Each copy is the whole list as a new file, ${PD_DELETIONS}/<UTC time>.jsonl.age, and the
# same beside nightly/ on the NAS. Never overwritten, and never deleted from the NAS: any
# one good file is enough, and an old night can be restored years later.
#
# The app's container seals and reads the files (manage.py deletions …). Its output is kept
# out of the log database (docker-compose.yml alone, row 119): a restore prints names.
# shellcheck disable=SC2034  # variables are used by the scripts that source this

PD_DELETIONS="${PD_BACKUP_ROOT}/deletions"
PD_DELETIONS_LOCK="${PD_DELETIONS_LOCK:-${PD_LOCK%.lock}-deletions.lock}"
PD_DELETIONS_KEEP=40   # files kept on the server; the NAS keeps all
# While this file exists the database is a restored night the list has not been applied to:
# no copy, backup or deploy may take it for the real one. It holds the night's date.
PD_RESTORING="${PD_DELETIONS}/.restoring"

pd_nas_deletions() { echo "$(pd_nas_base)deletions/"; }

# deletions_cli <arguments...>: manage.py deletions, in a one-off container.
deletions_cli() {
    pd_compose_local_logs run --rm --no-deps -T -v "${PD_DEPLOY_DIR}/scripts:/scripts:ro" \
        -e PYTHONPATH=/app api python /scripts/manage.py deletions "$@"
}

# deletions_save: writes the live list to a new file here, after reading it back. Sets
# DELETIONS_RECORDS; on failure returns 1 with the reason in DELETIONS_ERROR.
deletions_save() {
    local part err checked
    DELETIONS_ERROR=""
    mkdir -p "${PD_DELETIONS}"
    part="${PD_DELETIONS}/.new.partial"; err="$(mktemp)"
    if ! (set -o pipefail; deletions_cli export </dev/null 2>"${err}" | age -R "${PD_PUB}" > "${part}"); then
        DELETIONS_ERROR="could not write the list: $(tail -n 1 "${err}")"
    elif ! checked="$(set -o pipefail; age -d -i "${PD_KEY}" < "${part}" | deletions_cli check 2>"${err}")" \
        || ! DELETIONS_RECORDS="$(grep '^{' <<<"${checked}" | tail -n 1 | jq -er .records)"; then
        DELETIONS_ERROR="the new list does not read back"
    elif ! mv "${part}" "${PD_DELETIONS}/$(date -u +%Y%m%dT%H%M%SZ).jsonl.age"; then
        DELETIONS_ERROR="could not save the list in ${PD_DELETIONS}"
    fi
    rm -f "${part}" "${err}"
    [ -z "${DELETIONS_ERROR}" ]
}

# deletions_send: copies every file here to the NAS, and only adds. Then keeps the newest
# few here. Returns rsync's exit code.
deletions_send() {
    local empty rc=0
    empty="$(mktemp -d)"
    # The copy makes deletions/ but not its parent; make that first (once).
    rsync -r --timeout=60 "${empty}/" "$(pd_nas_base)" || rc=$?
    rmdir "${empty}"
    [ "${rc}" -eq 0 ] || return "${rc}"
    rsync -a --ignore-existing --exclude='.*' --timeout=60 "${PD_DELETIONS}/" "$(pd_nas_deletions)" || return $?
    find "${PD_DELETIONS}" -maxdepth 1 -type f -name '*.jsonl.age' | sort | head -n "-${PD_DELETIONS_KEEP}" \
        | xargs -r -d '\n' rm -f --
}

# deletions_stream <key> <folder...>: every file in the folders, decrypted, one after
# another, as `manage.py deletions check|plan|apply` reads them. One that does not decrypt
# comes out cut off, and is refused there by name. A copy of a file already given is left out.
deletions_stream() {
    local key="$1" dir f name same d; shift
    local -a done_dirs=()
    for dir in "$@"; do
        for f in "${dir}"/*.jsonl.age; do
            [ -f "${f}" ] || continue
            name="$(basename "${f}")"; same=0
            for d in "${done_dirs[@]}"; do cmp -s "${f}" "${d}/${name}" && same=1; done
            [ "${same}" = 1 ] && continue
            printf '\n#file %s\n' "${name}"
            age -d -i "${key}" < "${f}" 2>/dev/null || true
        done
        done_dirs+=("${dir}")
    done
}
