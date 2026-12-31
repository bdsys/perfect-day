#!/usr/bin/env bash
# scripts/nuc/40-update.sh — Deploy the latest code: build images on the NUC, migrate, restart
# Usage: sudo ./scripts/nuc/40-update.sh [sha]
# Example: sudo ./scripts/nuc/40-update.sh            # latest main
#          sudo ./scripts/nuc/40-update.sh abc1234    # a specific commit
#
# The app images (api, worker, beat, web, admin) are built here from the checked-out code;
# compose defines them with `build:` and no registry image, so there is nothing to pull.
# Before building a new commit, the running images are tagged `previous` so
# 50-rollback.sh can go back one deploy. CI-built images pulled on a timer are the
# planned replacement (PoC 25.4, finding P-2).
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: This script must be run as root (use sudo)." >&2
    exit 1
fi

# The API image runs as uid 10001 and copies this checkout (`COPY . .`), so every file git
# writes must stay world-readable. A caller's `umask 077` (the runbook dumps the database
# with one) survives sudo and would make `git pull` write 0600 files the app cannot read.
# Files that hold secrets set their own modes (app.env, the status folder, kept logs).
umask 022

# Step 1 pulls a new copy of this script; carry on with that copy (lib/self-update.sh).
# shellcheck source=lib/self-update.sh
source "$(dirname "$(readlink -f "$0")")/lib/self-update.sh"
self_update_snapshot

# Never deploy while the nightly backup runs, or run two deploys at once
# (lib/deploy-lock.sh). Waits up to 30 minutes for a running backup.
# shellcheck source=lib/deploy-lock.sh
source "$(dirname "$(readlink -f "$0")")/lib/deploy-lock.sh"
# shellcheck source=lib/readyz.sh
source "$(dirname "$(readlink -f "$0")")/lib/readyz.sh"
# shellcheck source=lib/smoke.sh
source "$(dirname "$(readlink -f "$0")")/lib/smoke.sh"
# The admin panel's status folder and the NUC's home address (row 62).
# shellcheck source=lib/status.sh
source "$(dirname "$(readlink -f "$0")")/lib/status.sh"
# Copies the app containers' logs before they are replaced (row 74).
# shellcheck source=lib/keep-logs.sh
source "$(dirname "$(readlink -f "$0")")/lib/keep-logs.sh"
# The logs collector (row 115): the production compose override and the logs database.
# shellcheck source=lib/compose-files.sh
source "$(dirname "$(readlink -f "$0")")/lib/compose-files.sh"
# shellcheck source=lib/logs-db.sh
source "$(dirname "$(readlink -f "$0")")/lib/logs-db.sh"
# Email settings (row 127): the old sender, the links' addresses, the Resend key.
# shellcheck source=lib/email-env.sh
source "$(dirname "$(readlink -f "$0")")/lib/email-env.sh"
# The performance collector (row 81): on only while Grafana Cloud is set up.
# shellcheck source=lib/telemetry.sh
source "$(dirname "$(readlink -f "$0")")/lib/telemetry.sh"
# A mark on the Grafana dashboards at each deploy (lib/deploy-mark.sh; never fails).
# shellcheck source=lib/deploy-mark.sh
source "$(dirname "$(readlink -f "$0")")/lib/deploy-mark.sh"
if ! deploy_lock_take; then
    echo "ERROR: a backup has held the lock for 30 minutes; not deploying." >&2
    exit 1
fi
restore_finished || exit 1

# deploy-status.json for the admin panel (row 62): "ok" only when this script reaches
# its end; any other way out, a failed smoke test included, records "failed".
DEPLOY_OK=0
deploy_finish() {
    local rc=$? result=failed
    [ "${rc}" -eq 0 ] && [ "${DEPLOY_OK}" = 1 ] && result=ok
    status_write_json deploy-status.json "$(jq -n --arg commit "${NEW_SHA:-}" \
        --arg at "$(date -u +%FT%TZ)" --arg result "${result}" \
        '{commit: $commit, finished_at: $at, result: $result}')" || true
    # Only once production started to change (migrations on): from then to now.
    if [ -n "${MARK_FROM_MS:-}" ]; then
        if [ "${result}" = ok ]; then deploy_mark deploy "${NEW_SHA:-}" "${MARK_FROM_MS}" || true
        else deploy_mark deploy-failed "${NEW_SHA:-}" "${MARK_FROM_MS}" || true; fi
    fi
}
trap deploy_finish EXIT

TARGET_SHA="${1:-}"
DEPLOY_DIR="/opt/perfect-day"
HEALTH_URL="https://perfectday-api.andrewlass.com/readyz"
HEALTH_TIMEOUT=90
SMOKE_SCRIPT="./scripts/smoke-test.sh"

LOG_DIR=/var/log/perfect-day
LOG_FILE="${LOG_DIR}/update-$(date +%Y%m%d-%H%M%S).log"

mkdir -p "${LOG_DIR}"
exec > >(tee -a "${LOG_FILE}" 8>&-) 2>&1  # tee must not hold the deploy lock

echo "=== Perfect Day Update ==="
[ -n "${TARGET_SHA}" ] && echo "SHA:    ${TARGET_SHA}" || echo "SHA:    HEAD (latest)"
echo ""

cd "${DEPLOY_DIR}"

IMAGE_PREFIX="perfect-day"   # compose project name (the deploy directory's name)
APP_SERVICES="api worker beat web admin"
PREV_FILE="${DEPLOY_DIR}/previous-deployed-sha"
DDNS_CONFIG="/etc/perfect-day/cloudflare-ddns.config.json"
# Full shas are recorded; an older short one (from earlier scripts) is expanded here.
DEPLOYED_SHA=$(cat "${DEPLOY_DIR}/last-deployed-sha" 2>/dev/null || echo '')
if [ -n "${DEPLOYED_SHA}" ]; then
    DEPLOYED_SHA=$(git rev-parse --verify -q "${DEPLOYED_SHA}^{commit}" || echo "${DEPLOYED_SHA}")
fi

echo '[1/8] Updating repository...'
git fetch origin
if [ -n "${TARGET_SHA}" ]; then
    git checkout -q "${TARGET_SHA}"
    echo "  Checked out sha: ${TARGET_SHA}"
else
    git checkout -q main    # leaves a detached HEAD from a rollback or a sha deploy
    git pull --ff-only
    echo "  Updated to: $(git rev-parse --short HEAD)"
fi
NEW_SHA=$(git rev-parse HEAD)
# If the pull changed this script, run the new copy from the top. Everything above is
# safe to repeat: a second log file starts, and the checkout or pull is a no-op.
self_update_rerun_if_changed "$@"

echo '[2/8] Rendering Caddyfile from template...'
ENV_FILE="/etc/perfect-day/app.env"
if [ -f "${ENV_FILE}" ]; then
    FORTIGATE_LAN_IP=$(grep -E '^FORTIGATE_LAN_IP=' "${ENV_FILE}" | cut -d= -f2-)
    export FORTIGATE_LAN_IP
else
    echo "  WARNING: ${ENV_FILE} not found — Caddyfile will use private_ranges fallback." >&2
fi
./scripts/nuc/render-caddyfile.sh
if [ -f "${ENV_FILE}" ]; then
    # Settings a newer release needs that an older install lacks (10-secrets.sh must
    # never be re-run on a NUC with data). Generated once, kept after, never printed.
    # Garage cannot start without its RPC secret (tracker row 41).
    python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure "${ENV_FILE}" GARAGE_RPC_SECRET hex32
    # The admin panel (row 62): Garage's admin API token, the origin certificate's
    # expiry (update it at renewal, deploy/cloudflare.md), and the home subnet the
    # panel accepts. Existing values, changed by hand or not, are kept.
    python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure "${ENV_FILE}" GARAGE_ADMIN_TOKEN hex32
    python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure-value "${ENV_FILE}" ORIGIN_CERT_NOT_AFTER 2027-11-16
    # Row 89: how many days the offline town list is kept before the worker downloads it
    # again (0 = never). Change it with envfile.py set, then restart; deploy/nuc-ops.md.
    python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure-value "${ENV_FILE}" PLACE_LIST_MAX_AGE_DAYS 30
    # Row 115: the logs database's three accounts (Fluent Bit writes, the admin panel
    # reads, the worker's nightly prune deletes), and how many days lines are kept.
    # Change the days with envfile.py set, then restart the worker; deploy/nuc-ops.md.
    for key in LOGS_WRITER_PASSWORD LOGS_READER_PASSWORD LOGS_PRUNER_PASSWORD; do
        python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure "${ENV_FILE}" "${key}" hex32
    done
    python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure-value "${ENV_FILE}" LOG_RETENTION_DAYS 90
    # Row 81: the performance collector's read-only database account (pd_monitor,
    # deploy/logs/monitor.sql). Hex, as it goes into a connection URL.
    python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure "${ENV_FILE}" PD_MONITOR_PASSWORD hex32
    # Row 161: the key Caddy shows CrowdSec. EDGE_CROWDSEC=off in this file stops Caddy asking.
    python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure "${ENV_FILE}" CROWDSEC_BOUNCER_KEY hex32
    # Phone notices: the private half of the key pair that names us to Apple, Google and
    # Mozilla (the app works out the public half). Changing it ends every phone's notices
    # until its owner next opens the app; deploy/nuc-ops.md § B-PhoneNotices.
    python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure "${ENV_FILE}" VAPID_PRIVATE_KEY hex32
    # Row 127: Perfect Day's sender, the email links' addresses, an empty Resend key
    # (nothing is sent until one is set: deploy/nuc-ops.md § B-Email), no SendGrid.
    email_env_update "${ENV_FILE}"
    # From here on, every compose call (and the boot service) loads the production
    # override, docker-compose.nuc.yml: our containers log to Fluent Bit.
    compose_files_follow_checkout "${ENV_FILE}"
    # Row 81: while /etc/perfect-day/grafana.env exists (15-update-config.sh
    # --grafana-cloud), the apps send to the collector and the admin panel reads it; when
    # it doesn't, neither (lib/telemetry.sh). The collector itself follows in step 6.
    telemetry_env_update "${ENV_FILE}"
    if LAN_SUBNET="$(pd_lan_subnet)" && [ -n "${LAN_SUBNET}" ]; then
        python3 "${DEPLOY_DIR}/scripts/nuc/lib/envfile.py" ensure-value "${ENV_FILE}" ADMIN_ALLOWED_NETWORKS "${LAN_SUBNET}"
    else
        echo "  WARNING: could not work out the home subnet; the admin panel refuses everyone" >&2
        echo "  until ADMIN_ALLOWED_NETWORKS is set: sudo python3 scripts/nuc/lib/envfile.py set ${ENV_FILE} ADMIN_ALLOWED_NETWORKS <subnet>" >&2
    fi
    # perfect-day.service runs compose as the perfectday user (docker group), which
    # must read this file through the .env symlinks: 640 root:docker, as 10-secrets.sh
    # writes it. At 600 the service failed at every boot, unnoticed (2026-11-18).
    chmod 640 "${ENV_FILE}"
    chown root:docker "${ENV_FILE}"
fi
# Before compose starts admin: docker would make a missing bind-mount folder as 0755.
status_dir_prepare

echo '[3/8] Keeping the running images for rollback...'
previous_complete() {
    for svc in ${APP_SERVICES}; do
        docker image inspect "${IMAGE_PREFIX}-${svc}:previous" > /dev/null 2>&1 || return 1
    done
}
if [ -z "${DEPLOYED_SHA}" ] || [ "${DEPLOYED_SHA}" = "${NEW_SHA}" ]; then
    echo "  Same commit as deployed (or none recorded); :previous left as it is"
elif [ "$(cat "${PREV_FILE}" 2>/dev/null || echo '')" = "${DEPLOYED_SHA}" ] && previous_complete; then
    # An earlier attempt at this update failed after tagging. The running containers
    # may already be the new build, so do not tag them over the good images.
    echo "  :previous already holds ${DEPLOYED_SHA} from an earlier attempt; keeping it"
else
    # Tag what is running, not :latest: after a failed build, :latest can be a new image.
    for svc in ${APP_SERVICES}; do
        CID=$(docker compose --profile nuc ps -q "${svc}")
        if [ -z "${CID}" ] && [ "${svc}" = admin ]; then
            # The first deploy with the admin panel: nothing runs it yet. It is built
            # from the API's image, so keep the running API's image for it. A rollback
            # past this release checks out a compose file without admin and leaves it
            # out of the restart (50-rollback.sh, compose_defined_services).
            CID=$(docker compose --profile nuc ps -q api)
            [ -n "${CID}" ] && echo "  admin is not running yet; keeping the running api image for it"
        fi
        if [ -z "${CID}" ]; then
            echo "ERROR: ${svc} is not running, so there is nothing to keep for a rollback." >&2
            echo "  Start the stack first (docker compose --profile nuc up -d), or deploy" >&2
            echo "  without a rollback copy by removing ${DEPLOY_DIR}/last-deployed-sha." >&2
            exit 1
        fi
        docker tag "$(docker inspect -f '{{.Image}}' "${CID}")" "${IMAGE_PREFIX}-${svc}:previous"
    done
    echo "${DEPLOYED_SHA}" > "${PREV_FILE}"
    echo "  Tagged the running images (${DEPLOYED_SHA}) as :previous"
fi

echo '[4/8] Building app images...'
# Row 99: the web image carries which build it is, for the footer.
export BUILD_SHA="${NEW_SHA}"
export BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
# shellcheck disable=SC2086
docker compose --profile nuc build ${APP_SERVICES}
# Fluent Bit (row 115) too: before anything stops, so an unreachable registry fails here.
docker compose --profile nuc pull edge garage logs crowdsec

echo '[5/8] Running migrations...'
MARK_FROM_MS="$(date +%s%3N)"
# The old containers' logs go with them; keep a copy first (row 74, never fails).
keep_container_logs deploy || true
# Row 115: the logs database. Created the first time; its accounts and grants are set
# again on every deploy. Postgres is running (infra stays up).
pd_logs_db_setup
echo '  Logs database ready'
# The worker and beat would otherwise run old code against a half-changed schema.
docker compose --profile nuc stop worker beat
# A container's log driver changes only when it is recreated. The app's containers are
# recreated below; the first deploy with the logs collector also recreates the
# database, the cache and the photo store, once: a few seconds without them. Their
# data stays in their volumes.
if [ "$(docker inspect -f '{{.HostConfig.LogConfig.Type}}' perfect-day-postgres-1 2>/dev/null || true)" != fluentd ]; then
    echo '  First deploy with the logs collector: restarting the database, cache and photo store once'
    if ! docker compose --profile nuc up -d --no-deps --force-recreate --wait --wait-timeout 120 postgres redis garage; then
        echo "ERROR: the database, cache or photo store did not come back healthy." >&2
        echo '  Check: docker compose --profile nuc ps; docker compose --profile nuc logs --tail=50 postgres' >&2
        exit 1
    fi
fi
# Fluent Bit: compose recreates it when its compose settings change; a changed config
# file (mounted, compose can't see it) needs --force-recreate, as Garage below.
LOGS_ARGS=()
if [ -n "${DEPLOYED_SHA}" ] && ! git diff --quiet "${DEPLOYED_SHA}" "${NEW_SHA}" -- deploy/fluent-bit 2>/dev/null; then
    LOGS_ARGS=(--force-recreate)
fi
# Containers log asynchronously: a collector that won't start must not fail a deploy
# with the worker stopped. Needs attention shows "No new log lines" instead.
docker compose --profile nuc up -d --no-deps "${LOGS_ARGS[@]}" logs ||
    echo "  WARNING: the logs collector did not start; check: docker compose --profile nuc logs --tail=50 logs" >&2
if ! docker compose --profile nuc run --rm api alembic upgrade head; then
    echo "ERROR: migrations failed. Each migration runs in one transaction, so the" >&2
    echo "  database is unchanged, but :latest now holds the new images, which a reboot" >&2
    echo "  would start on the old schema. Run now: sudo ./scripts/nuc/50-rollback.sh" >&2
    exit 1
fi
echo '  Migrations complete'

echo '[6/8] Restarting app services (infra stays up)...'
# shellcheck disable=SC2086
docker compose --profile nuc up -d --no-deps ${APP_SERVICES}
# CrowdSec (row 161), before the edge asks it. Pages load without it, so it never fails a
# deploy. Changed settings (mounted files) need --force-recreate.
CROWDSEC_ARGS=()
if [ -n "${DEPLOYED_SHA}" ] && ! git diff --quiet "${DEPLOYED_SHA}" "${NEW_SHA}" -- deploy/crowdsec 2>/dev/null; then
    CROWDSEC_ARGS=(--force-recreate)
fi
docker compose --profile nuc up -d --no-deps "${CROWDSEC_ARGS[@]}" crowdsec ||
    echo "  WARNING: CrowdSec did not start; pages load without its checks: docker compose --profile nuc logs --tail=50 crowdsec" >&2
./scripts/nuc/crowdsec-rules.sh --install ||
    echo "  WARNING: the daily update of CrowdSec's rules is not on" >&2
# Caddy and the DDNS updater read mounted files that compose cannot see change.
docker compose --profile nuc up -d --no-deps --force-recreate edge
# The photo store: compose recreates it when its image tag changed; a changed
# garage.toml (a mounted file compose cannot see) needs --force-recreate. Before the
# switch nothing uses it yet; after it, this is how a Garage update reaches the NUC.
GARAGE_ARGS=()
if [ -n "${DEPLOYED_SHA}" ] && ! git diff --quiet "${DEPLOYED_SHA}" "${NEW_SHA}" -- deploy/garage/garage.toml 2>/dev/null; then
    GARAGE_ARGS=(--force-recreate)
fi
if ! docker compose --profile nuc up -d --no-deps --wait --wait-timeout 120 "${GARAGE_ARGS[@]}" garage; then
    echo "ERROR: Garage, the photo store, did not become healthy (the app itself was restarted)." >&2
    echo '  Check it: docker compose --profile nuc logs --tail=50 garage' >&2
    exit 1
fi
if [ -f "${DDNS_CONFIG}" ]; then
    docker compose --profile nuc up -d --no-deps --force-recreate cloudflare-ddns
fi
echo '  Services restarted'
# Row 81: the performance collector, started (its database role first) while Grafana
# Cloud is set up, stopped and removed when not. Like the logs collector, it never fails
# a deploy: the apps send in the background and drop what can't be sent. A changed
# config file (mounted, compose can't see it) needs --force-recreate.
TELEMETRY_ARGS=()
if [ -n "${DEPLOYED_SHA}" ] && ! git diff --quiet "${DEPLOYED_SHA}" "${NEW_SHA}" -- deploy/telemetry 2>/dev/null; then
    TELEMETRY_ARGS=(--force-recreate)
fi
telemetry_apply "${TELEMETRY_ARGS[@]}" ||
    echo "  WARNING: the performance collector did not start or stop; check: docker compose --profile telemetry logs --tail=50 telemetry" >&2
# The local AI gateway (row 28): join api and worker to llm-hub's network if it is set up
# and there, and keep the 10-minute timer that re-joins them in step. Never fails a deploy.
./scripts/nuc/llm-gateway-attach.sh --install || true

echo '[7/8] Waiting for readiness...'
ELAPSED=0
until curl -sf --max-time 5 "${HEALTH_URL}" > /dev/null 2>&1; do
    if [ "${ELAPSED}" -ge "${HEALTH_TIMEOUT}" ]; then
        echo "ERROR: Service not healthy after ${HEALTH_TIMEOUT}s." >&2
        echo 'To go back to the previous deploy: sudo ./scripts/nuc/50-rollback.sh' >&2
        exit 1
    fi
    sleep 5
    ELAPSED=$(( ELAPSED + 5 ))
    echo "  Waiting... ${ELAPSED}s"
done
# /readyz answers 200 even when photo storage is down, so ask about storage itself.
STORAGE_WAIT=0
until readyz_storage_ok "${HEALTH_URL}"; do
    if [ "${STORAGE_WAIT}" -ge 30 ]; then
        echo "ERROR: the app is up but photo storage is not (see the line above)." >&2
        echo '  Check the store: docker compose --profile nuc ps; docker compose logs --tail=50 garage' >&2
        echo '  If this deploy caused it: sudo ./scripts/nuc/50-rollback.sh' >&2
        exit 1
    fi
    sleep 5
    STORAGE_WAIT=$(( STORAGE_WAIT + 5 ))
done
echo '  Photo storage: ok'

echo "${NEW_SHA}" > "${DEPLOY_DIR}/last-deployed-sha"
echo "  Recorded deployed SHA: ${NEW_SHA}"

echo '[8/8] Update complete.'
echo "Log: ${LOG_FILE}"

echo ""
echo "Running smoke test against ${HEALTH_URL%/readyz}..."
# Shows why a check failed, and tries once more after a one-off failure (lib/smoke.sh).
if run_smoke "${SMOKE_SCRIPT}" "${HEALTH_URL%/readyz}"; then
    echo "Smoke test passed."
else
    echo "WARNING: Smoke test failed. Check logs or run rollback:"
    echo "  sudo ./scripts/nuc/50-rollback.sh"
    exit 1
fi

# The admin panel (row 62), asked on the NUC's home address: a request to 127.0.0.1
# can arrive from Docker's gateway, which the panel refuses.
LAN_IP="$(pd_lan_ip || true)"
ADMIN_CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://${LAN_IP}:8081/login" || true)"
if [ -z "${LAN_IP}" ] || [ "${ADMIN_CODE}" != 200 ]; then
    echo "WARNING: the admin panel did not answer on :8081 (got ${ADMIN_CODE:-nothing})."
    echo '  Check it: docker compose --profile nuc logs --tail=50 admin'
    exit 1
fi
echo "Admin panel answered on http://${LAN_IP}:8081."
DEPLOY_OK=1
