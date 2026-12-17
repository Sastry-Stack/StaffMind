
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pytest


class _FakeResult:
    def __init__(self, scalar: Any = None) -> None:
        self._scalar = scalar

    def scalar_one_or_none(self) -> Any:
        return self._scalar


@dataclass
class _StubSession:
    added: list[Any] = field(default_factory=list)
    flushed: int = 0
    queued: list[Any] = field(default_factory=list)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def execute(self, *_args: Any, **_kwargs: Any) -> _FakeResult:
        if not self.queued:
            return _FakeResult(None)
        nxt = self.queued.pop(0)
        if isinstance(nxt, _FakeResult):
            return nxt
        return _FakeResult(nxt)


def _actor(role: str = "admin", *, org_id: uuid.UUID | None = None):
    from src.services.base import ActorContext
    return ActorContext(
        org_id=org_id or uuid.uuid4(),
        user_id=uuid.uuid4(),
        role=role,
        region_id=uuid.uuid4(),
        is_restricted_partner=False,
    )


def _run(coro):
    return asyncio.run(coro)


_CSV_HEADER = (
    "salesperson_email,service_offering_code,period_start,period_end,"
    "bob_amount,currency"
)


def _csv(*rows: str) -> bytes:
    return ("\n".join((_CSV_HEADER, *rows)) + "\n").encode("utf-8")


@pytest.mark.parametrize(
    "role",
    ["sales_rep", "pre_sales", "sales_manager", "marketing_lead", "exec",
     "sales_leader"],
)
def test_upload_csv_rejects_non_admin_role(role: str) -> None:
    from src.core.exceptions import PermissionDenied
    from src.services.bob_snapshot_service import BobSnapshotService

    svc = BobSnapshotService(_StubSession(), _actor(role))  # type: ignore[arg-type]

    async def _go():
        await svc.upload_csv(_csv(), "FY2026-Q2-manual")

    with pytest.raises(PermissionDenied):
        _run(_go())


@pytest.mark.parametrize(
    "role",
    ["delivery_pmo_system", "admin", "org_admin", "super_admin"],
)
def test_upload_csv_allows_writer_roles(role: str) -> None:
    from src.services.bob_snapshot_service import BobSnapshotService

    svc = BobSnapshotService(_StubSession(), _actor(role))  # type: ignore[arg-type]

    async def _go():
        return await svc.upload_csv(_csv(), "FY2026-Q2-manual")

    out = _run(_go())
    assert out["rows_processed"] == 0
    assert out["errors"] == []


def test_upload_csv_requires_source_reference() -> None:
    from src.core.exceptions import Validation
    from src.services.bob_snapshot_service import BobSnapshotService

    svc = BobSnapshotService(_StubSession(), _actor("admin"))  # type: ignore[arg-type]

    async def _go():
        await svc.upload_csv(_csv(), "")

    with pytest.raises(Validation):
        _run(_go())


def test_upload_csv_rejects_missing_required_column() -> None:
    from src.core.exceptions import Validation
    from src.services.bob_snapshot_service import BobSnapshotService

    svc = BobSnapshotService(_StubSession(), _actor("admin"))  # type: ignore[arg-type]

    bad_header = b"salesperson_email,service_offering_code,bob_amount\n"
    async def _go():
        await svc.upload_csv(bad_header, "FY2026")

    with pytest.raises(Validation):
        _run(_go())


def test_normalize_csv_row_happy_path() -> None:
    from src.services.bob_snapshot_service import BobSnapshotService

    raw = {
        "salesperson_email": " Hema@Pinacca.com ",
        "service_offering_code": " INT ",
        "period_start": "2026-04-01",
        "period_end": "2026-06-30",
        "bob_amount": "125000.50",
        "currency": " usd ",
    }
    out = BobSnapshotService._normalize_csv_row(raw)
    assert out["salesperson_email"] == "hema@pinacca.com"
    assert out["service_offering_code"] == "INT"
    assert out["bob_amount"] == Decimal("125000.50")
    assert out["currency"] == "USD"
    assert str(out["period_start"]) == "2026-04-01"
    assert str(out["period_end"]) == "2026-06-30"


@pytest.mark.parametrize(
    "field,value,fragment",
    [
        ("period_start", "not-a-date", "invalid date"),
        ("period_end", "2026-13-01", "invalid date"),
        ("bob_amount", "abc", "invalid bob_amount"),
        ("bob_amount", "-1", "must be >= 0"),
        ("currency", "US", "3-letter"),
        ("currency", "USDA", "3-letter"),
    ],
)
def test_normalize_csv_row_validation_errors(
    field: str, value: str, fragment: str,
) -> None:
    from src.core.exceptions import Validation
    from src.services.bob_snapshot_service import BobSnapshotService

    raw = {
        "salesperson_email": "hema@pinacca.com",
        "service_offering_code": "INT",
        "period_start": "2026-04-01",
        "period_end": "2026-06-30",
        "bob_amount": "1000",
        "currency": "USD",
    }
    raw[field] = value
    with pytest.raises(Validation) as ei:
        BobSnapshotService._normalize_csv_row(raw)
    assert fragment in ei.value.message


def test_normalize_csv_row_missing_value() -> None:
    from src.core.exceptions import Validation
    from src.services.bob_snapshot_service import BobSnapshotService

    raw = {
        "salesperson_email": "",
        "service_offering_code": "INT",
        "period_start": "2026-04-01",
        "period_end": "2026-06-30",
        "bob_amount": "1000",
        "currency": "USD",
    }
    with pytest.raises(Validation):
        BobSnapshotService._normalize_csv_row(raw)


def test_normalize_csv_row_period_end_before_start() -> None:
    from src.core.exceptions import Validation
    from src.services.bob_snapshot_service import BobSnapshotService

    raw = {
        "salesperson_email": "hema@pinacca.com",
        "service_offering_code": "INT",
        "period_start": "2026-06-30",
        "period_end": "2026-04-01",
        "bob_amount": "1000",
        "currency": "USD",
    }
    with pytest.raises(Validation):
        BobSnapshotService._normalize_csv_row(raw)


def _make_existing_snapshot() -> Any:
    return type("BobSnapshot", (), {
        "bob_amount": Decimal("0"),
        "currency": "USD",
        "snapshot_at": None,
        "source_system": "delivery_pmo",
    })()


def test_upload_csv_inserts_new_rows_with_manual_csv_source() -> None:
    from src.models.target_bob_forecast import BobSnapshot
    from src.services.bob_snapshot_service import BobSnapshotService

    user_id_a = uuid.uuid4()
    user_id_b = uuid.uuid4()
    so_id = uuid.uuid4()

    csv_bytes = _csv(
        "hema@pinacca.com,INT,2026-04-01,2026-06-30,125000,USD",
        "kannan@pinacca.com,INT,2026-04-01,2026-06-30,90000,USD",
    )

    session = _StubSession(queued=[
        user_id_a, so_id, None,
        user_id_b, None,
    ])
    svc = BobSnapshotService(session, _actor("admin"))  # type: ignore[arg-type]

    async def _go():
        return await svc.upload_csv(csv_bytes, "FY2026-Q2-manual")

    out = _run(_go())

    assert out["rows_processed"] == 2
    assert out["rows_inserted"] == 2
    assert out["rows_updated"] == 0
    assert out["errors"] == []

    snapshots = [r for r in session.added if isinstance(r, BobSnapshot)]
    assert len(snapshots) == 2
    for s in snapshots:
        assert s.source_system == "manual_csv"
        assert s.source_reference == "FY2026-Q2-manual"
        assert s.currency == "USD"

    from src.models.audit_log import AuditLog
    audits = [r for r in session.added if isinstance(r, AuditLog)]
    assert len(audits) == 1
    ctx = audits[0].context
    assert ctx["source"] == "manual_csv"
    assert ctx["rows_processed"] == 2
    assert ctx["rows_inserted"] == 2
    assert ctx["rows_updated"] == 0
    assert ctx["errors"] == 0


def test_upload_csv_updates_existing_row_with_manual_csv_stamp() -> None:
    from src.models.target_bob_forecast import BobSnapshot
    from src.services.bob_snapshot_service import BobSnapshotService

    user_id = uuid.uuid4()
    so_id = uuid.uuid4()
    existing = _make_existing_snapshot()

    csv_bytes = _csv("hema@pinacca.com,INT,2026-04-01,2026-06-30,125000,USD")
    session = _StubSession(queued=[user_id, so_id, existing])
    svc = BobSnapshotService(session, _actor("org_admin"))  # type: ignore[arg-type]

    async def _go():
        return await svc.upload_csv(csv_bytes, "FY2026-Q2-manual")

    out = _run(_go())
    assert out == {
        "rows_processed": 1,
        "rows_inserted": 0,
        "rows_updated": 1,
        "errors": [],
    }
    assert existing.source_system == "manual_csv"
    assert existing.bob_amount == Decimal("125000")
    snapshots = [r for r in session.added if isinstance(r, BobSnapshot)]
    assert snapshots == []


def test_upload_csv_collects_per_row_errors_without_aborting() -> None:
    from src.services.bob_snapshot_service import BobSnapshotService

    user_id = uuid.uuid4()
    so_id = uuid.uuid4()

    csv_bytes = _csv(
        "hema@pinacca.com,INT,2026-04-01,2026-06-30,125000,USD",
        "ghost@nowhere.com,INT,2026-04-01,2026-06-30,1,USD",
        "hema@pinacca.com,INT,2026-99-01,2026-06-30,1,USD",
    )

    session = _StubSession(queued=[
        user_id, so_id, None,
        None,
    ])
    svc = BobSnapshotService(session, _actor("admin"))  # type: ignore[arg-type]

    async def _go():
        return await svc.upload_csv(csv_bytes, "FY2026")

    out = _run(_go())
    assert out["rows_processed"] == 3
    assert out["rows_inserted"] == 1
    assert out["rows_updated"] == 0
    assert len(out["errors"]) == 2

    err_rows = sorted(e["row"] for e in out["errors"])
    assert err_rows == [3, 4]
    msgs = " ".join(e["message"] for e in out["errors"])
    assert "ghost@nowhere.com" in msgs or "no active user" in msgs
    assert "invalid date" in msgs


def test_upload_csv_caches_resolved_users_and_offerings() -> None:
    from src.services.bob_snapshot_service import BobSnapshotService

    user_id = uuid.uuid4()
    so_id = uuid.uuid4()

    csv_bytes = _csv(
        "hema@pinacca.com,INT,2026-04-01,2026-06-30,1,USD",
        "hema@pinacca.com,INT,2026-07-01,2026-09-30,2,USD",
        "hema@pinacca.com,INT,2026-10-01,2026-12-31,3,USD",
    )
    session = _StubSession(queued=[
        user_id, so_id, None,
        None,
        None,
    ])
    svc = BobSnapshotService(session, _actor("admin"))  # type: ignore[arg-type]

    async def _go():
        return await svc.upload_csv(csv_bytes, "FY2026")

    out = _run(_go())
    assert out["rows_processed"] == 3
    assert out["rows_inserted"] == 3
    assert out["errors"] == []
    from src.models.target_bob_forecast import BobSnapshot
    snaps = [r for r in session.added if isinstance(r, BobSnapshot)]
    assert len(snaps) == 3


def test_upload_csv_writer_roles_constant_is_locked_down() -> None:
    from src.services.bob_snapshot_service import BobSnapshotService
    assert set(BobSnapshotService._CSV_UPLOAD_ROLES) == {
        "delivery_pmo_system", "delivery_pmo_user", "admin", "org_admin", "super_admin",
    }


def test_upload_csv_required_columns_constant_matches_spec() -> None:
    from src.services.bob_snapshot_service import BobSnapshotService
    assert set(BobSnapshotService._CSV_REQUIRED_COLUMNS) == {
        "salesperson_email", "service_offering_code",
        "period_start", "period_end", "bob_amount", "currency",
    }
