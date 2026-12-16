#!/usr/bin/env bash
# Pull Dynamics 365 into the local StaffMind using YOUR Azure login, not the app
# registration.
#
#   scripts/pull_d365_as_me.sh                  # connectivity check only
#   scripts/pull_d365_as_me.sh accounts         # one entity
#   scripts/pull_d365_as_me.sh all              # accounts, contacts, leads, opps
#
# WHY THIS EXISTS. Dataverse refuses a service principal until a Power Platform
# admin creates an Application User for it in the target environment
# (0x80072560, "the user is not a member of the organization"). A human who
# already has Dynamics access needs no such record — they ARE a member. So this
# runs the same importer under a DELEGATED token and unblocks the migration
# without waiting on an admin.
#
# THE TOKEN IS NEVER STORED. It is minted per run, passed to one `docker exec`
# process, and expires in about an hour. It is not written to .env, not logged
# (only its length is), and there is no HTTP endpoint that accepts one — that
# would turn the app into a credential forwarder.
#
# READ-ONLY still holds. The connector refuses any method but GET by URL host,
# regardless of whose token it is carrying, so a delegated token with write
# privileges in Dynamics still cannot write from here
# (tests/test_dynamics_read_only.py).
set -euo pipefail

# Git Bash on Windows rewrites arguments that look like POSIX paths, so
# `/app/pull_d365.py` reached docker as `C:/…/Git/app/pull_d365.py`. Harmless
# elsewhere; required here.
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"

ENTITY="${1:-check}"
REGION_CODE="${REGION_CODE:-US}"
CONTAINER="${CONTAINER:-pinacca-api}"

BASE_URL="$(grep -E '^DYNAMICS_BASE_URL=' .env | head -1 | cut -d= -f2-)"
if [[ -z "${BASE_URL}" ]]; then
  echo "DYNAMICS_BASE_URL is not set in .env" >&2
  exit 1
fi
echo "Target environment : ${BASE_URL}"
echo "Signed in as       : $(az account show --query user.name -o tsv)"

# --resource is the Dataverse environment itself; the CLI is a pre-consented
# first-party client, so no app registration is involved on this path.
TOKEN="$(az account get-access-token --resource "${BASE_URL}" --query accessToken -o tsv)"
if [[ -z "${TOKEN}" ]]; then
  echo "Could not mint a Dataverse token — is 'az login' current?" >&2
  exit 1
fi
echo "Delegated token    : issued (${#TOKEN} chars, ~1h)"
echo

# -e passes the token to THIS process only. It is not in the image, not in .env,
# and gone when the process exits.
docker exec \
  -e "DYNAMICS_ACCESS_TOKEN=${TOKEN}" \
  -e "DYNAMICS_DEV_MOCK=False" \
  -e "DYNAMICS_BASE_URL=${BASE_URL}" \
  -e "PULL_ENTITY=${ENTITY}" \
  -e "PULL_REGION_CODE=${REGION_CODE}" \
  "${CONTAINER}" python /app/pull_d365.py
