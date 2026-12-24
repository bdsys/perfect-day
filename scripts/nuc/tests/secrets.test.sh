#!/usr/bin/env bash
# Tests for scripts/nuc/10-secrets.sh: a re-run keeps the storage address and the
# Garage RPC secret (tracker row 41). Writes only into a temp folder.
# Usage: bash scripts/nuc/tests/secrets.test.sh
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SECRETS="${HERE}/../10-secrets.sh"
TOP="$(mktemp -d)"
trap 'rm -rf "${TOP}"' EXIT

FAILS=0
check() { # check <description> <command...>
    local desc="$1"; shift
    if "$@"; then echo "  ok   ${desc}"; else echo "  FAIL ${desc}"; FAILS=$((FAILS + 1)); fi
}

export PD_SECRETS_ALLOW_NONROOT=1 PD_ETC="${TOP}/etc" PD_LOG_DIR="${TOP}/log"
mkdir -p "${PD_ETC}"
ENV_FILE="${PD_ETC}/app.env"
val() { sed -n "s/^$1=//p" "${ENV_FILE}"; }
# Prompts, in order: Anthropic, Gemini, Google id, Google secret, Cloudflare token,
# zone, FortiGate IP. Blank keeps the stored value. (No SendGrid since row 127.)
FRESH_ANSWERS=$'anthropic-key\n\ngoogle-id\ngoogle-secret\n\n\n\n'
KEEP_ANSWERS=$'\n\n\n\n\n\n\n'

echo "fresh_install"
RC=0; OUT="$(bash "${SECRETS}" <<<"${FRESH_ANSWERS}" 2>&1)" || RC=$?
check "exits 0" test "${RC}" -eq 0
check "storage address is Garage" test "$(val S3_ENDPOINT_URL)" = "http://garage:3900"
check "Garage RPC secret is 64 hex" bash -c '[[ "$1" =~ ^[0-9a-f]{64}$ ]]' _ "$(val GARAGE_RPC_SECRET)"
check "S3 secret long enough for Garage (>=16)" test "$(val S3_SECRET_KEY | wc -c)" -gt 16
check "RPC secret never printed" bash -c '! grep -q "$1" <<<"$2"' _ "$(val GARAGE_RPC_SECRET)" "${OUT}"
check "one S3_ENDPOINT_URL line" test "$(grep -c '^S3_ENDPOINT_URL=' "${ENV_FILE}")" -eq 1

echo "monitor_password (row 81)"
check "the collector's database password is 64 hex" bash -c '[[ "$1" =~ ^[0-9a-f]{64}$ ]]' _ "$(val PD_MONITOR_PASSWORD)"
check "  ...never printed" bash -c '! grep -q "$1" <<<"$2"' _ "$(val PD_MONITOR_PASSWORD)" "${OUT}"
MONPW="$(val PD_MONITOR_PASSWORD)"

echo "phone_notices_key"
check "the phone notices key is 64 hex" bash -c '[[ "$1" =~ ^[0-9a-f]{64}$ ]]' _ "$(val VAPID_PRIVATE_KEY)"
check "  ...never printed" bash -c '! grep -q "$1" <<<"$2"' _ "$(val VAPID_PRIVATE_KEY)" "${OUT}"
VAPID="$(val VAPID_PRIVATE_KEY)"

echo "email_settings (row 127)"
check "no SendGrid setting" bash -c '! grep -q "SENDGRID" "$1"' _ "${ENV_FILE}"
check "Resend key line, empty" bash -c 'grep -qx "RESEND_API_KEY=" "$1"' _ "${ENV_FILE}"
check "sender is Perfect Day's" test "$(val EMAIL_FROM)" = "Perfect Day <no-reply@perfectday.andrewlass.com>"
check "web base URL" test "$(val WEB_BASE_URL)" = "https://perfectday.andrewlass.com"
check "API base URL" test "$(val API_BASE_URL)" = "https://perfectday-api.andrewlass.com"
# The containers get app.env through compose's env_file: the unquoted sender, with its
# space and angle brackets, must reach them whole. `docker compose config` needs no daemon.
mkdir -p "${TOP}/compose"
printf 'services:\n  t:\n    image: alpine\n    env_file: [%s]\n' "${ENV_FILE}" > "${TOP}/compose/docker-compose.yml"
check "compose passes the sender whole" bash -c \
    'docker compose --project-directory "$1" -f "$1/docker-compose.yml" config --format json 2>/dev/null | python3 -c "import json,sys; print(json.load(sys.stdin)[\"services\"][\"t\"][\"environment\"][\"EMAIL_FROM\"])" | grep -qx "Perfect Day <no-reply@perfectday.andrewlass.com>"' _ "${TOP}/compose"

echo "no_minio_settings"
check "fresh install writes no MINIO_ settings" bash -c '! grep -q "^MINIO_" "$1"' _ "${ENV_FILE}"
check "S3 secret is generated, 48 hex" bash -c '[[ "$1" =~ ^[0-9a-f]{48}$ ]]' _ "$(val S3_SECRET_KEY)"
S3SEC="$(val S3_SECRET_KEY)"
RC=0; bash "${SECRETS}" <<<"${KEEP_ANSWERS}" >/dev/null 2>&1 || RC=$?
check "a re-run keeps the S3 secret (Garage refuses a changed one)" test "$(val S3_SECRET_KEY)" = "${S3SEC}"
check "a re-run keeps the monitor password" test "$(val PD_MONITOR_PASSWORD)" = "${MONPW}"
check "a re-run keeps the phone notices key" test "$(val VAPID_PRIVATE_KEY)" = "${VAPID}"

echo "rerun_keeps_a_set_resend_key"
RE_FAKE='re_fakeTestValue_0123456789abcdef'
python3 "${HERE}/../lib/envfile.py" set "${ENV_FILE}" RESEND_API_KEY "${RE_FAKE}" >/dev/null
RC=0; OUT="$(bash "${SECRETS}" <<<"${KEEP_ANSWERS}" 2>&1)" || RC=$?
check "exits 0" test "${RC}" -eq 0
check "Resend key kept" test "$(val RESEND_API_KEY)" = "${RE_FAKE}"
check "Resend key never printed" bash -c '! grep -q "$1" <<<"$2"' _ "${RE_FAKE}" "${OUT}"

echo "rerun_keeps_minio_address_and_rpc_secret"
# An install from before the switch: its storage is still MinIO.
python3 "${HERE}/../lib/envfile.py" set "${ENV_FILE}" S3_ENDPOINT_URL http://minio:9000 >/dev/null
RPC="$(val GARAGE_RPC_SECRET)"; MASTER="$(val MASTER_SECRET)"
RC=0; OUT="$(bash "${SECRETS}" <<<"${KEEP_ANSWERS}" 2>&1)" || RC=$?
check "exits 0" test "${RC}" -eq 0
check "storage address kept" test "$(val S3_ENDPOINT_URL)" = "http://minio:9000"
check "RPC secret kept" test "$(val GARAGE_RPC_SECRET)" = "${RPC}"
check "MASTER_SECRET kept" test "$(val MASTER_SECRET)" = "${MASTER}"
check "says the address was kept" grep -q "S3_ENDPOINT_URL kept" <<<"${OUT}"

echo "rerun_on_old_install_without_rpc_secret"
grep -v '^GARAGE_RPC_SECRET=' "${ENV_FILE}" > "${TOP}/x" && cat "${TOP}/x" > "${ENV_FILE}"
RC=0; bash "${SECRETS}" <<<"${KEEP_ANSWERS}" >/dev/null 2>&1 || RC=$?
check "exits 0" test "${RC}" -eq 0
check "RPC secret generated" bash -c '[[ "$1" =~ ^[0-9a-f]{64}$ ]]' _ "$(val GARAGE_RPC_SECRET)"
check "address still kept" test "$(val S3_ENDPOINT_URL)" = "http://minio:9000"

echo "deploy_ensures_rpc_secret_before_restart"
# 40-update.sh cannot run here (root, git, /opt). Pin the order instead: a deploy
# must add a missing GARAGE_RPC_SECRET before it restarts anything (plan Review
# Focus 1), so Garage can always start.
UPDATE="${HERE}/../40-update.sh"
ensure_line="$({ grep -n 'envfile.py" ensure "${ENV_FILE}" GARAGE_RPC_SECRET hex32' "${UPDATE}" || true; } | head -n 1 | cut -d: -f1)"
restart_line="$({ grep -n "\[6/8\]" "${UPDATE}" || true; } | head -n 1 | cut -d: -f1)"
check "40-update.sh ensures GARAGE_RPC_SECRET" test -n "${ensure_line}"
check "before it restarts the app" test "${ensure_line:-999999}" -lt "${restart_line:-0}"
vapid_line="$({ grep -n 'envfile.py" ensure "${ENV_FILE}" VAPID_PRIVATE_KEY hex32' "${UPDATE}" || true; } | head -n 1 | cut -d: -f1)"
check "40-update.sh adds the phone notices key before it restarts the app" test "${vapid_line:-999999}" -lt "${restart_line:-0}"

echo "deploy_keeps_app_env_readable_by_the_service"
# perfect-day.service runs compose as the perfectday user (docker group). With app.env
# at 600 it failed at every boot for two months unnoticed (found 2026-11-18).
mode_line="$({ grep -n 'chmod 640 "${ENV_FILE}"' "${UPDATE}" || true; } | head -n 1 | cut -d: -f1)"
check "40-update.sh sets app.env to 640" test -n "${mode_line}"
check "and root:docker" grep -q 'chown root:docker "${ENV_FILE}"' "${UPDATE}"
check "before it restarts the app" test "${mode_line:-999999}" -lt "${restart_line:-0}"

echo ""
if [ "${FAILS}" -eq 0 ]; then echo "secrets: all passed"; else echo "secrets: ${FAILS} failed"; exit 1; fi
