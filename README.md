# StaffMind

Revenue operations platform built for IT professional services and managed services firms. The sales forecast and the Delivery PMO's Book of Business sit in the same screen against the same target — neither side can edit the other's number. Every AI recommendation requires a named human to approve, reject, or override it before any record changes.

> 📄 **New here? Read the one-page overview:** [`docs/StaffMind.html`](docs/StaffMind.html) — what we built, the business architecture & domain, how it's built, how the AI runs it, and how you use it. Self-contained, light/dark, open it in any browser.

---

## Architecture at a glance

| Layer | Stack |
|---|---|
| Frontend | React 18 + TypeScript + Vite 5 + Tailwind + shadcn/ui (served by nginx in prod) |
| Backend | FastAPI + SQLAlchemy 2 (async) + Pydantic v2 |
| Database | PostgreSQL 16 with the `pgvector` extension |
| Cache + queue | Redis 7 + Celery 5 |
| Event bus | NATS 2.10 (JetStream) |
| Search | Meilisearch 1.7 |
| Object storage | MinIO (S3-compatible) — Azure Blob Storage in production |
| Auth | Microsoft Entra ID (Azure AD) SSO; dev-mode local login fallback |
| AI | Anthropic Claude — 18 agents, all gated by human-in-the-loop approval |
| Container runtime | Docker — one Dockerfile per service, all 13 wired to `docker-compose.yml` |

---

## Quickstart — pick one workflow

### Option A — fully Dockerized (recommended)

Everything runs in containers. Closest to what the pipeline builds and what production ships.

**Prerequisites:** Docker Desktop only.

```bash
git clone <repo-url>
cd staffmind
cp .env.example .env
docker compose --profile app up -d --build
```

That command builds all 13 images and brings the full stack up. First build takes ~5–10 minutes; subsequent rebuilds reuse the layer cache and are seconds.

Open these once the containers settle (~30 s):

| URL | What |
|---|---|
| http://localhost:8701/ | **StaffMind frontend** (nginx-served bundle, reverse-proxies `/api/*`) |
| http://localhost:8700/api/v1/health | Backend health |
| http://localhost:8716 | MinIO console |

Sign in with `admin@pinacca.com` and any password (dev-mock SSO is enabled).

Seed data: the `migrate` service runs `alembic upgrade head` on boot; run the seed scripts once after first up:

```bash
docker compose exec api python scripts/seed_dev_data.py
docker compose exec api python scripts/seed_realistic.py
docker compose exec api python scripts/seed_staffing.py   # Staffing division users + demo book
```

### Option B — hybrid dev (hot reload)

Infrastructure in Docker, backend + frontend running on the host so you get hot reload while editing code.

**Prerequisites:** Docker Desktop, Python 3.13, Node 18+.

```bash
# 1. Infrastructure only
docker compose up -d        # NOTE: no --profile app — that omits api/worker/beat/frontend

# 2. Python deps + migrations
python -m venv .venv
.venv\Scripts\activate                # Windows; macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
python scripts/seed_dev_data.py
python scripts/seed_realistic.py
python scripts/seed_staffing.py

# 3. Backend (with reload)
uvicorn src.main:app --reload --host 0.0.0.0 --port 8700

# 4. Frontend (in another terminal, with HMR)
cd frontend
npm install
npm run dev                  # → http://localhost:8080
```

In this mode the frontend is at **8080** (Vite dev server), not 8701.

---

## Port map (host ports)

All host ports use the 87xx range to avoid collisions with other projects.

| Port | Service | Mode |
|---|---|---|
| 8080 | Vite dev server | Hybrid dev only |
| 8700 | FastAPI / uvicorn | Both |
| 8701 | nginx (frontend bundle + `/api/*` proxy) | Full Docker only |
| 8710 | Postgres | Both |
| 8711 | Redis | Both |
| 8712 | NATS client · 8713 NATS monitoring | Both |
| 8714 | Meilisearch | Both |
| 8715 | MinIO API · 8716 MinIO console | Both |

---

## Repository layout

```
.
├── src/                          # FastAPI backend (Python 3.12+)
│   ├── agents/                   # 18 Claude-based AI agents — registry.py is source of truth
│   ├── core/                     # config, security, exceptions
│   ├── models/                   # SQLAlchemy ORM models
│   ├── routers/                  # API endpoints (versioned at /api/v1)
│   ├── services/                 # business logic
│   └── jobs/                     # Celery tasks + beat schedule
├── alembic/                      # database migrations
├── scripts/                      # seed + admin scripts
├── tests/                        # pytest suites (unit + integration)
├── frontend/                     # Vite + React app
│   └── src/
│       ├── pages/                # route components
│       ├── components/           # shared UI (incl. shadcn/ui)
│       ├── data/                 # static lookup tables (e.g. agentDisplayMeta)
│       └── lib/api/              # API client + endpoints
├── apps/teams-bot/               # Microsoft Teams bot (Mudila) — manifest + README
│
├── docker/                       # One Dockerfile per service, in its own subdir
│   ├── api/Dockerfile            # FastAPI / uvicorn
│   ├── worker/Dockerfile         # Celery worker (concurrency 4)
│   ├── beat/Dockerfile           # Celery beat scheduler (single replica)
│   ├── migrate/Dockerfile        # One-shot Alembic upgrade head
│   ├── frontend/Dockerfile       # Vite build → nginx 1.25-alpine, port 8701
│   ├── postgres/Dockerfile       # pgvector/pgvector:pg16 + baked init SQL
│   ├── redis/Dockerfile          # redis:7-alpine + AOF
│   ├── nats/Dockerfile           # nats:2.10-alpine + JetStream + monitoring
│   ├── meilisearch/Dockerfile    # getmeili/meilisearch:v1.7
│   └── minio/Dockerfile          # minio/minio + console
│
├── docker-compose.yml            # dev stack — every service has its own build: block
├── docker-compose.prod.yml       # single-VPS validation rig with healthchecks + restart
├── pyproject.toml                # Python deps pinned for Python 3.13 wheel support
├── .env.example                  # dev env template
├── .env.production.example       # production env template (Azure Key Vault guidance)
└── README.md
```

Every service in [docker-compose.yml](docker-compose.yml) has its own `Dockerfile.<service>` and a `build:` block. There is a 1:1 mapping; `docker compose config -q` validates it.

---

## Build and test

```bash
# Lint + type-check
ruff check .
mypy src

# Unit tests
pytest

# Integration tests (require docker compose up — infra services running)
INTEGRATION_DB_URL="postgresql+asyncpg://pinacca:dev_change_me@localhost:8710/staffmind_test" \
  pytest tests/integration

# Frontend
cd frontend && npm run build && npm run lint
```

### Building individual images

```bash
# Build one service (cache-aware)
docker compose --profile app build api

# Rebuild without cache (e.g. after dependency changes)
docker compose --profile app build --no-cache api

# Build everything
docker compose --profile app build
```

---

## Configuration — environment variables

All configuration is via env vars (12-factor). [src/core/config.py](src/core/config.py) defines defaults; [.env.example](.env.example) overrides them for local dev.

Key flags:

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development` / `staging` / `production` — gates several code paths |
| `ENTRA_DEV_MOCK` | `true` allows local password login bypassing Entra SSO |
| `*_DEV_MOCK` flags | Each external integration (Graph, SMTP, Dynamics, Fireflies, Notion, Delivery PMO, Claim, FX) has its own mock toggle — flip to `false` and supply real credentials to enable |
| `JWT_ALGORITHM` | `HS256` for dev (string secret), `RS256` for prod (PEM key pair per ADR-0001) |
| `LLM_PROVIDER` | `mock` / `claude` / `copilot` / `gemini` / `self_hosted` |
| `ANTHROPIC_API_KEY` | Required when `LLM_PROVIDER=claude` |

See [.env.production.example](.env.production.example) for the full list with Azure-specific guidance.

---

## Roles & Permissions

User roles are defined as the `UserRole` enum in [src/models/user.py](src/models/user.py). All role identifiers across the codebase — backend RBAC, frontend `ROLE_GATES`, seeds, and tests — must match these exact strings.

| Role | Audience | Core responsibilities | Key permissions |
|---|---|---|---|
| `sales_rep` | Account Executives | Own leads & opportunities; capture activities; move stages; close-won/close-lost on their own deals | Read/write where `owner_user_id = self`; region-scoped; no Approvals / AI Agents / Settings |
| `pre_sales` | Solution engineers | Support sellers on Developing+ opportunities | Read/write opps via `sales_pairings`; same data scope as `sales_rep` |
| `marketing_lead` | Marketing manager / demand-gen | Review AGT-03 MQL recommendations; approve/reject MQL | MQL approve/reject org-wide; read-only opportunities |
| `sales_ops` | RevOps | Data hygiene, dedup, migration, reconciliation, AI cockpit tuning | Migration tools; cross-region reports |
| `sales_manager` | First-line sales managers | Own forecast for their team; reassign deals; review BoB-vs-Forecast gap | Read/write opps in their region; upsert `gtm_targets`; view Approvals |
| `exec` | CRO / CEO / executive | Cross-org dashboards; QBR reviews; closed-lost pattern briefs | Read everything; read-mostly (no business-record writes) |
| `restricted_partner` | External partners / sister-co contacts (App-Stack) | Limited collaboration on allow-listed accounts | Hard-scoped to `restricted_partners.allowed_account_ids` |
| `org_admin` | Customer's StaffMind administrator | User management, org settings, integrations, manual BoB CSV upload | Full read/write within own org; user CRUD via Settings → Users |
| `super_admin` | Pinacca platform team | Tenant provisioning, cross-org troubleshooting | Cross-org; only role permitted to grant `super_admin` and `delivery_pmo_system` |
| `delivery_pmo_system` | **System actor — not a human** | Writes `bob_snapshots` via the Delivery PMO integration (IR-3) | Service account; do not assign to humans |

`users.is_restricted_partner` is a boolean overlay (not a role). It can be combined with the base role to further constrain visibility to an explicit account allow-list. Most-restrictive-wins.

### Route-level gates

The frontend mirrors the backend RBAC in [`App.tsx`](frontend/src/App.tsx) `ROLE_GATES`. Currently gated routes:

| Route | Allowed roles |
|---|---|
| `/approvals` | `sales_manager`, `org_admin`, `super_admin`, `exec` |
| `/ai-agents` | `org_admin`, `super_admin`, `exec` |
| `/settings`  | `org_admin`, `super_admin` |

Within `/settings`, the **Users** tab is visible only to `org_admin` and `super_admin`. The backend `/api/v1/users` management endpoints (POST / PATCH / DELETE) enforce the same gate.

### Bootstrap seed

`scripts/seed_dev_data.py` creates exactly one active user per role under the `pinacca` dev org. After `make migrate` run:

```bash
docker compose exec api python scripts/seed_dev_data.py
```

`scripts/seed_realistic.py` additionally seeds the real Pinacca employee directory.

---

## Production deployment

The repository ships with everything a CI/CD pipeline needs to deploy to **Azure Container Apps**:

| Artifact | Purpose |
|---|---|
| Per-service Dockerfiles | One image per Container App — independent versioning, scaling, rollout |
| [docker-compose.prod.yml](docker-compose.prod.yml) | Single-VPS validation rig + parity testing |
| [.env.production.example](.env.production.example) | Documents every required env var; secrets marked `${REQUIRED}` |
| [pyproject.toml](pyproject.toml) | Python deps pinned to exact versions |

Production secrets (JWT private key, DB password, API keys, Entra client secret) must come from a secrets manager (Azure Key Vault) and be injected via Container Apps `--secrets` + `--env-vars` at deploy time. Never commit `.env.production`.

### Minimum gate before any cloud deploy

- [ ] All `dev_change_me` and dev-mock secrets rotated to strong random values
- [ ] Real Entra ID app registered, `ENTRA_DEV_MOCK=false`
- [ ] Real `ANTHROPIC_API_KEY` from a workspace with spend caps
- [ ] RSA keypair generated; `JWT_ALGORITHM=RS256` with the PEM private key in Key Vault
- [ ] Managed Postgres + Redis provisioned with TLS enforced
- [ ] Migrations run as a one-shot Container Apps Job (not at every API start)
- [ ] Healthcheck `/api/v1/health` returns 200 from inside the Container Apps env
- [ ] Smoke tests pass against the staging hostname before flipping DNS

---

## License

Proprietary — Pinacca Inc.
