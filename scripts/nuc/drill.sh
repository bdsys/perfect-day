#!/usr/bin/env bash
# scripts/nuc/drill.sh — prove a backup restores (tracker row 36).
#
# Usage: sudo ./scripts/nuc/drill.sh [YYYY-MM-DD]   (default: the newest night on the NAS)
#
# Fetches the night from the NAS, restores it into a throwaway compose project
# (perfect-day-drill: postgres and the photo store only, nothing published, so nothing scans
# Google, calls Anthropic, sends email or touches DNS), then checks that:
#   - the backup's MASTER_SECRET and OAUTH_TOKEN_SECRET are the live ones (other
#     settings that differ are named, not failed on),
#   - row and object counts match the backup's manifest,
#   - photos and avatars decrypt (manage.py photos verify),
#   - the NAS's list of deletions opens, is under 26 hours old, and can be applied to the
#     night; and a made-up account, hand-over and photo are repeated as they should be, in a
#     transaction that is undone (row 67). It never erases anything: that calls Google,
#   - every file of the NAS's photo store, all nights' photos, reads back whole,
#   - only postgres and the store S3_ENDPOINT_URL names ran, with no published ports.
# The project and its volumes are always removed afterwards. The data never leaves
# this machine. Prints DRILL PASSED or DRILL FAILED: <reasons>, and writes the result to
# /var/log/perfect-day/status/drill-status.json for the admin panel (row 62) on every
# way out, a run stopped part-way included.
set -euo pipefail
umask 077

HERE="$(dirname "$(readlink -f "$0")")"
# shellcheck source=lib/backup.sh
source "${HERE}/lib/backup.sh"

PROJECT="perfect-day-drill"
# Row 119: docker-compose.yml alone (-f overrides COMPOSE_FILE). COMPOSE_FILE in app.env
# also loads docker-compose.nuc.yml, whose fluentd logging sent the drill's output (the
# whole photo bucket, through photos export) to Fluent Bit and filled Docker's buffer.
# Here the drill's containers keep Docker's local logs, removed with them.
compose_p() { (cd "${PD_DEPLOY_DIR}" && docker compose -f docker-compose.yml -p "${PROJECT}" "$@"); }
RUN_API=(run --rm --no-deps -T -v "${PD_DEPLOY_DIR}/scripts:/scripts:ro" -e PYTHONPATH=/app api)

DATE="${1:-}"
STATUS_WRITTEN=0
# drill_write_status <passed|failed> [reason...]: drill-status.json, once per run.
drill_write_status() {
    local result="$1"; shift
    STATUS_WRITTEN=1
    status_write_json drill-status.json "$(jq -n --arg at "$(date -u +%FT%TZ)" --arg night "${DATE}" \
        --arg result "${result}" '{finished_at: $at, night: $night, result: $result, reasons: $ARGS.positional}' \
        --args "$@")" || echo "Drill: could not write drill-status.json" >&2
}
# drill_stop <reason>: a failure that ends the drill early.
drill_stop() {
    echo "DRILL FAILED: $1"
    drill_write_status failed "$1"
    exit 1
}
drill_on_exit() {
    [ "${STATUS_WRITTEN}" = 1 ] || drill_write_status failed "stopped before finishing"
}
trap drill_on_exit EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

if [ -z "${DATE}" ]; then
    DATE="$(rsync --list-only --timeout=60 "${PD_NAS_URL}" | awk '{print $NF}' \
        | grep -E '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' | sort | tail -n 1)" || true
    [ -n "${DATE}" ] || drill_stop "no nights found on ${PD_NAS_URL}"
fi

mkdir -p "${PD_BACKUP_ROOT}"
TMP="$(mktemp -d "${PD_BACKUP_ROOT}/drill.XXXX")"
teardown() {
    compose_p down -v >/dev/null 2>&1 || true
    docker image rm "${PROJECT}-api:latest" >/dev/null 2>&1 || true  # the tag restore.sh borrowed
    rm -rf "${TMP}"
}
# The status is written first: teardown can take a while, and a status saying the run
# was stopped is better than none.
trap 'drill_on_exit; teardown' EXIT

# drill_deletions: repeats on the drill's copy what a real restore of this night would
# (restore.sh, row 67). Numbers only: no name is printed.
drill_deletions() {
    local cli=(compose_p run --rm --no-deps -T -v "${PD_DEPLOY_DIR}/scripts:/scripts:ro"
        -e PYTHONPATH=/app -e PD_DRILL=1 api python /scripts/manage.py deletions)
    local found newest applied
    mkdir -p "${TMP}/deletions"
    rsync -a --timeout=60 "$(pd_nas_deletions)" "${TMP}/deletions/" \
        || { REASONS+=("could not fetch the list of deletions from the NAS"); return 0; }
    found="$(deletions_stream "${PD_KEY}" "${TMP}/deletions" | "${cli[@]}" check || true)"
    found="$(grep '^{' <<<"${found}" | tail -n 1 || true)"
    newest="$(jq -r '.newest // ""' <<<"${found}" 2>/dev/null || true)"
    if [ -z "${newest}" ]; then
        REASONS+=("the NAS has no usable list of deletions"); return 0
    fi
    [ "$(jq -r .bad <<<"${found}")" = 0 ] || REASONS+=("$(jq -r .bad <<<"${found}") damaged list(s) of deletions on the NAS")
    [ $(( $(date +%s) - $(date -d "${newest}" +%s) )) -le $((26 * 3600)) ] \
        || REASONS+=("the newest list of deletions on the NAS is from ${newest}, over 26 hours old")
    compose_p run --rm --no-deps -T api alembic upgrade head </dev/null \
        || { REASONS+=("the restored database could not be migrated"); return 0; }
    if applied="$(deletions_stream "${PD_KEY}" "${TMP}/deletions" | "${cli[@]}" apply --after-restore --night "${DATE}")"; then
        echo "Drill: deletions since ${DATE}: $(grep '^{' <<<"${applied}" | tail -n 1)"
    else
        REASONS+=("the deletions since ${DATE} could not be repeated"); return 0
    fi
    "${cli[@]}" rehearse </dev/null || REASONS+=("the rehearsal of a deletion failed")
}

REASONS=()
echo "Drill: restoring ${DATE} from the NAS into ${PROJECT}"
rsync -a --timeout=60 "${PD_NAS_URL}${DATE}/" "${TMP}/night/" \
    || drill_stop "could not fetch ${DATE} from the NAS"
MANIFEST="${TMP}/night/manifest.json"
if jq -e '.photos.snapshot' "${MANIFEST}" >/dev/null 2>&1; then
    rsync -a --timeout=600 --exclude='/locks/*' "$(pd_nas_base)photos/" "${TMP}/photos/" \
        || drill_stop "could not fetch the photo store from the NAS"
    photo_restic "${PD_KEY}" "${TMP}/photos" check --read-data -q \
        || REASONS+=("the NAS's photo store has damaged or missing files")
fi

# The drill restores with the live /etc/perfect-day/app.env, so it has only tested the
# backup if the keys the data is encrypted under are the live ones: MASTER_SECRET
# (photos, avatars) and OAUTH_TOKEN_SECRET (Google tokens). Other settings come and go
# over the year a night is kept (GARAGE_RPC_SECRET was added, the MINIO_* lines removed,
# row 41), so they are named, never failed on. Values are never printed.
age -d -i "${PD_KEY}" < "${TMP}/night/config.tar.age" | tar -xOf - "${PD_ETC#/}/app.env" > "${TMP}/app.env" \
    || REASONS+=("the config backup has no app.env")
for key in MASTER_SECRET OAUTH_TOKEN_SECRET; do
    was="$(python3 "${PD_ENVFILE_PY}" get "${TMP}/app.env" "${key}" 2>/dev/null || echo "<absent>")"
    now="$(python3 "${PD_ENVFILE_PY}" get "${PD_ETC}/app.env" "${key}" 2>/dev/null || echo "<absent>")"
    [ "${was}" = "${now}" ] || REASONS+=("${key} in the backup's app.env is not the live one")
done
unset was now
others="$(diff <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "${TMP}/app.env" | sort) \
               <(grep -E '^[A-Za-z_][A-Za-z0-9_]*=' "${PD_ETC}/app.env" | sort) \
          | sed -nE 's/^[<>] ([A-Za-z_][A-Za-z0-9_]*)=.*/\1/p' \
          | grep -vxE 'MASTER_SECRET|OAUTH_TOKEN_SECRET' | sort -u | tr '\n' ' ')" || true
[ -n "${others}" ] && echo "Drill: note: these settings differ from the live config (no key; the live ones are used): ${others}"
STORE="$(storage_service_from_env "${PD_ETC}/app.env")" || drill_stop "unknown photo store"

if "${HERE}/restore.sh" "${DATE}" --source-dir "${TMP}/night" --photos "${TMP}/photos" --into "${PROJECT}" </dev/null; then
    rows="$(compose_p exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "select (select count(*) from users), (select count(*) from diaries), (select count(*) from entries), (select count(*) from photos)"')"
    IFS='|' read -r n_users n_diaries n_entries n_photos <<<"${rows}"
    for t in users diaries entries photos; do
        got="n_${t}"; want="$(jq -r ".rows.${t}" "${MANIFEST}")"
        [ "${!got}" = "${want}" ] || REASONS+=("${t}: ${!got} rows restored, the backup has ${want}")
    done

    objects="$(compose_p "${RUN_API[@]}" python /scripts/manage.py photos export 2>/dev/null \
        | tar -tvf - | grep -c '^-' || true)"
    want="$(jq -r .objects "${MANIFEST}")"
    [ "${objects}" = "${want}" ] || REASONS+=("objects: ${objects} restored, the backup has ${want}")

    compose_p "${RUN_API[@]}" python /scripts/manage.py photos verify \
        || REASONS+=("photos verify failed: some photos or avatars did not decrypt")

    drill_deletions
else
    REASONS+=("restore.sh failed")
fi

running="$(compose_p ps --services --status running | sort | tr '\n' ' ')"
expected="$(printf '%s\n' postgres "${STORE}" | sort | tr '\n' ' ')"
[ "${running}" = "${expected}" ] || REASONS+=("expected only postgres and ${STORE} running, saw: ${running}")
if docker ps --filter "label=com.docker.compose.project=${PROJECT}" --format '{{.Ports}}' | grep -q -- '->'; then
    REASONS+=("a drill container published a port")
fi

if [ "${#REASONS[@]}" -eq 0 ]; then
    echo "DRILL PASSED (${DATE})"
    drill_write_status passed
else
    echo "DRILL FAILED: $(IFS='; '; echo "${REASONS[*]}")"
    drill_write_status failed "${REASONS[@]}"
    exit 1
fi
