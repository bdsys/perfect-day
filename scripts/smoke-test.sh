#!/usr/bin/env bash
# smoke-test.sh — curl-based API walkthrough asserting HTTP status codes at each step
# Usage: ./scripts/smoke-test.sh [api_base_url]
# Default: http://localhost:8000
set -euo pipefail

BASE="${1:-http://localhost:8000}"
PASS=0
FAIL=0

# ---- Migration check (local dev only) ----
# When targeting localhost, verify the DB is at alembic head before running.
# Skipped for remote BASE values (staging, prod) since we don't have local DB access.
if [[ "${BASE}" == *"localhost"* || "${BASE}" == *"127.0.0.1"* ]]; then
  if command -v docker &>/dev/null && docker compose ps postgres --quiet 2>/dev/null | grep -q .; then
    # Resolve expected head first; if we can't (venv missing, etc.) skip the whole check.
    ALEMBIC_HEAD=$(cd apps/api 2>/dev/null && \
      ../../apps/api/.venv/bin/alembic heads --resolve-dependencies 2>/dev/null | \
      grep -oE '^[0-9a-f]+' | head -1 || true)
    if [ -z "${ALEMBIC_HEAD}" ]; then
      echo "⚠ Could not resolve alembic head — skipping migration check"
    else
      # Use to_regclass so the query succeeds even when alembic_version doesn't exist yet.
      TABLE_EXISTS=$(docker compose exec -T postgres psql -U perfectday -d perfectday -tAq \
        -c "SELECT to_regclass('public.alembic_version') IS NOT NULL;" 2>/dev/null \
        | tr -d '[:space:]')
      if [ "${TABLE_EXISTS}" != "t" ]; then
        echo "✗ Database is not migrated (no alembic_version table)" >&2
        echo "  Run: make migrate" >&2
        exit 1
      fi
      DB_VERSION=$(docker compose exec -T postgres psql -U perfectday -d perfectday -tAq \
        -c "SELECT version_num FROM alembic_version LIMIT 1;" 2>/dev/null \
        | tr -d '[:space:]')
      if [ -z "${DB_VERSION}" ]; then
        echo "✗ alembic_version table exists but has no rows — run: make migrate" >&2
        exit 1
      elif [ "${DB_VERSION}" != "${ALEMBIC_HEAD}" ]; then
        echo "✗ Migration mismatch: DB is on ${DB_VERSION}, head is ${ALEMBIC_HEAD}" >&2
        echo "  Run: make migrate" >&2
        exit 1
      else
        echo "✓ DB migrations current (${DB_VERSION})"
      fi
    fi
  fi
fi

_check() {
  local desc="$1" expected="$2" actual="$3"
  if [ "$actual" = "$expected" ]; then
    echo "  ✓ ${desc} (HTTP ${actual})"
    PASS=$(( PASS + 1 ))
  else
    echo "  ✗ ${desc} — expected HTTP ${expected}, got HTTP ${actual}" >&2
    FAIL=$(( FAIL + 1 ))
  fi
}

_http() { curl -s -o /dev/null -w "%{http_code}" "$@"; }

echo "=== Perfect Day Smoke Test against ${BASE} ==="

# ---- Health ----
echo ""
echo "--- Health ---"
_check "GET /healthz" 200 "$(_http "${BASE}/healthz")"
_check "GET /readyz"  200 "$(_http "${BASE}/readyz")"

# ---- Cleanup: on exit, delete every smoke-test account ----
# Runs however the script ends, so a run that fails halfway still cleans up, and it
# also removes accounts an earlier failed run left behind. It needs the database
# behind BASE: a localhost BASE uses the local one; on the NUC, 40-update.sh sets
# SMOKE_CLEANUP=1. Anywhere else it is skipped. A failed cleanup only warns: it
# never fails the smoke test (and so never prompts a rollback).
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
_cleanup() {
  local status=$?
  echo ""
  echo "--- Cleanup ---"
  if [[ "${BASE}" == *"localhost"* || "${BASE}" == *"127.0.0.1"* || "${SMOKE_CLEANUP:-}" == "1" ]]; then
    local out
    if out=$("${REPO_ROOT}/scripts/admin.sh" users purge-smoke 2>&1); then
      echo "  ✓ ${out##*$'\n'}"
    else
      echo "  ⚠ Cleanup failed; smoke-test accounts may be left behind."
      echo "    Retry on the machine that runs the database: ./scripts/admin.sh users purge-smoke"
      echo "${out}" | tail -3 | sed 's/^/    /'
    fi
  else
    echo "  ⚠ Cleanup skipped: no database access for ${BASE}."
    echo "    On the NUC, run: sudo SMOKE_CLEANUP=1 ./scripts/smoke-test.sh ${BASE}"
  fi
  exit "${status}"
}
trap _cleanup EXIT

# ---- Auth: register ----
echo ""
echo "--- Auth ---"
TIMESTAMP=$(date +%s)
EMAIL="smoke+${TIMESTAMP}@example.com"
PASSWORD="Password1!"

REGISTER=$(curl -sf -X POST "${BASE}/v1/auth/register" \
  -H "Content-Type: application/json" \
  -d "{\"email\":\"${EMAIL}\",\"password\":\"${PASSWORD}\",\"ai_agreement\":true}")
_check "POST /v1/auth/register" 201 \
  "$(_http -X POST "${BASE}/v1/auth/register" \
     -H "Content-Type: application/json" \
     -d "{\"email\":\"smoke2+${TIMESTAMP}@example.com\",\"password\":\"${PASSWORD}\",\"ai_agreement\":true}")"

TOKEN=$(echo "${REGISTER}" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

_check "POST /v1/auth/login" 200 \
  "$(_http -X POST "${BASE}/v1/auth/login" \
     -H "Content-Type: application/json" \
     -d "{\"email\":\"${EMAIL}\",\"password\":\"${PASSWORD}\",\"ai_agreement\":true}")"

_check "GET /v1/auth/me" 200 \
  "$(_http "${BASE}/v1/auth/me" -H "Authorization: Bearer ${TOKEN}")"

# ---- Diaries ----
echo ""
echo "--- Diaries ---"
DIARY_BODY=$(mktemp)
DIARY_STATUS=$(curl -s -o "${DIARY_BODY}" -w "%{http_code}" -X POST "${BASE}/v1/diaries" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d "{\"name\":\"Smoke Test Diary\",\"timezone\":\"UTC\"}")
_check "POST /v1/diaries" 201 "${DIARY_STATUS}"
DIARY_ID=$(python3 -c "import json; print(json.load(open('${DIARY_BODY}'))['id'])")

_check "GET /v1/diaries" 200 \
  "$(_http "${BASE}/v1/diaries" -H "Authorization: Bearer ${TOKEN}")"

_check "GET /v1/diaries/{id}" 200 \
  "$(_http "${BASE}/v1/diaries/${DIARY_ID}" -H "Authorization: Bearer ${TOKEN}")"

# ---- Entries ----
echo ""
echo "--- Entries ---"
TODAY=$(date +%Y-%m-%d)
ENTRY=$(curl -sf -X POST "${BASE}/v1/diaries/${DIARY_ID}/entries" \
  -H "Authorization: Bearer ${TOKEN}" \
  -H "Content-Type: application/json" \
  -d "{\"entry_date\":\"${TODAY}\",\"title\":\"Smoke Entry\",\"body_markdown\":\"Hello world.\"}")
ENTRY_ID=$(echo "${ENTRY}" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")

_check "POST /v1/diaries/{id}/entries" 201 \
  "$(_http -X POST "${BASE}/v1/diaries/${DIARY_ID}/entries" \
     -H "Authorization: Bearer ${TOKEN}" \
     -H "Content-Type: application/json" \
     -d "{\"entry_date\":\"${TODAY}\",\"title\":\"Entry2\"}")"

_check "GET /v1/diaries/{id}/entries" 200 \
  "$(_http "${BASE}/v1/diaries/${DIARY_ID}/entries" -H "Authorization: Bearer ${TOKEN}")"

_check "GET /v1/entries/{id}" 200 \
  "$(_http "${BASE}/v1/entries/${ENTRY_ID}" -H "Authorization: Bearer ${TOKEN}")"

_check "PATCH /v1/entries/{id}" 200 \
  "$(_http -X PATCH "${BASE}/v1/entries/${ENTRY_ID}" \
     -H "Authorization: Bearer ${TOKEN}" \
     -H "Content-Type: application/json" \
     -d "{\"body_markdown\":\"Updated body.\"}")"

_check "POST /v1/entries/{id}/publish" 200 \
  "$(_http -X POST "${BASE}/v1/entries/${ENTRY_ID}/publish" \
     -H "Authorization: Bearer ${TOKEN}")"

_check "POST /v1/entries/{id}/unpublish" 200 \
  "$(_http -X POST "${BASE}/v1/entries/${ENTRY_ID}/unpublish" \
     -H "Authorization: Bearer ${TOKEN}")"

# ---- Scan endpoint (queues task; 202/409 both acceptable) ----
echo ""
echo "--- Scan ---"
SCAN_STATUS=$(_http -X POST "${BASE}/v1/diaries/${DIARY_ID}/scan/run" \
  -H "Authorization: Bearer ${TOKEN}")
if [ "${SCAN_STATUS}" = "202" ] || [ "${SCAN_STATUS}" = "409" ]; then
  echo "  ✓ POST /v1/diaries/{id}/scan/run (HTTP ${SCAN_STATUS})"
  PASS=$(( PASS + 1 ))
else
  echo "  ✗ POST /v1/diaries/{id}/scan/run — expected 202 or 409, got ${SCAN_STATUS}" >&2
  FAIL=$(( FAIL + 1 ))
fi

# ---- Integrations ----
echo ""
echo "--- Integrations ---"
_check "GET /v1/integrations" 200 \
  "$(_http "${BASE}/v1/integrations" -H "Authorization: Bearer ${TOKEN}")"

_check "GET /v1/integrations/google/authorize" 200 \
  "$(_http "${BASE}/v1/integrations/google/authorize?scopes=calendar" \
     -H "Authorization: Bearer ${TOKEN}")"

# ---- Summary ----
echo ""
echo "=== Results: ${PASS} passed, ${FAIL} failed ==="
[ "${FAIL}" -eq 0 ] || exit 1
