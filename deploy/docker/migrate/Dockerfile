# StaffMind — One-shot Alembic migration image.
#
# Runs `alembic upgrade head` and exits. In Azure deploy this as a
# Container Apps Job (not a regular Container App), triggered manually or
# from CI before each release. Never run migrations from the API container's
# startup — that races across replicas.
#
# Structurally identical to Dockerfile.api / Dockerfile.worker / Dockerfile.beat.

# ─── Stage 1: builder ────────────────────────────────────────────────────────
FROM python:3.12-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential \
      libpq-dev \
      curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/pyproject.toml README.md ./
COPY backend/src/ ./src/

RUN pip install --upgrade pip \
    && pip install -e ".[dev]"

# ─── Stage 2: runtime ────────────────────────────────────────────────────────
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

RUN apt-get update && apt-get install -y --no-install-recommends \
      libpq5 \
      curl \
      tini \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 pinacca
WORKDIR /app

COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin/ /usr/local/bin/

COPY --chown=pinacca:pinacca backend/pyproject.toml backend/alembic.ini README.md ./
COPY --chown=pinacca:pinacca backend/src/ ./src/
COPY --chown=pinacca:pinacca backend/alembic/ ./alembic/
COPY --chown=pinacca:pinacca backend/scripts/ ./scripts/

USER pinacca

# No EXPOSE — short-lived job.

ENTRYPOINT ["/usr/bin/tini", "--"]

# One-shot migration. Exits 0 on success, non-zero on failure. CI and a
# Container Apps JOB inspect the exit code — that is still the preferred shape.
#
# MIGRATE_KEEP_ALIVE exists because some deployment platforms cannot create a
# Container Apps Job at all, only long-running Container Apps. Validra is one:
# its Terraform has modules for acr / container_app / postgresql / redis and no
# job primitive, so it deploys this image as an App. The container then does its
# work, exits 0, and the platform reports `revision=Stopped, replicas=0` and
# marks the whole deployment FAILED — for the one thing a one-shot container is
# supposed to do (observed on staffmind-Hackathon, 2026-08-31).
#
#   unset  → exit after migrating. Local compose depends on exactly this
#            (`condition: service_completed_successfully`), so the default must
#            not change or `docker compose up` waits forever.
#   "true" → idle after migrating, so a Container App sees a live replica.
#
# A FAILED migration still exits non-zero either way, so it crash-loops and is
# visible. Deploy with ingress disabled and min=max=1 replicas: alembic takes no
# lock, so two replicas starting together would both run `upgrade head`.
CMD ["sh", "-c", "alembic upgrade head || exit 1; if [ \"$MIGRATE_KEEP_ALIVE\" = \"true\" ]; then exec sleep infinity; fi"]
