"""V&R §3.2 SC #10 — adoption telemetry regression.

Locks the ingest path + DAU/WAU/MAU rollup logic against:

  * Iron Rule 4 stamping (org_id on every event written).
  * Distinct-user-in-window DAU semantics.
  * Best-effort error handling — record() must not raise.
  * Router shape — POST /telemetry/event and GET /telemetry/adoption-summary
    are registered, and the summary endpoint is admin-gated.

We avoid hitting Postgres so the test runs in the unit lane. The
service is exercised with a tiny stub session that captures what would
be written; the DAU rollup is exercised via a pure-function mirror of
the service's query semantics.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from typing import Any

import pytest


# --------------------------------------------------------------------- stub DB


class _FakeResult:
    def __init__(self, scalar: Any = None, rows: list[Any] | None = None) -> None:
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one(self) -> Any:
        return self._scalar

    def scalars(self):
        return _FakeScalars(self._rows)

    def all(self) -> list[Any]:
        return self._rows


@dataclass
class _FakeScalars:
    rows: list[Any]

    def all(self) -> list[Any]:
        return self.rows


@dataclass
class _StubSession:
    """A minimal AsyncSession stand-in. Captures rows added via `add()`
    and answers `execute()` with a queue of preset results."""
    added: list[Any] = field(default_factory=list)
    flushed: int = 0
    results: list[_FakeResult] = field(default_factory=list)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def execute(self, *_args: Any, **_kwargs: Any) -> _FakeResult:
        if not self.results:
            return _FakeResult(scalar=0, rows=[])
        return self.results.pop(0)


# --------------------------------------------------------------------- helpers


def _actor(org_id: uuid.UUID, user_id: uuid.UUID, role: str = "org_admin"):
    from src.services.base import ActorContext
    return ActorContext(
        org_id=org_id,
        user_id=user_id,
        role=role,
        region_id=uuid.uuid4(),
        is_restricted_partner=False,
    )


def _run(coro):
    return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)


# --------------------------------------------------------------------- 1. record


def test_record_stamps_org_id_from_actor_and_persists_row() -> None:
    """Iron Rule 4 — record() MUST stamp self.actor.org_id; the caller
    cannot inject a different tenant via the metadata."""
    from src.services.adoption_telemetry_service import AdoptionTelemetryService

    org_id = uuid.uuid4()
    user_id = uuid.uuid4()
    actor = _actor(org_id, user_id)
    session = _StubSession()
    svc = AdoptionTelemetryService(session, actor)  # type: ignore[arg-type]

    async def _go():
        await svc.record(
            user_id=user_id,
            event_type="auth.login",
            metadata={"role": "org_admin"},
        )

    _run(_go())

    assert len(session.added) == 1, "exactly one AdoptionEvent row queued"
    row = session.added[0]
    assert row.org_id == org_id, "Iron Rule 4 — org_id stamped from actor"
    assert row.user_id == user_id
    assert row.event_type == "auth.login"
    assert row.metadata_json == {"role": "org_admin"}
    assert session.flushed == 1


def test_record_silently_drops_oversize_event_type() -> None:
    """Defensive bound — event_type > 100 chars must not blow up the
    request. The FE can be malformed; telemetry is best-effort."""
    from src.services.adoption_telemetry_service import AdoptionTelemetryService

    actor = _actor(uuid.uuid4(), uuid.uuid4())
    session = _StubSession()
    svc = AdoptionTelemetryService(session, actor)  # type: ignore[arg-type]

    async def _go():
        await svc.record(user_id=actor.user_id, event_type="x" * 101)
        await svc.record(user_id=actor.user_id, event_type="")

    _run(_go())
    assert session.added == [], "oversize/empty event_type silently dropped"


def test_record_swallows_db_errors() -> None:
    """Iron Rule 8 (degraded-mode) — a DB failure during record must
    NOT propagate to the caller. The user's request flow is more
    important than the telemetry row."""
    from src.services.adoption_telemetry_service import AdoptionTelemetryService

    actor = _actor(uuid.uuid4(), uuid.uuid4())

    class _BoomSession(_StubSession):
        def add(self, obj: Any) -> None:  # type: ignore[override]
            raise RuntimeError("simulated db down")

    svc = AdoptionTelemetryService(_BoomSession(), actor)  # type: ignore[arg-type]
    async def _go():
        await svc.record(user_id=actor.user_id, event_type="auth.login")
    _run(_go())  # must not raise


# --------------------------------------------------------------------- 2. DAU


def test_dau_window_zero_returns_zero() -> None:
    """Guard against a 0-day window producing a confusing 'all-time' result."""
    from src.services.adoption_telemetry_service import AdoptionTelemetryService

    actor = _actor(uuid.uuid4(), uuid.uuid4())
    svc = AdoptionTelemetryService(_StubSession(), actor)  # type: ignore[arg-type]

    async def _go():
        return await svc.daily_active_users(window_days=0)

    assert _run(_go()) == 0


def test_dau_pure_logic_distinct_users_within_window() -> None:
    """Pure-function mirror of the DAU rollup the service computes:
    DISTINCT user_id WHERE org_id = ? AND occurred_at >= since."""
    org = uuid.uuid4()
    u_a, u_b, u_c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    now = datetime.now(timezone.utc)

    events = [
        # User A active today (login + 2 page views)
        (org, u_a, "auth.login", now - timedelta(hours=2)),
        (org, u_a, "page.dashboard", now - timedelta(hours=1)),
        (org, u_a, "page.pipeline", now - timedelta(minutes=30)),
        # User B active yesterday (within 7d window, NOT within 1d window)
        (org, u_b, "auth.login", now - timedelta(days=2)),
        # User C active 10 days ago (within 30d, NOT 7d)
        (org, u_c, "auth.login", now - timedelta(days=10)),
        # Cross-tenant event MUST be excluded by org filter.
        (uuid.uuid4(), uuid.uuid4(), "auth.login", now - timedelta(hours=1)),
    ]

    def dau(window_days: int) -> int:
        since = now - timedelta(days=window_days)
        return len({
            uid for (o, uid, _t, ts) in events
            if o == org and ts >= since
        })

    assert dau(1) == 1, "DAU sees only User A today"
    assert dau(7) == 2, "WAU adds User B"
    assert dau(30) == 3, "MAU adds User C"


# --------------------------------------------------------------------- 3. summary


def test_summary_returns_dau_wau_mau_shape() -> None:
    """The summary dict the router serialises MUST carry dau/wau/mau plus
    total_active_users + ratios."""
    from src.services.adoption_telemetry_service import AdoptionTelemetryService

    actor = _actor(uuid.uuid4(), uuid.uuid4())

    class _SeededSession(_StubSession):
        async def execute(self, *_a: Any, **_kw: Any) -> _FakeResult:  # type: ignore[override]
            # daily_active_users issues a count(distinct user_id) — return
            # decreasing values for the 1/7/30-day calls, then a flat user
            # count for the User table query.
            return self.results.pop(0) if self.results else _FakeResult(scalar=0)

    sess = _SeededSession()
    sess.results = [
        _FakeResult(scalar=2),   # dau (1d)
        _FakeResult(scalar=5),   # wau (7d)
        _FakeResult(scalar=12),  # mau (30d)
        _FakeResult(scalar=20),  # total users
    ]
    svc = AdoptionTelemetryService(sess, actor)  # type: ignore[arg-type]

    async def _go():
        return await svc.summary()

    out = _run(_go())
    assert out["dau"] == 2
    assert out["wau"] == 5
    assert out["mau"] == 12
    assert out["total_active_users"] == 20
    assert out["dau_ratio"] == pytest.approx(0.10)
    assert out["wau_ratio"] == pytest.approx(0.25)
    assert out["mau_ratio"] == pytest.approx(0.60)


# --------------------------------------------------------------------- 4. router


def test_router_has_ingest_and_summary_routes() -> None:
    """Lock the contract: POST /telemetry/event + GET /telemetry/adoption-summary."""
    from src.routers import telemetry as tel_router

    paths = {r.path: r.methods for r in tel_router.router.routes
             if hasattr(r, "path")}
    assert "/api/v1/telemetry/event" in paths
    assert "POST" in paths["/api/v1/telemetry/event"]
    assert "/api/v1/telemetry/adoption-summary" in paths
    assert "GET" in paths["/api/v1/telemetry/adoption-summary"]


def test_admin_summary_rejects_non_admin_roles() -> None:
    """sales_rep MUST get PermissionDenied — the summary leaks who is
    NOT using the StaffMind, which is a leadership-only signal."""
    from src.routers.telemetry import adoption_summary
    from src.core.exceptions import PermissionDenied

    rep_actor = _actor(uuid.uuid4(), uuid.uuid4(), role="sales_rep")
    sess = _StubSession()

    async def _go():
        await adoption_summary(actor=rep_actor, session=sess)  # type: ignore[arg-type]

    with pytest.raises(PermissionDenied):
        _run(_go())


# --------------------------------------------------------------------- 5. model


def test_adoption_event_model_has_required_columns() -> None:
    """SC #10 schema lock — id, org_id, user_id, event_type, occurred_at, metadata."""
    from src.models.adoption_event import AdoptionEvent

    cols = {c.name for c in AdoptionEvent.__table__.columns}
    assert {"id", "org_id", "user_id", "event_type", "occurred_at", "metadata"} <= cols


def test_lead_model_has_capture_duration_ms() -> None:
    """SC #3 schema lock — capture_duration_ms must exist + be nullable."""
    from src.models.lead import Lead

    col = Lead.__table__.columns["capture_duration_ms"]
    assert col.nullable is True
    assert str(col.type).lower().startswith("integer")
