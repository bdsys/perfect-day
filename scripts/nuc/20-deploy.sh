#!/usr/bin/env bash
# scripts/nuc/20-deploy.sh — First deploy (or full redeploy) to the NUC
# Run on the NUC as: sudo ./scripts/nuc/20-deploy.sh [--clean]
#   --clean  Wipe all Docker volumes before deploying (required after re-running 10-secrets.sh,
#            or after a partial teardown). Covers --profile nuc AND --profile dev so pgadmin
#            containers from stray dev invocations don't block the volume wipe.
#            The wipe runs AFTER git pull so compose sees the current YAML.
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

CLEAN=false
for arg in "$@"; do
    case "$arg" in
        --clean) CLEAN=true ;;
        *) echo "Unknown argument: $arg" >&2; exit 1 ;;
    esac
done

REPO_URL="git@github.com:bdsys/perfect-day.git"
DEPLOY_DIR="/opt/perfect-day"
ENV_FILE="/etc/perfect-day/app.env"
HEALTH_URL="https://perfectday-api.andrewlass.com/readyz"
HEALTH_TIMEOUT=90

LOG_DIR=/var/log/perfect-day
LOG_FILE="${LOG_DIR}/deploy-$(date +%Y%m%d-%H%M%S).log"

mkdir -p "${LOG_DIR}"
exec > >(tee -a "${LOG_FILE}") 2>&1

echo "=== Perfect Day First Deploy ==="
echo "Deploy dir: ${DEPLOY_DIR}"
echo "Date: $(date)"
echo ""

echo '[1/8] Cloning or updating repository...'
# /opt/perfect-day is owned by perfectday:docker (per 00-bootstrap.sh) but this
# script runs as root. Tell git the directory is safe to avoid "dubious ownership".
git config --global --add safe.directory "${DEPLOY_DIR}"
if [ -d "${DEPLOY_DIR}/.git" ]; then
    cd "${DEPLOY_DIR}"
    git pull --ff-only
    echo '  Updated existing repo'
else
    if ! git clone "${REPO_URL}" "${DEPLOY_DIR}"; then
        echo "" >&2
        echo "ERROR: git clone failed." >&2
        echo "Ensure a deploy key is installed at /root/.ssh/id_ed25519 and its" >&2
        echo "public key is added to the repository as a deploy key on GitHub." >&2
        exit 1
    fi
    cd "${DEPLOY_DIR}"
    echo '  Cloned fresh repo'
fi

# ── --clean: wipe all volumes AFTER git pull so compose has the current YAML ──
# This must run before the secrets symlink and before pulling/building images,
# because Postgres only honors POSTGRES_PASSWORD on first init — if the data
# volume survives a secrets regeneration the passwords drift and auth fails.
if [ "${CLEAN}" = true ]; then
    echo '[2/8] Wiping Docker volumes (--clean)...'
    echo '  WARNING: Wiping all perfect-day_* volumes. Postgres data will be lost.'
    cd "${DEPLOY_DIR}"

    # Stop containers across BOTH profiles: --profile nuc (api, worker, beat, web, edge, ddns)
    # and --profile dev (pgadmin) — pgadmin is dev-only but gets left running when the NUC
    # was accidentally brought up with `make up` or `docker compose up` without --profile nuc.
    # Row 81: the performance collector has its own profile, which `down` leaves running on
    # the compose network: removed first, by its compose labels.
    if [ -f scripts/nuc/lib/telemetry.sh ]; then
        (source scripts/nuc/lib/telemetry.sh && telemetry_collector_remove) || true
    fi
    docker compose --profile nuc --profile dev down -v --remove-orphans 2>/dev/null || true

    # Backstop: kill any container still holding a reference to a perfect-day_* volume
    # (e.g. a container started with `docker run` outside of compose).
    for vol in $(docker volume ls --format '{{.Name}}' | grep '^perfect-day_' || true); do
        container_ids=$(docker ps -a --filter volume="${vol}" --format '{{.ID}}' || true)
        if [ -n "${container_ids}" ]; then
            echo "  Force-removing container(s) still holding ${vol}: ${container_ids}"
            echo "${container_ids}" | xargs -r docker rm -f
        fi
    done

    # Now every volume referencing container is gone — remove the volumes.
    vols=$(docker volume ls --format '{{.Name}}' | grep '^perfect-day_' || true)
    if [ -n "${vols}" ]; then
        echo "${vols}" | xargs docker volume rm
        echo "  Volumes removed: $(echo "${vols}" | tr '\n' ' ')"
    else
        echo "  No perfect-day_* volumes found (already clean)."
    fi
else
    echo '[2/8] Skipping volume wipe (no --clean flag).'
fi

echo '[3/8] Linking secrets file...'
if [ ! -f "${ENV_FILE}" ]; then
    echo "ERROR: ${ENV_FILE} not found. Run scripts/nuc/10-secrets.sh first." >&2
    exit 1
fi
# Compose reads ./.env for ${VAR} interpolation (postgres creds, the storage settings);
# api/worker/beat services consume ./apps/api/.env via env_file. Symlink both
# to the same source-of-truth secrets file.
ln -sf "${ENV_FILE}" "${DEPLOY_DIR}/.env"
mkdir -p "${DEPLOY_DIR}/apps/api"
ln -sf "${ENV_FILE}" "${DEPLOY_DIR}/apps/api/.env"
echo "  Linked ${ENV_FILE} -> ${DEPLOY_DIR}/.env"
echo "  Linked ${ENV_FILE} -> ${DEPLOY_DIR}/apps/api/.env"

echo '[4/8] Rendering Caddyfile from template...'
FORTIGATE_LAN_IP=$(grep -E '^FORTIGATE_LAN_IP=' "${DEPLOY_DIR}/.env" | cut -d= -f2-)
export FORTIGATE_LAN_IP
"${DEPLOY_DIR}/scripts/nuc/render-caddyfile.sh"

echo '[5/8] Building app images...'
cd "${DEPLOY_DIR}"
# The app services have `build:` and no registry image, so they are always built here
# (CI-built images pulled from a registry are planned: PoC 25.4, finding P-2).
docker compose --profile nuc build api worker beat web
docker compose --profile nuc pull edge

echo '[6/8] Running Alembic migrations...'
docker compose --profile nuc run --rm api alembic upgrade head
echo '  Migrations complete'
# Row 115: the logs database, before Fluent Bit starts with the rest below.
# shellcheck source=lib/logs-db.sh
source "${DEPLOY_DIR}/scripts/nuc/lib/logs-db.sh"
pd_logs_db_setup
echo '  Logs database ready'

echo '[7/8] Starting all services...'
docker compose --profile nuc up -d
echo '  Services started'

# Garage creates the photos bucket itself (--default-bucket): nothing to seed.

echo '[8/8] Waiting for readiness...'
ELAPSED=0
until curl -sf --max-time 5 "${HEALTH_URL}" > /dev/null 2>&1; do
    if [ "${ELAPSED}" -ge "${HEALTH_TIMEOUT}" ]; then
        echo "ERROR: Service not healthy after ${HEALTH_TIMEOUT}s" >&2
        docker compose logs --tail=50
        exit 1
    fi
    sleep 5
    ELAPSED=$(( ELAPSED + 5 ))
    echo "  Waiting... ${ELAPSED}s"
done

SHA=$(git rev-parse --short HEAD)
echo "${SHA}" > "${DEPLOY_DIR}/last-deployed-sha"

# Re-enable systemd so the stack auto-starts on next NUC reboot.
# We only `enable`, not `start` — services are already running from the compose up above.
if systemctl list-unit-files 2>/dev/null | grep -q '^perfect-day\.service'; then
    systemctl enable perfect-day.service >/dev/null 2>&1 || true
    echo '  Systemd perfect-day.service re-enabled (auto-start on reboot).'
fi

echo ''
echo '╔══════════════════════════════════════════════════════════════════╗'
echo "║  Deploy complete: sha-${SHA}"
echo '╚══════════════════════════════════════════════════════════════════╝'
echo "Log: ${LOG_FILE}"
