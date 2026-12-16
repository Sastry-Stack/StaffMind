# StaffMind — Postgres image.
#
# Wraps the official pgvector/pgvector:pg16 image so the Pinacca init SQL is
# baked into the image (rather than relying on a volume mount at runtime).
# Anything in /docker-entrypoint-initdb.d/ runs ONCE when the data volume is
# first created — subsequent restarts skip it.
#
# In Azure, do NOT deploy this. Use Azure Database for PostgreSQL Flexible
# Server with the `vector` extension enabled at provisioning time.

FROM pgvector/pgvector:pg16

# Baked init script (runs once when the data dir is empty).
COPY scripts/postgres-init.sql /docker-entrypoint-initdb.d/00-init.sql

# Default DB/user/password come from POSTGRES_* env vars at container start
# (set in docker-compose.yml). Listen on 5432 — the standard Postgres port.
EXPOSE 5432

HEALTHCHECK --interval=5s --timeout=3s --retries=10 \
  CMD pg_isready -U "$POSTGRES_USER" || exit 1
