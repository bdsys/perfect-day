#!/usr/bin/env bash
# Tests for scripts/nuc/lib/email-env.sh: the email settings a deploy brings an older
# app.env up to (row 127, ruling R16). Temp files only; the app.env below is shaped like
# production's on 2026-12-20 (the old template's sender, a SendGrid line, no Resend key,
# no base URLs). Fake values only.
# Usage: bash scripts/nuc/tests/email-env.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

# shellcheck source=../lib/email-env.sh
source "${HERE}/../lib/email-env.sh"

FROM='Perfect Day <no-reply@perfectday.andrewlass.com>'
SG_FAKE='SG.fake-sendgrid-value-0123456789'
RE_FAKE='re_fakeTestValue_0123456789abcdef'

setup() {
    WORK="$(mktemp -d "${TOP}/w.XXXX")"
    E="${WORK}/app.env"
    cat > "${E}" <<EOF
ENV=production
MASTER_SECRET=keep-me
CORS_ORIGINS=["https://perfectday.andrewlass.com"]
NEXT_PUBLIC_API_URL=https://perfectday-api.andrewlass.com
# SendGrid (optional — email notifications)
SENDGRID_API_KEY=${SG_FAKE}
EMAIL_FROM=pd@bdsys.net
EOF
    chmod 640 "${E}"
}
val() { python3 "${HERE}/../lib/envfile.py" get "${E}" "$1" 2>/dev/null; }
count() { grep -c "^$1=" "${E}" || true; }

echo "production_app_env_brought_up_to_date"
setup
RC=0; OUT="$(email_env_update "${E}" 2>&1)" || RC=$?
check "exits 0" test "${RC}" -eq 0
check "old sender replaced" test "$(val EMAIL_FROM)" = "${FROM}"
check "web address from CORS_ORIGINS" test "$(val WEB_BASE_URL)" = "https://perfectday.andrewlass.com"
check "API address from NEXT_PUBLIC_API_URL" test "$(val API_BASE_URL)" = "https://perfectday-api.andrewlass.com"
check "SendGrid line gone" test "$(count SENDGRID_API_KEY)" -eq 0
check "SendGrid comment gone" bash -c '! grep -q "SendGrid" "$1"' _ "${E}"
check "email comment in its place" grep -qx '# Email (row 127): sent through Resend' "${E}"
check "Resend key added, empty" test "$(count RESEND_API_KEY)" -eq 1 -a -z "$(val RESEND_API_KEY)"
check "one line each" test "$(count EMAIL_FROM)$(count WEB_BASE_URL)$(count API_BASE_URL)" = "111"
check "other settings kept" test "$(val MASTER_SECRET)" = "keep-me"
check "mode 640 kept" test "$(stat -c %a "${E}")" = "640"
check "SendGrid value never printed" bash -c '! grep -q "$1" <<<"$2"' _ "${SG_FAKE}" "${OUT}"
check "no secret printed" bash -c '! grep -q "keep-me" <<<"$1"' _ "${OUT}"
check "no sender warning for Perfect Day's own" bash -c '! grep -q "WARNING" <<<"$1"' _ "${OUT}"

echo "second_deploy_changes_nothing"
sum="$(sha256sum "${E}")"; n_bak="$(ls "${E}".bak-* | wc -l)"
RC=0; email_env_update "${E}" >/dev/null 2>&1 || RC=$?
check "exits 0" test "${RC}" -eq 0
check "file byte-identical" test "$(sha256sum "${E}")" = "${sum}"
check "no new backup" test "$(ls "${E}".bak-* | wc -l)" -eq "${n_bak}"

echo "values set by hand are kept"
setup
python3 "${HERE}/../lib/envfile.py" set "${E}" EMAIL_FROM 'Other <other@example.test>' >/dev/null
python3 "${HERE}/../lib/envfile.py" set "${E}" WEB_BASE_URL https://web.example.test >/dev/null
python3 "${HERE}/../lib/envfile.py" set "${E}" API_BASE_URL https://api.example.test >/dev/null
python3 "${HERE}/../lib/envfile.py" set "${E}" RESEND_API_KEY "${RE_FAKE}" >/dev/null
OUT="$(email_env_update "${E}" 2>&1)"
check "sender kept" test "$(val EMAIL_FROM)" = "Other <other@example.test>"
check "web address kept" test "$(val WEB_BASE_URL)" = "https://web.example.test"
check "API address kept" test "$(val API_BASE_URL)" = "https://api.example.test"
check "Resend key never overwritten" test "$(val RESEND_API_KEY)" = "${RE_FAKE}"
check "Resend key never printed" bash -c '! grep -q "$1" <<<"$2"' _ "${RE_FAKE}" "${OUT}"
check "warns: the sender is outside the verified domain" grep -q "WARNING: EMAIL_FROM is not an address at perfectday.andrewlass.com" <<<"${OUT}"

echo "sender warning: forms of the address"
for form in 'no-reply@perfectday.andrewlass.com' 'Perfect Day <No-Reply@PerfectDay.AndrewLass.com>'; do
    setup
    python3 "${HERE}/../lib/envfile.py" set "${E}" EMAIL_FROM "${form}" >/dev/null
    RC=0; OUT="$(email_env_update "${E}" 2>&1)" || RC=$?
    check "'${form}': no warning" bash -c '! grep -q "WARNING: EMAIL_FROM" <<<"$1"' _ "${OUT}"
done
for form in 'pd@other.example.test' 'X <a@perfectday.andrewlass.com.evil.test>' 'Perfect Day'; do
    setup
    python3 "${HERE}/../lib/envfile.py" set "${E}" EMAIL_FROM "${form}" >/dev/null
    RC=0; OUT="$(email_env_update "${E}" 2>&1)" || RC=$?
    check "'${form}': warns" grep -q "WARNING: EMAIL_FROM" <<<"${OUT}"
    check "  ...and the deploy goes on" test "${RC}" -eq 0
done

echo "an install without EMAIL_FROM gets the default"
setup
python3 "${HERE}/../lib/envfile.py" unset "${E}" EMAIL_FROM >/dev/null
email_env_update "${E}" >/dev/null 2>&1
check "sender added" test "$(val EMAIL_FROM)" = "${FROM}"

echo "no web origin: warns, deploy goes on"
setup
python3 "${HERE}/../lib/envfile.py" unset "${E}" CORS_ORIGINS >/dev/null
RC=0; OUT="$(email_env_update "${E}" 2>&1)" || RC=$?
check "exits 0" test "${RC}" -eq 0
check "WEB_BASE_URL not invented" test "$(count WEB_BASE_URL)" -eq 0
check "says how to set it" grep -q "15-update-config.sh" <<<"${OUT}"
check "the rest still done" test "$(val EMAIL_FROM)" = "${FROM}"

echo "40-update.sh runs it before restarting the app"
UPDATE="${HERE}/../40-update.sh"
call_line="$({ grep -n 'email_env_update "${ENV_FILE}"' "${UPDATE}" || true; } | head -n 1 | cut -d: -f1)"
restart_line="$({ grep -n "\[6/8\]" "${UPDATE}" || true; } | head -n 1 | cut -d: -f1)"
mode_line="$({ grep -n 'chmod 640 "${ENV_FILE}"' "${UPDATE}" || true; } | head -n 1 | cut -d: -f1)"
check "40-update.sh sources lib/email-env.sh" grep -q 'source "$(dirname "$(readlink -f "$0")")/lib/email-env.sh"' "${UPDATE}"
check "40-update.sh calls email_env_update" test -n "${call_line}"
check "before it sets app.env's mode" test "${call_line:-999999}" -lt "${mode_line:-0}"
check "before it restarts the app" test "${call_line:-999999}" -lt "${restart_line:-0}"

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "email-env: all passed"; else echo "email-env: ${FAILS} failed"; exit 1; fi
