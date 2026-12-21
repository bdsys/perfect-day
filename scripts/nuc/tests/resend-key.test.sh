#!/usr/bin/env bash
# Tests for 15-update-config.sh --resend-key (row 127): the Resend key is typed at a
# hidden prompt, never taken from the command line, never printed; the email links'
# base URLs follow the hostnames. Temp files only, fake values only.
# Usage: bash scripts/nuc/tests/resend-key.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="${HERE}/../15-update-config.sh"
WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}
val() { grep -E "^$2=" "$1" | tail -1 | cut -d= -f2-; }
E="${WORK}/app.env"

KEY='re_fakeTestValue_0123456789abcdef'
OLD_KEY='re_oldFakeValue_abcdef0123456789'

setup() {
    rm -rf "${WORK:?}"/*
    cat > "${E}" <<EOF
ENV=production
MASTER_SECRET=keep-me
CORS_ORIGINS=["https://perfectday.andrewlass.com"]
NEXT_PUBLIC_API_URL=https://perfectday-api.andrewlass.com
RESEND_API_KEY=${OLD_KEY}
EOF
    chmod 600 "${E}"
}
# No DDNS file: the script says DDNS is not configured and leaves it.
run() { PD_APP_ENV="${E}" PD_DDNS_CONFIG="${WORK}/none.json" PD_ALLOW_NONROOT=1 bash "${SCRIPT}" "$@"; }
not_in() { ! grep -qF -- "$1" <<<"$2"; } # not_in <needle> <haystack>

echo "--resend-key writes the typed key"
setup
RC=0; OUT="$(printf '%s\n' "${KEY}" | run --resend-key 2>&1)" || RC=$?
check "exits 0" test "${RC}" -eq 0
check "key written" test "$(val "$E" RESEND_API_KEY)" = "${KEY}"
check "one key line" test "$(grep -c '^RESEND_API_KEY=' "$E")" -eq 1
check "key never printed (stdout or stderr)" not_in "${KEY}" "${OUT}"
check "nor the old one" not_in "${OLD_KEY}" "${OUT}"
check "names the setting" grep -q "RESEND_API_KEY" <<<"${OUT}"
check "web base URL from the hostname" test "$(val "$E" WEB_BASE_URL)" = "https://perfectday.andrewlass.com"
check "API base URL from the hostname" test "$(val "$E" API_BASE_URL)" = "https://perfectday-api.andrewlass.com"
check "mode stays 600" test "$(stat -c %a "$E")" = "600"
check "backup kept" bash -c "ls '${WORK}'/app.env.bak-* >/dev/null"
check "other keys untouched" test "$(val "$E" MASTER_SECRET)" = "keep-me"

echo "without --resend-key: base URLs set, key untouched"
setup
OUT="$(run 2>&1)"
check "web base URL" test "$(val "$E" WEB_BASE_URL)" = "https://perfectday.andrewlass.com"
check "API base URL" test "$(val "$E" API_BASE_URL)" = "https://perfectday-api.andrewlass.com"
check "key kept" test "$(val "$E" RESEND_API_KEY)" = "${OLD_KEY}"
check "key never printed" not_in "${OLD_KEY}" "${OUT}"

echo "the key on the command line is refused"
for form in "--resend-key ${KEY}" "--resend-key=${KEY}"; do
    setup
    cp "$E" "${WORK}/app.orig"
    # shellcheck disable=SC2086 # split the form into its words on purpose
    RC=0; OUT="$(run ${form} </dev/null 2>&1)" || RC=$?
    check "'${form%%${KEY}}…' exits non-zero" test "${RC}" -ne 0
    check "  ...app.env unchanged" cmp -s "$E" "${WORK}/app.orig"
    check "  ...key not echoed back" not_in "${KEY}" "${OUT}"
    check "  ...says to type it at the prompt" grep -qi "prompt" <<<"${OUT}"
done

echo "the key from the environment is not used"
setup
cp "$E" "${WORK}/app.orig"
RC=0; OUT="$(RESEND_API_KEY="${KEY}" RESEND_KEY="${KEY}" run --resend-key </dev/null 2>&1)" || RC=$?
check "exits non-zero (nothing typed)" test "${RC}" -ne 0
check "  ...app.env unchanged" cmp -s "$E" "${WORK}/app.orig"
check "  ...key not printed" not_in "${KEY}" "${OUT}"

echo "something that is not a Resend key is refused"
for bad in "" "sk-0123456789abcdefghij" "re_short" "re_has space_0123456789"; do
    setup
    cp "$E" "${WORK}/app.orig"
    RC=0; OUT="$(printf '%s\n' "${bad}" | run --resend-key 2>&1)" || RC=$?
    check "'${bad:0:5}…' exits non-zero" test "${RC}" -ne 0
    check "  ...app.env unchanged" cmp -s "$E" "${WORK}/app.orig"
    [ -n "${bad}" ] && check "  ...not printed" not_in "${bad}" "${OUT}"
done

echo "--resend-key with --google-client does both"
setup
cat > "${WORK}/nuc-client.json" <<'EOF'
{"web":{"client_id":"new-id.apps.googleusercontent.com","client_secret":"new-secret",
"javascript_origins":["https://perfectday.andrewlass.com"],
"redirect_uris":["https://perfectday-api.andrewlass.com/v1/integrations/google/callback"]}}
EOF
printf '%s\n' "${KEY}" | run --resend-key --google-client "${WORK}/nuc-client.json" >/dev/null 2>&1
check "key written" test "$(val "$E" RESEND_API_KEY)" = "${KEY}"
check "client ID written" test "$(val "$E" GOOGLE_CLIENT_ID)" = "new-id.apps.googleusercontent.com"

echo
if [ "${FAILS}" -eq 0 ]; then echo "resend-key: all passed"; else echo "resend-key: ${FAILS} failed"; exit 1; fi
