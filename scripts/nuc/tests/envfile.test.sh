#!/usr/bin/env bash
# Tests for scripts/nuc/lib/envfile.py, the safe one-setting env-file editor
# (tracker row 41). Temp files only.
# Usage: bash scripts/nuc/tests/envfile.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENVFILE="${HERE}/../lib/envfile.py"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}
ef() { python3 "${ENVFILE}" "$@"; }

setup() {
    WORK="$(mktemp -d "${TOP}/w.XXXX")"
    REAL="${WORK}/etc/app.env"
    mkdir -p "${WORK}/etc" "${WORK}/deploy"
    printf '%s\n' '# Perfect Day' 'MASTER_SECRET=abc123' '#S3_ENDPOINT_URL=http://old:1' \
        'S3_ENDPOINT_URL=http://minio:9000' 'DATABASE_URL=postgresql://u:p=q@h/db' > "${REAL}"
    chmod 600 "${REAL}"
    ln -s "${REAL}" "${WORK}/deploy/.env"
    LINK="${WORK}/deploy/.env"
}

echo "replace_comment"
setup
OUT="$(ef replace-comment "${LINK}" '# Perfect Day' '# Perfect Day settings')"
check "the comment replaced" grep -qx '# Perfect Day settings' "${REAL}"
check "the old comment gone" bash -c '! grep -qx "# Perfect Day" "$1"' _ "${REAL}"
check "the link is still a link" test -L "${LINK}"
check "mode 600 kept" test "$(stat -c %a "${REAL}")" = "600"
check "a backup exists" bash -c 'ls "$1".bak-* >/dev/null 2>&1' _ "${REAL}"
check "says so" grep -q "comment replaced" <<<"${OUT}"
n_bak="$(ls "${REAL}".bak-* | wc -l)"; sum="$(sha256sum "${REAL}")"
OUT="$(ef replace-comment "${LINK}" '# Perfect Day' '# Perfect Day settings')"
check "absent: nothing changed" test "$(sha256sum "${REAL}")" = "${sum}"
check "absent: no new backup" test "$(ls "${REAL}".bak-* | wc -l)" -eq "${n_bak}"
check "absent: says so" grep -q "comment not present" <<<"${OUT}"
RC=0; ef replace-comment "${LINK}" 'MASTER_SECRET=abc123' '# gone' >/dev/null 2>&1 || RC=$?
check "a setting is never replaced: exit 2" test "${RC}" -eq 2
check "the setting kept" grep -qx 'MASTER_SECRET=abc123' "${REAL}"
RC=0; ef replace-comment "${LINK}" '# Perfect Day settings' 'MASTER_SECRET=x' >/dev/null 2>&1 || RC=$?
check "never writes a setting: exit 2" test "${RC}" -eq 2
check "the secret unchanged" test "$(grep -c '^MASTER_SECRET=' "${REAL}")" -eq 1

echo "set_through_symlink"
setup
before_other="$(grep -v '^S3_ENDPOINT_URL=' "${REAL}")"
OUT="$(ef set "${LINK}" S3_ENDPOINT_URL http://garage:3900)"
check "the link is still a link" test -L "${LINK}"
check "the target changed" grep -qx 'S3_ENDPOINT_URL=http://garage:3900' "${REAL}"
check "exactly one live line" test "$(grep -c '^S3_ENDPOINT_URL=' "${REAL}")" -eq 1
check "mode 600 kept" test "$(stat -c %a "${REAL}")" = "600"
check "a backup exists" bash -c 'ls "$1".bak-* >/dev/null 2>&1' _ "${REAL}"
check "backup holds the old value" bash -c 'grep -qx "S3_ENDPOINT_URL=http://minio:9000" "$1".bak-*' _ "${REAL}"
check "other lines byte-identical" test "$(grep -v '^S3_ENDPOINT_URL=' "${REAL}")" = "${before_other}"
check "commented line untouched" grep -qx '#S3_ENDPOINT_URL=http://old:1' "${REAL}"
check "says where" grep -q "S3_ENDPOINT_URL set in ${REAL}" <<<"${OUT}"

echo "set_appends_missing_key"
setup
ef set "${REAL}" GARAGE_X value-1 >/dev/null
check "appended once" test "$(grep -c '^GARAGE_X=value-1$' "${REAL}")" -eq 1
check "last line" test "$(tail -n 1 "${REAL}")" = "GARAGE_X=value-1"

echo "duplicate_key_refused"
setup
echo 'S3_ENDPOINT_URL=http://dup:1' >> "${REAL}"
sum="$(sha256sum "${REAL}")"
RC=0; ef set "${REAL}" S3_ENDPOINT_URL http://garage:3900 2>/dev/null || RC=$?
check "set exits 4" test "${RC}" -eq 4
check "file unchanged" test "$(sha256sum "${REAL}")" = "${sum}"
RC=0; ef get "${REAL}" S3_ENDPOINT_URL >/dev/null 2>&1 || RC=$?
check "get exits 4" test "${RC}" -eq 4

echo "get_values"
setup
check "value with = round-trips" test "$(ef get "${LINK}" DATABASE_URL)" = "postgresql://u:p=q@h/db"
RC=0; ef get "${REAL}" NOPE >/dev/null 2>&1 || RC=$?
check "absent exits 3" test "${RC}" -eq 3
check "commented line is not a value" test "$(ef get "${REAL}" S3_ENDPOINT_URL)" = "http://minio:9000"

echo "ensure_generates_once_and_never_prints"
setup
OUT1="$(ef ensure "${LINK}" GARAGE_RPC_SECRET hex32)"
value="$(sed -n 's/^GARAGE_RPC_SECRET=//p' "${REAL}")"
check "says generated" test "${OUT1}" = "GARAGE_RPC_SECRET generated"
check "64 hex characters" bash -c '[[ "$1" =~ ^[0-9a-f]{64}$ ]]' _ "${value}"
check "value not printed" bash -c '! grep -q "$1" <<<"$2"' _ "${value}" "${OUT1}"
check "link kept" test -L "${LINK}"
check "mode 600 kept" test "$(stat -c %a "${REAL}")" = "600"
OUT2="$(ef ensure "${LINK}" GARAGE_RPC_SECRET hex32)"
check "second run says kept" test "${OUT2}" = "GARAGE_RPC_SECRET kept"
check "value unchanged" test "$(sed -n 's/^GARAGE_RPC_SECRET=//p' "${REAL}")" = "${value}"
RC=0; ef ensure "${REAL}" X nope >/dev/null 2>&1 || RC=$?
check "unknown generator exits 2" test "${RC}" -eq 2

echo "unset_removes_the_live_line"
setup
before_other="$(grep -v '^DATABASE_URL=' "${REAL}")"
OUT="$(ef unset "${LINK}" DATABASE_URL)"
check "line gone" bash -c '! grep -q "^DATABASE_URL=" "$1"' _ "${REAL}"
check "other lines byte-identical" test "$(cat "${REAL}")" = "${before_other}"
check "link kept" test -L "${LINK}"
check "mode 600 kept" test "$(stat -c %a "${REAL}")" = "600"
check "a backup exists" bash -c 'ls "$1".bak-* >/dev/null 2>&1' _ "${REAL}"
check "says so" grep -q "DATABASE_URL removed" <<<"${OUT}"
check "value not printed" bash -c '! grep -q "p=q" <<<"$1"' _ "${OUT}"
OUT="$(ef unset "${REAL}" DATABASE_URL)"
check "absent is fine" grep -q "DATABASE_URL was not set" <<<"${OUT}"
check "commented line untouched" grep -qx '#S3_ENDPOINT_URL=http://old:1' "${REAL}"

echo "ensure_value (row 62)"
setup
OUT="$(ef ensure-value "${LINK}" ORIGIN_CERT_NOT_AFTER 2027-11-16)"
check "ensure-value adds when absent" grep -qx 'ORIGIN_CERT_NOT_AFTER=2027-11-16' "${REAL}"
check "  ...says so without the value" test "${OUT}" = "ORIGIN_CERT_NOT_AFTER added"
check "  ...the link is still a link" test -L "${LINK}"
OUT="$(ef ensure-value "${LINK}" MASTER_SECRET other)"
check "ensure-value keeps existing value" grep -qx 'MASTER_SECRET=abc123' "${REAL}"
check "  ...says kept" test "${OUT}" = "MASTER_SECRET kept"
check "  ...one live line" test "$(grep -c '^MASTER_SECRET=' "${REAL}")" -eq 1

echo "set_if_equals (row 127)"
setup
echo 'EMAIL_FROM=pd@bdsys.net' >> "${REAL}"
before_other="$(grep -v '^EMAIL_FROM=' "${REAL}")"
OUT="$(ef set-if-equals "${LINK}" EMAIL_FROM pd@bdsys.net 'Perfect Day <no-reply@example.test>')"
check "replaces the old value" grep -qx 'EMAIL_FROM=Perfect Day <no-reply@example.test>' "${REAL}"
check "  ...one live line" test "$(grep -c '^EMAIL_FROM=' "${REAL}")" -eq 1
check "  ...other lines byte-identical" test "$(grep -v '^EMAIL_FROM=' "${REAL}")" = "${before_other}"
check "  ...link kept" test -L "${LINK}"
check "  ...mode 600 kept" test "$(stat -c %a "${REAL}")" = "600"
check "  ...a backup exists" bash -c 'ls "$1".bak-* >/dev/null 2>&1' _ "${REAL}"
check "  ...says replaced, without values" test "${OUT}" = "EMAIL_FROM replaced"
sum="$(sha256sum "${REAL}")"; n_bak="$(ls "${REAL}".bak-* | wc -l)"
OUT="$(ef set-if-equals "${LINK}" EMAIL_FROM pd@bdsys.net 'Perfect Day <no-reply@example.test>')"
check "a second run changes nothing" test "$(sha256sum "${REAL}")" = "${sum}"
check "  ...and makes no backup" test "$(ls "${REAL}".bak-* | wc -l)" -eq "${n_bak}"
check "  ...says kept" test "${OUT}" = "EMAIL_FROM kept"
ef set "${REAL}" EMAIL_FROM 'Someone Else <x@example.test>' >/dev/null
ef set-if-equals "${REAL}" EMAIL_FROM pd@bdsys.net 'Perfect Day <no-reply@example.test>' >/dev/null
check "another value is left alone" grep -qx 'EMAIL_FROM=Someone Else <x@example.test>' "${REAL}"
ef set "${REAL}" EMAIL_FROM 'pd@bdsys.net.other' >/dev/null
ef set-if-equals "${REAL}" EMAIL_FROM pd@bdsys.net new >/dev/null
check "only an exact match is replaced" grep -qx 'EMAIL_FROM=pd@bdsys.net.other' "${REAL}"
setup
sum="$(sha256sum "${REAL}")"
OUT="$(ef set-if-equals "${REAL}" EMAIL_FROM pd@bdsys.net new)"
check "absent: file unchanged" test "$(sha256sum "${REAL}")" = "${sum}"
check "  ...says not set" test "${OUT}" = "EMAIL_FROM was not set"
printf '%s\n' 'EMAIL_FROM=pd@bdsys.net' 'EMAIL_FROM=pd@bdsys.net' >> "${REAL}"
sum="$(sha256sum "${REAL}")"
RC=0; ef set-if-equals "${REAL}" EMAIL_FROM pd@bdsys.net new 2>/dev/null || RC=$?
check "duplicated: exits 4" test "${RC}" -eq 4
check "  ...file unchanged" test "$(sha256sum "${REAL}")" = "${sum}"

echo "ensure_origin (row 127)"
setup
printf '%s\n' 'CORS_ORIGINS=["https://web.example.test"]' \
    'NEXT_PUBLIC_API_URL=https://api.example.test' >> "${REAL}"
OUT="$(ef ensure-origin "${LINK}" WEB_BASE_URL CORS_ORIGINS)"
check "origin from a JSON list" grep -qx 'WEB_BASE_URL=https://web.example.test' "${REAL}"
check "  ...says added from where" test "${OUT}" = "WEB_BASE_URL added from CORS_ORIGINS"
check "  ...link kept" test -L "${LINK}"
check "  ...mode 600 kept" test "$(stat -c %a "${REAL}")" = "600"
ef ensure-origin "${LINK}" API_BASE_URL NEXT_PUBLIC_API_URL >/dev/null
check "origin from a plain URL" grep -qx 'API_BASE_URL=https://api.example.test' "${REAL}"
ef set "${REAL}" WEB_BASE_URL https://by-hand.example.test >/dev/null
sum="$(sha256sum "${REAL}")"
OUT="$(ef ensure-origin "${REAL}" WEB_BASE_URL CORS_ORIGINS)"
check "an existing value is kept" test "$(sha256sum "${REAL}")" = "${sum}"
check "  ...says kept" test "${OUT}" = "WEB_BASE_URL kept"
setup
printf '%s\n' 'CORS_ORIGINS=["http://localhost:3000", "https://web.example.test/"]' \
    'NEXT_PUBLIC_API_URL=https://api.example.test/v1/' >> "${REAL}"
ef ensure-origin "${REAL}" WEB_BASE_URL CORS_ORIGINS >/dev/null
check "the first https origin, without the slash" grep -qx 'WEB_BASE_URL=https://web.example.test' "${REAL}"
ef ensure-origin "${REAL}" API_BASE_URL NEXT_PUBLIC_API_URL >/dev/null
check "scheme and host only" grep -qx 'API_BASE_URL=https://api.example.test' "${REAL}"
setup
printf '%s\n' 'CORS_ORIGINS=["http://localhost:3000"]' 'BAD=not a url' >> "${REAL}"
sum="$(sha256sum "${REAL}")"
RC=0; ef ensure-origin "${REAL}" WEB_BASE_URL CORS_ORIGINS 2>/dev/null || RC=$?
check "no https origin: exits 5" test "${RC}" -eq 5
RC=0; ef ensure-origin "${REAL}" WEB_BASE_URL BAD 2>/dev/null || RC=$?
check "not a URL: exits 5" test "${RC}" -eq 5
RC=0; ef ensure-origin "${REAL}" WEB_BASE_URL NOPE 2>/dev/null || RC=$?
check "source absent: exits 3" test "${RC}" -eq 3
check "  ...file unchanged throughout" test "$(sha256sum "${REAL}")" = "${sum}"

echo "set_from_stdin (row 81: secrets never on a command line)"
setup
OUT="$(printf 'S3_ENDPOINT_URL=http://garage:3900\nNEW_TOKEN=tok=en-value\n' | ef set-from-stdin "${LINK}")" || true
check "the link is still a link" test -L "${LINK}"
check "existing key replaced" grep -qx 'S3_ENDPOINT_URL=http://garage:3900' "${REAL}"
check "new key appended, value with = kept whole" grep -qx 'NEW_TOKEN=tok=en-value' "${REAL}"
check "one live line each" test "$(grep -c '^S3_ENDPOINT_URL=' "${REAL}")$(grep -c '^NEW_TOKEN=' "${REAL}")" = 11
check "commented line untouched" grep -qx '#S3_ENDPOINT_URL=http://old:1' "${REAL}"
check "mode 600 kept" test "$(stat -c %a "${REAL}")" = "600"
check "one write, one backup" test "$(ls "${REAL}".bak-* | wc -l)" -eq 1
check "names printed, never values" bash -c '[[ "$1" == *NEW_TOKEN* ]] && ! grep -q "tok=en" <<<"$1"' _ "${OUT}"
setup
sum="$(sha256sum "${REAL}")"
RC=0; printf 'not a setting\n' | ef set-from-stdin "${REAL}" >/dev/null 2>&1 || RC=$?
check "a line without KEY= exits 2" test "${RC}" -eq 2
RC=0; printf 'A=1\nA=2\n' | ef set-from-stdin "${REAL}" >/dev/null 2>&1 || RC=$?
check "a key twice in the input exits 2" test "${RC}" -eq 2
printf 'DUP=1\nDUP=2\n' >> "${REAL}"; sum="$(sha256sum "${REAL}")"
RC=0; printf 'OK=1\nDUP=3\n' | ef set-from-stdin "${REAL}" >/dev/null 2>&1 || RC=$?
check "a key set twice in the file exits 4" test "${RC}" -eq 4
check "  ...file unchanged throughout" test "$(sha256sum "${REAL}")" = "${sum}"
RC=0; ef set-from-stdin "${REAL}" </dev/null >/dev/null 2>&1 || RC=$?
check "empty input exits 2" test "${RC}" -eq 2
setup
printf 'TOKEN=secret-value\n' | ef set-from-stdin --no-backup "${REAL}" >/dev/null 2>&1 || true
check "--no-backup: set" grep -qx 'TOKEN=secret-value' "${REAL}"
check "--no-backup: no copy made" bash -c '! ls "$1".bak-* >/dev/null 2>&1' _ "${REAL}"
check "--no-backup: mode 600 kept" test "$(stat -c %a "${REAL}")" = "600"

echo "missing_file"
RC=0; ef get "${TOP}/none.env" X >/dev/null 2>&1 || RC=$?
check "exits 2" test "${RC}" -eq 2

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "envfile: all passed"; else echo "envfile: ${FAILS} failed"; exit 1; fi
