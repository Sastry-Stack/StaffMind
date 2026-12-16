# StaffMind — Makefile
#
# All host-side ports live in the 87xx range so a dev box running several
# projects never collides on Postgres 5432 / Redis 6379 / Vite 5173 / etc.
# See docker-compose.yml header for the full port map.
#
#   8700  FastAPI API           (make run-api)
#   8701  Vite frontend         (make run-frontend)
#   8710  Postgres
#   8711  Redis
#   8712  NATS client
#   8713  NATS monitoring
#   8714  Meilisearch
#   8715  MinIO API
#   8716  MinIO console
#
# Every host port is overridable via env, e.g.  POSTGRES_PORT=5432 make up.
# Container-internal ports stay at the service defaults.
.PHONY: help \
        setup doctor install \
        up down ps logs restart destroy status \
        up-all up-infra down-all build-images rebuild \
        api-logs worker-logs beat-logs frontend-logs api-shell \
        db-shell redis-shell nats-info meili-info \
        migrate migrate-down migrate-docker seed-docker seed-demo \
        seed-demo-docker seed-realistic seed-realistic-docker \
        wipe-demo wipe-pipeline reset-db db-summary \
        run-api run-frontend run-worker run-beat \
        test lint type audit-tenancy counts enforce harden check \
        seed-dev clean

# Python interpreter to use for venv creation. Override with:
#   make setup PYTHON=python3.12
PYTHON ?= python3
VENV ?= .venv

# Standardised host ports — override on the command line if you must.
API_PORT      ?= 8700
FRONTEND_PORT ?= 8701
POSTGRES_PORT ?= 8710
REDIS_PORT    ?= 8711

help:
	@echo "StaffMind — common commands"
	@echo ""
	@echo "─── First-time setup ───────────────────────────────────────────────"
	@echo "  setup            Create .venv + install backend + frontend deps"
	@echo "  doctor           Diagnose the local toolchain (Python, npm, docker)"
	@echo "  install          Install backend + frontend deps (venv already active)"
	@echo ""
	@echo "─── Docker — infra only (host runs the app, hot-reload) ────────────"
	@echo "  up               docker compose up -d  +  show status"
	@echo "  down             docker compose down (app continues on host)"
	@echo "  ps               Container status + port mappings"
	@echo "  logs             Tail logs from all containers (Ctrl-C to exit)"
	@echo "  restart          down + up (preserves volumes)"
	@echo "  destroy          down -v  (DELETES Postgres/Redis/Meili volumes)"
	@echo "  status           Health-check across every container"
	@echo "  db-shell         psql into the dev Postgres"
	@echo "  redis-shell      redis-cli into the dev Redis"
	@echo "  nats-info        NATS server info"
	@echo "  meili-info       Meilisearch health + indexes"
	@echo ""
	@echo "─── Docker — full stack (api + frontend + worker + beat in containers) ──"
	@echo "  up-all           Build images + start infra + app (--profile app)"
	@echo "  up-infra         Alias for 'up' (infra only)"
	@echo "  down-all         Stop & remove ALL containers (infra + app)"
	@echo "  build-images     docker compose build (api + frontend)"
	@echo "  rebuild          Rebuild images + recreate app containers (no volume loss)"
	@echo "  migrate-docker   Run alembic upgrade head inside the api image"
	@echo "  seed-docker      Run seed_dev_data.py inside the api image"
	@echo "  api-logs         tail -f the pinacca-api container"
	@echo "  worker-logs      tail -f the pinacca-worker container"
	@echo "  beat-logs        tail -f the pinacca-beat container"
	@echo "  frontend-logs    tail -f the pinacca-frontend (nginx) container"
	@echo "  api-shell        Shell into the running api container"
	@echo ""
	@echo "─── App processes ──────────────────────────────────────────────────"
	@echo "  run-api          Run FastAPI on :$(API_PORT) with reload"
	@echo "  run-frontend     Run Vite dev server on :$(FRONTEND_PORT)"
	@echo "  run-worker       Run Celery worker"
	@echo "  run-beat         Run Celery beat (scheduled jobs)"
	@echo ""
	@echo "─── DB ──────────────────────────────────────────────────────────────"
	@echo "  migrate          Alembic upgrade head"
	@echo "  migrate-down     Round-trip: downgrade base → upgrade head (CI gate)"
	@echo "  seed-dev         Seed foundation (org + regions + service offerings) on host"
	@echo "  seed-demo        Seed rich demo (users + accounts + opps + ...) on host"
	@echo "  seed-demo-docker Same demo seed, inside the api container"
	@echo "  seed-realistic   Realistic Pinacca seed (real persona names + accounts)"
	@echo "  seed-realistic-docker  Same realistic seed, inside the api container"
	@echo "  db-summary       Show row counts for every table"
	@echo "  wipe-demo        Delete only demo-seeded rows (keeps foundation + your data)"
	@echo "  wipe-pipeline    Wipe transactional rows; keep foundation + admin users"
	@echo "  reset-db         TRUNCATE every tenant table (you re-seed afterwards)"
	@echo ""
	@echo "  Add FORCE=1 to wipe-* / reset-db to skip the confirmation prompt."
	@echo ""
	@echo "─── Quality gates ──────────────────────────────────────────────────"
	@echo "  test             pytest with coverage"
	@echo "  lint             ruff + mypy + frontend eslint"
	@echo "  audit-tenancy    Iron Rule 4 lint (org_id explicit in every query)"
	@echo "  enforce          CLAUDE.md mechanical gates — the binding check"
	@echo "  check            Alias for enforce"
	@echo "  harden           Production-hardening skill on staged diff"
	@echo ""
	@echo "─── Cleanup ─────────────────────────────────────────────────────────"
	@echo "  clean            Remove caches and build artifacts"
	@echo ""
	@echo "Typical first-run:  make setup → source $(VENV)/bin/activate → make up → make migrate → make seed-dev → make run-api"

# ─── Setup / doctor ──────────────────────────────────────────────────────────

setup:
	@echo "─── StaffMind setup ───────────────────────────────────────────"
	@echo "Python interpreter: $$($(PYTHON) --version)"
	@$(PYTHON) -c "import sys; assert sys.version_info >= (3, 12), \
		'Python >= 3.12 required (got ' + '.'.join(map(str, sys.version_info[:3])) + ')'" \
		|| { echo "❌ Python >= 3.12 required. Install via brew install python@3.12."; exit 2; }
	@if [ ! -d "$(VENV)" ]; then \
		echo "Creating venv at $(VENV)/ ..."; \
		$(PYTHON) -m venv $(VENV); \
	else \
		echo "Reusing existing venv at $(VENV)/"; \
	fi
	@echo ""
	@echo "Installing backend deps (this takes ~30s on first run)..."
	@$(VENV)/bin/pip install --quiet --upgrade pip
	@$(VENV)/bin/pip install --quiet -e ".[dev]"
	@echo ""
	@if [ -d frontend ] && command -v npm >/dev/null 2>&1; then \
		echo "Installing frontend deps..."; \
		cd frontend && npm install --silent; \
	fi
	@echo ""
	@echo "✅ Setup complete."
	@echo ""
	@echo "Now activate the venv and run the gate:"
	@echo "    source $(VENV)/bin/activate"
	@echo "    make enforce"

doctor:
	@echo "─── StaffMind doctor ──────────────────────────────────────────"
	@echo "Working dir:      $$(pwd)"
	@echo "Python (default): $$($(PYTHON) --version 2>&1)  ($$($(PYTHON) -c 'import sys; print(sys.executable)'))"
	@$(PYTHON) -c "import sys; in_venv = sys.prefix != sys.base_prefix; print('In a venv:        '+('YES — '+sys.prefix if in_venv else 'NO — using system python'))"
	@echo ""
	@echo "── Python 3.12+ interpreters found on this machine ──"
	@for p in python3.13 python3.12 \
	         /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 \
	         /usr/local/bin/python3.13 /usr/local/bin/python3.12; do \
		if command -v $$p >/dev/null 2>&1; then \
			path=$$(command -v $$p); ver=$$($$p --version 2>&1); \
			echo "  ✅ $$ver        $$path"; \
		fi; \
	done; \
	if ! command -v python3.12 >/dev/null 2>&1 && ! command -v python3.13 >/dev/null 2>&1 && \
	   [ ! -x /opt/homebrew/bin/python3.12 ] && [ ! -x /opt/homebrew/bin/python3.13 ] && \
	   [ ! -x /usr/local/bin/python3.12 ] && [ ! -x /usr/local/bin/python3.13 ]; then \
		echo "  ❌ none found. Install: brew install python@3.12"; \
	fi
	@echo ""
	@echo "── Backend deps (against $(PYTHON)) ──"
	@echo "pytest:           $$($(PYTHON) -c 'import pytest; print(pytest.__version__)' 2>/dev/null || echo 'NOT INSTALLED')"
	@echo "sqlalchemy:       $$($(PYTHON) -c 'import sqlalchemy; print(sqlalchemy.__version__)' 2>/dev/null || echo 'NOT INSTALLED')"
	@echo "fastapi:          $$($(PYTHON) -c 'import fastapi; print(fastapi.__version__)' 2>/dev/null || echo 'NOT INSTALLED')"
	@echo "alembic:          $$($(PYTHON) -c 'import alembic; print(alembic.__version__)' 2>/dev/null || echo 'NOT INSTALLED')"
	@echo "celery:           $$($(PYTHON) -c 'import celery; print(celery.__version__)' 2>/dev/null || echo 'NOT INSTALLED')"
	@echo ""
	@echo "── Frontend / infra ──"
	@echo "node:             $$(node --version 2>/dev/null || echo 'NOT INSTALLED')"
	@echo "npm:              $$(npm --version 2>/dev/null || echo 'NOT INSTALLED')"
	@echo "docker:           $$(docker --version 2>/dev/null || echo 'NOT INSTALLED')"
	@echo "docker compose:   $$(docker compose version 2>/dev/null || echo 'NOT INSTALLED')"
	@echo ""
	@echo "── Standardised host ports (87xx) ──"
	@echo "  API:        $(API_PORT)"
	@echo "  Frontend:   $(FRONTEND_PORT)"
	@echo "  Postgres:   $(POSTGRES_PORT)"
	@echo "  Redis:      $(REDIS_PORT)"
	@echo "  NATS:       8712 (mon: 8713)"
	@echo "  Meili:      8714"
	@echo "  MinIO:      8715 (console: 8716)"
	@echo ""
	@echo "If any backend dep shows NOT INSTALLED, run:  make setup PYTHON=python3.12"

install:
	pip install -e ".[dev]"
	cd frontend && npm install

# ─── Docker stack ────────────────────────────────────────────────────────────

up:
	@echo "─── Bringing up staffmind stack ────────────────────────────────"
	docker compose up -d
	@echo ""
	@echo "Waiting for healthchecks to settle (5s) ..."
	@sleep 5
	@docker compose ps
	@echo ""
	@echo "Stack URLs:"
	@echo "  Postgres   localhost:$(POSTGRES_PORT)   (db=$${POSTGRES_DB:-staffmind} user=$${POSTGRES_USER:-pinacca})"
	@echo "  Redis      localhost:$(REDIS_PORT)"
	@echo "  Meili      http://localhost:8714"
	@echo "  MinIO API  http://localhost:8715"
	@echo "  MinIO UI   http://localhost:8716   (pinacca / dev_change_me)"
	@echo ""
	@echo "Next:  make migrate && make seed-dev && make run-api"

down:
	docker compose down

ps:
	@docker compose ps

logs:
	docker compose logs -f --tail=100

restart: down up

destroy:
	@echo "⚠️  This will DELETE all Postgres/Redis/Meili/MinIO volumes."
	@echo "    Run with FORCE=1 to skip the prompt."
	@if [ "$$FORCE" != "1" ]; then \
		printf "Type DESTROY to confirm: "; \
		read confirm; \
		[ "$$confirm" = "DESTROY" ] || { echo "Aborted."; exit 1; }; \
	fi
	docker compose down -v

status:
	@echo "─── Container health ───────────────────────────────────────────"
	@docker compose ps --format "table {{.Service}}\t{{.Status}}\t{{.Ports}}"
	@echo ""
	@echo "─── Healthchecks ──────────────────────────────────────────────"
	@docker compose ps --format json 2>/dev/null | \
		python3 -c "import json,sys; \
		[print(f\"  {row['Service']:<14} → {row.get('Health','—')}\") \
		 for line in sys.stdin if line.strip() \
		 for row in [json.loads(line)]]" || true

db-shell:
	@echo "Connecting to Postgres on localhost:$(POSTGRES_PORT) ..."
	docker compose exec postgres psql -U $${POSTGRES_USER:-pinacca} -d $${POSTGRES_DB:-staffmind}

redis-shell:
	docker compose exec redis redis-cli

nats-info:
	@curl -s http://localhost:8713/varz | python3 -m json.tool | head -40

meili-info:
	@curl -s http://localhost:8714/health
	@echo ""
	@curl -s -H "Authorization: Bearer $${MEILI_MASTER_KEY:-dev_master_key_change_me}" \
		http://localhost:8714/indexes | python3 -m json.tool

# ─── Full-Docker mode (--profile app) ───────────────────────────────────────

up-infra: up

build-images:
	@echo "─── Building API + frontend images ─────────────────────────────"
	docker compose --profile app build

up-all:
	@echo "─── Full stack in Docker (infra + api + frontend + workers) ────"
	@if [ ! -f .env ]; then \
		echo "❌ .env missing. Run:  cp .env.example .env"; exit 2; \
	fi
	docker compose --profile app build
	docker compose --profile app up -d
	@echo ""
	@echo "Waiting for healthchecks to settle (15s) ..."
	@sleep 15
	@docker compose --profile app ps
	@echo ""
	@echo "URLs (all from inside Docker — nothing runs on the host):"
	@echo "  StaffMind UI       http://localhost:$(FRONTEND_PORT)"
	@echo "  API docs     http://localhost:$(API_PORT)/docs"
	@echo "  API health   http://localhost:$(API_PORT)/api/v1/health"
	@echo "  MinIO UI     http://localhost:8716    (pinacca/dev_change_me)"
	@echo ""
	@echo "Next:  make seed-docker     (one-time)"
	@echo "Logs:  make api-logs / worker-logs / beat-logs / frontend-logs"

down-all:
	docker compose --profile app down

rebuild:
	@echo "─── Rebuilding api + frontend, recreating containers ───────────"
	docker compose --profile app build
	docker compose --profile app up -d --force-recreate --no-deps api worker beat frontend
	@sleep 5
	@docker compose --profile app ps

migrate-docker:
	@echo "─── alembic upgrade head (inside the api image) ────────────────"
	docker compose --profile app run --rm migrate

seed-docker:
	@echo "─── seed_dev_data.py (inside the api image) ────────────────────"
	docker compose --profile app run --rm api python scripts/seed_dev_data.py

api-logs:
	docker compose logs -f --tail=200 api

worker-logs:
	docker compose logs -f --tail=200 worker

beat-logs:
	docker compose logs -f --tail=200 beat

frontend-logs:
	docker compose logs -f --tail=200 frontend

api-shell:
	docker compose exec api bash || docker compose exec api sh

# ─── DB ──────────────────────────────────────────────────────────────────────

migrate:
	alembic upgrade head

migrate-down:
	@echo "Production-hardening Clause 6: round-trip downgrade/upgrade"
	alembic downgrade base
	alembic upgrade head

seed-dev:
	python scripts/seed_dev_data.py

seed-demo:
	@echo "─── Demo seed (users + accounts + opps + activities + transcript) ──"
	python scripts/seed_demo_data.py

seed-demo-docker:
	@echo "─── Demo seed (inside the api image) ───────────────────────────"
	docker compose --profile app run --rm api python scripts/seed_demo_data.py

seed-realistic:
	@echo "─── Realistic seed (Pinacca persona names + real-day scenario) ──"
	python scripts/seed_realistic.py

seed-realistic-docker:
	@echo "─── Realistic seed (inside the api image) ──────────────────────"
	docker compose --profile app run --rm api python scripts/seed_realistic.py

# ─── Wipe targets ──────────────────────────────────────────────────────────

db-summary:
	@docker compose --profile app run --rm api python scripts/wipe_data.py --mode=demo --summary-only

# The org a wipe targets. Every wipe here is a table-wide TRUNCATE, so the
# script REFUSES to run at all once the database holds more than one org —
# naming the target is how an operator states intent (JOB-11). Override with:
#   make wipe-demo ORG_SLUG=someorg
ORG_SLUG ?= pinacca

wipe-demo:
	@echo "─── Wipe DEMO rows only (keeps foundation + user-created rows) ──"
	docker compose --profile app run --rm api python scripts/wipe_data.py --mode=demo --org-slug=$(ORG_SLUG) $${FORCE:+--force}

wipe-pipeline:
	@echo "─── Wipe transactional rows (keeps foundation + admin users) ────"
	docker compose --profile app run --rm api python scripts/wipe_data.py --mode=pipeline --org-slug=$(ORG_SLUG) $${FORCE:+--force}

reset-db:
	@echo "─── Full DB reset (TRUNCATE every tenant table CASCADE) ─────────"
	@echo "    You'll need to re-seed afterwards: make seed-docker [+ make seed-demo-docker]"
	docker compose --profile app run --rm api python scripts/wipe_data.py --mode=full --org-slug=$(ORG_SLUG) $${FORCE:+--force}

# ─── App processes ───────────────────────────────────────────────────────────

run-api:
	@echo "FastAPI dev server: http://localhost:$(API_PORT)"
	uvicorn src.main:app --reload --host 0.0.0.0 --port $(API_PORT)

run-frontend:
	@echo "Vite dev server: http://localhost:$(FRONTEND_PORT)"
	cd frontend && npm run dev -- --port $(FRONTEND_PORT)

run-worker:
	celery -A src.jobs.celery_app worker --loglevel=info

run-beat:
	celery -A src.jobs.celery_app beat --loglevel=info

# ─── Quality ─────────────────────────────────────────────────────────────────

test:
	pytest -v --cov=src --cov-report=term-missing

lint:
	ruff check src tests scripts
	ruff format --check src tests scripts
	mypy src
	cd frontend && npm run lint && npm run type-check

audit-tenancy:
	python scripts/audit_tenancy.py

counts:
	@python3 scripts/generate_counts.py --print

enforce:
	@echo "Run the CLAUDE.md mechanical gates (one-stop guardrail check)."
	@python3 -c "import pytest" 2>/dev/null || { \
		echo ""; \
		echo "❌ pytest is not installed in this Python environment:"; \
		python3 -c "import sys; print('   '+sys.executable)"; \
		echo ""; \
		echo "Fix:  pip install -e '.[dev]'   (inside the right venv)"; \
		echo "Or:   deactivate                (if you are in another project's venv)"; \
		echo ""; \
		exit 1; \
	}
	python3 scripts/enforce_guardrails.py

check: enforce
	@echo "All CLAUDE.md guardrails green."

harden:
	@echo "Run the production-hardening skill on staged changes."
	@echo "See .claude/skills/production-hardening/SKILL.md"

# ─── Cleanup ─────────────────────────────────────────────────────────────────

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type d -name .pytest_cache -exec rm -rf {} +
	find . -type d -name .mypy_cache -exec rm -rf {} +
	find . -type d -name .ruff_cache -exec rm -rf {} +
	rm -rf .coverage htmlcov build dist *.egg-info
	cd frontend && rm -rf dist .vite node_modules/.cache
