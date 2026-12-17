# StaffMind — Meilisearch image.
#
# Wraps getmeili/meilisearch:v1.7 to default the env to development.
# Master key must still be supplied at runtime via MEILI_MASTER_KEY env var;
# never bake a real key into the image.
#
# Production options: self-host as a Container App with persistent volume,
# OR use Meilisearch Cloud. This image is fine for either, but for Cloud
# you'd skip the image entirely.

FROM getmeili/meilisearch:v1.7

# 7700: Meilisearch's only listening port (HTTP API + search).
EXPOSE 7700

# Dev-friendly defaults. In prod-style deployments, set MEILI_ENV=production
# via env var; this only sets a default for the dev compose.
ENV MEILI_ENV=development

# Master key is intentionally NOT set here — must come from .env / Key Vault
# at runtime. Without it Meilisearch starts in "no-auth" mode which is a
# security risk.

# Healthcheck: the official image is busybox-based with `nc` available;
# probe the listening port rather than the HTTP endpoint to avoid first-boot
# flakiness with --spider on HTTP/200.
HEALTHCHECK --interval=5s --timeout=3s --retries=20 --start-period=15s \
  CMD nc -z 127.0.0.1 7700 || exit 1
