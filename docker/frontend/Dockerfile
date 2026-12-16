# StaffMind — Frontend image.
#
# Two-stage build: compile the Vite bundle with Node, then serve the
# static output via nginx on port 8701. Nginx also reverse-proxies
# `/api/*` to the api container so the SPA can call relative URLs.

# ─── Stage 1: build the SPA ──────────────────────────────────────────────────
FROM node:20-bookworm-slim AS build

WORKDIR /app

# Lockfile-first for cacheable installs. The prototype's lock was removed
# during the migration; npm-install regenerates one on first build and
# subsequent rebuilds will reuse it via Docker's layer cache.
#
# NOTE on the `|| npm install` fallback: the ACR deploy pipeline was
# injecting this fallback itself but with a syntax error (semicolon
# before ||, `npm ci --silent; || npm install --silent;`) that Debian's
# /bin/sh rejects. We now write the fallback inline in the correct
# form so the pipeline has nothing to add. If the lock file drifts
# from package.json in CI, npm ci fails and we transparently fall
# back to `npm install` — same net result, no build break.
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci --silent || npm install --silent; else npm install --no-audit --no-fund --silent; fi

# Source tree.
COPY frontend/ ./
# Override the API target to the container hostname; Vite proxies during
# `npm run dev` aren't used in this image — nginx handles the proxy at runtime.
ENV VITE_API_TARGET=http://api:8700
# Demo credentials are OPT-IN (CTO-REVIEW-V1 H-9): only a build that
# explicitly passes --build-arg SHOW_DEMO_CREDENTIALS=true renders the
# demo panel / pre-filled admin form. Default (prod) = blank login.
ARG SHOW_DEMO_CREDENTIALS=false
ENV VITE_SHOW_DEMO_CREDENTIALS=${SHOW_DEMO_CREDENTIALS}
RUN npm run build

# ─── Stage 2: serve with nginx ───────────────────────────────────────────────
FROM nginx:1.25-alpine AS runtime

# Drop the default config; replace with one that listens on 8701 and proxies /api.
RUN rm /etc/nginx/conf.d/default.conf

# Site config lives as a TEMPLATE under /etc/nginx/templates/ — the
# nginx image's `/docker-entrypoint.d/20-envsubst-on-templates.sh`
# runs envsubst on every `.template` file in that directory at
# container start and writes the result to /etc/nginx/conf.d/ (same
# filename minus the .template suffix). That lets us hold the API
# upstream in an env var, so:
#   * local docker-compose:  API_UPSTREAM=api:8700 (compose DNS)
#   * Azure Container Apps:  API_UPSTREAM=<api-app-fqdn>:80
# Previous version hard-coded `api:8700`, which crashed nginx in ACA
# with `host not found in upstream "api"` because no docker-compose
# service DNS exists there.
COPY docker/frontend/staffmind.conf.template /etc/nginx/templates/staffmind.conf.template

# Default upstream — works out of the box for docker-compose. Any
# non-compose environment (ACA, k8s, bare docker run) MUST override.
ENV API_UPSTREAM=api:8700

# Scheme nginx uses to reach the API. docker-compose talks plain HTTP to the
# `api` service; Azure Container Apps' ingress is HTTPS-only, so ACA MUST set
# API_SCHEME=https (and API_UPSTREAM to the api app FQDN with no port). Held
# as an env var so the same image serves both without a rebuild.
ENV API_SCHEME=http

COPY --from=build /app/dist /usr/share/nginx/html

# Runtime SPA config (window.__RUNTIME_ENV__) — lets deploy-time env vars flip
# behaviour without a rebuild. The template is rendered to
# /usr/share/nginx/html/env-config.js at container start by the hook script.
# Default OFF so demo credentials stay opt-in (H-9).
ENV SHOW_DEMO_CREDENTIALS=false
COPY docker/frontend/env-config.js.template /etc/nginx/env-config.js.template
COPY docker/frontend/40-runtime-env.sh /docker-entrypoint.d/40-runtime-env.sh
# Strip any CR before chmod: a Windows (CRLF) checkout turns the shebang into
# `#!/bin/sh\r`, so the loader can't find the interpreter and the container
# exits 127 ("40-runtime-env.sh: not found"). Normalising here makes the image
# build correctly regardless of the host's git autocrlf setting.
RUN sed -i 's/\r$//' /docker-entrypoint.d/40-runtime-env.sh \
    && chmod +x /docker-entrypoint.d/40-runtime-env.sh

# Give the `nginx` user write access to the runtime dirs it needs before we
# drop privileges. The base image creates these owned by root, and nginx
# can't `mkdir` /var/cache/nginx/client_temp at startup otherwise.
RUN chown -R nginx:nginx /var/cache/nginx /var/run /var/log/nginx \
                          /usr/share/nginx/html /etc/nginx/conf.d \
    && touch /var/run/nginx.pid \
    && chown nginx:nginx /var/run/nginx.pid

EXPOSE 8701

# nginx binds 8701 (non-privileged), so we can run as the `nginx` user.
USER nginx
CMD ["nginx", "-g", "daemon off;"]
