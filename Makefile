# Stockwright developer and operator tasks. `make help` lists them.
#
# Python tools run from the uv-managed virtualenv (.venv). On macOS, LightGBM needs an OpenMP runtime: the
# libomp shipped inside torch (tsfm extra), scikit-learn or Homebrew (`brew install libomp`) is put on
# DYLD_LIBRARY_PATH for the targets that run it. `make setup` stops with instructions when none is present;
# `make setup UV_SYNC_ARGS="--extra tsfm"` installs torch (and the foundation models) instead.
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
UV_SYNC_ARGS ?=
# Directories that may hold libomp.dylib on macOS, in order of preference.
OMP_CANDIDATES := $(CURDIR)/$(SITE_PACKAGES)/torch/lib $(CURDIR)/$(SITE_PACKAGES)/sklearn/.dylibs \
	/opt/homebrew/opt/libomp/lib /usr/local/opt/libomp/lib
ifeq ($(shell uname -s),Darwin)
OMP_DIR := $(patsubst %/libomp.dylib,%,$(firstword $(wildcard $(addsuffix /libomp.dylib,$(OMP_CANDIDATES)))))
ifneq ($(OMP_DIR),)
ML_ENV := DYLD_LIBRARY_PATH=$(OMP_DIR)
else
OMP_MISSING := 1
endif
endif
# Backup/restore tests need pg_dump/pg_restore/psql; without them on PATH, run them inside the Postgres container:
#   make test-ops TEST_PG_EXEC="docker exec -i stockwright-pg"
TEST_PG_EXEC ?=
ifneq ($(strip $(TEST_PG_EXEC)),)
OPS_ENV := STOCKWRIGHT_TEST_PG_EXEC="$(TEST_PG_EXEC)"
endif
TEST_ENV := HF_HUB_OFFLINE=1 $(ML_ENV) $(OPS_ENV)
OMP_HELP := brew install libomp, or make setup UV_SYNC_ARGS="--extra tsfm"
ifdef OMP_MISSING
$(warning libomp not found: LightGBM tests and jobs will fail on macOS ($(OMP_HELP)))
endif

.PHONY: help
help: ## List targets
	@grep -hE '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | sort \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

# --------------------------------------------------------------------------------------------------------------
# Development
# --------------------------------------------------------------------------------------------------------------
.PHONY: setup
setup: ## Install Python deps from uv.lock (+ web deps if web/ exists) and the git hooks
	$(UV) sync --locked $(UV_SYNC_ARGS)
	@if [ "$$(uname -s)" = Darwin ]; then \
		for d in $(OMP_CANDIDATES); do if [ -e "$$d/libomp.dylib" ]; then exit 0; fi; done; \
		echo 'LightGBM needs libomp on macOS and none was found: $(OMP_HELP).' >&2; \
		exit 1; \
	fi
	@if [ -f web/package-lock.json ]; then (cd web && $(NPM) ci); fi
	@if command -v pre-commit >/dev/null; then pre-commit install; \
		else echo "pre-commit not installed; skipping git hooks (pipx install pre-commit)"; fi

.PHONY: env
env: ## Create deploy/.env, .env.postgres and .env.migrate with fresh secrets (never overwrites)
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
ps: ## Show service status and health, including exited one-shot jobs such as migrate
	$(COMPOSE) ps -a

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

# The backup container runs as uid 10001 and writes to BACKUP_DIR on the host. Like compose, backup-dir takes
# BACKUP_DIR from the environment, else from deploy/.env, else ./backups, relative to deploy/ (the compose project
# directory); deploy/.env is read with compose's rules for quoted values and inline ` # comments`. Docker would create a missing directory owned by root, which uid 10001 cannot write on Linux, so the
# directory is prepared (as root) or the fix is printed before the job starts. Docker Desktop and colima (macOS,
# Windows) map file ownership, so there a missing directory is only created.
BACKUP_UID := 10001
COMPOSE_DIR := $(patsubst %/,%,$(dir $(COMPOSE_FILE)))
BACKUP_ENV_FILE ?= $(COMPOSE_DIR)/.env
BACKUP_HOST_OS ?= $(shell uname -s)

.PHONY: backup-dir
backup-dir: ## Create BACKUP_DIR for the backup container (uid 10001), or print the command that does
	@dir="$${BACKUP_DIR:-}"; \
	if [ -z "$$dir" ] && [ -f "$(BACKUP_ENV_FILE)" ]; then \
		raw="$$(sed -n 's/^[[:space:]]*BACKUP_DIR[[:space:]]*=[[:space:]]*//p' "$(BACKUP_ENV_FILE)" | tail -n 1)"; \
		case "$$raw" in \
			\"*) dir=$${raw#\"}; dir=$${dir%%\"*} ;; \
			\'*) dir=$${raw#\'}; dir=$${dir%%\'*} ;; \
			*) dir="$$(printf '%s\n' "$$raw" | sed -e 's/[[:space:]]#.*$$//' -e 's/[[:space:]]*$$//')" ;; \
		esac; \
	fi; \
	dir="$${dir:-./backups}"; \
	case "$$dir" in /*) ;; *) dir="$(COMPOSE_DIR)/$$dir" ;; esac; \
	if [ "$(BACKUP_HOST_OS)" != "Linux" ]; then mkdir -p "$$dir"; exit 0; fi; \
	if [ "$$(id -u)" = "0" ]; then \
		mkdir -p -m 0700 "$$dir"; chown $(BACKUP_UID):$(BACKUP_UID) "$$dir"; exit 0; \
	fi; \
	owner=""; \
	if [ -d "$$dir" ]; then owner="$$(ls -nd "$$dir" | awk '{print $$3}')"; fi; \
	if [ "$$owner" = "$(BACKUP_UID)" ]; then exit 0; fi; \
	if [ -n "$$owner" ]; then problem="is owned by uid $$owner"; else problem="does not exist"; fi; \
	echo "backup directory $$dir $$problem; the backup container runs as uid $(BACKUP_UID) and must own it." >&2; \
	quoted="$$(printf '%q' "$$dir")"; \
	echo "Fix once with: sudo install -d -o $(BACKUP_UID) -g $(BACKUP_UID) -m 0700 $$quoted" >&2; \
	echo "(an existing directory: sudo chown $(BACKUP_UID):$(BACKUP_UID) $$quoted), or run make backup as root." >&2; \
	exit 1

.PHONY: backup
backup: backup-dir ## pg_dump (custom format) + artifact archive into BACKUP_DIR (default deploy/backups)
	$(COMPOSE) --profile ops run --rm backup

# Extra restore.sh options, e.g. RESTORE_ARGS=--no-artifacts for the monthly restore check into a scratch
# database (RUNBOOK §6), which must not extract into the live artifact volume.
RESTORE_ARGS ?=

.PHONY: restore
restore: ## Restore BACKUP=<timestamp> into the (empty) database; see RUNBOOK before running
	@test -n "$(BACKUP)" || { echo "usage: make restore BACKUP=<timestamp directory name> [RESTORE_ARGS=--no-artifacts]"; exit 2; }
	$(COMPOSE) --profile ops run --rm restore /backups/$(BACKUP) $(RESTORE_ARGS)

# --------------------------------------------------------------------------------------------------------------
# Full-stack browser tests (local; needs the Postgres test server, see tests/conftest.py, and Playwright chromium).
# Set STOCKWRIGHT_TEST_DATABASE_URL to a superuser URL to use another server than 127.0.0.1:54329.
# --------------------------------------------------------------------------------------------------------------
E2E_ARGS ?=
.PHONY: e2e-fullstack
e2e-fullstack: ## Throwaway DB + seeded demo + api + worker + SPA, run the fullstack Playwright specs, tear down
	$(TEST_ENV) $(PY) scripts/e2e_stack.py -- $(NPM) --prefix web run e2e -- --project=fullstack $(E2E_ARGS)

.PHONY: screenshots
screenshots: ## Re-shoot docs/screenshots from a throwaway seeded stack, then shrink the PNGs
	STOCKWRIGHT_SCREENSHOT_DIR=$(CURDIR)/docs/screenshots $(TEST_ENV) $(PY) scripts/e2e_stack.py -- \
		$(NPM) --prefix web run e2e -- --project=fullstack screenshots.spec.ts
	$(PY) scripts/e2e_stack.py shrink-png docs/screenshots/*.png

# --------------------------------------------------------------------------------------------------------------
# Performance benchmarks (local; need the Postgres test server, see docs/benchmarks/BENCHMARKS.md). Results go
# to benchmarks/results/<UTC date>/ as JSON; the API benchmark uses port 8130 (benchmarks/config.json).
# --------------------------------------------------------------------------------------------------------------
BENCH_ENV := HF_HUB_OFFLINE=1 $(ML_ENV)

.PHONY: bench
bench: ## Scale, ML micro, job and API latency benchmarks (several minutes; mind the machine's load)
	$(BENCH_ENV) $(PY) -m benchmarks.scale
	$(BENCH_ENV) $(PY) -m benchmarks.ml_micro
	$(BENCH_ENV) $(PY) -m benchmarks.jobs
	$(BENCH_ENV) $(PY) -m benchmarks.api_latency

.PHONY: bench-profile
bench-profile: ## Profile one demo backtest (cProfile) into benchmarks/results/<date>/profile_backtest.json
	$(BENCH_ENV) $(PY) -m benchmarks.profile_backtest
