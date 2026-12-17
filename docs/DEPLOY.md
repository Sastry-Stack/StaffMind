# Deploying StaffMind

Frontend on Vercel, backend on Google Cloud Run, data on Cloud SQL (PostgreSQL 16).
The browser only ever talks to the Vercel domain: `/api/*` is proxied to Cloud Run
(`frontend/vercel.json`), so the httpOnly refresh cookie stays same-origin.

## 1. Backend (Google Cloud)

Demo path with no paid database: create a free Postgres at neon.tech, then run `PROJECT=<id> NEON_URL=<connection string> MODE=demo bash deploy/gcp/setup.sh` (after `gcloud auth login`). It builds the image, runs migrations, deploys the API to Cloud Run, loads demo users and writes the API host into `frontend/vercel.json`. It skips Redis. The Cloud SQL steps below are the production path and cost money.

```bash
PROJECT=<gcp-project>  REGION=us-central1
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com sqladmin.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com secretmanager.googleapis.com redis.googleapis.com vpcaccess.googleapis.com

# Database: Cloud SQL Postgres 16 (supports pgvector, pg_trgm and uuid-ossp)
gcloud sql instances create staffmind-db --database-version=POSTGRES_16 --tier=db-custom-2-7680 --region=$REGION
gcloud sql databases create staffmind --instance=staffmind-db
gcloud sql users create staffmind --instance=staffmind-db --password="<strong-password>"

# Image
gcloud artifacts repositories create staffmind --repository-format=docker --location=$REGION
gcloud builds submit --config deploy/cloudbuild.yaml .

# Secrets (never put these in the image or the repo)
printf '%s' "<random 64 chars>" | gcloud secrets create jwt-secret --data-file=-
printf '%s' "postgresql+asyncpg://staffmind:<pw>@/staffmind?host=/cloudsql/$PROJECT:$REGION:staffmind-db" \
  | gcloud secrets create database-url --data-file=-
printf '%s' "postgresql://staffmind:<pw>@/staffmind?host=/cloudsql/$PROJECT:$REGION:staffmind-db" \
  | gcloud secrets create database-url-sync --data-file=-

# Migrations (run once per release), as a Cloud Run job on the same image
gcloud run jobs create staffmind-migrate --region=$REGION \
  --image=$REGION-docker.pkg.dev/$PROJECT/staffmind/api:latest \
  --set-cloudsql-instances=$PROJECT:$REGION:staffmind-db \
  --set-secrets=DATABASE_URL_SYNC=database-url-sync:latest,DATABASE_URL=database-url:latest,JWT_SECRET_KEY=jwt-secret:latest \
  --command=alembic --args=upgrade,head
gcloud run jobs execute staffmind-migrate --region=$REGION --wait

# API service (container listens on 8700)
gcloud run deploy staffmind-api --region=$REGION --port=8700 --allow-unauthenticated \
  --image=$REGION-docker.pkg.dev/$PROJECT/staffmind/api:latest \
  --add-cloudsql-instances=$PROJECT:$REGION:staffmind-db \
  --set-secrets=DATABASE_URL=database-url:latest,DATABASE_URL_SYNC=database-url-sync:latest,JWT_SECRET_KEY=jwt-secret:latest \
  --set-env-vars=APP_ENV=production,APP_CORS_ORIGINS=https://<your-vercel-domain>,REDIS_URL=redis://<memorystore-ip>:6379/0
```

Redis: create a Memorystore instance and give Cloud Run access through a Serverless VPC connector
(`--vpc-connector`). Sign-in tokens and rate limits use it.

### Production switches that must be set
`APP_ENV=production` makes the API refuse to start unless these hold (`backend/src/core/config.py`):
`ENTRA_DEV_MOCK=false` with `ENTRA_TENANT_ID` / `ENTRA_CLIENT_ID` / `ENTRA_CLIENT_SECRET` set,
`DEV_ALLOW_PASSWORDLESS_LOGIN=false`, and `LLM_PROVIDER` set to `claude` (with `ANTHROPIC_API_KEY`)
or `openai_compat`. For a private demo you can use `APP_ENV=staging`, but that keeps the passwordless
dev login on, so do not expose a staging service publicly.

### Not verified
Background workers (Celery worker and beat), Meilisearch search and object storage are separate
services in `deploy/docker-compose.yml`. They are not part of the steps above and have not been
checked on Cloud Run.

## 2. Frontend (Vercel)

1. In `frontend/vercel.json`, replace `REPLACE-WITH-CLOUD-RUN-URL` with the `staffmind-api` service host.
2. `cd frontend && npx vercel --prod` (or import the repo in Vercel with root directory `frontend`).
3. Put the resulting `https://<project>.vercel.app` into the API's `APP_CORS_ORIGINS` and, for SSO, the
   Entra app's redirect URI.

## 3. Check it works
- `https://<vercel-domain>/api/v1/health` returns JSON, not the HTML app shell.
- Sign in, open Today, reload on a deep link such as `/accounts` (must not 404).
