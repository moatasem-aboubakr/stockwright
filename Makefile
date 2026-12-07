# Stockwright developer and operator tasks. `make help` lists them.
#
# Python tools run from the uv-managed virtualenv (.venv). On macOS, LightGBM needs an OpenMP runtime: the
# libomp shipped inside torch (tsfm extra) or scikit-learn is put on DYLD_LIBRARY_PATH for test targets.
# Docker targets honour DOCKER (e.g. `make up DOCKER="docker --context colima-p1"`).

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

VENV ?= .venv
PY := $(VENV)/bin/python
UV ?= uv
NPM ?= npm
DOCKER ?= docker
COMPOSE_FILE ?= deploy/docker-compose.yml
COMPOSE := $(DOCKER) compose -f $(COMPOSE_FILE)
PYTEST_ARGS ?=
IMAGE ?= stockwright:local
# Demo user's e-mail for `make seed-demo` (evaluation instances only).
DEMO_EMAIL ?=
WEB_IMAGE ?= stockwright-web:local

SITE_PACKAGES := $(VENV)/lib/python3.12/site-packages
ifeq ($(shell uname -s),Darwin)
OMP_DIR := $(firstword $(wildcard $(CURDIR)/$(SITE_PACKAGES)/torch/lib $(CURDIR)/$(SITE_PACKAGES)/sklearn/.dylibs))
ifneq ($(OMP_DIR),)
ML_ENV := DYLD_LIBRARY_PATH=$(OMP_DIR)
endif
endif
# Backup/restore tests need pg_dump/pg_restore/psql; without them on PATH, run them inside the Postgres container:
#   make test-ops TEST_PG_EXEC="docker exec -i stockwright-pg"
TEST_PG_EXEC ?=
ifneq ($(strip $(TEST_PG_EXEC)),)
OPS_ENV := STOCKWRIGHT_TEST_PG_EXEC="$(TEST_PG_EXEC)"
endif
TEST_ENV := HF_HUB_OFFLINE=1 $(ML_ENV) $(OPS_ENV)

.PHONY: help
help: ## List targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | sort \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# --------------------------------------------------------------------------------------------------------------
# Development
# --------------------------------------------------------------------------------------------------------------
.PHONY: setup
setup: ## Install Python deps from uv.lock (+ web deps if web/ exists) and the git hooks
	$(UV) sync --locked
	@if [ -f web/package-lock.json ]; then (cd web && $(NPM) ci); fi
	@if command -v pre-commit >/dev/null; then pre-commit install; \
		else echo "pre-commit not installed; skipping git hooks (pipx install pre-commit)"; fi

.PHONY: env
env: ## Create deploy/.env and deploy/.env.postgres with fresh secrets (never overwrites)
	$(PY) deploy/generate_env.py

.PHONY: lint
lint: ## ruff check + ruff format --check
	$(VENV)/bin/ruff check .
	$(VENV)/bin/ruff format --check .

.PHONY: format
format: ## Apply ruff fixes and formatting
	$(VENV)/bin/ruff check --fix .
	$(VENV)/bin/ruff format .

.PHONY: typecheck
typecheck: ## mypy --strict on the package and the deploy scripts
	$(VENV)/bin/mypy src deploy/healthcheck.py deploy/generate_env.py

.PHONY: test
test: ## Full Python test suite (needs Postgres for the db tests; see tests/conftest.py)
	$(TEST_ENV) $(PY) -m pytest -m "not tsfm" $(PYTEST_ARGS)

.PHONY: test-ml
test-ml: ## ML library tests
	$(TEST_ENV) $(PY) -m pytest tests/ml -m "not tsfm" $(PYTEST_ARGS)

.PHONY: test-platform
test-platform: ## Web platform tests (Postgres)
	$(TEST_ENV) $(PY) -m pytest tests/platform $(PYTEST_ARGS)

.PHONY: test-ops
test-ops: ## Deployment/operations tests (backup tests need pg tools or TEST_PG_EXEC)
	$(TEST_ENV) $(PY) -m pytest tests/ops $(PYTEST_ARGS)

.PHONY: coverage
coverage: ## Test suite with coverage (XML + terminal)
	$(TEST_ENV) $(PY) -m pytest -m "not tsfm" --cov --cov-report=term-missing:skip-covered --cov-report=xml $(PYTEST_ARGS)

.PHONY: security
security: ## bandit + pip-audit of the locked runtime dependencies
	$(VENV)/bin/bandit -q -r src -ll
	@tmp="$$(mktemp)"; trap 'rm -f "$$tmp"' EXIT; \
		$(UV) export --locked --no-dev --all-extras --no-emit-project --format requirements-txt -o "$$tmp" >/dev/null; \
		$(VENV)/bin/pip-audit --strict --disable-pip -r "$$tmp"

.PHONY: web
web: ## Web app checks: install, typecheck, lint, unit tests, build
	cd web && $(NPM) ci && $(NPM) run typecheck && $(NPM) run lint && $(NPM) test && $(NPM) run build

.PHONY: openapi
openapi: ## Regenerate the OpenAPI document and the web client types (web/src/api/schema.d.ts)
	@if [ -f web/package.json ]; then cd web && STOCKWRIGHT_PYTHON=$(CURDIR)/$(PY) $(NPM) run gen:api; \
		else $(PY) scripts/export_openapi.py openapi.json; fi

# --------------------------------------------------------------------------------------------------------------
# Containers (docker compose; run `make env` first)
# --------------------------------------------------------------------------------------------------------------
.PHONY: image
image: ## Build the API/worker image
	$(DOCKER) build -f deploy/Dockerfile --target runtime -t $(IMAGE) .

.PHONY: image-web
image-web: ## Build the SPA + reverse proxy image
	$(DOCKER) build -f deploy/Dockerfile --target web -t $(WEB_IMAGE) .

.PHONY: config
config: ## Validate the compose file (all profiles)
	$(COMPOSE) --profile demo --profile ops config --quiet

.PHONY: up
up: ## Build and start the stack and wait until healthy (http://localhost:WEB_PORT, default 8080)
	$(COMPOSE) up -d --build --wait

.PHONY: down
down: ## Stop the stack (volumes are kept)
	$(COMPOSE) down

.PHONY: ps
ps: ## Show service status and health
	$(COMPOSE) ps

.PHONY: logs
logs: ## Follow service logs (SERVICE=api to narrow)
	$(COMPOSE) logs -f --tail=200 $(SERVICE)

.PHONY: migrate
migrate: ## Apply database migrations (one-shot migrate service, owner role)
	$(COMPOSE) run --rm migrate

# `compose run SERVICE ARGS` replaces the service's command, so the CLI sub-command is repeated after the service
# name. The password is piped to --password-stdin, so it never appears in a process list or the shell history.
.PHONY: seed-demo
seed-demo: ## Load the demo tenant: make seed-demo DEMO_EMAIL=<e-mail> (password read from the terminal or stdin)
	@test -n "$(DEMO_EMAIL)" || { echo "usage: make seed-demo DEMO_EMAIL=<e-mail> (the password is read from the terminal or stdin)"; exit 2; }
	@if [ -t 0 ]; then read -r -s -p "Password for $(DEMO_EMAIL): " password; echo >&2; \
		else IFS= read -r password; fi; \
		printf '%s\n' "$$password" | $(COMPOSE) --profile demo run --rm -T seed-demo seed-demo --email "$(DEMO_EMAIL)" --password-stdin

.PHONY: backup
backup: ## pg_dump (custom format) + artifact archive into BACKUP_DIR (default deploy/backups)
	$(COMPOSE) --profile ops run --rm backup

.PHONY: restore
restore: ## Restore BACKUP=<timestamp> into the (empty) database; see RUNBOOK before running
	@test -n "$(BACKUP)" || { echo "usage: make restore BACKUP=<timestamp directory name>"; exit 2; }
	$(COMPOSE) --profile ops run --rm restore /backups/$(BACKUP)
