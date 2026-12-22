.PHONY: nuke-dev up down infra api worker beat web migrate lint typecheck \
        test test-web test-scripts test-fast test-all test-e2e test-live test-smoke test-coverage \
        web-e2e-install bootstrap lock lock-upgrade

API_DIR  := apps/api
WEB_DIR  := apps/web
PYTEST   := $(API_DIR)/.venv/bin/pytest
VENV_BIN := $(API_DIR)/.venv/bin

# ---------------------------------------------------------------------------
# Python dependency locks
# ---------------------------------------------------------------------------
# apps/api/requirements.lock (runtime) and requirements-dev.lock (runtime +
# dev tools) pin every package, with hashes. Docker and CI install from them,
# so a build never picks up a new library version on its own.
# Resolved inside python:3.12-slim, the same Python as the API image and CI.
#   make lock          after editing pyproject.toml; keeps every other pin
#   make lock-upgrade  move everything to the newest allowed versions
# Run `make test-all` before committing a changed lock.
PIP_TOOLS := pip-tools==7.6.2
LOCK_CMD = docker run --rm -v $(CURDIR)/$(API_DIR):/src -w /src python:3.12-slim sh -c '\
	pip install -q --root-user-action=ignore $(PIP_TOOLS) && \
	pip-compile -q --generate-hashes --allow-unsafe --strip-extras $(1) \
	  -o requirements.lock pyproject.toml && \
	pip-compile -q --generate-hashes --allow-unsafe --strip-extras $(1) \
	  --extra dev -c requirements.lock -o requirements-dev.lock pyproject.toml && \
	chown $(shell id -u):$(shell id -g) requirements.lock requirements-dev.lock'

lock:
	$(call LOCK_CMD,)

lock-upgrade:
	$(call LOCK_CMD,--upgrade)

# ---------------------------------------------------------------------------
# Stack lifecycle
# ---------------------------------------------------------------------------

# Option A: run everything in Docker (no hot-reload)
up:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml --profile dev up -d --build

down:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml --profile dev down

# Wipe the local dev stack (containers, volumes, e2e scratch folders; never images).
# Refuses on the NUC and asks you to type "nuke". See scripts/nuke-dev.sh.
nuke-dev:
	./scripts/nuke-dev.sh

logs:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml --profile dev logs -f

# Option B: infra in Docker + app processes locally (hot-reload dev)
#   Step 1: make infra          — start postgres, redis, garage only
#   Step 2 (separate terminals):
#     make api    — FastAPI with --reload on :8000
#     make worker — Celery worker
#     make beat   — Celery beat scheduler
#     make web    — Next.js dev server on :3000
infra:
	docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --wait postgres redis garage

# Run app processes locally (use after `make infra`, not after `make up`)
api:
	cd $(API_DIR) && $(CURDIR)/$(VENV_BIN)/uvicorn app.main:app --reload --port 8000

worker:
	cd $(API_DIR) && $(CURDIR)/$(VENV_BIN)/celery -A app.workers.celery_app worker --loglevel=info --concurrency=2

beat:
	cd $(API_DIR) && $(CURDIR)/$(VENV_BIN)/celery -A app.workers.celery_app beat --loglevel=info

web:
	cd $(WEB_DIR) && npm run dev

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

migrate:
	cd $(API_DIR) && $(CURDIR)/$(VENV_BIN)/alembic upgrade head

migrate-down:
	cd $(API_DIR) && $(CURDIR)/$(VENV_BIN)/alembic downgrade -1

# ---------------------------------------------------------------------------
# Code quality
# ---------------------------------------------------------------------------

lint:
	cd $(API_DIR) && $(CURDIR)/$(VENV_BIN)/ruff check app tests
	cd $(WEB_DIR) && npx eslint src --max-warnings 0

typecheck:
	cd $(API_DIR) && $(CURDIR)/$(VENV_BIN)/mypy app
	cd $(WEB_DIR) && npx tsc --noEmit

format:
	cd $(API_DIR) && $(CURDIR)/$(VENV_BIN)/ruff format app tests

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

test-fast:
	cd $(API_DIR) && $(CURDIR)/$(PYTEST) tests/unit -q

# API tests run in TEST_WORKERS processes, each with its own Postgres, Redis and Garage;
# a file's tests stay together, in order. Low on memory, or another run going on?
#   make test TEST_WORKERS=2     (0 = no parallel workers)
TEST_WORKERS ?= 4

test:
	cd $(API_DIR) && $(CURDIR)/$(PYTEST) tests/unit tests/integration -q -n $(TEST_WORKERS) --dist loadfile

# Shell tests for the NUC scripts (no root; the Fluent Bit ones run Docker). Part of test-all and CI's Lint job.
# Several at a time: scripts/run-script-tests.sh (SCRIPT_TEST_JOBS=1 for one at a time).
test-scripts:
	./scripts/run-script-tests.sh scripts/nuc/tests scripts/tests

# Web unit tests (Jest). Part of test-all and of CI's Web build job.
# Four workers: Jest's default (one per processor thread) took 4.9 GB on the 8 GB dev PC and
# was no faster than four, which took 1.9 GB (row 130).
test-web:
	cd $(WEB_DIR) && npx jest --ci --maxWorkers=4

# Run lint → typecheck → API unit+integration → web unit → e2e in fail-fast order.
# Excludes test-live (real API cost) and smoke-test.sh (needs a running stack).
test-all:
	@echo "TIP: First time on Linux/WSL? See the 'Linux / WSL one-time setup' section in README.md."
	@echo "TIP: Before the app is usable locally, run: make bootstrap  (or manually: make migrate)"
	@$(MAKE) lint
	@$(MAKE) test-scripts
	@$(MAKE) typecheck
	@$(MAKE) test
	@$(MAKE) test-web
	@$(MAKE) test-e2e
	@echo ""
	@echo "All checks passed."
	@echo "Note: 'make test-live' and 'make test-smoke' are not included here."
	@echo "See docs/local-dev.md for when to use them."

test-coverage:
	cd $(API_DIR) && $(CURDIR)/$(PYTEST) tests/unit tests/integration \
	  --cov=app --cov-report=term-missing --cov-report=html:htmlcov -q

test-e2e:
	docker compose -f docker-compose.yml -f docker-compose.test.yml build api web
	docker compose -f docker-compose.yml -f docker-compose.test.yml up -d
	./scripts/wait-for-healthy.sh http://localhost:8000/readyz 60
	./scripts/wait-for-healthy.sh http://localhost:3000 90
	./scripts/wait-for-healthy.sh http://localhost:3000/login 90
	cd $(API_DIR) && DATABASE_URL_SYNC=postgresql://perfectday:perfectday@localhost:5432/perfectday_test \
	  $(CURDIR)/$(VENV_BIN)/alembic upgrade head
	$(MAKE) web-e2e-install
	cd $(WEB_DIR) && CI=1 npx playwright test
	docker compose -f docker-compose.yml -f docker-compose.test.yml down -v

web-e2e-install:
	@if [ "$$(uname)" = "Linux" ]; then \
	  echo "Linux detected — using system Chrome, skipping Playwright browser download."; \
	else \
	  cd $(WEB_DIR) && npx playwright install chromium; \
	fi

test-live:
	@echo "Runs live LLM golden tests — never in CI. Requires ANTHROPIC_API_KEY (and optionally GEMINI_API_KEY)."
	cd $(API_DIR) && \
	  ANTHROPIC_API_KEY=$$(grep '^ANTHROPIC_API_KEY=' .env | cut -d= -f2-) \
	  GEMINI_API_KEY=$$(grep '^GEMINI_API_KEY=' .env | cut -d= -f2-) \
	  ANTHROPIC_BASE_URL=https://api.anthropic.com \
	  $(CURDIR)/$(PYTEST) tests/integration/test_llm_live.py -q -m live

# Curl-based API smoke test against a running stack (default: http://localhost:8000).
# Override with: make test-smoke BASE=http://example.com
test-smoke:
	@# `make up` returns once containers start, before the API is listening.
	./scripts/wait-for-healthy.sh $(or $(BASE),http://localhost:8000)/readyz 90
	./scripts/smoke-test.sh $(BASE)

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

bootstrap:
	./scripts/bootstrap-local.sh
