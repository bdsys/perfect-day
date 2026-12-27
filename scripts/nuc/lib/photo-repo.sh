#!/usr/bin/env bash
# The photo part of the nightly backup: one restic repository that holds each photo once,
# with a snapshot per night (tag "night:YYYY-MM-DD"). Sourced by lib/backup.sh.
# Design: docs/superpowers/specs/2026-12-24-backup-photos-once-design.md
#
# On the server ${PD_BACKUP_ROOT}/photos, on the NAS photos/ beside nightly/. It opens with
# the backup key: restic's password is the key file's AGE-SECRET-KEY line.
# A function that finds the repository unusable says why in PHOTOS_PROBLEM and returns 1;
# the night then copies every photo in full instead (backup_make_night).
# shellcheck disable=SC2034  # variables are used by the scripts that source this

PD_PHOTO_REPO="${PD_BACKUP_ROOT}/photos"

# The NAS folder that holds nightly/ and photos/, with a trailing slash.
pd_nas_base() { local url="${PD_NAS_URL%/}"; echo "${url%/*}/"; }

# photo_restic <key file> <repository> <restic arguments...>
photo_restic() {
    local key="$1" repo="$2" secret; shift 2
    secret="$(grep -m1 '^AGE-SECRET-KEY-' "${key}")" || { echo "no backup key in ${key}" >&2; return 1; }
    RESTIC_PASSWORD="${secret}" restic --no-cache --repo "${repo}" "$@"
}

# photo_nas_state: what the NAS holds, compared with the server's own repository:
#   unreachable, none, same, other, or there (it has one and the server has none).
photo_nas_state() {
    local base tmp listing state
    base="$(pd_nas_base)"
    tmp="$(mktemp -d)"; mkdir "${tmp}/empty"
    # The first line makes the folder on a new NAS; listing a missing one would fail.
    if ! rsync -r --timeout=60 "${tmp}/empty/" "${base}" >/dev/null 2>&1 \
        || ! listing="$(rsync --list-only --timeout=60 "${base}" 2>/dev/null)"; then
        state=unreachable
    elif ! grep -qE '[[:space:]]photos$' <<<"${listing}"; then
        state=none
    elif ! rsync -a --timeout=60 "${base}photos/config" "${tmp}/config" >/dev/null 2>&1 \
        || [ ! -s "${tmp}/config" ]; then
        state=other   # a photos folder that isn't a whole repository: never write over it
    elif [ ! -f "${PD_PHOTO_REPO}/config" ]; then
        state=there
    elif cmp -s "${tmp}/config" "${PD_PHOTO_REPO}/config"; then
        state=same
    else
        state=other
    fi
    rm -rf "${tmp}"
    echo "${state}"
}

# photo_repo_open: makes sure the server has a repository that opens. A machine without one
# takes over the NAS's (a rebuilt server), and starts a new one only if the NAS is known to
# have none: two repositories can't share a folder.
photo_repo_open() {
    local state new="${PD_PHOTO_REPO}.partial"
    PHOTOS_PROBLEM=""
    if ! command -v restic >/dev/null; then
        PHOTOS_PROBLEM="restic is not installed (run scripts/nuc/30-backup.sh)"; return 1
    fi
    state="$(photo_nas_state)"
    if [ "${state}" = other ]; then
        PHOTOS_PROBLEM="the NAS holds a different photo store"; return 1
    fi
    if [ ! -f "${PD_PHOTO_REPO}/config" ]; then
        if [ -e "${PD_PHOTO_REPO}" ]; then
            PHOTOS_PROBLEM="${PD_PHOTO_REPO} is damaged: it has no config file"; return 1
        fi
        rm -rf "${new}"
        case "${state}" in
            none)
                backup_log "starting the photo store"
                photo_restic "${PD_KEY}" "${new}" init -q >&2 \
                    || { PHOTOS_PROBLEM="could not start the photo store"; return 1; } ;;
            there)
                backup_log "this server has no photo store: taking over the NAS's"
                rsync -a --timeout=600 --exclude='/locks/*' "$(pd_nas_base)photos/" "${new}/" >&2 \
                    || { PHOTOS_PROBLEM="could not fetch the photo store from the NAS"; return 1; } ;;
            *)
                PHOTOS_PROBLEM="this server has no photo store and the NAS can't be reached to look for one"
                return 1 ;;
        esac
        mv "${new}" "${PD_PHOTO_REPO}" || { PHOTOS_PROBLEM="could not put the photo store in place"; return 1; }
    fi
    # The run's own lock (PD_LOCK) keeps a second run out, so any lock here is left over
    # from a run that was killed.
    photo_restic "${PD_KEY}" "${PD_PHOTO_REPO}" unlock --remove-all -q >&2 \
        || { PHOTOS_PROBLEM="the photo store does not open with the backup key"; return 1; }
}

# photo_repo_save <night> <file for the export's messages>: adds tonight's photos and reads
# back every file of the repository, older nights' included. Sets PHOTOS_SNAPSHOT.
# Returns 1 with PHOTOS_PROBLEM when the repository is at fault, 2 when the export is.
photo_repo_save() {
    local night="$1" err="$2" out st
    PHOTOS_SNAPSHOT=""
    out="$(mktemp)"
    st=(0 0)
    photo_export "${err}" | photo_restic "${PD_KEY}" "${PD_PHOTO_REPO}" backup --json --host perfect-day \
        --tag "night:${night}" --stdin --stdin-filename photos.tar > "${out}" || st=("${PIPESTATUS[@]}")
    PHOTOS_SNAPSHOT="$(jq -r 'select(.message_type == "summary") | .snapshot_id' "${out}" 2>/dev/null | tail -n 1)"
    local added; added="$(jq -r 'select(.message_type == "summary") | .data_added' "${out}" 2>/dev/null | tail -n 1)"
    rm -f "${out}"
    if [ "${st[1]}" -ne 0 ] || ! [[ "${PHOTOS_SNAPSHOT}" =~ ^[0-9a-f]{8,64}$ ]]; then
        PHOTOS_SNAPSHOT=""
        PHOTOS_PROBLEM="the photo store could not take tonight's photos"; return 1
    fi
    [ "${st[0]}" -eq 0 ] || return 2
    backup_log "new in the photo store: ${added} bytes; reading every photo file back"
    if ! photo_restic "${PD_KEY}" "${PD_PHOTO_REPO}" check --read-data -q >&2; then
        PHOTOS_SNAPSHOT=""
        PHOTOS_PROBLEM="the photo store has damaged or missing files"; return 1
    fi
}

# photo_tar <dir> <key> <repository> [suffix]: a night's photos as the tar the export made,
# from the snapshot its manifest names, else from its own photos.tar.age (nights from before
# 2026-12-24, and nights copied in full). The manifest decides: a night made again on the
# same day can still have the earlier run's full copy beside it on the NAS.
photo_tar() {
    local dir="$1" key="$2" repo="$3" sfx="${4:-}" snapshot
    snapshot="$(jq -r '.photos.snapshot // empty' "${dir}/manifest.json${sfx}")" || return 1
    if [ -z "${snapshot}" ]; then
        [ -f "${dir}/photos.tar.age${sfx}" ] || { echo "the night names no photos" >&2; return 1; }
        age -d -i "${key}" < "${dir}/photos.tar.age${sfx}"
        return
    fi
    [[ "${snapshot}" =~ ^[0-9a-f]{8,64}$ ]] || { echo "the night's photo snapshot has no valid name" >&2; return 1; }
    photo_restic "${key}" "${repo}" dump --no-lock -q "${snapshot}" photos.tar
}

# photo_nas_add: copies the repository to the NAS, never deleting. It compares contents, so
# a file damaged on the NAS is replaced by the one photo_repo_save just read back; their
# number goes in PHOTOS_NAS_MENDED. Returns rsync's code, or 1 for another repository.
photo_nas_add() {
    local listing state
    PHOTOS_NAS_MENDED=0
    state="$(photo_nas_state)"
    case "${state}" in
        none|same) ;;
        unreachable) return 30 ;;
        *) echo "the NAS holds a different photo store" >&2; return 1 ;;
    esac
    listing="$(rsync -a --checksum --itemize-changes --timeout=600 --exclude='/locks/*' \
        "${PD_PHOTO_REPO}/" "$(pd_nas_base)photos/")" || return $?
    # "<fc": a file the NAS already had, with other contents. A new file is "<f+".
    PHOTOS_NAS_MENDED="$(grep -cE '^[<>]fc' <<<"${listing}" || true)"
}

# photo_repo_prune <nights to keep, one per line>: drops the snapshots of every other night
# and the data only they used, checks the repository, then deletes on the NAS what it no
# longer holds. Call it only after photo_nas_add, with every night the server and the NAS
# keep. Returns 1 with PHOTOS_PROBLEM when the repository is at fault, else rsync's code.
photo_repo_prune() {
    local keep="$1" snapshots ids
    [ -n "${keep}" ] || { PHOTOS_PROBLEM="no nights to keep: old photos were not cleared"; return 1; }
    snapshots="$(photo_restic "${PD_KEY}" "${PD_PHOTO_REPO}" snapshots --json)" \
        && ids="$(jq -r --arg keep "${keep}" '($keep | split("\n")) as $nights | .[]?
            | select([(.tags // [])[] | select(startswith("night:")) | .[6:] | IN($nights[])] | any | not) | .id' \
            <<<"${snapshots}")" \
        || { PHOTOS_PROBLEM="could not list the photo store's nights"; return 1; }
    if [ -n "${ids}" ]; then
        backup_log "clearing $(wc -l <<<"${ids}") expired night(s) from the photo store"
        # --max-unused 0: by default restic leaves up to 5% of deleted data in place.
        # shellcheck disable=SC2086  # one argument per snapshot id
        photo_restic "${PD_KEY}" "${PD_PHOTO_REPO}" forget -q --prune --max-unused 0 ${ids} >&2 \
            && photo_restic "${PD_KEY}" "${PD_PHOTO_REPO}" check -q >&2 \
            || { PHOTOS_PROBLEM="clearing expired nights from the photo store failed"; return 1; }
    fi
    rsync -a --delete-after --timeout=600 --exclude='/locks/*' "${PD_PHOTO_REPO}/" "$(pd_nas_base)photos/"
}
