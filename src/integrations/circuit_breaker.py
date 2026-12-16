"""Iron Rule 8 — per-tenant, per-integration circuit breaker on the
`integration_health` table.

State machine:
                       failure ≥ N
   CLOSED ──────────────────────────────→ OPEN
      ↑                                    │
      │            recovery test (success) │
      │                                    ↓
      └──────────────────────────────── HALF_OPEN

When OPEN, calls raise `DegradedMode`; the router returns HTTP 503 and the
frontend banner appears (per Iron Rule 8). When HALF_OPEN, the next call is
attempted live; success → CLOSED, failure → OPEN again.

Spec: §07-environments-runbooks Degraded Mode, Iron Rule 8.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger
from src.models.agent_decision import CircuitState, IntegrationHealth

log = get_logger(__name__)


async def _load_or_create(
    session: AsyncSession, *, org_id: uuid.UUID, integration_name: str
) -> IntegrationHealth:
    stmt = (
        select(IntegrationHealth)
        .where(IntegrationHealth.org_id == org_id)
        .where(IntegrationHealth.integration_name == integration_name)
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        row = IntegrationHealth(
            org_id=org_id,
            integration_name=integration_name,
            circuit_state=CircuitState.CLOSED,
            failure_streak=0,
        )
        session.add(row)
        await session.flush()
    return row


async def record_success(
    session: AsyncSession, *, org_id: uuid.UUID, integration_name: str
) -> None:
    row = await _load_or_create(
        session, org_id=org_id, integration_name=integration_name
    )
    row.circuit_state = CircuitState.CLOSED
    row.failure_streak = 0
    row.last_success_at = datetime.now(UTC)
    row.degraded_mode_message = None
    await session.flush()


async def record_failure(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    integration_name: str,
    message: str,
) -> None:
    cfg = get_settings()
    row = await _load_or_create(
        session, org_id=org_id, integration_name=integration_name
    )
    row.failure_streak += 1
    row.last_failure_at = datetime.now(UTC)
    row.degraded_mode_message = message[:500]
    if row.failure_streak >= cfg.CIRCUIT_BREAKER_FAILURE_THRESHOLD:
        row.circuit_state = CircuitState.OPEN
    await session.flush()


async def check(
    session: AsyncSession, *, org_id: uuid.UUID, integration_name: str
) -> None:
    """Raise `DegradedMode` if the breaker is OPEN and recovery window not yet
    elapsed. Transition to HALF_OPEN if it has — caller's next attempt is the
    probe."""
    cfg = get_settings()
    row = await _load_or_create(
        session, org_id=org_id, integration_name=integration_name
    )
    if row.circuit_state == CircuitState.CLOSED:
        return
    if row.circuit_state == CircuitState.HALF_OPEN:
        return  # caller attempts; success/failure feedback drives transition
    # OPEN:
    cooled = (
        row.last_failure_at
        and datetime.now(UTC) - row.last_failure_at
        > timedelta(seconds=cfg.CIRCUIT_BREAKER_RECOVERY_SECONDS)
    )
    if cooled:
        row.circuit_state = CircuitState.HALF_OPEN
        await session.flush()
        return
    raise DegradedMode(
        f"{integration_name} is in degraded mode.",
        details={"reason": row.degraded_mode_message or "circuit open"},
    )


@asynccontextmanager
async def guarded(
    session: AsyncSession, *, org_id: uuid.UUID, integration_name: str
) -> AsyncIterator[None]:
    """Use as: `async with guarded(session, org_id=..., integration_name=...):
    ...do the call...`. Translates exceptions into circuit-breaker state.
    """
    await check(session, org_id=org_id, integration_name=integration_name)
    try:
        yield
    except DegradedMode:
        raise
    except Exception as exc:  # - intentional: any failure trips
        await record_failure(
            session,
            org_id=org_id,
            integration_name=integration_name,
            message=str(exc),
        )
        raise DegradedMode(
            f"{integration_name} call failed: {exc}",
        ) from exc
    else:
        await record_success(
            session, org_id=org_id, integration_name=integration_name
        )
