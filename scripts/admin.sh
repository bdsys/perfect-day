#!/usr/bin/env bash
# Admin CLI wrapper for Perfect Day.
# Usage: ./scripts/admin.sh <command> [options]
#
# Runs scripts/manage.py:
#   - with the local venv when it exists (dev: `make infra` or `make up`), reading
#     DATABASE_URL_SYNC from apps/api/.env;
#   - otherwise inside a one-off API container (the NUC, or a dev machine without a
#     venv), reading DATABASE_URL_SYNC from the container's environment (app.env).
# On the NUC this changes PRODUCTION data. Deletes ask you to type "yes" first.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PYTHON="$REPO_ROOT/apps/api/.venv/bin/python"
MANAGE="$REPO_ROOT/scripts/manage.py"

if [[ -x "$VENV_PYTHON" ]]; then
    exec "$VENV_PYTHON" "$MANAGE" "$@"
fi

# `llm …` (row 28) runs inside the RUNNING api container: that one is joined to llm-hub's
# gateway network by scripts/nuc/llm-gateway-attach.sh, and a one-off container is not.
if [[ "${1:-}" == llm ]]; then
    API=perfect-day-api-1
    if [[ "$(docker inspect -f '{{.State.Running}}' "$API" 2>/dev/null)" != true ]]; then
        echo "ERROR: $API is not running; start the stack (or deploy) first." >&2
        exit 1
    fi
    docker cp "$MANAGE" "$API:/tmp/pd-manage.py" >/dev/null
    rc=0
    docker exec "$API" env PYTHONPATH=/app python /tmp/pd-manage.py "$@" || rc=$?
    docker exec -u 0 "$API" rm -f /tmp/pd-manage.py || true  # docker cp wrote it as root; /tmp is sticky
    exit "$rc"
fi

# `firewall …` (row 161) reads the logs database, whose address only the running admin
# container has.
if [[ "${1:-}" == firewall ]]; then
    shift
    exec docker exec perfect-day-admin-1 python -m app.admin.firewall "$@"
fi

# The API image holds apps/api at /app but not scripts/, so mount scripts/ read-only.
# --no-deps: never start or recreate Postgres and friends for an admin command.
exec docker compose -f "$REPO_ROOT/docker-compose.yml" run --rm --no-deps \
    -v "$REPO_ROOT/scripts:/scripts:ro" -e PYTHONPATH=/app \
    api python /scripts/manage.py "$@"
