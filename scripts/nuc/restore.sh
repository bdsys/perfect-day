#!/usr/bin/env bash
# scripts/nuc/restore.sh — restore one night's backup (tracker row 36).
#
# Usage: sudo ./scripts/nuc/restore.sh <YYYY-MM-DD> [--from-nas] [--into <project>]
#            [--with-config | --config-only] [--key <path>] [--source-dir <dir>]
#
#   (no --into)       PRODUCTION: asks you to type the date, takes a safety dump to
#                     /var/backups/perfect-day/pre-restore-<ts>.sql.gz, stops api,
#                     worker and beat, saves the live list of deletions, replaces and
#                     migrates the database and imports the photos. Then it shows what
#                     people deleted, handed over or took back since that night, by name,
#                     asks you to type "apply", and repeats it (row 67). Only then does
#                     the app start, the smoke test run, and what was erased go again.
#                     From the moment the database is replaced until "apply" is done, a
#                     failure leaves the app OFF: it would bring deleted accounts back.
#   --finish          go on with a restore that stopped before "apply" was done
#   --keep <id>       with --finish: leave this account, diary, entry or photo (an id
#                     from the plan) as that night had it. Repeat it for more. For small
#                     things (row 141) a kind from the plan, such as "comment", not an id.
#   --without-deletion-list
#                     restore although there is no usable list of deletions. Everything
#                     deleted since that night comes back.
#   --into <project>  restores into another compose project's postgres and photo
#                     store (e.g. perfect-day-drill); starts only those two. The
#                     store is the one S3_ENDPOINT_URL names (garage).
#   --from-nas        fetches the night from rsync://192.168.1.112/Backups/perfect-day/
#   --with-config     also puts /etc/perfect-day back (asks you to type "replace config";
#                     the current one is kept as /etc/perfect-day.pre-restore-<ts>).
#                     The live S3_ENDPOINT_URL is kept: it says which photo store
#                     this machine runs, not a secret, so a night from before the
#                     move to Garage (2026-11-18) restores here unchanged (row 41).
#   --config-only     only /etc/perfect-day, no Docker: step one on a new machine,
#                     before 20-deploy.sh (see deploy/nuc-ops.md § B7). Never run
#                     10-secrets.sh on a machine you are restoring.
#   --photos <dir>    with --source-dir: the photo store the night's photos are in
#   --key <path>      the backup's private key (default /etc/perfect-day/backup.key)
set -euo pipefail
umask 077

HERE="$(dirname "$(readlink -f "$0")")"
# shellcheck source=lib/backup.sh
source "${HERE}/lib/backup.sh"

die() { echo "restore: $*" >&2; exit 1; }

DATE="${1:-}"; [ $# -gt 0 ] && shift
FROM_NAS=0; INTO=""; WITH_CONFIG=0; CONFIG_ONLY=0; KEY="${PD_KEY}"; SOURCE_DIR=""; PHOTOS="${PD_PHOTO_REPO}"
FINISH=0; WITHOUT_LIST=0; KEEP=()
while [ $# -gt 0 ]; do
    case "$1" in
        --from-nas) FROM_NAS=1 ;;
        --into) INTO="${2:?--into needs a project name}"; shift ;;
        --with-config) WITH_CONFIG=1 ;;
        --config-only) CONFIG_ONLY=1 ;;
        --key) KEY="${2:?--key needs a path}"; shift ;;
        --source-dir) SOURCE_DIR="${2:?--source-dir needs a path}"; shift ;;
        --photos) PHOTOS="${2:?--photos needs a path}"; shift ;;
        --finish) FINISH=1 ;;
        --without-deletion-list) WITHOUT_LIST=1 ;;
        --keep) KEEP+=(--keep "${2:?--keep needs an id or a kind from the plan}"); shift ;;
        *) die "unknown option: $1" ;;
    esac
    shift
done

[[ "${DATE}" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || die "give the night as YYYY-MM-DD"
[ "${INTO}" = "perfect-day" ] && die "--into perfect-day is production; leave out --into to restore production"
[ -n "${INTO}" ] && [ "${WITH_CONFIG}" = 1 ] && die "--with-config only applies to this machine's own config, not --into"
if [ -n "${INTO}" ] && [ "${FINISH}${WITHOUT_LIST}${#KEEP[@]}" != 000 ]; then
    die "--finish, --keep and --without-deletion-list are for production, not --into"
fi
[ "${#KEEP[@]}" -eq 0 ] || [ "${FINISH}" = 1 ] || die "--keep goes with --finish, once you have seen the plan"

# ── the night's files ───────────────────────────────────────────────────────
FETCHED=""; LISTS=""
cleanup() { rm -rf ${FETCHED:+"${FETCHED}"} ${LISTS:+"${LISTS}"}; return 0; }
trap cleanup EXIT

# ── the list of deletions (row 67) ──────────────────────────────────────────
# take_locks: no backup, deploy or copy of the list may meet a half-restored database.
take_locks() {
    exec 9>"${PD_LOCK}"
    flock -n 9 || die "a backup or a deploy is running; try again when it is done"
    mkdir -p "${PD_DELETIONS}"
    exec 7>"${PD_DELETIONS_LOCK}"
    flock -w 60 7 || die "the list of deletions is being copied; try again in a minute"
}

lists() { deletions_stream "${KEY}" "${LISTS}" "${PD_DELETIONS}"; }

# fetch_lists: the NAS's files beside the ones here; sets LISTS_NEWEST (empty if there is no
# good file) and names each file that can't be used.
fetch_lists() {
    local found
    mkdir -p "${PD_BACKUP_ROOT}"
    LISTS="$(mktemp -d "${PD_BACKUP_ROOT}/restore.XXXX")"
    rsync -a --timeout=60 "$(pd_nas_deletions)" "${LISTS}/" >/dev/null 2>&1 \
        || echo "The NAS's copies of the list of deletions could not be fetched; using the ones here."
    found="$(lists | deletions_cli check || true)"
    LISTS_NEWEST="$(grep '^{' <<<"${found}" | tail -n 1 | jq -r '.newest // ""' 2>/dev/null || true)"
}

# repeat_deletions: shows the plan, asks, and applies it. The app is off.
repeat_deletions() {
    if [ "${WITHOUT_LIST}" = 1 ]; then
        deletions_cli apply --after-restore --night "${DATE}" --without-list </dev/null >/dev/null \
            || die "could not finish the restore"
    else
        # Names go to the screen only: docker-compose.yml alone, so not to the log database.
        lists | deletions_cli plan --after-restore "${KEEP[@]}" >/dev/null \
            || die "could not work out what to repeat"
        echo ""
        echo "Type \"apply\" to repeat this and start the app. Anything else stops here with the"
        echo "app off, to go on later, for example with --finish --keep <id or kind> to keep something:"
        read -r answer || true
        [ "${answer:-}" = "apply" ] || die "stopped at the plan; nothing of it was applied"
        lists | deletions_cli apply --after-restore --night "${DATE}" "${KEEP[@]}" >/dev/null \
            || die "could not repeat the deletions; nothing of it was applied"
    fi
    rm -f "${PD_RESTORING}" "${PD_RESTORING}.loaded" "${PD_RESTORING}.safety"
    STAGE=applied
}

# start_app: the last part, once the database is right.
start_app() {
    pd_compose up -d api worker beat
    SMOKE_CLEANUP=1 "${PD_DEPLOY_DIR}/scripts/smoke-test.sh" "${PD_SMOKE_URL:-https://perfectday-api.andrewlass.com}"
    PROD_DONE=1
    echo "Erasing again what had been erased for good"
    deletions_cli finish </dev/null \
        || die "something erased for good is still here (hidden from everyone). Look at the message above, then run: sudo $0 ${DATE} --finish"
    echo "Production restored from ${DATE}."
}

SAFETY=""; STAGE=before; PROD_DONE=0
# From the first change to production on: say exactly where it stands and what to do.
on_prod_exit() {
    local rc=$?
    cleanup
    [ "${PROD_DONE}" = 1 ] && return
    set +e
    echo "" >&2
    case "${STAGE}" in
        before)
            if [ -e "${PD_RESTORING}" ]; then
                echo "restore: FAILED (exit ${rc}). The app stays OFF: an earlier restore was not finished. Run this again." >&2
            else
                echo "restore: FAILED (exit ${rc}) before the database was touched. Starting api, worker and beat again." >&2
                pd_compose up -d api worker beat
            fi
            return ;;
        applied)
            echo "restore: FAILED (exit ${rc}) after the database was put right. The app may be on or off:" >&2
            echo "    cd ${PD_DEPLOY_DIR} && sudo docker compose --profile nuc up -d api worker beat" >&2
            echo "    sudo $0 ${DATE} --finish" >&2 ;;
        loading)
            echo "restore: FAILED (exit ${rc}) half-way. The app stays OFF, or what people deleted would be back." >&2
            echo "  To try again, run the same restore command." >&2 ;;
        loaded)
            echo "restore: STOPPED (exit ${rc}). The night is loaded, and the app stays OFF until what people" >&2
            echo "  deleted since then is deleted again. To go on:" >&2
            echo "    sudo $0 ${DATE} --finish$([ "${WITHOUT_LIST}" = 0 ] || echo " --without-deletion-list")" >&2 ;;
    esac
    echo "  Or put the database back as it was before this restore:" >&2
    echo "    cd ${PD_DEPLOY_DIR} && sudo docker compose --profile nuc stop api worker beat" >&2
    echo "    sudo docker compose --profile nuc exec -T postgres sh -c 'psql -U \"\$POSTGRES_USER\" -d postgres -c \"DROP DATABASE IF EXISTS \\\"\$POSTGRES_DB\\\" WITH (FORCE)\" -c \"CREATE DATABASE \\\"\$POSTGRES_DB\\\" OWNER \\\"\$POSTGRES_USER\\\"\"'" >&2
    echo "    sudo gunzip -c ${SAFETY:-${PD_BACKUP_ROOT}/pre-restore-<time>.sql.gz} | sudo docker compose --profile nuc exec -T postgres sh -c 'psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\"'" >&2
    echo "    sudo rm -f ${PD_RESTORING} ${PD_RESTORING}.loaded ${PD_RESTORING}.safety" >&2
    echo "    sudo docker compose --profile nuc up -d api worker beat" >&2
}

if [ "${FINISH}" = 1 ]; then
    take_locks
    if [ -e "${PD_RESTORING}" ]; then
        [ "$(cat "${PD_RESTORING}")" = "${DATE}" ] || die "the restore to finish is the one of $(cat "${PD_RESTORING}")"
        [ -e "${PD_RESTORING}.loaded" ] || die "that restore stopped before the night was wholly loaded. Run it again: sudo $0 ${DATE}"
        if [ "${WITHOUT_LIST}" = 0 ]; then
            fetch_lists
            [ -n "${LISTS_NEWEST}" ] || die "there is no usable list of deletions"
        fi
        SAFETY="$(cat "${PD_RESTORING}.safety" 2>/dev/null || true)"
        STAGE=loaded
        trap on_prod_exit EXIT
        repeat_deletions
    else
        [ "${#KEEP[@]}" -eq 0 ] || die "the plan has been applied already; --keep comes too late"
        STAGE=applied
        trap on_prod_exit EXIT
    fi
    start_app
    exit 0
fi

if [ -n "${SOURCE_DIR}" ]; then
    SRC="${SOURCE_DIR}"
elif [ "${FROM_NAS}" = 1 ]; then
    mkdir -p "${PD_BACKUP_ROOT}"
    FETCHED="$(mktemp -d "${PD_BACKUP_ROOT}/restore.XXXX")"
    rsync -a --timeout=60 "${PD_NAS_URL}${DATE}/" "${FETCHED}/" || die "could not fetch ${DATE} from the NAS"
    SRC="${FETCHED}"
else
    SRC="${PD_NIGHTLY}/${DATE}"
fi
[ -f "${SRC}/manifest.json" ] || die "no backup for ${DATE} in ${SRC}"

FILES=(db.sql.gz.age config.tar.age)
if [ "${CONFIG_ONLY}" = 1 ]; then
    PHOTOS=none
elif jq -e '.photos.snapshot' "${SRC}/manifest.json" >/dev/null; then
    # The photos are in the store all nights share (lib/photo-repo.sh).
    command -v restic >/dev/null || die "restic is not installed: sudo apt-get install restic"
    if [ -n "${FETCHED}" ]; then
        PHOTOS="${FETCHED}/photo-store"
        rsync -a --timeout=600 --exclude='/locks/*' "$(pd_nas_base)photos/" "${PHOTOS}/" \
            || die "could not fetch the photo store from the NAS"
    fi
else
    FILES+=(photos.tar.age)
fi
for f in "${FILES[@]}"; do
    want="$(jq -r --arg f "${f}" '.files[$f].sha256' "${SRC}/manifest.json")"
    got="$(sha256sum "${SRC}/${f}" 2>/dev/null | cut -d' ' -f1 || true)"
    [ -n "${got}" ] && [ "${got}" = "${want}" ] || die "${f} does not match its checksum in manifest.json; not restoring"
done

# Prove the whole night decrypts and is complete before anything is changed: a
# wrong or mis-pasted key must fail here, not after production's database is gone.
backup_check_files "${SRC}" "${KEY}" "${PHOTOS}" || die "not restoring: the backup for ${DATE} is not usable (see above)"

decrypt() { age -d -i "${KEY}" < "${SRC}/$1"; }

# ── config ──────────────────────────────────────────────────────────────────
if [ "${CONFIG_ONLY}" = 1 ] || [ "${WITH_CONFIG}" = 1 ]; then
    echo "This puts ${PD_ETC} back as it was on ${DATE}. Type \"replace config\" to go on:"
    read -r answer || true
    [ "${answer:-}" = "replace config" ] || die "config not restored"
    if [ -d "${PD_ETC}" ]; then
        saved="${PD_ETC}.pre-restore-$(date +%Y%m%d-%H%M%S)"
        cp -a "${PD_ETC}" "${saved}"
        echo "Current config kept at ${saved}"
    fi
    live_endpoint="$(python3 "${PD_ENVFILE_PY}" get "${PD_ETC}/app.env" S3_ENDPOINT_URL 2>/dev/null || true)"
    decrypt config.tar.age | tar -C / -xf -
    echo "Config restored."
    if [ -n "${live_endpoint}" ]; then
        python3 "${PD_ENVFILE_PY}" set "${PD_ETC}/app.env" S3_ENDPOINT_URL "${live_endpoint}" >/dev/null
        echo "  kept the storage address this machine uses (${live_endpoint})"
    else
        # A new machine: keep the night's store only if this compose file defines it.
        svc="$(storage_service_from_env "${PD_ETC}/app.env" 2>/dev/null || echo unknown)"
        if ! grep -qE "^  ${svc}:" "${PD_DEPLOY_DIR}/docker-compose.yml" 2>/dev/null; then
            python3 "${PD_ENVFILE_PY}" set "${PD_ETC}/app.env" S3_ENDPOINT_URL http://garage:3900 >/dev/null
            echo "  the backup's photo store is ${svc}, but there is no ${svc} service here;"
            echo "  S3_ENDPOINT_URL set to http://garage:3900"
        fi
    fi
    [ "${CONFIG_ONLY}" = 1 ] && exit 0
fi

PSQL_RESTORE='psql -q -o /dev/null -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
IMPORT=(run --rm --no-deps -T -v "${PD_DEPLOY_DIR}/scripts:/scripts:ro" -e PYTHONPATH=/app
        api python /scripts/manage.py photos import)

# ── into another project (the drill) ────────────────────────────────────────
if [ -n "${INTO}" ]; then
    # Row 119: docker-compose.yml alone (-f overrides COMPOSE_FILE), so the drill's
    # postgres, store and import containers keep Docker's local logs, removed with them,
    # and none of their output goes to Fluent Bit.
    compose_p() { (cd "${PD_DEPLOY_DIR}" && docker compose -f docker-compose.yml -p "${INTO}" "$@"); }
    # The api service has no image name, so a new project would build its own;
    # borrow production's built image under this project's name instead.
    docker tag perfect-day-api:latest "${INTO}-api:latest"
    store="$(storage_service_from_env "${PD_ETC}/app.env")" || die "not restoring: see above"
    compose_p up -d --wait postgres "${store}"
    decrypt db.sql.gz.age | gunzip | compose_p exec -T postgres sh -c "${PSQL_RESTORE}"
    photo_tar "${SRC}" "${KEY}" "${PHOTOS}" | compose_p "${IMPORT[@]}"
    echo "Restored ${DATE} into project ${INTO}."
    exit 0
fi

# ── production ──────────────────────────────────────────────────────────────
take_locks
fetch_lists
if [ "${WITHOUT_LIST}" = 0 ]; then
    # The list is copied just before each backup starts, so a whole one is never older than
    # its night by more than minutes.
    started="$(jq -r '.started // ""' "${SRC}/manifest.json")"
    oldest_ok="$(date -d "${started:-${DATE}} - 1 hour" +%s)"
    if [ -z "${LISTS_NEWEST}" ] || [ "$(date -d "${LISTS_NEWEST}" +%s)" -lt "${oldest_ok}" ]; then
        echo "The newest usable list of deletions is ${LISTS_NEWEST:-missing}." >&2
        echo "Without one, everything people deleted since that night comes back, and an account whose" >&2
        echo "owner took its deletion back can be lost. To restore anyway: --without-deletion-list" >&2
        die "nothing changed"
    fi
fi

echo "This REPLACES production's database and photos with the backup from ${DATE}."
if [ "${WITHOUT_LIST}" = 1 ]; then
    echo "Everything people deleted since then COMES BACK. Type \"bring deletions back\" to accept that:"
    read -r answer || true
    [ "${answer:-}" = "bring deletions back" ] || die "nothing changed"
fi
echo "Type the date (${DATE}) to go on:"
read -r answer || true
[ "${answer:-}" = "${DATE}" ] || die "nothing changed"

if [ -e "${PD_RESTORING}" ]; then
    # What is there now is a half-restored night: the dump to go back to is the first one.
    SAFETY="$(cat "${PD_RESTORING}.safety" 2>/dev/null || true)"
    echo "An earlier restore was not finished; its safety dump is kept: ${SAFETY}"
else
    SAFETY="${PD_BACKUP_ROOT}/pre-restore-$(date +%Y%m%d-%H%M%S).sql.gz"
    pd_compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' </dev/null | gzip > "${SAFETY}"
    echo "Safety dump of the current database: ${SAFETY}"
fi

trap on_prod_exit EXIT
pd_compose stop api worker beat
if [ -e "${PD_RESTORING}" ]; then
    echo "This database's own list is not the live one, so the copies are used."
elif deletions_save; then
    echo "Saved the live list of deletions (${DELETIONS_RECORDS} records)."
else
    echo "WARNING: the live list of deletions could not be saved (${DELETIONS_ERROR})."
    [ "${WITHOUT_LIST}" = 1 ] || echo "  Going on with the copies; the newest is from ${LISTS_NEWEST}."
fi

rm -f "${PD_RESTORING}.loaded"
echo "${SAFETY}" > "${PD_RESTORING}.safety"
echo "${DATE}" > "${PD_RESTORING}"
STAGE=loading
pd_compose exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS \"$POSTGRES_DB\" WITH (FORCE)" -c "CREATE DATABASE \"$POSTGRES_DB\" OWNER \"$POSTGRES_USER\""' </dev/null
decrypt db.sql.gz.age | gunzip | pd_compose exec -T postgres sh -c "${PSQL_RESTORE}"
# An older night's database is behind the code; the list needs its table too.
pd_compose run --rm --no-deps -T api alembic upgrade head </dev/null
photo_tar "${SRC}" "${KEY}" "${PHOTOS}" | pd_compose "${IMPORT[@]}"
touch "${PD_RESTORING}.loaded"
STAGE=loaded
repeat_deletions
start_app
