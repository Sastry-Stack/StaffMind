"""Health endpoints — Iron Rule 8 service-check.

Spec: docs/04-api-contract.md §4.18, docs/02-architecture.md §2.8.

Three endpoints:

* `GET /api/v1/health/liveness`  — LIVENESS. Returns 200 as long as the API
  process is responsive. Used by Docker / k8s container healthchecks.
  Never inspects external dependencies — a brief NATS hiccup must NOT
  cause the orchestrator to kill an otherwise-serving API (Iron Rule 8).

* `GET /api/v1/health/readiness` — READINESS. Returns 200 only when every
  CRITICAL dependency (postgres + redis) is reachable AND the database
  schema is at the migration head this code expects. Used by load
  balancers to decide whether to send traffic.

  The schema gate exists because a deployed API whose DB is behind on
  migrations answers every request touching the changed table with a 500,
  while still reporting itself healthy. That is exactly how a deploy that
  skipped `alembic upgrade head` (in ACA the `migrate` job is a MANUAL
  one-shot — nothing blocks the API from starting without it) turns into
  "login returns 500" with no signal pointing at the schema. A DB that is
  BEHIND the code fails readiness loudly; a DB that is AHEAD (an app
  rollback) does not — bricking a rollback would be worse than the bug.

* `GET /api/v1/health`       — FULL diagnostic. Reports every dependency,
  including the three this build does not use (NATS, Meili, MinIO), which
  are reported and never counted — see `_NOT_IN_USE_SERVICES`. Returns 200
  with body `status: degraded` when an in-use but non-critical dependency
  is down; only returns 503 when a CRITICAL dep (postgres / redis) is down.
"""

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


VERSION = "0.1.0-phase0"

# Critical = the API can't usefully serve traffic without these.
# Optional = degraded-mode acceptable per Iron Rule 8.
_CRITICAL_SERVICES = {"postgres", "redis"}

# Deployed, and touched by nothing. A repo-wide search finds no NATS client and
# no publisher, no Meilisearch query (global search is Postgres ILIKE — see
# routers/search.py) and no MinIO call (documents are Azure Blob). The bus is
# unlit by design, ADR-002.
#
# They were counted in `overall` anyway, which meant `/health` answered
# `degraded` every second of every day in production. On 2026-12-08 Redis
# stopped accepting connections for thirty minutes and this endpoint said
# exactly what it had said the day before — so nobody was alerted, and nobody
# could have been: a signal that is permanently red carries no information and
# cannot have an alarm attached to it. A dependency that no code path touches
# must not be able to move the verdict.
#
# The probes stay, and their answers stay published (under `not_in_use` in the
# body) — when NATS is finally lit, the check is already there and already
# truthful. They simply do not vote. That is how `_email_health` has always
# behaved: it reports CONFIGURATION in its own vocabulary, outside `services`,
# so it can inform without deciding. These three now behave the same way.
_NOT_IN_USE_SERVICES = {"nats", "meilisearch", "minio"}

#: Every dependency `/health` reports, in report order. `scripts/check_deploy.py`
#: pins its diagnosis table against this list (tests/test_check_deploy.py), and
#: tests/test_health.py pins this list against what the endpoint actually
#: returns — so a dependency added here without a diagnosis, or added to the
#: handler without being declared here, fails a test rather than shipping a
#: service the deploy verifier cannot explain.
HEALTH_SERVICES: tuple[str, ...] = (
    "postgres",
    "redis",
    "nats",
    "meilisearch",
    "minio",
)


def _nats_monitoring_url() -> str:
    """Derive the NATS monitoring endpoint.

    Precedence:
      1. Explicit override via `NATS_MONITORING_URL` env — used in
         production where NATS runs externally on a non-default port
         or behind a proxy. This is the only setting that guarantees
         the health check hits the right endpoint.
      2. Otherwise, derive from `NATS_URL` host:
         - host=='localhost' → port 8713 (docker-compose host-mapped)
         - anything else → port 8222 (container-internal default)

    Bug fix RA6-H1: this used to be hardcoded to `http://localhost:8222`,
    which only worked if NATS ran in the same container as the API.
    Prod audit RA-M1: the host-based fallback is wrong when NATS is
    external — `NATS_MONITORING_URL` unblocks that case.
    """
    settings = get_settings()
    explicit = getattr(settings, "NATS_MONITORING_URL", None) or None
    if explicit:
        return explicit
    parsed = urlparse(settings.NATS_URL)
    host = parsed.hostname or "localhost"
    port = 8713 if host == "localhost" else 8222
    return f"http://{host}:{port}/healthz"


# Wall-clock cap for a single dependency probe. Without this, an
# unreachable Postgres/Redis (dropped packets / wrong host / NSG block)
# makes the connect HANG — readiness then blocks for tens of seconds and
# ACA's own readiness probe hangs with it, so the app never goes healthy.
# A hard cap turns "hang" into a fast, explicit "fail" that names the dep.
_DEP_PROBE_TIMEOUT_S = 3.0


def _exc_detail(exc: BaseException) -> str:
    """Something a reader can act on, for exceptions that carry no message.

    `asyncio.wait_for` raises a bare `TimeoutError()`, so `str(exc)` is the
    empty string — which is how a probe failure reached the dev log as
    `health.redis_failed error=` and named nothing at all. The timeout IS the
    diagnosis here (a dependency that hangs rather than refuses is the exact
    shape of the 2026-12-08 outage), so the class name is the one thing the
    line must not drop.
    """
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
    """Reachable AND answering its health route — any 4xx counts as fail.

    This used to accept anything under 500, so a 404 read as healthy. A 404 on
    a health path is never good news: it is a wrong path, a doubled prefix, or
    an ACA ingress error page answering in place of the service — all of which
    then look identical to a service that is up. The whole point of this probe
    is to tell those apart, so it has to call them what they are.
    """
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
        if resp.status_code < 400:
            return "ok"
        # Status only — the URL can carry an endpoint credential.
        log.warning(f"health.{name}_bad_status", status=resp.status_code)
        return "fail"
    except Exception as exc:
        log.warning(f"health.{name}_failed", error=_exc_detail(exc))
        return "fail"


def classify_schema(
    current: set[str], heads: set[str], known: set[str]
) -> str:
    """Pure decision: is the DB's alembic revision usable by THIS code?

    ``current`` = revisions stamped in the DB, ``heads`` = head revision(s)
    bundled with this build, ``known`` = every revision in this build's
    migration graph.

      * ``ok``      — DB is exactly at this build's head(s).
      * ``behind``  — DB sits on a revision this build knows, but not head:
                      migrations that this code's ORM depends on have not
                      run. This is the failure mode that 500s every query
                      against a changed table, so it BLOCKS readiness.
      * ``ahead``   — DB carries a revision this build has never heard of
                      (the app was rolled back, the DB was not). Reported,
                      but does NOT block: refusing traffic would turn a
                      rollback into an outage.
      * ``unknown`` — nothing stamped, or nothing to compare against.
    """
    if not heads or not known:
        return "unknown"
    if not current:
        # An empty/absent alembic_version against a schema-bearing build
        # means no migration ever ran here. Treat as behind, not unknown.
        return "behind"
    if current == heads:
        return "ok"
    if current <= known:
        return "behind"
    return "ahead"


@lru_cache(maxsize=1)
def _migration_graph() -> tuple[frozenset[str], frozenset[str]]:
    """(head revisions, all known revisions) from the migration scripts
    bundled in this image. Empty pair when they can't be read — we then
    decline to judge rather than fail a working API."""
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
    except Exception as exc:  # never let a probe raise
        log.warning("health.migration_graph_unreadable", error=_exc_detail(exc))
        return frozenset(), frozenset()


async def _check_schema(*, postgres_ok: bool) -> tuple[str, dict[str, Any]]:
    """Compare the DB's stamped revision against this build's head."""
    heads, known = _migration_graph()
    if not heads:
        return "unknown", {}
    if not postgres_ok:
        # Postgres is already reported down; don't double-report it here.
        return "unknown", {}
    try:
        engine = get_engine()

        async def _read() -> set[str]:
            async with engine.connect() as conn:
                rows = await conn.execute(text("SELECT version_num FROM alembic_version"))
                return {r[0] for r in rows}

        current = await asyncio.wait_for(_read(), timeout=_DEP_PROBE_TIMEOUT_S)
    except Exception as exc:
        # Postgres answers but alembic_version is unreadable/absent ⇒ this
        # database was never migrated by this application.
        log.warning("health.schema_version_unreadable", error=_exc_detail(exc))
        current = set()

    state = classify_schema(current, set(heads), set(known))
    return state, {"current": sorted(current), "expected": sorted(heads)}


async def _check_redis() -> str:
    try:
        from src.core.redis_client import async_redis

        # Through the shared factory, but with the probe's OWN budget on both
        # socket options rather than the product default. `asyncio.wait_for`
        # alone bounded how long we WAIT; it did not bound the socket, so the
        # cancelled connect could linger after the probe had already answered.
        # A health check that outlives its own verdict is the thing most likely
        # to be running when everything else is on fire.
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
    # Only `behind` blocks: the ORM is guaranteed to reference columns the
    # DB doesn't have. `ahead`/`unknown` are surfaced but never fatal.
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
# `response_model=HealthStatus` used to be declared here and never once ran:
# the handler returns a bare JSONResponse (it has to, to choose 503), and
# FastAPI validates a response model only against a value it serializes
# itself. That silence is how `email` — a key no schema mentions — has been in
# this payload unnoticed. Dropping the declaration rather than widening the
# schema: `HealthStatus` still BUILDS the core of the body, so the three
# fields it owns are still validated where it is constructed, while a schema
# listing every diagnostic block would be a second place to keep in step and
# the one nothing enforces.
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
    # What each dependency reports to a reader. The unused three answer
    # `not_in_use` — a third state, next to `ok` and `fail` — because "down"
    # would be a false alarm about something nothing calls, and "ok" would
    # claim a health the product does not depend on either way.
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
        # Serving, but not whole. Today the in-use set IS the critical set, so
        # this branch is unreachable — which is the honest reading rather than
        # an oversight: there is currently no non-critical dependency left for
        # `degraded` to describe. It stays, because the day one is added (a lit
        # NATS, a real search index) this is the word for it, and because the
        # value of the fix is precisely that `degraded` now means something a
        # dashboard can react to instead of being the resting state.
        overall = "degraded"
    else:
        overall = "fail"

    payload = HealthStatus(status=overall, version=VERSION, services=services)
    body = payload.model_dump()
    # Email: which provider is live, whether it holds credentials, and whether
    # sending is switched on. Reports CONFIGURATION only — never a secret, not
    # even a masked prefix (see notifications/email.provider_status).
    body["email"] = _email_health()
    # The unused three, as the probes actually found them. Keeping this is the
    # difference between not counting a dependency and not looking at it: when
    # NATS is lit, whoever lights it reads this line to find out whether the
    # endpoint has been reachable all along.
    body["not_in_use"] = {
        name: state for name, state in probed.items() if name in _NOT_IN_USE_SERVICES
    }
    # 503 ONLY when a critical dep is down. Degraded still returns 200 per
    # Iron Rule 8.
    http_status = (
        status.HTTP_200_OK if critical_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    )
    return JSONResponse(status_code=http_status, content=body)


def _email_health() -> dict[str, Any]:
    """Provider / configured / enabled — no credential ever crosses this line.

    `reachable` is deliberately NOT a live probe: sending a real message to
    test reachability on every health check would cost money and quota. The
    admin page's "send test email" is the on-demand reachability check.
    """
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
    except Exception as exc:  # never let a health check take the app down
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
        "phase": "Phase 0 — Foundations & Migration",
    }
