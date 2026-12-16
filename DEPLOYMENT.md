# Production Deployment & Hardening — StaffMind

This is the pre-production checklist. The app **fails fast on boot** if
`APP_ENV=production` and a security-critical setting is unsafe
(`src/core/config.py::_enforce_production_safety`), so several items below
are enforced by code — the rest are manual ops/infra steps.

Status legend: ✅ enforced by code · 🔧 manual step you perform.

---

## 1. Authentication — Entra ID SSO  ✅ + 🔧
The dev build accepts **any password** for SSO users (`ENTRA_DEV_MOCK=true`).
Production refuses to boot with that flag on.

🔧 Steps:
1. Azure Portal → Entra ID → **App registrations → New registration**
   (single-tenant).
2. Redirect URI: `https://<frontend-host>/api/v1/auth/sso/callback`.
3. Copy **Tenant ID** and **Application (client) ID**.
4. **Certificates & secrets → New client secret** (≤12-month rotation).
5. Set in the prod env: `ENTRA_DEV_MOCK=false`, `ENTRA_TENANT_ID`,
   `ENTRA_CLIENT_ID`, `ENTRA_CLIENT_SECRET`, `ENTRA_REDIRECT_URI`.
   (Missing any of these → boot fails by design.)

## 2. JWT signing  ✅ + 🔧
ADR-0001 specifies **RS256** for prod (`.env.production.example` sets it).
🔧 Generate an RSA keypair, store the **private** PEM in Key Vault, set
`JWT_SECRET_KEY` to the PEM and `JWT_ALGORITHM=RS256`. Min 32 chars is
code-enforced.

## 3. Secrets — rotate every dev default  ✅ + 🔧
Code blocks boot if `MEILI_MASTER_KEY` or `S3_SECRET_KEY` are still the dev
defaults. 🔧 Put **all** secrets in **Azure Key Vault** and reference them via
Container Apps `secretRef` / managed identity — never in a committed file:
DB password, `JWT_SECRET_KEY`, `MEILI_MASTER_KEY`, `S3_*`, `ENTRA_CLIENT_SECRET`,
`ANTHROPIC_API_KEY`, every `*_WEBHOOK_SECRET`, `EMAIL_INBOUND_SHARED_SECRET`.

## 4. External integrations  ✅(LLM) + 🔧
`LLM_PROVIDER=mock` is a hard boot failure (fabricated AI). The other
integration mocks (`GRAPH/SMTP/DYNAMICS/FIREFLIES/NOTION/DELIVERY_PMO/CLAIM/FX`)
**log a loud startup warning** but don't block boot — they return fake data
until wired. 🔧 For each integration you depend on: set its `*_DEV_MOCK=false`
and provide credentials (see `.env.production.example`). Confirm the startup
log shows **no** "starting with mocked integrations" warning for anything you
rely on.

## 5. Managed data services (do NOT use the docker-compose containers)  🔧
- **PostgreSQL** → Azure Database for PostgreSQL **Flexible Server**;
  enable the **`vector`** extension (confirm region support), non-superuser
  app role, `sslmode=require`, zone-redundant HA, automated backups.
- **Redis** → Azure Cache for Redis (Standard+); TLS `rediss://…:6380`.
- **Object storage (documents)** → **Azure Blob Storage** (see §5a). The legacy
  `minio`/`S3_*` config is health-check-only and NOT the document store — do
  not rely on it.
- **NATS** / **Meilisearch** → separate Container Apps with persistent
  volumes (no managed Azure equivalent).
- Run `alembic upgrade head` against the prod DB before first traffic
  (the `migrate` image does this). This includes `0048_documents`.

## 5a. Document storage — Azure Blob (Document Management capability)  🔧
The document capability's ACTIVE provider is Azure Blob. Enterprise-grade
posture = **no account keys anywhere** — auth is managed identity + short-lived
user-delegation SAS. Prerequisites:

- [ ] **Storage account** (StorageV2, LRS/ZRS). One **private** blob container
  (default name `crm-documents`) — provisioned by infra (the app never
  auto-creates it in the managed-identity path; least privilege).
- [ ] **Managed identity / workload identity** for the `api` **and** `worker`
  (the abandoned-upload sweep runs in the worker), granted **Storage Blob Data
  Contributor** on the account (needed to mint user-delegation SAS + verify/
  delete blobs).
- [ ] **Config** (non-secret → platform env / Key Vault *references*, never a
  key): set `DOCUMENT_STORAGE_PROVIDER=azure` and
  `AZURE_STORAGE_ACCOUNT_URL=https://<acct>.blob.core.windows.net`,
  `AZURE_STORAGE_CONTAINER=<container>`. Leave `AZURE_STORAGE_CONNECTION_STRING`
  **empty** (connection strings embed a key and are LOCAL/Azurite only).
- [ ] Confirm the startup log shows **no** "DOCUMENT_STORAGE_PROVIDER=memory/
  azurite" warning — those tiers return fake/dev blobs.
- [ ] **CORS (required for direct-to-blob upload)** — the browser PUTs files
  straight to Blob, so the storage account needs **blob-service CORS rules**
  allowing the app's origin: `AllowedOrigins=https://<app-host>`,
  `AllowedMethods=GET,PUT,OPTIONS,HEAD`, `AllowedHeaders=x-ms-blob-type,content-type,*`,
  `MaxAgeInSeconds=3600`. Without it the upload preflight 403s
  ("CORS not enabled"). Set the specific origin, NOT `*`. (Dev/Azurite CORS is
  auto-configured by the app on the connection-string path.)
- [ ] Recommended: enable blob **soft-delete + versioning** and restrict the
  account to the app subnet (private endpoint / network rules).
- [ ] **Malware scanning is DEFERRED** (`DOCUMENT_SCAN_ENABLED=false`). If
  uploads are from untrusted users, wire an approved scanner
  (SCANNING→READY/QUARANTINED) **before** go-live — do not claim files are
  scanned until then.
- Dependencies `azure-storage-blob`, `azure-identity`, `aiohttp` ship in the
  image (aiohttp is the async Azure transport — required).
- Local testing tiers + Azurite recipe: `docs/transformation/journeys/DOCUMENT-MANAGEMENT.md`.

## 6. Frontend build  🔧
Build the frontend image with **`VITE_SHOW_DEMO_CREDENTIALS=false`** so the
demo-credentials panel (seeded logins) is omitted from the production bundle.

## 7. Seed / dev data  🔧
Do **not** run `scripts/seed_dev_data.py` against prod. The `*.dev@pinacca.com`
accounts (and any with a cleared `password_hash`) must not exist in the prod
DB — with real SSO they couldn't log in anyway, but remove them to be clean.

## 8. Topology / hardening  🔧
- TLS everywhere (Container Apps ingress + DB/Redis).
- Grafana: disable anonymous auth, set a real admin password (the dev compose
  has `GF_AUTH_ANONYMOUS_ENABLED=true`); or use Azure Managed Grafana.
- Set CPU/memory per the sizing table (api/worker scale out; **beat stays a
  single replica** — it's the cron scheduler).
- Observability → Azure Monitor / App Insights via the OTLP exporter.

## 9. Load test before go-live  🔧
No load testing has been done. Run k6/Locust at expected concurrency against
the real endpoints; tune `DB_POOL_SIZE`, Celery `--concurrency`, and replica
counts from the results.

---

### Verify the guard locally
```bash
# Should FAIL fast listing the unsafe items:
APP_ENV=production python -c "from src.core.config import get_settings; get_settings()"
```
Boot the API with `APP_ENV=production` and a correctly-filled
`.env.production`; a clean boot (no ValueError, no mocked-integration warning
for anything you depend on) is the green light.
