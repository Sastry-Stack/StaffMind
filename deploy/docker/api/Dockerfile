# StaffMind — API image (FastAPI / uvicorn).
#
# Multi-stage build. Builder installs Python deps into system site-packages;
# runtime copies them into a slim image without compilers, runs as non-root,
# and uses tini as PID-1 so SIGTERM forwards cleanly to uvicorn workers.
#
# This file is structurally identical to Dockerfile.worker / Dockerfile.beat /
# Dockerfile.migrate — only the CMD differs. Docker's layer cache reuses
# every layer except the last across all four builds.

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

EXPOSE 8700

ENTRYPOINT ["/usr/bin/tini", "--"]

# API role — FastAPI via uvicorn.
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8700"]
