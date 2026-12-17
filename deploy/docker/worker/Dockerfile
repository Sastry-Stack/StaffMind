# StaffMind — Celery worker image.
#
# Same Python environment as the API; only the CMD differs. The worker
# consumes Celery tasks dispatched to Redis (default broker) and runs them
# off the API request path — long-running enrichment, telemetry ingest,
# scheduled job execution, etc.
#
# Structurally identical to Dockerfile.api / Dockerfile.beat / Dockerfile.migrate;
# Docker layer cache reuses all builder layers.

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

# No EXPOSE — worker has no inbound port; it pulls jobs from Redis.

ENTRYPOINT ["/usr/bin/tini", "--"]

# Worker role — Celery worker, 4 concurrent slots. Tune --concurrency per
# Container App replica based on observed task latency vs CPU saturation.
CMD ["celery", "-A", "src.jobs.celery_app", "worker", \
     "--loglevel=info", \
     "--concurrency=4"]
