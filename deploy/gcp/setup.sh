#!/usr/bin/env bash
set -euo pipefail

PROJECT="${PROJECT:?set PROJECT=<gcp-project-id>}"
REGION="${REGION:-us-central1}"
MODE="${MODE:-demo}"
WEB_ORIGIN="${WEB_ORIGIN:-*}"
DB_TIER="${DB_TIER:-db-g1-small}"

cd "$(dirname "$0")/../.."

gcloud config set project "$PROJECT"
gcloud services enable run.googleapis.com sqladmin.googleapis.com artifactregistry.googleapis.com \
  cloudbuild.googleapis.com secretmanager.googleapis.com redis.googleapis.com vpcaccess.googleapis.com compute.googleapis.com

rand() { python3 -c "import secrets;print(secrets.token_urlsafe(48))"; }
DB_PASS="$(rand)"
JWT="$(rand)"

gcloud sql instances describe staffmind-db >/dev/null 2>&1 || \
  gcloud sql instances create staffmind-db --database-version=POSTGRES_16 --tier="$DB_TIER" --region="$REGION"
gcloud sql databases create staffmind --instance=staffmind-db 2>/dev/null || true
gcloud sql users create staffmind --instance=staffmind-db --password="$DB_PASS" 2>/dev/null \
  || gcloud sql users set-password staffmind --instance=staffmind-db --password="$DB_PASS"

gcloud artifacts repositories describe staffmind --location="$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create staffmind --repository-format=docker --location="$REGION"
gcloud builds submit --config deploy/cloudbuild.yaml --substitutions=_REGION="$REGION" .

CONN="$PROJECT:$REGION:staffmind-db"
put_secret() {
  gcloud secrets describe "$1" >/dev/null 2>&1 || gcloud secrets create "$1" --replication-policy=automatic
  printf '%s' "$2" | gcloud secrets versions add "$1" --data-file=-
}
put_secret jwt-secret "$JWT"
put_secret database-url "postgresql+asyncpg://staffmind:${DB_PASS}@/staffmind?host=/cloudsql/${CONN}"
put_secret database-url-sync "postgresql://staffmind:${DB_PASS}@/staffmind?host=/cloudsql/${CONN}"

PROJECT_NUM="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
for s in jwt-secret database-url database-url-sync; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:${PROJECT_NUM}-compute@developer.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor >/dev/null
done

IMAGE="$REGION-docker.pkg.dev/$PROJECT/staffmind/api:latest"
SECRETS="DATABASE_URL=database-url:latest,DATABASE_URL_SYNC=database-url-sync:latest,JWT_SECRET_KEY=jwt-secret:latest"

gcloud run jobs deploy staffmind-migrate --region="$REGION" --image="$IMAGE" \
  --set-cloudsql-instances="$CONN" --set-secrets="$SECRETS" \
  --command=alembic --args=upgrade,head
gcloud run jobs execute staffmind-migrate --region="$REGION" --wait

if [ "$MODE" = "prod" ]; then
  ENVVARS="APP_ENV=production,ENTRA_DEV_MOCK=false,DEV_ALLOW_PASSWORDLESS_LOGIN=false,APP_CORS_ORIGINS=${WEB_ORIGIN}"
  echo "prod mode: also set ENTRA_* and LLM_PROVIDER/ANTHROPIC_API_KEY on the service, or it will not start."
else
  ENVVARS="APP_ENV=staging,LLM_PROVIDER=mock,APP_CORS_ORIGINS=${WEB_ORIGIN}"
fi

gcloud run deploy staffmind-api --region="$REGION" --port=8700 --allow-unauthenticated \
  --image="$IMAGE" --add-cloudsql-instances="$CONN" \
  --set-secrets="$SECRETS" --set-env-vars="$ENVVARS" --memory=1Gi

URL="$(gcloud run services describe staffmind-api --region="$REGION" --format='value(status.url)')"
HOST="${URL#https://}"
sed -i "s#REPLACE-WITH-CLOUD-RUN-URL#${HOST}#" frontend/vercel.json
echo "API: $URL"
echo "frontend/vercel.json now proxies /api to $HOST. Commit it, then deploy frontend/ on Vercel."
if [ "$MODE" != "prod" ]; then
  echo "Load demo users once: gcloud run jobs create staffmind-seed --region=$REGION --image=$IMAGE --set-cloudsql-instances=$CONN --set-secrets=$SECRETS --set-env-vars=PYTHONPATH=/app,APP_ENV=staging,LLM_PROVIDER=mock --command=python --args=scripts/seed_dev_data.py && gcloud run jobs execute staffmind-seed --region=$REGION --wait"
fi
