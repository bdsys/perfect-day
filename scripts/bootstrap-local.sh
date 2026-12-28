#!/usr/bin/env bash
# bootstrap-local.sh — one-command local dev setup
# Idempotent: safe to re-run.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_DIR="${REPO_ROOT}/apps/api"
WEB_DIR="${REPO_ROOT}/apps/web"

echo "=== Perfect Day — Local Bootstrap ==="
echo "Repo: ${REPO_ROOT}"

# ---- 1. Create .env from example if missing ----
if [ ! -f "${API_DIR}/.env" ]; then
  echo "→ Creating ${API_DIR}/.env from .env.example"
  cp "${API_DIR}/.env.example" "${API_DIR}/.env"
  echo "→ Generating secrets..."
  SECRETS=$(bash "${REPO_ROOT}/scripts/gen-secrets.sh")
  # Inject generated secrets into .env (replace placeholder values)
  while IFS='=' read -r key value; do
    [[ "$key" =~ ^#.*$ || -z "$key" ]] && continue
    # Only replace keys that exist in .env
    if grep -q "^${key}=" "${API_DIR}/.env"; then
      sed -i.bak "s|^${key}=.*|${key}=${value}|" "${API_DIR}/.env"
    fi
  done <<< "$SECRETS"
  rm -f "${API_DIR}/.env.bak"
  echo "✓ .env created. Edit ${API_DIR}/.env to add GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, ANTHROPIC_API_KEY."
else
  echo "✓ .env already exists — skipping creation"
fi

# ---- 2. Start infrastructure ----
echo "→ Starting postgres, redis, garage (waiting until healthy)..."
# Garage creates the photos bucket itself (--default-bucket), so nothing to seed.
docker compose -f "${REPO_ROOT}/docker-compose.yml" -f "${REPO_ROOT}/docker-compose.dev.yml" \
  up -d --wait postgres redis garage
echo "→ Waiting for postgres..."
# Postgres via pg_isready
for i in $(seq 1 20); do
  docker compose -f "${REPO_ROOT}/docker-compose.yml" exec -T postgres \
    pg_isready -U perfectday > /dev/null 2>&1 && break
  sleep 3
done

# ---- 4. Python env + migrations ----
# Same Python (3.14) and same hashed lock as CI and the production image. Not 3.14.0-3.14.4:
# see requires-python in apps/api/pyproject.toml.
PY_WANTED='>=3.14.5,<3.15'
if ! command -v uv &>/dev/null; then
  echo "uv is required: https://docs.astral.sh/uv/getting-started/installation/"
  exit 1
fi
if [ -d "${API_DIR}/.venv" ] && \
   ! "${API_DIR}/.venv/bin/python" -c \
     'import sys; sys.exit(not (3, 14, 5) <= sys.version_info[:3] < (3, 15))' 2>/dev/null; then
  echo "→ Removing .venv (not Python ${PY_WANTED})..."
  rm -rf "${API_DIR}/.venv"
fi
echo "→ Installing Python 3.14 deps from requirements-dev.lock..."
(
  cd "${API_DIR}"
  # The check above removed any venv with another Python, so a .venv still here is a good
  # one: keep it. (`uv venv` refuses an existing venv when no terminal is attached.)
  if [ ! -d .venv ]; then
    uv venv --python "${PY_WANTED}" .venv
  fi
  uv pip sync --python .venv/bin/python requirements-dev.lock
  uv pip install --python .venv/bin/python --no-deps -e .
)

echo "→ Running Alembic migrations..."
cd "${API_DIR}" && .venv/bin/alembic upgrade head
cd "${REPO_ROOT}"

# ---- 5. Node / pnpm ----
if command -v pnpm &>/dev/null; then
  echo "→ Installing Node deps (pnpm)..."
  pnpm install --dir "${REPO_ROOT}"
else
  echo "→ pnpm not found, using npm..."
  npm install --prefix "${WEB_DIR}"
fi

# ---- 6. Playwright browsers ----
if [ "$(uname)" = "Linux" ]; then
  echo "→ Linux detected — using system Chrome, skipping Playwright browser download."
  echo "✓ Playwright browsers ready (system Chrome)"
else
  echo "→ Installing Playwright browsers (chromium)..."
  cd "${WEB_DIR}" && npx playwright install chromium
  cd "${REPO_ROOT}"
  echo "✓ Playwright browsers ready"
fi

echo ""
echo "=== Bootstrap complete ==="
echo "  make up        — start all Docker services"
echo "  make api       — run FastAPI locally (hot-reload)"
echo "  make worker    — run Celery worker"
echo "  make web       — run Next.js dev server"
echo "  make test-fast — unit tests"
echo "  make test      — unit + integration"
echo ""
echo "Edit ${API_DIR}/.env to add your API keys before running the stack."
