#!/bin/sh
# Render the SPA's runtime env config at container start, so deploy-time env
# vars (e.g. SHOW_DEMO_CREDENTIALS) flip behaviour without a rebuild. Runs via
# the nginx image's /docker-entrypoint.d/ hook, before nginx starts.
set -eu

# Default OFF (opt-in) — demo credentials never appear unless explicitly enabled.
: "${SHOW_DEMO_CREDENTIALS:=false}"
export SHOW_DEMO_CREDENTIALS

envsubst '${SHOW_DEMO_CREDENTIALS}' \
  < /etc/nginx/env-config.js.template \
  > /usr/share/nginx/html/env-config.js

echo "runtime-env: SHOW_DEMO_CREDENTIALS=${SHOW_DEMO_CREDENTIALS}"
