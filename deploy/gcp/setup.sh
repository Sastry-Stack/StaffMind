#!/usr/bin/env bash
set -euo pipefail

PROJECT="${PROJECT:?set PROJECT=<gcp-project-id>}"
NEON_URL="${NEON_URL:?set NEON_URL=<postgresql:// connection string from neon.tech>}"
REGION="${REGION:-us-central1}"
MODE="${MODE:-demo}"
WEB_ORIGIN="${WEB_ORIGIN:-*}"

cd "$(dirname "$0")/../.."

PY="$(command -v python3 >/dev/null 2>&1 && python3 -c 1 >/dev/null 2>&1 && echo python3 || echo python)"

read -r DB_ASYNC DB_SYNC < <(NEON_URL="$NEON_URL" $PY - <<'PYEOF'
import os
from urllib.parse import urlsplit, urlunsplit
u = urlsplit(os.environ["NEON_URL"].strip())
base = u._replace(query="")
sync = urlunsplit(base._replace(scheme="postgresql")) + "?sslmode=require"
asyn = urlunsplit(base._replace(scheme="postgresql+asyncpg")) + "?ssl=require"
print(asyn, sync)
PYEOF
)
DB_ASYNC="${DB_ASYNC%$'\r'}"; DB_SYNC="${DB_SYNC%$'\r'}"

gcloud config set project "$PROJECT"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com

JWT="$($PY -c "import secrets;print(secrets.token_urlsafe(48))" | tr -d "\r")"

gcloud artifacts repositories describe staffmind --location="$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create staffmind --repository-format=docker --location="$REGION"
[ -n "${SKIP_BUILD:-}" ] || gcloud builds submit --config deploy/cloudbuild.yaml --substitutions=_REGION="$REGION" .

put_secret() {
  gcloud secrets describe "$1" >/dev/null 2>&1 || gcloud secrets create "$1" --replication-policy=automatic
  printf '%s' "$2" | gcloud secrets versions add "$1" --data-file=-
}
put_secret jwt-secret "$JWT"
put_secret database-url "$DB_ASYNC"
put_secret database-url-sync "$DB_SYNC"

PROJECT_NUM="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
for s in jwt-secret database-url database-url-sync; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:${PROJECT_NUM}-compute@developer.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor >/dev/null
done

IMAGE="$REGION-docker.pkg.dev/$PROJECT/staffmind/api:latest"
SECRETS="DATABASE_URL=database-url:latest,DATABASE_URL_SYNC=database-url-sync:latest,JWT_SECRET_KEY=jwt-secret:latest"

gcloud run jobs deploy staffmind-migrate --region="$REGION" --image="$IMAGE" \
  --set-secrets="$SECRETS" --command=alembic --args=upgrade,head
gcloud run jobs execute staffmind-migrate --region="$REGION" --wait

if [ "$MODE" = "prod" ]; then
  ENVVARS="APP_ENV=production,ENTRA_DEV_MOCK=false,DEV_ALLOW_PASSWORDLESS_LOGIN=false,APP_CORS_ORIGINS=${WEB_ORIGIN}"
  echo "prod mode: also set ENTRA_* and LLM_PROVIDER/ANTHROPIC_API_KEY on the service, or it will not start."
else
  ENVVARS="APP_ENV=staging,LLM_PROVIDER=mock,APP_CORS_ORIGINS=${WEB_ORIGIN}"
fi

gcloud run deploy staffmind-api --region="$REGION" --port=8700 --allow-unauthenticated \
  --image="$IMAGE" --set-secrets="$SECRETS" --set-env-vars="$ENVVARS" \
  --memory=1Gi --min-instances=0 --max-instances=2

URL="$(gcloud run services describe staffmind-api --region="$REGION" --format='value(status.url)')"
HOST="${URL#https://}"
sed -i "s#REPLACE-WITH-CLOUD-RUN-URL#${HOST}#" frontend/vercel.json
echo "API: $URL"
echo "frontend/vercel.json now proxies /api to $HOST."

if [ "$MODE" != "prod" ]; then
  gcloud run jobs deploy staffmind-seed --region="$REGION" --image="$IMAGE" \
    --set-secrets="$SECRETS" --set-env-vars="PYTHONPATH=/app,APP_ENV=staging,LLM_PROVIDER=mock" \
    --command=python --args=scripts/seed_dev_data.py
  gcloud run jobs execute staffmind-seed --region="$REGION" --wait
fi
