# SurveyScout: every task is a target here; `make` lists them. People, the git hook and CI all
# run the same targets (L09: one interface for the project's tasks).

PYTHON_SERVICES := src/common src/data-collector src/data-processor src/mcp-service src/api-service
LOCKED_PROJECTS := . $(PYTHON_SERVICES) src/data-versioning
DOCKERFILES := $(wildcard src/*/Dockerfile) Dockerfile.checks

# uv refuses a stale lockfile instead of quietly re-locking it: a lockfile changes only on purpose
export UV_LOCKED := 1

.DEFAULT_GOAL := help
.PHONY: help setup lock run up down logs ps pipeline retrieval-example data-version local local-down verify-memory \
        test test-images fmt fmt-check lint lint-config check-fast check clean

help: ## list the targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# ---- environments ------------------------------------------------------------------------
setup: ## install every environment exactly as its lockfile says, and the git hook
	uv sync --group dev
	@for s in $(PYTHON_SERVICES); do echo "== $$s"; (cd $$s && uv sync) || exit 1; done
	uv run pre-commit install

lock: ## re-lock every project after editing a pyproject.toml (on purpose)
	@for p in $(LOCKED_PROJECTS); do echo "== $$p"; (cd $$p && env -u UV_LOCKED uv lock) || exit 1; done

# ---- the app -----------------------------------------------------------------------------
run: ## build and start everything in the background: the pipeline, then the app (MS2)
	docker compose up --build --detach
	@echo "frontend  http://localhost:3000"
	@echo "api docs  http://localhost:9000/docs"
	@echo "mcp       http://localhost:8080/mcp"
	@echo "follow the pipeline with: make logs"

up: ## the same in the foreground, with every log
	docker compose up --build

down: ## stop and remove the containers and the network; data and named volumes stay
	docker compose down

logs: ## follow every service's log
	docker compose logs --follow

ps: ## which services are up, and which have exited
	docker compose ps --all

pipeline: ## only the data pipeline: collect, then process (the databases start as needed)
	docker compose up --detach --wait postgres chromadb
	docker compose run --rm --build data-collector
	docker compose run --rm --build --no-deps data-processor

retrieval-example: ## run one query through the API and save it as MS2 evidence (starts the stack if needed)
	docker compose run --rm --build retrieval-example

local: ## containerized app using the existing local SQLite/Chroma corpus
	docker compose -f docker-compose.local.yml up --build --detach --wait

local-down: ## stop local containers, preserving data and volumes
	docker compose -f docker-compose.local.yml down

verify-memory: ## bounded paid DeepSeek check, entirely inside its verification container
	docker compose -f docker-compose.local.yml run --rm --build verify-memory

data-version: ## a shell with DVC, the repo and the service account key (docs/data_versioning.md)
	docker compose run --rm data-versioning

# ---- quality (L09) -------------------------------------------------------------------------
test: ## every test suite; hermetic: no network, no keys, no running services
	@for s in $(PYTHON_SERVICES); do echo "== $$s"; (cd $$s && uv run pytest -q -p no:cacheprovider) || exit 1; done
	uv run --group test pytest -q -p no:cacheprovider tests

test-images: ## the same suites inside each service's dev image: only Docker needed (L09)
	@for s in data-collector data-processor mcp-service; do echo "== $$s"; \
		docker build -q --target dev -t surveyscout-$$s-dev -f src/$$s/Dockerfile src >/dev/null && \
		docker run --rm surveyscout-$$s-dev || exit 1; done
	@echo "== api-service"; docker build -q --target dev -t surveyscout-api-service-dev src/api-service >/dev/null && \
		docker run --rm surveyscout-api-service-dev

fmt: ## format the Python code, one way, no arguments
	uv run --group lint ruff format src tests

fmt-check: ## say which files the formatter would change
	uv run --group lint ruff format --check src tests

lint: ## check the code against the rules in pyproject.toml
	uv run --group lint ruff check src tests

lint-config: ## lint the YAML, the pyproject files, the lockfiles and the Dockerfiles
	uv run --group lint yamllint --strict .
	@for p in $(LOCKED_PROJECTS); do uv run --group lint validate-pyproject $$p/pyproject.toml || exit 1; done
	@for p in $(LOCKED_PROJECTS); do (cd $$p && uv lock --check) || exit 1; done
	uv run --group lint hadolint $(DOCKERFILES) src/frontend-app/Dockerfile.dev

check-fast: fmt-check lint lint-config ## what the pre-commit hook runs: fast and hermetic

check: check-fast test ## everything a merge must pass

clean: ## remove caches and coverage files (never data)
	find . -type d \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \) -prune -exec rm -rf {} +
	find . -name .coverage -delete
