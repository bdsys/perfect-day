#!/usr/bin/env bash
# scripts/nuc/50-rollback.sh — Go back one deploy
# Usage: sudo ./scripts/nuc/50-rollback.sh
#
# 40-update.sh tags the running app images `previous` before it builds a new commit,
# and records that commit in previous-deployed-sha. This script puts those images
# back, checks out that commit (so the compose file matches the images) and restarts.
# It goes back exactly one deploy; the next 40-update.sh returns to main.
#
# It keeps the current Caddyfile and /etc/perfect-day/app.env: those follow the
# public hostnames, not the code, and an older template could route names that no
# longer exist.
#
# Database migrations are NOT rolled back. If the newer release migrated the schema
# and the older code cannot run on it, downgrade BEFORE rolling back, while the newer
# image (which has the newer migration files) is still :latest:
#   ls via: git ls-tree --name-only <previous sha> apps/api/alembic/versions/
#   docker compose --profile nuc run --rm api alembic downgrade <that commit's head revision>
set -euo pipefail

# shellcheck source=lib/backup.sh
source "$(dirname "$(readlink -f "$0")")/lib/backup.sh"
# shellcheck source=lib/readyz.sh
source "$(dirname "$(readlink -f "$0")")/lib/readyz.sh"
# shellcheck source=lib/keep-logs.sh
source "$(dirname "$(readlink -f "$0")")/lib/keep-logs.sh"
# Row 115: COMPOSE_FILE follows the checkout (compose_files_follow_checkout).
# shellcheck source=lib/compose-files.sh
source "$(dirname "$(readlink -f "$0")")/lib/compose-files.sh"
# Row 81: the performance collector follows the checkout too (lib/telemetry.sh); its
# database role is set up through lib/logs-db.sh.
# shellcheck source=lib/logs-db.sh
source "$(dirname "$(readlink -f "$0")")/lib/logs-db.sh"
# shellcheck source=lib/telemetry.sh
source "$(dirname "$(readlink -f "$0")")/lib/telemetry.sh"
# Row 161: CrowdSec follows the checkout (crowdsec_follow_checkout).
# shellcheck source=lib/crowdsec.sh
source "$(dirname "$(readlink -f "$0")")/lib/crowdsec.sh"
# A mark on the Grafana dashboards (lib/deploy-mark.sh; never fails): "rollback" when
# this script reaches its end, "rollback-failed" for any other way out after the restart.
# shellcheck source=lib/deploy-mark.sh
source "$(dirname "$(readlink -f "$0")")/lib/deploy-mark.sh"
ROLLBACK_OK=0
rollback_finish() {
    [ -n "${MARK_FROM_MS:-}" ] || return 0
    if [ "${ROLLBACK_OK}" = 1 ]; then deploy_mark rollback "${PREV_SHA:-}" "${MARK_FROM_MS}" || true
    else deploy_mark rollback-failed "${PREV_SHA:-}" "${MARK_FROM_MS}" || true; fi
}
trap rollback_finish EXIT

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: This script must be run as root (use sudo)." >&2
    exit 1
fi

# The API image runs as uid 10001 and copies this checkout (`COPY . .`), so every file git
# writes must stay world-readable. A caller's `umask 077` (the runbook dumps the database
# with one) survives sudo and would make `git pull` write 0600 files the app cannot read.
# Files that hold secrets set their own modes (app.env, the status folder, kept logs).
umask 022

DEPLOY_DIR="/opt/perfect-day"
HEALTH_URL="https://perfectday-api.andrewlass.com/readyz"
HEALTH_TIMEOUT=90
IMAGE_PREFIX="perfect-day"   # compose project name (the deploy directory's name)
# admin (row 62): rolling back past the release that added the panel checks out a
# compose file without admin, so it is left out of the restart below (the newer admin
# container keeps running, home network only).
APP_SERVICES="api worker beat web admin"

LOG_DIR=/var/log/perfect-day
LOG_FILE="${LOG_DIR}/rollback-$(date +%Y%m%d-%H%M%S).log"

mkdir -p "${LOG_DIR}"
exec > >(tee -a "${LOG_FILE}") 2>&1

echo "=== Perfect Day Rollback ==="
# shellcheck source=lib/deploy-lock.sh
source "$(dirname "$(readlink -f "$0")")/lib/deploy-lock.sh"
restore_finished || exit 1
cd "${DEPLOY_DIR}"

PREV_SHA=$(cat "${DEPLOY_DIR}/previous-deployed-sha" 2>/dev/null || echo '')
if [ -z "${PREV_SHA}" ]; then
    echo "ERROR: ${DEPLOY_DIR}/previous-deployed-sha not found: no earlier deploy to go back to." >&2
    exit 1
fi
for svc in ${APP_SERVICES}; do
    if ! docker image inspect "${IMAGE_PREFIX}-${svc}:previous" > /dev/null 2>&1; then
        echo "ERROR: image ${IMAGE_PREFIX}-${svc}:previous not found. Nothing changed." >&2
        exit 1
    fi
done
echo "Rolling back to ${PREV_SHA} (currently $(cat "${DEPLOY_DIR}/last-deployed-sha" 2>/dev/null || echo unknown))"

# The previous release must be able to use the photo store this machine runs. Before
# row 41 the compose file pinned the old store; going back to such a release would
# break every photo while /readyz still answered 200.
PREV_COMPOSE="$(mktemp)"
git show "${PREV_SHA}:docker-compose.yml" > "${PREV_COMPOSE}"
if ! why="$(compose_serves_store "${PREV_COMPOSE}" /etc/perfect-day/app.env 2>&1)"; then
    rm -f "${PREV_COMPOSE}"
    echo "ERROR: cannot roll back to ${PREV_SHA}: ${why}." >&2
    echo "  Releases before row 41 need MinIO, which this machine no longer has (photos" >&2
    echo "  moved to Garage on 2026-11-18). Fix forward instead: revert the bad change on" >&2
    echo "  main and run sudo ./scripts/nuc/40-update.sh. Nothing changed." >&2
    exit 1
fi
rm -f "${PREV_COMPOSE}"

# The bad release's logs are the ones worth reading; keep a copy first (row 74).
keep_container_logs rollback || true

echo '[1/4] Checking out the previous commit (Caddyfile and app.env are kept)...'
git checkout -q "${PREV_SHA}"
# Row 115: a release from before the logs collector has no docker-compose.nuc.yml, and
# compose refuses to run while COMPOSE_FILE names a missing file.
compose_files_follow_checkout /etc/perfect-day/app.env
# Row 81: a release without the collector (or Grafana Cloud not set up): the apps stop
# sending to it and the admin card stops reading it; it is removed after the restart.
telemetry_env_update /etc/perfect-day/app.env ||
    echo "  WARNING: could not update the telemetry settings in /etc/perfect-day/app.env" >&2

echo '[2/4] Restoring the previous images...'
MARK_FROM_MS="$(date +%s%3N)"
for svc in ${APP_SERVICES}; do
    docker tag "${IMAGE_PREFIX}-${svc}:previous" "${IMAGE_PREFIX}-${svc}:latest"
done
# Only the services the older compose file defines (before row 62 it has no admin).
# The newer admin container, if any, keeps running; it is home-network only.
UP_SERVICES="$(compose_defined_services docker-compose.yml ${APP_SERVICES})"
# shellcheck disable=SC2086
docker compose --profile nuc up -d --no-deps --force-recreate ${UP_SERVICES}
# Stock Caddy in an older release still starts on this Caddyfile: the CrowdSec lines are in a
# folder only newer releases mount (edge-crowdsec.test.sh).
crowdsec_follow_checkout
docker compose --profile nuc up -d --no-deps --force-recreate edge
# Row 81: rolled back to a release without the collector, the newer one would keep
# running with nothing managing it: remove it. With one, restart it on that release's
# config (a mounted file compose can't see change).
telemetry_apply --force-recreate ||
    echo "  WARNING: the performance collector did not start or stop; check: docker ps --filter label=com.docker.compose.service=telemetry" >&2
echo '  Services restarted'
# The local AI gateway (row 28). Rolled back to a release without this script, the
# 10-minute timer's runs fail (harmlessly, in the journal) until the next deploy.
if [ -x ./scripts/nuc/llm-gateway-attach.sh ]; then ./scripts/nuc/llm-gateway-attach.sh || true; fi

echo '[3/4] Waiting for readiness...'
ELAPSED=0
until curl -sf --max-time 5 "${HEALTH_URL}" > /dev/null 2>&1; do
    if [ "${ELAPSED}" -ge "${HEALTH_TIMEOUT}" ]; then
        echo "ERROR: Rollback target also unhealthy after ${HEALTH_TIMEOUT}s." >&2
        echo 'Check service logs: docker compose --profile nuc logs --tail=100' >&2
        exit 1
    fi
    sleep 5
    ELAPSED=$(( ELAPSED + 5 ))
    echo "  Waiting... ${ELAPSED}s"
done
echo "${PREV_SHA}" > "${DEPLOY_DIR}/last-deployed-sha"
status_mark_rollback "${PREV_SHA}"
# /readyz answers 200 even with photo storage down, so ask about storage itself.
if ! readyz_storage_ok "${HEALTH_URL}"; then
    echo "WARNING: rolled back, but photo storage is not ok (see the line above)." >&2
    echo '  Check the store: docker compose --profile nuc ps; docker compose logs --tail=50 garage' >&2
fi

echo "[4/4] Rollback complete: ${PREV_SHA}"
ROLLBACK_OK=1
echo "Log: ${LOG_FILE}"
echo ''
echo 'NOTE: Database migrations are NOT rolled back. If the older code fails on the'
echo 'newer schema, the downgrade has to run with the NEWER image (only it has the newer'
echo 'migration files): run 40-update.sh again to return to it, then'
echo "  docker compose --profile nuc run --rm api alembic downgrade <head revision of ${PREV_SHA}>"
echo 'and roll back again. See the header of this script.'
