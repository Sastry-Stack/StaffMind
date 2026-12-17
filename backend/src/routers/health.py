
from __future__ import annotations

import asyncio
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from src.core.config import get_settings
from src.core.logging import get_logger
from src.db.session import get_engine
from src.schemas.common import HealthStatus

log = get_logger(__name__)

router = APIRouter(prefix="/api/v1", tags=["health"])


VERSION = "0.1.0"

_CRITICAL_SERVICES = {"postgres", "redis"}

_NOT_IN_USE_SERVICES = {"nats", "meilisearch", "minio"}

HEALTH_SERVICES: tuple[str, ...] = (
    "postgres",
    "redis",
    "nats",
    "meilisearch",
    "minio",
)


def _nats_monitoring_url() -> str:
    settings = get_settings()
    explicit = getattr(settings, "NATS_MONITORING_URL", None) or None
    if explicit:
        return explicit
    parsed = urlparse(settings.NATS_URL)
    host = parsed.hostname or "localhost"
    port = 8713 if host == "localhost" else 8222
    return f"http://{host}:{port}/healthz"


_DEP_PROBE_TIMEOUT_S = 3.0


def _exc_detail(exc: BaseException) -> str:
    return str(exc) or type(exc).__name__


async def _check_postgres() -> str:
    try:
        engine = get_engine()

        async def _ping() -> None:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

        await asyncio.wait_for(_ping(), timeout=_DEP_PROBE_TIMEOUT_S)
        return "ok"
    except Exception as exc:
        log.warning("health.postgres_failed", error=_exc_detail(exc))
        return "fail"


async def _check_http(name: str, url: str, *, timeout: float = 2.0) -> str:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
        if resp.status_code < 400:
            return "ok"
        log.warning(f"health.{name}_bad_status", status=resp.status_code)
        return "fail"
    except Exception as exc:
        log.warning(f"health.{name}_failed", error=_exc_detail(exc))
        return "fail"


def classify_schema(
    current: set[str], heads: set[str], known: set[str]
) -> str:
    if not heads or not known:
        return "unknown"
    if not current:
        return "behind"
    if current == heads:
        return "ok"
    if current <= known:
        return "behind"
    return "ahead"


@lru_cache(maxsize=1)
def _migration_graph() -> tuple[frozenset[str], frozenset[str]]:
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        root = Path(__file__).resolve().parents[2]
        ini = root / "alembic.ini"
        if not ini.exists():
            return frozenset(), frozenset()
        cfg = Config(str(ini))
        cfg.set_main_option("script_location", str(root / "alembic"))
        script = ScriptDirectory.from_config(cfg)
        heads = frozenset(script.get_heads())
        known = frozenset(r.revision for r in script.walk_revisions())
        return heads, known
    except Exception as exc:
        log.warning("health.migration_graph_unreadable", error=_exc_detail(exc))
        return frozenset(), frozenset()


async def _check_schema(*, postgres_ok: bool) -> tuple[str, dict[str, Any]]:
    heads, known = _migration_graph()
    if not heads:
        return "unknown", {}
    if not postgres_ok:
        return "unknown", {}
    try:
        engine = get_engine()

        async def _read() -> set[str]:
            async with engine.connect() as conn:
                rows = await conn.execute(text("SELECT version_num FROM alembic_version"))
                return {r[0] for r in rows}

        current = await asyncio.wait_for(_read(), timeout=_DEP_PROBE_TIMEOUT_S)
    except Exception as exc:
        log.warning("health.schema_version_unreadable", error=_exc_detail(exc))
        current = set()

    state = classify_schema(current, set(heads), set(known))
    return state, {"current": sorted(current), "expected": sorted(heads)}


async def _check_redis() -> str:
    try:
        from src.core.redis_client import async_redis

        client = async_redis(
            socket_connect_timeout=_DEP_PROBE_TIMEOUT_S,
            socket_timeout=_DEP_PROBE_TIMEOUT_S,
        )
        try:
            await asyncio.wait_for(client.ping(), timeout=_DEP_PROBE_TIMEOUT_S)
            return "ok"
        finally:
            await client.aclose()
    except Exception as exc:
        log.warning("health.redis_failed", error=_exc_detail(exc))
        return "fail"


@router.get(
    "/health/liveness",
    summary="Liveness probe",
    description=(
        "Always returns 200 if the API process is responsive. Used by "
        "Docker / k8s container healthchecks. Does NOT inspect external "
        "dependencies — Iron Rule 8 says transient external outages must "
        "not kill an otherwise-serving API."
    ),
)
async def health_liveness() -> dict[str, str]:
    return {"status": "ok", "version": VERSION}


@router.get(
    "/health/readiness",
    summary="Readiness probe",
    description=(
        "Returns 200 only when CRITICAL dependencies (postgres + redis) "
        "are reachable; 503 otherwise. Used by load balancers to decide "
        "whether to route traffic."
    ),
)
async def health_readiness() -> Any:
    pg, rd = await asyncio.gather(_check_postgres(), _check_redis())
    schema, schema_detail = await _check_schema(postgres_ok=(pg == "ok"))
    services = {"postgres": pg, "redis": rd, "schema": schema}
    all_critical_ok = pg == "ok" and rd == "ok" and schema != "behind"
    payload: dict[str, Any] = {
        "status": "ok" if all_critical_ok else "not_ready",
        "version": VERSION,
        "services": services,
    }
    if schema_detail:
        payload["schema_revision"] = schema_detail
    if schema == "behind":
        payload["detail"] = (
            "Database schema is behind this build — run `alembic upgrade head` "
            "(in Azure Container Apps: `az containerapp job start --name migrate`). "
            "Serving traffic now would 500 on every query touching a migrated table."
        )
    http_status = (
        status.HTTP_200_OK if all_critical_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return JSONResponse(status_code=http_status, content=payload)


@router.get(
    "/health",
    summary="Full diagnostic health check",
    description=(
        "Reports DB / Redis / NATS / Meilisearch / MinIO. The three this "
        "build does not use report `not_in_use` and never move the overall "
        "status. Returns 200 with `status: degraded` when an IN-USE but "
        "non-critical dependency is down; returns 503 ONLY when a CRITICAL "
        "dep (postgres / redis) is down. Iron Rule 8: degraded state is "
        "visible, not fatal. The body is a superset of `HealthStatus` — it "
        "also carries `email` and `not_in_use`."
    ),
)
async def health() -> Any:
    settings = get_settings()
    pg_task = _check_postgres()
    redis_task = _check_redis()
    nats_task = _check_http("nats", _nats_monitoring_url())
    meili_task = _check_http("meilisearch", f"{settings.MEILI_HOST}/health")
    minio_task = _check_http("minio", f"{settings.S3_ENDPOINT}/minio/health/live")

    pg, rd, nats, meili, minio = await asyncio.gather(
        pg_task, redis_task, nats_task, meili_task, minio_task
    )

    probed = {
        "postgres": pg,
        "redis": rd,
        "nats": nats,
        "meilisearch": meili,
        "minio": minio,
    }
    services = {
        name: ("not_in_use" if name in _NOT_IN_USE_SERVICES else state)
        for name, state in probed.items()
    }

    in_use_ok = all(
        state == "ok"
        for name, state in probed.items()
        if name not in _NOT_IN_USE_SERVICES
    )
    critical_ok = all(probed[name] == "ok" for name in _CRITICAL_SERVICES)
    if in_use_ok:
        overall = "ok"
    elif critical_ok:
        overall = "degraded"
    else:
        overall = "fail"

    payload = HealthStatus(status=overall, version=VERSION, services=services)
    body = payload.model_dump()
    body["email"] = _email_health()
    body["not_in_use"] = {
        name: state for name, state in probed.items() if name in _NOT_IN_USE_SERVICES
    }
    http_status = (
        status.HTTP_200_OK if critical_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return JSONResponse(status_code=http_status, content=body)


def _email_health() -> dict[str, Any]:
    try:
        from src.notifications.email import provider_status

        st = provider_status()
        return {
            "provider": st["provider"],
            "enabled": st["enabled"],
            "configured": st["active_configured"],
            "providers_configured": st["configured"],
            "status": (
                "ok" if (st["enabled"] and st["active_configured"])
                else "disabled" if not st["enabled"]
                else "unconfigured"
            ),
        }
    except Exception as exc:
        return {"status": "error", "detail": type(exc).__name__}


@router.get(
    "/version",
    summary="App + spec version",
    description="Returns app version and the spec version it targets.",
)
async def version() -> dict[str, str]:
    return {
        "app_version": VERSION,
        "spec_version": "1.0",
        "phase": "production",
    }
