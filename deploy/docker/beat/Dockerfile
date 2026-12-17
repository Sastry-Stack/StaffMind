# StaffMind — Celery beat scheduler image.
#
# Single-replica scheduler that fires periodic tasks defined in
# src/jobs/celery_app.py beat_schedule. The worker consumes them; beat
# only dispatches.
#
# IMPORTANT: deploy this with min_replicas=max_replicas=1. Running multiple
# beat replicas causes duplicate schedule firings.
#
# Structurally identical to Dockerfile.api / Dockerfile.worker / Dockerfile.migrate.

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

# Beat writes a celerybeat-schedule file (gdbm) at runtime to remember last-fired
# times across restarts. The default path is the CWD, which would be /app — but
# WORKDIR creates /app as root and we drop privileges to `pinacca` below.
# Create a dedicated state dir owned by pinacca instead, and point beat at it.
RUN mkdir -p /var/lib/pinacca/beat && chown -R pinacca:pinacca /var/lib/pinacca

COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin/ /usr/local/bin/

COPY --chown=pinacca:pinacca backend/pyproject.toml backend/alembic.ini README.md ./
COPY --chown=pinacca:pinacca backend/src/ ./src/
COPY --chown=pinacca:pinacca backend/alembic/ ./alembic/
COPY --chown=pinacca:pinacca backend/scripts/ ./scripts/

USER pinacca

# No EXPOSE — beat has no inbound port.

ENTRYPOINT ["/usr/bin/tini", "--"]

# Beat role — Celery scheduler. Single replica only. Schedule file lives in
# the writable state dir created above so a corrupt schedule can be rewritten
# on next boot.
CMD ["celery", "-A", "src.jobs.celery_app", "beat", \
     "--loglevel=info", \
     "--schedule=/var/lib/pinacca/beat/celerybeat-schedule"]
