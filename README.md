# StaffMind

Revenue operations platform for IT professional services and managed services firms. The sales forecast and the Delivery PMO's Book of Business sit on one screen, against one target.

Product specification: [docs/StaffMind_Vision_and_Requirements_v2.md](docs/StaffMind_Vision_and_Requirements_v2.md). Engineering rules: [CLAUDE.md](CLAUDE.md). Current state: [HANDOFF.md](HANDOFF.md).

## Repository layout

```
backend/            FastAPI service (Python 3.12)
  src/              agents, core, models, routers, services, jobs
  alembic/          database migrations
  scripts/          seed, admin and lint scripts
  tests/            pytest suites (unit, integration, isolation)
  pyproject.toml
  .env.example      backend settings template (copy to backend/.env)
frontend/           React 18 + TypeScript + Vite + Tailwind + shadcn/ui
  vercel.json       Vercel config: /api rewrite, SPA fallback, headers
  .env.example      frontend settings template
deploy/             everything that builds or ships the app
  docker/           one Dockerfile per service
  docker-compose*.yml
  cloudbuild.yaml   Google Cloud Build for the API image
docs/               deployment guides, test guide, product specification
apps/teams-bot/     Microsoft Teams bot manifest
Makefile            common commands (run `make help`)
```

## Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, TypeScript, Vite 5, Tailwind 3, shadcn/ui, TanStack Query |
| Backend | FastAPI, SQLAlchemy 2 (async), Pydantic v2, Alembic |
| Database | PostgreSQL 16 with `pgvector`, `pg_trgm`, `uuid-ossp` |
| Queue and cache | Redis 7, Celery 5 |
| Search, storage | Meilisearch, MinIO (S3 compatible) |
| Auth | Microsoft Entra ID SSO; local dev login when `APP_ENV=development` |
| AI | Anthropic Claude behind a provider adapter; `LLM_PROVIDER=mock` in dev |

## Run it

### Everything in Docker

Needs Docker Desktop.

```bash
cp backend/.env.example backend/.env
make stack
```

`make stack` builds every image from `deploy/` and starts the full stack. The `migrate` service applies migrations on boot. Load dev data once:

```bash
docker compose -f deploy/docker-compose.yml --profile app exec api python scripts/seed_dev_data.py
```

### Hot reload on the host

Infrastructure in Docker, API and web app on the host. Needs Python 3.12 and Node 18+.

```bash
cp backend/.env.example backend/.env
make setup
make up
make migrate
make seed
make api     # terminal 1, http://localhost:8700
make web     # terminal 2, http://localhost:8701
```

Sign in at http://localhost:8701 as `org.admin.dev@pinacca.com`. The dev login takes no password.

### Ports

| Port | Service |
|---|---|
| 8700 | API |
| 8701 | Web app (Vite in dev, nginx in Docker) |
| 8710 | Postgres |
| 8711 | Redis |
| 8712, 8713 | NATS client, monitoring |
| 8714 | Meilisearch |
| 8715, 8716 | MinIO API, console |

## Test and lint

```bash
make test             # backend unit tests
make lint             # ruff, mypy, eslint, tsc
make audit-tenancy    # tenant-isolation lint
cd frontend && npm test
```

Integration tests need Postgres from `make up`:

```bash
cd backend
INTEGRATION_DB_URL="postgresql+asyncpg://pinacca:dev_change_me@localhost:8710/staffmind_test" pytest tests/integration
```

## Configuration

Settings come from environment variables. [backend/src/core/config.py](backend/src/core/config.py) holds defaults. [backend/.env.example](backend/.env.example) is the template. The loader reads `backend/.env`, whether you run from the repo root or from `backend/`.

| Variable | Purpose |
|---|---|
| `APP_ENV` | `development`, `staging` or `production`. Production refuses to start with dev shortcuts on. |
| `ENTRA_DEV_MOCK` | `true` allows local login without Entra SSO. |
| `LLM_PROVIDER` | `mock`, `claude` or `openai_compat`. |
| `ANTHROPIC_API_KEY` | Required when `LLM_PROVIDER=claude`. |
| `JWT_ALGORITHM` | `HS256` in dev, `RS256` with a PEM key pair in production. |

Frontend: `VITE_API_TARGET` points the dev server's `/api` proxy at the API (default `http://localhost:8700`).

## Deploy

[docs/DEPLOY.md](docs/DEPLOY.md) covers the Vercel frontend with the API on Google Cloud Run and Cloud SQL. [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) covers Azure Container Apps. Before any cloud deploy:

- [ ] Rotate every `dev_change_me` and dev-mock secret.
- [ ] Register a real Entra app and set `ENTRA_DEV_MOCK=false`.
- [ ] Set a real LLM key from a workspace with spend caps.
- [ ] Use an RSA key pair with `JWT_ALGORITHM=RS256`; keep the private key in a secrets manager.
- [ ] Use managed Postgres and Redis with TLS.
- [ ] Run migrations as a one-shot job, not at API start.
- [ ] Check `/api/v1/health` returns 200 inside the target environment.

## Roles

Roles are the `UserRole` enum in [backend/src/models/user.py](backend/src/models/user.py). Backend RBAC, the frontend `ROLE_GATES` in [frontend/src/App.tsx](frontend/src/App.tsx), seeds and tests must agree. `scripts/seed_dev_data.py` creates one active user per role in the `pinacca` dev org.

| Role | Audience |
|---|---|
| `sales_rep` | Account executives |
| `pre_sales` | Solution engineers |
| `marketing_lead` | Demand generation |
| `sales_ops` | RevOps |
| `sales_manager` | First-line managers |
| `exec` | CRO, CEO |
| `restricted_partner` | External partners on an account allow-list |
| `org_admin` | Customer administrator |
| `super_admin` | Platform team |
| `delivery_pmo_system` | System actor for the Delivery PMO feed, never a human |

## License

Proprietary. Pinacca Inc.
