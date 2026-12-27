#!/usr/bin/env bash
# The nightly backup keeps each photo once (restic), end to end: backup-run.sh,
# restore.sh and drill.sh with the real restic, age and rsync against a folder standing
# in for the NAS. Only docker and df are PATH shims, so it never touches /var, /etc or
# Docker. Needs restic and age: skipped without them on a developer's PC, a failure in CI.
# Design: docs/superpowers/specs/2026-12-24-backup-photos-once-design.md
# Usage: bash scripts/nuc/tests/backup-photos.test.sh
set -euo pipefail

for tool in restic age rsync; do
    command -v "${tool}" >/dev/null && continue
    [ -n "${CI:-}" ] && { echo "backup-photos: ${tool} is not installed"; exit 1; }
    echo "backup-photos: SKIPPED, ${tool} is not installed (sudo apt-get install restic age rsync)"
    exit 0
done

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN="${HERE}/../backup-run.sh"
RESTORE="${HERE}/../restore.sh"
DRILL="${HERE}/../drill.sh"
TOP="$(mktemp -d)"
trap 'chmod -R u+w "${TOP}"; rm -rf "${TOP}"' EXIT
BASE_PATH="${PATH}"

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}
not() { ! "$@"; }

age-keygen -o "${TOP}/backup.key" 2>/dev/null
age-keygen -o "${TOP}/other.key" 2>/dev/null

setup() {
    WORK="$(mktemp -d "${TOP}/w.XXXX")"
    mkdir -p "${WORK}/bin" "${WORK}/etc/perfect-day" "${WORK}/backups" "${WORK}/log" "${WORK}/calls" \
        "${WORK}/deploy/scripts" "${WORK}/objects/u1" "${WORK}/imported" "${WORK}/nas/Backups"
    printf 'MASTER_SECRET=live\nS3_ENDPOINT_URL=http://garage:3900\n' > "${WORK}/etc/perfect-day/app.env"
    printf 'services:\n  postgres:\n    image: p\n  garage:\n    image: g\n' > "${WORK}/deploy/docker-compose.yml"
    cp "${TOP}/backup.key" "${WORK}/etc/perfect-day/backup.key"
    age-keygen -y "${TOP}/backup.key" > "${WORK}/etc/perfect-day/backup.pub"
    # docker: the database, the photo export (a tar of OBJECTS, as manage.py writes it) and
    # the import (into IMPORTED, which a later export in the drill project reads back).
    cat > "${WORK}/bin/docker" <<'SHIM'
#!/usr/bin/env bash
echo "docker $*" >> "${CALLS}/docker"
export_tar() { tar -C "$1" --sort=name --mtime=@0 --owner=0 --group=0 -cf - $(cd "$1" && find . -type f | sed 's|^\./||' | sort); }
case "$*" in
    *"ps --services"*) printf 'garage\npostgres\n' ;;
    *pg_dump*) printf -- '-- dump\n-- PostgreSQL database dump complete\n' ;;
    *"photos export"*)
        dir="${OBJECTS}"; [[ "$*" == *perfect-day-drill* ]] && dir="${IMPORTED}"
        export_tar "${dir}"
        [ -n "${EXPORT_FAIL:-}" ] && { echo "store went away" >&2; exit 1; }
        echo "{\"objects\": $(find "${dir}" -type f | wc -l), \"bytes\": 7}" >&2 ;;
    *"photos import"*) rm -rf "${IMPORTED:?}"/*; tar -C "${IMPORTED}" -xf - ;;
    # The list of deletions (row 67), sealed by the app in real life: here one line.
    *"deletions export"*) echo "list $(date -u +%FT%TZ)" ;;
    *"deletions check"*)
        newest="$(sed -n 's/^list //p' | sort | tail -n 1)"
        jq -nc --arg n "${newest}" '{good: 1, bad: 0, newest: $n, records: 3}'; [ -n "${newest}" ] ;;
    *"deletions "*) cat > /dev/null ;;
    *"photos verify"*) echo "checked=1 failures=0" ;;
    *"-At -c"*) echo "1|2|3|4" ;;
    *psql*) cat > /dev/null ;;
esac
exit 0
SHIM
    printf '#!/usr/bin/env bash\necho h\necho "/dev/x 1 1 50000000 1%% /"\n' > "${WORK}/bin/df"
    printf '#!/usr/bin/env bash\nexit 0\n' > "${WORK}/deploy/scripts/smoke-test.sh"
    chmod +x "${WORK}/bin/"* "${WORK}/deploy/scripts/smoke-test.sh"
    export PATH="${WORK}/bin:${BASE_PATH}" CALLS="${WORK}/calls" OBJECTS="${WORK}/objects" IMPORTED="${WORK}/imported"
    export PD_BACKUP_ROOT="${WORK}/backups" PD_ETC="${WORK}/etc/perfect-day" PD_LOG_DIR="${WORK}/log" \
        PD_DEPLOY_DIR="${WORK}/deploy" PD_LOCK="${WORK}/backup.lock" \
        PD_NAS_URL="${WORK}/nas/Backups/perfect-day/nightly/"
    unset EXPORT_FAIL
    REPO="${PD_BACKUP_ROOT}/photos"; NAS="${WORK}/nas/Backups/perfect-day"
}
photo() { head -c "${2:-1500000}" /dev/urandom > "${OBJECTS}/u1/$1.enc"; }
night() { RC=0; OUT="$(TODAY="$1" bash "${RUN}" 2>&1)" || RC=$?; }
status() { jq -r "$1" "${PD_LOG_DIR}/status/backup-status.json"; }
size() { du -sb "$1" | cut -f1; }
r() { local repo="$1"; shift; RESTIC_PASSWORD="$(grep ^AGE-SECRET "${TOP}/backup.key")" restic --no-cache --repo "${repo}" "$@"; }
snapshots() { r "$1" snapshots --json | jq length; }
restores_to() { # restores_to <night> <folder with the expected objects> [restore.sh options]
    local date="$1" want="$2"; shift 2
    bash "${RESTORE}" "${date}" --into perfect-day-drill "$@" </dev/null > "${WORK}/restore.out" 2>&1 || return 1
    diff -r "${want}" "${IMPORTED}" >/dev/null
}
damage() { # damage <repo>: changes one byte of its largest file, keeping the size and the time
    local f t; f="$(find "$1/data" -type f -printf '%s %p\n' | sort -n | tail -n 1 | cut -d' ' -f2-)"
    t="$(stat -c %y "${f}")"
    chmod u+w "${f}"; printf '\x00\x01\x02\x03' | dd of="${f}" bs=1 seek=5000 conv=notrunc status=none
    touch -d "${t}" "${f}"; chmod 400 "${f}"
}

echo "three nights keep each photo once"
setup
photo a; photo b; photo c
night 2026-11-16
check "the first night is ok" test "${RC},$(status .result)" = "0,ok"
FIRST="$(size "${REPO}")"
check "the night holds no photos of its own" test ! -e "${PD_BACKUP_ROOT}/nightly/2026-11-16/photos.tar.age"
check "the manifest names the snapshot" bash -c '[[ "$(jq -r .photos.snapshot "$1")" =~ ^[0-9a-f]{8,64}$ ]]' _ "${PD_BACKUP_ROOT}/nightly/2026-11-16/manifest.json"
check "and counts the photos" test "$(jq -r .objects "${PD_BACKUP_ROOT}/nightly/2026-11-16/manifest.json")" = 3
cp -a "${OBJECTS}" "${WORK}/on-16"
night 2026-11-17
GREW=$(( $(size "${REPO}") - FIRST ))
check "a night with nothing new adds almost nothing (${GREW} bytes)" test "${GREW}" -lt 100000
photo d
night 2026-11-18
GREW=$(( $(size "${REPO}") - FIRST ))
check "one new photo adds about one photo (${GREW} bytes)" test "${GREW}" -lt 4500000
check "three snapshots" test "$(snapshots "${REPO}")" = 3
check "the NAS has the same photo store" diff -r --exclude=locks "${REPO}" "${NAS}/photos"
check "and the three nights" test "$(ls "${NAS}/nightly" | wc -l)" = 3
check "photo keys can't be read on disk" not grep -rqa "u1/a.enc" "${PD_BACKUP_ROOT}" "${NAS}"
check "status: the size counts the photo store" test "$(status '.sizes.photos > 4000000')" = true
check "the store is private" test "$(stat -c %a "${REPO}")" = 700

echo "every night restores as it was"
check "the first night" restores_to 2026-11-16 "${WORK}/on-16"
check "the last night" restores_to 2026-11-18 "${OBJECTS}"
check "the first night, from the NAS" restores_to 2026-11-16 "${WORK}/on-16" --from-nas
check "nothing fetched is left behind" test -z "$(find "${PD_BACKUP_ROOT}" -maxdepth 1 -name 'restore.*')"
rm -rf "${IMPORTED:?}"/*
RC=0; bash "${RESTORE}" 2026-11-16 <<<$'2026-11-16\napply' >/dev/null 2>&1 || RC=$?
check "into production too" bash -c '[ "$1" = 0 ] && diff -r "$2" "$3"' _ "${RC}" "${WORK}/on-16" "${IMPORTED}"

echo "the wrong key changes nothing"
: > "${CALLS}/docker"
RC=0; OUT="$(bash "${RESTORE}" 2026-11-16 --key "${TOP}/other.key" <<<"2026-11-16" 2>&1)" || RC=$?
check "exits 1" test "${RC}" -eq 1
check "no docker calls" test ! -s "${CALLS}/docker"

echo "the drill proves it, from the NAS"
RC=0; OUT="$(bash "${DRILL}" 2>&1)" || RC=$?
check "passes" test "${RC}" -eq 0
check "leaves nothing behind" test -z "$(find "${PD_BACKUP_ROOT}" -maxdepth 1 -name 'drill.*')"
damage "${NAS}/photos"
RC=0; OUT="$(bash "${DRILL}" 2026-11-18 2>&1)" || RC=$?
check "fails when a photo file on the NAS is damaged" test "${RC}" -ne 0

echo "the next night mends a damaged file on the NAS, and says so"
night 2026-11-19
check "warning" test "${RC},$(status .result)" = "5,warning"
check "says the NAS had a damaged file" grep -q "damaged on the NAS" <<<"$(status .error)"
check "the NAS is whole again" r "${NAS}/photos" check --read-data -q
night 2026-11-20
check "the night after is ok" test "${RC},$(status .result)" = "0,ok"

echo "a missing file on the NAS comes back"
rm -f "$(find "${NAS}/photos/data" -type f | head -n 1)"
night 2026-11-21
check "the NAS is whole again" r "${NAS}/photos" check --read-data -q

echo "an erased photo leaves with the last night that held it"
setup
# Under 5% of the store on purpose: restic by default leaves that much removed data behind.
photo keep 60000000; photo erased 300000
night 2026-11-01
WITH="$(size "${REPO}")"
rm "${OBJECTS}/u1/erased.enc"
night 2026-11-02
check "still there while the first night is kept" test "$(size "${REPO}")" -ge "${WITH}"
# The first night is November's monthly copy: it goes once three newer months have one
# and 30 newer nights exist.
for i in $(seq 1 30); do
    d="$(date -d "2027-01-20 +${i} day" +%F)"
    cp -a "${PD_BACKUP_ROOT}/nightly/2026-11-02" "${PD_BACKUP_ROOT}/nightly/${d}"
done
mv "${PD_BACKUP_ROOT}/nightly/2027-01-21" "${PD_BACKUP_ROOT}/nightly/2027-01-01"
mkdir -p "${PD_BACKUP_ROOT}/nightly/2027-02-01"
night 2027-02-20
check "the run is ok" test "${RC},$(status .result)" = "0,ok"
check "the first night is gone" test ! -e "${PD_BACKUP_ROOT}/nightly/2026-11-01"
check "its photo is gone from the server" test "$(size "${REPO}")" -lt $((WITH - 290000))
check "and from the NAS" test "$(size "${NAS}/photos")" -lt $((WITH - 290000))
check "what is kept still restores" restores_to 2027-02-20 "${OBJECTS}"

echo "a damaged file on the server: a full copy that night, and the NAS is left alone"
setup
photo a; photo b
night 2026-11-16
damage "${REPO}"
cp -a "${NAS}/photos" "${WORK}/nas-before"
night 2026-11-17
check "warning, not ok" test "${RC},$(status .result)" = "5,warning"
check "says the photo files are damaged" grep -q "damaged" <<<"$(status .error)"
check "tonight has every photo in full" test -f "${PD_BACKUP_ROOT}/nightly/2026-11-17/photos.tar.age"
check "tonight restores" restores_to 2026-11-17 "${OBJECTS}"
check "tonight is on the NAS" test -f "${NAS}/nightly/2026-11-17/photos.tar.age"
check "the NAS's photo store was not touched" diff -r "${WORK}/nas-before" "${NAS}/photos"
echo "the runbook's repair: copy the good files back"
rsync -a --checksum "${NAS}/photos/" "${REPO}/"
night 2026-11-18
check "ok again" test "${RC},$(status .result)" = "0,ok"
check "the night from before the damage restores" restores_to 2026-11-16 "${OBJECTS}"

echo "restic is not installed: a full copy, and a warning"
setup; photo a
mkdir "${WORK}/norestic"
for t in $(tr ':' '\n' <<<"${BASE_PATH}" | sort -u); do
    [ -d "${t}" ] && find "${t}/" -maxdepth 1 ! -name restic ! -type d -exec ln -sf -t "${WORK}/norestic" {} + 2>/dev/null
done
SAVED="${PATH}"; export PATH="${WORK}/bin:${WORK}/norestic"; hash -r
night 2026-11-18
export PATH="${SAVED}"; hash -r
check "warning" test "${RC},$(status .result)" = "5,warning"
check "says what to do" grep -q "30-backup.sh" <<<"$(status .error)"
check "the full copy restores" restores_to 2026-11-18 "${OBJECTS}"

echo "the same night again, now with restic: the NAS still has the full copy beside it"
echo "one more photo" > "${OBJECTS}/u1/later.enc"
# The first run was hours earlier. Here both fit in one second, and rsync takes a file of the
# same size and the same second for the same file.
find "${PD_BACKUP_ROOT}/nightly/2026-11-18" "${NAS}/nightly/2026-11-18" -type f -exec touch -d '2 hours ago' {} +
night 2026-11-18
check "ok" test "${RC},$(status .result)" = "0,ok"
check "the full copy is still on the NAS" test -f "${NAS}/nightly/2026-11-18/photos.tar.age"
check "the restore from the NAS has the later photo" restores_to 2026-11-18 "${OBJECTS}" --from-nas

echo "a failed export fails the night and harms no other"
setup; photo a
night 2026-11-17
cp -a "${OBJECTS}" "${WORK}/on-17"
export EXPORT_FAIL=1; photo b
night 2026-11-18
check "failed" test "${RC},$(status .result)" = "1,failed"
check "no night kept" test ! -e "${PD_BACKUP_ROOT}/nightly/2026-11-18"
unset EXPORT_FAIL
check "the night before restores" restores_to 2026-11-17 "${WORK}/on-17"
night 2026-11-19
check "the next night is ok" test "${RC},$(status .result)" = "0,ok"
check "the failed run's snapshot is gone" test "$(snapshots "${REPO}")" = 2

echo "a run killed part-way leaves a lock; the next one goes on"
printf '{"time":"2026-11-19T03:00:00Z","exclusive":true,"hostname":"x","username":"root","pid":1}' > "${REPO}/locks/$(printf 'a%.0s' $(seq 64))" 2>/dev/null || true
night 2026-11-20
check "the next night still makes a complete backup" test -f "${PD_BACKUP_ROOT}/nightly/2026-11-20/manifest.json"
check "that restores" restores_to 2026-11-20 "${OBJECTS}"

echo "a rebuilt server takes over the NAS's photo store"
setup; photo a; photo b
night 2026-11-16; night 2026-11-17
cp -a "${OBJECTS}" "${WORK}/on-16"
rm -rf "${REPO}" "${PD_BACKUP_ROOT}/nightly"
photo c
night 2026-11-18
check "ok" test "${RC},$(status .result)" = "0,ok"
check "all three snapshots are there" test "$(snapshots "${REPO}")" = 3
check "and on the NAS" test "$(snapshots "${NAS}/photos")" = 3
check "an old night still restores from the NAS" restores_to 2026-11-16 "${WORK}/on-16" --from-nas

echo "a rebuilt server that can't reach the NAS never starts a second store"
rm -rf "${REPO}"
SAVED="${PD_NAS_URL}"; export PD_NAS_URL="rsync://127.0.0.1:1/Backups/perfect-day/nightly/"
night 2026-11-19
export PD_NAS_URL="${SAVED}"
check "kept here in full" test -f "${PD_BACKUP_ROOT}/nightly/2026-11-19/photos.tar.age"
check "no store was started" test ! -e "${REPO}"
check "result nas_failed" test "${RC},$(status .result)" = "2,nas_failed"

echo "another photo store on the NAS is never overwritten"
setup; photo a
night 2026-11-16
rm -rf "${NAS}/photos"; r "${NAS}/photos" init -q
OTHER="$(sha256sum "${NAS}/photos/config")"
night 2026-11-17
check "warning" test "${RC},$(status .result)" = "5,warning"
check "says why" grep -q "different photo store" <<<"$(status .error)"
check "the NAS's store is as it was" test "$(sha256sum "${NAS}/photos/config")" = "${OTHER}"
check "tonight is complete on the NAS" test -f "${NAS}/nightly/2026-11-17/photos.tar.age"

echo "a wrong clock deletes nothing"
setup; photo a
night 2026-11-16; night 2026-11-17
night 2027-06-01
check "exits 4" test "${RC}" -eq 4
check "all snapshots stay" test "$(snapshots "${REPO}")" = 3

echo "only the config, on a new machine: the photos aren't needed"
setup; photo a
night 2026-11-16
rm -rf "${REPO}" "${PD_BACKUP_ROOT}/nightly" "${NAS}/photos"
RC=0; bash "${RESTORE}" 2026-11-16 --from-nas --config-only <<<"replace config" >/dev/null 2>&1 || RC=$?
check "exits 0" test "${RC}" -eq 0
RC=0; OUT="$(bash "${RESTORE}" 2026-11-16 --from-nas <<<$'2026-11-16\napply' 2>&1)" || RC=$?
check "but the data restore refuses, before changing anything" bash -c '[ "$1" = 1 ] && ! grep -q "Type the date" <<<"$2"' _ "${RC}" "${OUT}"

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "backup-photos: all passed"; else echo "backup-photos: ${FAILS} failed"; exit 1; fi
