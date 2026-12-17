#!/usr/bin/env bash
# Apply the Azure Container Apps configuration this app needs to actually run.
#
#   RG=rg-val-staffmind-sandbox APP_PREFIX=ca-val-crm- APP_SUFFIX=-sandbox \
#     scripts/aca_configure.sh                # DRY RUN: prints the plan
#
#   ... APPLY=1 scripts/aca_configure.sh      # executes it
#
# WHY THIS EXISTS. `docker-compose.aca.yml` hardcodes docker-compose hostnames
# --- `@postgres:5432`, `redis://redis:6379`, `http://meilisearch:7700`. Those
# are correct for docker-compose and resolve to NOTHING in Azure Container Apps,
# where the pipeline renames every app (`postgres` becomes
# `ca-val-crm-postgres-sandbox`). So `az containerapp compose create` produces a
# stack that starts cleanly and cannot reach its own database.
#
# That has now been diagnosed and hand-fixed on two separate environments, and
# docs/DEPLOY-ACA.md carried the warning both times: hand-fixes vanish on the
# next deploy. This script is the fix living in the repo instead of in someone's
# terminal history. Run it as a deploy STEP, every time. It is idempotent --
# re-running changes nothing that is already correct.
#
# WHAT IT DOES
#   1. Internal TCP ingress on postgres + redis. HTTP ingress cannot carry those
#      protocols; it is also what makes a database answer a browser with
#      "upstream connect error", and what put a public FQDN on one.
#   2. Rewrites the service URLs on api / worker / beat / migrate to the REAL
#      app names, as one clean value each.
#   3. Removes ingress from the worker and beat apps, which serve no HTTP
#      and are killed on a loop for failing a probe they cannot answer.
#   4. Points the frontend's nginx at the api app (API_UPSTREAM + API_SCHEME).
#   5. Closes the demo-credentials panel.
#
# WHAT IT DELIBERATELY DOES NOT DO
#   * Set APP_ENV=production. That flips the fail-fast config guard, and doing
#     it in the same step as the wiring means two classes of failure land at
#     once. Set it deliberately, after this reports clean.
#   * Run migrations or create users. Those are separate, ordered steps -- see
#     the end of the output.
#   * Print a secret. Values go in through `az containerapp secret set` and are
#     referenced as `secretref:`; nothing sensitive reaches stdout or a
#     revision's command line.
set -euo pipefail

RG="${RG:?set RG to the resource group holding the container apps}"
APP_PREFIX="${APP_PREFIX:-ca-val-crm-}"
APP_SUFFIX="${APP_SUFFIX:--sandbox}"
APPLY="${APPLY:-0}"

# Secrets. Required only when applying: a dry run should work with none of them
# so the plan can be reviewed by someone who holds no credentials.
PGPASS="${POSTGRES_PASSWORD:-}"
PGDB="${POSTGRES_DB:-staffmind}"
PGUSER="${POSTGRES_USER:-pinacca}"
# Set these to point at MANAGED services instead of the bundled container apps.
# The bundled postgres is STATELESS -- every restart loses every row -- so for
# production this is the variable that matters most on the page.
EXTERNAL_DATABASE_URL="${EXTERNAL_DATABASE_URL:-}"
EXTERNAL_REDIS_URL="${EXTERNAL_REDIS_URL:-}"

app() { echo "${APP_PREFIX}$1${APP_SUFFIX}"; }

API=$(app api); WORKER=$(app worker); BEAT=$(app beat)
MIGRATE=$(app migrate); FRONTEND=$(app frontend)
PG=$(app postgres); REDIS=$(app redis); NATS=$(app nats)
MEILI=$(app meilisearch); MINIO=$(app minio)

run() {
  if [[ "${APPLY}" == "1" ]]; then
    echo "  + $*"
    "$@"
  else
    echo "  would run: $*"
  fi
}

echo "Resource group : ${RG}"
echo "App names      : ${APP_PREFIX}<service>${APP_SUFFIX}"
echo "Mode           : $([[ "${APPLY}" == "1" ]] && echo APPLY || echo 'DRY RUN (set APPLY=1 to execute)')"
echo

# ── Preflight ────────────────────────────────────────────────────────────────
# Fail on a missing app rather than half-configuring the stack. A typo'd prefix
# would otherwise silently configure nothing and report success.
#
# The bundled data services are required only when they are what we are using.
# Pointing at a MANAGED database -- the recommendation for production -- means
# no postgres container app exists at all, and an earlier version of this
# preflight refused to run in exactly that case. Found by dry-running against
# rg-staffmind-dev, which uses a managed Postgres and has no postgres app.
required=("${API}" "${WORKER}" "${BEAT}" "${FRONTEND}")
[[ -z "${EXTERNAL_DATABASE_URL}" ]] && required+=("${PG}")
[[ -z "${EXTERNAL_REDIS_URL}" ]] && required+=("${REDIS}")

missing=(); denied=()
for a in "${required[@]}"; do
  # Absent and forbidden are DIFFERENT answers that send you to different
  # people. Collapsing them into "not found" sends someone hunting a typo in
  # the prefix when the real problem is their role assignment -- the exact
  # class of wrong diagnosis this tooling exists to prevent.
  if err=$(az containerapp show -n "${a}" -g "${RG}" -o none 2>&1); then
    continue
  fi
  case "${err}" in
    *AuthorizationFailed*|*"does not have authorization"*) denied+=("${a}") ;;
    *) missing+=("${a}") ;;
  esac
done
if (( ${#denied[@]} )); then
  echo "Not authorized to read these container apps. This is a PERMISSIONS" >&2
  echo "problem, not a naming one -- you need Contributor or equivalent on" >&2
  echo "${RG}:" >&2
  printf '  %s\n' "${denied[@]}" >&2
  echo "Signed in as: $(az account show --query user.name -o tsv 2>/dev/null || echo unknown)" >&2
  exit 1
fi
if (( ${#missing[@]} )); then
  echo "These container apps do not exist (check RG / APP_PREFIX / APP_SUFFIX):" >&2
  printf '  %s\n' "${missing[@]}" >&2
  exit 1
fi
echo "Preflight      : all core apps found"
echo

if [[ "${APPLY}" == "1" && -z "${EXTERNAL_DATABASE_URL}" && -z "${PGPASS}" ]]; then
  echo "POSTGRES_PASSWORD is required (or set EXTERNAL_DATABASE_URL to point at" >&2
  echo "a managed database instead of the bundled, STATELESS container app)." >&2
  exit 1
fi

# ── 1. Data services: internal TCP ingress ───────────────────────────────────
# Also the security fix: external ingress on a database is a hole. Whoever
# enabled it was chasing "make the URL work", which it never could.
echo "1. Data-service ingress (internal, TCP)"
ingress_targets=()
[[ -z "${EXTERNAL_DATABASE_URL}" ]] && ingress_targets+=("${PG}:5432")
[[ -z "${EXTERNAL_REDIS_URL}" ]] && ingress_targets+=("${REDIS}:6379")
if (( ${#ingress_targets[@]} == 0 )); then
  echo "   skipped -- both data services are managed (EXTERNAL_*_URL set)"
fi
for pair in "${ingress_targets[@]+"${ingress_targets[@]}"}"; do
  name="${pair%:*}"; port="${pair##*:}"
  run az containerapp ingress enable -n "${name}" -g "${RG}" \
      --type internal --transport tcp --target-port "${port}" \
      --exposed-port "${port}" -o none
done
echo

# ── 1b. Apps that serve no HTTP must have NO ingress ─────────────────────────
# A Celery worker and a Celery beat scheduler listen on no port. Given HTTP
# ingress they can never satisfy ACA's probe, so ACA kills them -- `beat` in
# rg-staffmind-dev had restarted 558 times while working perfectly each time,
# for about four minutes. Every job on a daily cron therefore never fired.
echo "1b. Headless apps (worker, beat) -- ingress removed"
for a in "${WORKER}" "${BEAT}"; do
  cur=$(az containerapp show -n "${a}" -g "${RG}" \
          --query "properties.configuration.ingress.targetPort" -o tsv 2>/dev/null || true)
  if [[ -z "${cur}" || "${cur}" == "None" ]]; then
    echo "   ${a}: already headless"
    continue
  fi
  echo "   ${a}: ingress on :${cur} -- it serves no HTTP, so this is why it restarts"
  run az containerapp ingress disable -n "${a}" -g "${RG}" -o none
done

# `migrate` cannot be fixed here: it is a one-shot that exits when finished, and
# ACA can only read that as a failed long-running app. It belongs as an ACA JOB
# (docs/DEPLOY-ACA.md says so). Reported, not touched -- converting an app to a
# job is a create/delete, not a setting, and not something a wiring script
# should do unasked.
# Joined onto one line: more than one revision can be active, and two states
# separated by a newline breaks the sentence this prints around them.
mig_state=$(az containerapp revision list -n "${MIGRATE}" -g "${RG}" \
              --query "[?properties.active].properties.runningState" -o tsv 2>/dev/null \
              | tr '\n' ' ' | sed 's/  *$//' || true)
if [[ -n "${mig_state}" ]]; then
  echo "   ${MIGRATE}: ${mig_state} -- expected. It is a one-shot deployed as an"
  echo "     app; make it an ACA Job so 'did migrations run' is answerable."
fi
echo

# ── 2. Service URLs on every app that talks to them ──────────────────────────
# `<app-name>:<port>` -- NOT the compose service name. One clean value each:
# a previous pipeline concatenated KEY=value pairs into a single secret and left
# a literal <PG_HOST> placeholder, which is why this is spelled out here rather
# than templated somewhere less visible.
DB_URL="${EXTERNAL_DATABASE_URL:-postgresql+asyncpg://${PGUSER}:${PGPASS}@${PG}:5432/${PGDB}}"
DB_URL_SYNC="${EXTERNAL_DATABASE_URL:+}"
if [[ -n "${EXTERNAL_DATABASE_URL}" ]]; then
  # Same target, sync driver: strip the +asyncpg the async URL carries.
  DB_URL_SYNC="${EXTERNAL_DATABASE_URL/postgresql+asyncpg:/postgresql:}"
else
  DB_URL_SYNC="postgresql://${PGUSER}:${PGPASS}@${PG}:5432/${PGDB}"
fi
RD_URL="${EXTERNAL_REDIS_URL:-redis://${REDIS}:6379/0}"

echo "2. Connection strings on api / worker / beat / migrate"
echo "   postgres -> ${PG}:5432        (value passed as a secret, not shown)"
echo "   redis    -> ${RD_URL//:*@/:***@}"
for a in "${API}" "${WORKER}" "${BEAT}" "${MIGRATE}"; do
  az containerapp show -n "${a}" -g "${RG}" -o none 2>/dev/null || {
    echo "   (skipping ${a} -- not present; migrate may be an ACA Job)"; continue; }
  # Secrets first, then env vars that REFERENCE them. Never inline: a value in
  # `--set-env-vars` is stored in the revision spec in plaintext.
  #
  # MEILI_HOST / S3_ENDPOINT carry NO PORT, which looks wrong and is not: ACA
  # routes east-west HTTP by app name to whatever the target app's ingress
  # targetPort is, so `http://<app>:7700` asks for port 7700 on the INGRESS
  # (which listens on 80/443) and fails. Copied from the working
  # rg-staffmind-dev deployment rather than reasoned about -- an earlier version
  # of this script appended the container ports and would have left search and
  # document storage quietly broken while everything else came up green.
  run az containerapp secret set -n "${a}" -g "${RG}" -o none --secrets \
      "database-url=${DB_URL}" \
      "database-url-sync=${DB_URL_SYNC}" \
      "redis-url=${RD_URL}"
  run az containerapp update -n "${a}" -g "${RG}" -o none --set-env-vars \
      "DATABASE_URL=secretref:database-url" \
      "DATABASE_URL_SYNC=secretref:database-url-sync" \
      "REDIS_URL=secretref:redis-url" \
      "NATS_URL=nats://${NATS}:4222" \
      "MEILI_HOST=http://${MEILI}" \
      "S3_ENDPOINT=http://${MINIO}"
done
echo

# ── 3. The frontend's nginx must reach the API over ingress ──────────────────
# The nastiest failure of the set: the SPA loads and every request then fails,
# which reads as an application bug rather than a deploy one.
echo "3. Frontend -> API proxy"
API_FQDN=$(az containerapp show -n "${API}" -g "${RG}" \
             --query properties.configuration.ingress.fqdn -o tsv 2>/dev/null || true)
if [[ -z "${API_FQDN}" ]]; then
  echo "   ! ${API} has no ingress FQDN -- enable ingress on it first." >&2
  exit 1
fi

# The INTERNAL form, `<app>.internal.<env-domain>`. An app with EXTERNAL
# ingress reports the external FQDN in `ingress.fqdn`, and using that would
# send east-west traffic out to the public edge and back -- it happens to work,
# so it would have looked correct. The known-good rg-staffmind-dev deployment
# uses the internal form with an externally-ingressed api app, so that is what
# this sets. Already-internal apps report the `.internal.` name themselves, so
# only add it when it is absent.
if [[ "${API_FQDN}" == *".internal."* ]]; then
  API_UPSTREAM="${API_FQDN}"
else
  API_UPSTREAM="${API_FQDN/./.internal.}"
fi
echo "   API_UPSTREAM -> ${API_UPSTREAM}"
echo "   (external FQDN is ${API_FQDN} -- deliberately NOT used: east-west"
echo "    traffic should not leave the environment)"
run az containerapp update -n "${FRONTEND}" -g "${RG}" -o none --set-env-vars \
    "API_UPSTREAM=${API_UPSTREAM}" \
    "API_SCHEME=https" \
    "SHOW_DEMO_CREDENTIALS=false"
echo

# ── Next steps, in order ─────────────────────────────────────────────────────
FE_FQDN=$(az containerapp show -n "${FRONTEND}" -g "${RG}" \
            --query properties.configuration.ingress.fqdn -o tsv 2>/dev/null || echo "<frontend-fqdn>")
cat <<NEXT
Next, in this order:

  1. Verify the wiring took:
       python scripts/check_deploy.py https://${API_FQDN} https://${FE_FQDN}
     Expect postgres + redis "ok". Nothing below works until they are.

  2. Migrations:
       az containerapp job start --name ${MIGRATE} -g ${RG}
     (or run 'alembic upgrade head' from the api image). check_deploy reports
     schema state, so re-run it after.

  3. First administrator -- only needed once, and only for APP_ENV=production,
     where SSO is the sole way in:
       ADMIN_EMAIL=<a real Entra address> python scripts/bootstrap_prod.py

  4. APP_ENV=production, deliberately and on its own. The fail-fast guard will
     refuse to boot while anything unsafe remains and will name each item. Also
     required, and NOT checked by that guard:
       ENTRA_REDIRECT_URI=https://${API_FQDN}/api/v1/auth/sso/callback
         (that exact URI registered in the Entra app registration)
       FRONTEND_BASE_URL=https://${FE_FQDN}
         (without it the post-SSO redirect has nowhere to land: login hangs)

  5. For real production, replace the BUNDLED postgres and redis -- they are
     stateless container apps and lose every row on restart. Re-run this script
     with EXTERNAL_DATABASE_URL / EXTERNAL_REDIS_URL pointing at Azure Database
     for PostgreSQL Flexible Server (pgvector enabled) and Azure Cache.
NEXT
