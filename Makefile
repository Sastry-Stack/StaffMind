.PHONY: help setup up down destroy ps logs stack stack-down migrate seed seed-demo wipe-demo wipe-pipeline reset-db api web worker beat test lint audit-tenancy enforce clean

PYTHON  ?= python3
VENV    ?= .venv
COMPOSE := docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.override.yml
APP     := $(COMPOSE) --profile app
API_PORT ?= 8700
WEB_PORT ?= 8701
ORG_SLUG ?= pinacca

help:
	@echo "setup           create .venv, install backend and frontend dependencies"
	@echo "up / down       start / stop infrastructure containers (db, redis, search, storage)"
	@echo "stack           build and start everything in Docker"
	@echo "migrate         apply database migrations"
	@echo "seed            load development data"
	@echo "api / web       run the API / the web app on the host with hot reload"
	@echo "worker / beat   run Celery worker / scheduler on the host"
	@echo "test            backend tests"
	@echo "lint            ruff, mypy, eslint, tsc"
	@echo "audit-tenancy   tenant-isolation lint"
	@echo "wipe-demo | wipe-pipeline | reset-db   data cleanup (ORG_SLUG=$(ORG_SLUG))"

setup:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --quiet --upgrade pip
	$(VENV)/bin/pip install --quiet -e "backend[dev]"
	cd frontend && npm install --silent

up:
	$(COMPOSE) up -d

down:
	$(COMPOSE) down

destroy:
	$(COMPOSE) down -v

ps:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100

stack:
	@test -f backend/.env || { echo "backend/.env missing: cp backend/.env.example backend/.env"; exit 2; }
	$(APP) build
	$(APP) up -d

stack-down:
	$(APP) down

migrate:
	cd backend && alembic upgrade head

seed:
	cd backend && python scripts/seed_dev_data.py

seed-demo:
	cd backend && python scripts/seed_demo_data.py

wipe-demo:
	$(APP) run --rm api python scripts/wipe_data.py --mode=demo --org-slug=$(ORG_SLUG) $${FORCE:+--force}

wipe-pipeline:
	$(APP) run --rm api python scripts/wipe_data.py --mode=pipeline --org-slug=$(ORG_SLUG) $${FORCE:+--force}

reset-db:
	$(APP) run --rm api python scripts/wipe_data.py --mode=full --org-slug=$(ORG_SLUG) $${FORCE:+--force}

api:
	cd backend && uvicorn src.main:app --reload --host 0.0.0.0 --port $(API_PORT)

web:
	cd frontend && npm run dev -- --port $(WEB_PORT)

worker:
	cd backend && celery -A src.jobs.celery_app worker --loglevel=info

beat:
	cd backend && celery -A src.jobs.celery_app beat --loglevel=info

test:
	cd backend && pytest -v --cov=src --cov-report=term-missing

lint:
	cd backend && ruff check src tests scripts && ruff format --check src tests scripts && mypy src
	cd frontend && npm run lint && npm run type-check

audit-tenancy:
	cd backend && python scripts/audit_tenancy.py

enforce:
	cd backend && python scripts/enforce_guardrails.py

clean:
	cd frontend && rm -rf dist .vite node_modules/.cache
