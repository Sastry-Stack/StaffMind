"""V&R § 3.2 SC #9 — salesperson hand-off regression.

Pure-function tests against the bulk-transfer logic. Full DB integration
sits in tests/integration/ when wired; these unit tests pin the contract:

  * role gate — only sales_leader / admin / org_admin / super_admin /
    sales_manager are allowed to call transfer_all_ownership.
  * scope — accounts owned by from_user are reassigned to to_user.
  * scope — only OPEN opportunities (close_outcome IS NULL) are moved.
  * scope — only OPEN leads (status in NEW / ATTEMPTING_CONTACT /
    ENGAGED / QUALIFIED) are moved.
  * audit — one ``handoff`` row per transferred entity + one
    ``handoff.summary`` row per call.
  * counts — return dict matches V&R counts contract.
  * include_* flags switch each entity class off independently.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pytest


# --------------------------------------------------------------------- stubs


class _FakeResult:
    """Mimic SQLAlchemy Result.scalars().all() / .scalar_one_or_none()."""

    def __init__(
        self,
        rows: list[Any] | None = None,
        *,
        scalar: Any = "__unset__",
    ) -> None:
        self._rows = rows or []
        self._scalar = scalar

    def scalars(self) -> "_FakeScalars":
        return _FakeScalars(self._rows)

    def scalar_one_or_none(self) -> Any:
        if self._scalar != "__unset__":
            return self._scalar
        if not self._rows:
            return None
        return self._rows[0]


@dataclass
class _FakeScalars:
    rows: list[Any]

    def all(self) -> list[Any]:
        return self.rows


@dataclass
class _StubSession:
    """A minimal AsyncSession stand-in. Hands back queued results
    in FIFO order and captures everything added via ``.add()``."""

    added: list[Any] = field(default_factory=list)
    flushed: int = 0
    queued: list[_FakeResult] = field(default_factory=list)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def execute(self, *_args: Any, **_kwargs: Any) -> _FakeResult:
        if not self.queued:
            return _FakeResult([])
        return self.queued.pop(0)


# --------------------------------------------------------------------- helpers


def _actor(role: str = "sales_leader", *, org_id: uuid.UUID | None = None):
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


class _Row:
    """A thin row stand-in carrying the fields the service writes."""

    def __init__(self, **kwargs: Any) -> None:
        self.id = kwargs.pop("id", uuid.uuid4())
        for k, v in kwargs.items():
            setattr(self, k, v)


def _make_user(user_id: uuid.UUID, role_value: str):
    from src.models.user import UserRole
    return _Row(
        id=user_id,
        role=UserRole(role_value),
        org_id=uuid.uuid4(),
    )


# --------------------------------------------------------------------- 1. role gate


def test_handoff_rejects_non_leadership_role() -> None:
    """Iron Rule 4 — only sales-leadership roles can trigger hand-off."""
    from src.core.exceptions import PermissionDenied
    from src.services.handoff_service import HandoffService

    svc = HandoffService(_StubSession(), _actor("sales_rep"))  # type: ignore[arg-type]

    async def _go():
        await svc.transfer_all_ownership(uuid.uuid4(), uuid.uuid4())

    with pytest.raises(PermissionDenied):
        _run(_go())


def test_handoff_rejects_pre_sales_actor() -> None:
    from src.core.exceptions import PermissionDenied
    from src.services.handoff_service import HandoffService

    svc = HandoffService(_StubSession(), _actor("pre_sales"))  # type: ignore[arg-type]

    async def _go():
        await svc.transfer_all_ownership(uuid.uuid4(), uuid.uuid4())

    with pytest.raises(PermissionDenied):
        _run(_go())


@pytest.mark.parametrize(
    "role",
    ["admin", "org_admin", "super_admin", "sales_leader", "sales_manager"],
)
def test_handoff_allows_leadership_roles(role: str) -> None:
    """All documented leadership / admin roles must pass the gate."""
    from src.services.handoff_service import HandoffService

    org_id = uuid.uuid4()
    from_user_id, to_user_id = uuid.uuid4(), uuid.uuid4()
    session = _StubSession(queued=[
        _FakeResult(scalar=_make_user(from_user_id, "sales_rep")),
        _FakeResult(scalar=_make_user(to_user_id, "sales_rep")),
        _FakeResult([]),  # accounts query
        _FakeResult([]),  # opps query
        _FakeResult([]),  # leads query
    ])
    svc = HandoffService(session, _actor(role, org_id=org_id))  # type: ignore[arg-type]

    async def _go():
        return await svc.transfer_all_ownership(from_user_id, to_user_id)

    out = _run(_go())
    assert out == {
        "accounts_transferred": 0,
        "opportunities_transferred": 0,
        "leads_transferred": 0,
    }


# --------------------------------------------------------------------- 2. validation


def test_handoff_rejects_same_user_handoff() -> None:
    from src.core.exceptions import Validation
    from src.services.handoff_service import HandoffService

    svc = HandoffService(_StubSession(), _actor("sales_leader"))  # type: ignore[arg-type]
    same = uuid.uuid4()

    async def _go():
        await svc.transfer_all_ownership(same, same)

    with pytest.raises(Validation):
        _run(_go())


def test_handoff_rejects_unknown_from_user() -> None:
    from src.core.exceptions import NotFound
    from src.services.handoff_service import HandoffService

    session = _StubSession(queued=[
        _FakeResult(scalar=None),  # from_user lookup returns None
    ])
    svc = HandoffService(session, _actor("sales_leader"))  # type: ignore[arg-type]

    async def _go():
        await svc.transfer_all_ownership(uuid.uuid4(), uuid.uuid4())

    with pytest.raises(NotFound):
        _run(_go())


def test_handoff_rejects_unknown_to_user() -> None:
    from src.core.exceptions import NotFound
    from src.services.handoff_service import HandoffService

    from_id, to_id = uuid.uuid4(), uuid.uuid4()
    session = _StubSession(queued=[
        _FakeResult(scalar=_make_user(from_id, "sales_rep")),
        _FakeResult(scalar=None),  # to_user lookup
    ])
    svc = HandoffService(session, _actor("sales_leader"))  # type: ignore[arg-type]

    async def _go():
        await svc.transfer_all_ownership(from_id, to_id)

    with pytest.raises(NotFound):
        _run(_go())


def test_handoff_rejects_non_sales_successor() -> None:
    """The receiver must be a sales_rep or sales_manager — handing
    pipeline to a marketing_lead would orphan the targets."""
    from src.core.exceptions import Validation
    from src.services.handoff_service import HandoffService

    from_id, to_id = uuid.uuid4(), uuid.uuid4()
    session = _StubSession(queued=[
        _FakeResult(scalar=_make_user(from_id, "sales_rep")),
        _FakeResult(scalar=_make_user(to_id, "marketing_lead")),
    ])
    svc = HandoffService(session, _actor("sales_leader"))  # type: ignore[arg-type]

    async def _go():
        await svc.transfer_all_ownership(from_id, to_id)

    with pytest.raises(Validation):
        _run(_go())


# --------------------------------------------------------------------- 3. bulk transfer + counts + audit


def test_handoff_transfers_accounts_opps_leads_and_writes_audit() -> None:
    """Full happy path — every entity flips owner + writes a per-entity
    audit row, plus the summary row. Counts contract honored."""
    from src.models.audit_log import AuditLog
    from src.services.handoff_service import HandoffService

    org_id = uuid.uuid4()
    from_id, to_id = uuid.uuid4(), uuid.uuid4()

    accounts = [_Row(owner_user_id=from_id) for _ in range(3)]
    opps = [_Row(owner_user_id=from_id) for _ in range(2)]
    leads = [_Row(owner_user_id=from_id) for _ in range(4)]

    session = _StubSession(queued=[
        _FakeResult(scalar=_make_user(from_id, "sales_rep")),
        _FakeResult(scalar=_make_user(to_id, "sales_rep")),
        _FakeResult(accounts),
        _FakeResult(opps),
        _FakeResult(leads),
    ])
    svc = HandoffService(session, _actor("sales_leader", org_id=org_id))  # type: ignore[arg-type]

    async def _go():
        return await svc.transfer_all_ownership(from_id, to_id)

    out = _run(_go())

    # Counts
    assert out == {
        "accounts_transferred": 3,
        "opportunities_transferred": 2,
        "leads_transferred": 4,
    }
    # Every entity reassigned
    assert all(a.owner_user_id == to_id for a in accounts)
    assert all(o.owner_user_id == to_id for o in opps)
    assert all(ld.owner_user_id == to_id for ld in leads)

    # Audit: 3 + 2 + 4 entity rows + 1 summary row = 10
    audit_rows = [r for r in session.added if isinstance(r, AuditLog)]
    assert len(audit_rows) == 3 + 2 + 4 + 1

    # Per-entity-type audit counts
    by_type = {}
    summary = None
    for r in audit_rows:
        if r.action == "handoff.summary":
            summary = r
            continue
        assert r.action == "handoff"
        by_type[r.entity_type] = by_type.get(r.entity_type, 0) + 1
    assert by_type == {"accounts": 3, "opportunities": 2, "leads": 4}

    # Every per-entity context carries from / to / transferred_at
    for r in audit_rows:
        if r.action == "handoff.summary":
            continue
        assert r.context["from_user_id"] == str(from_id)
        assert r.context["to_user_id"] == str(to_id)
        assert "transferred_at" in r.context

    # Summary row carries the counts too
    assert summary is not None
    assert summary.context["accounts_transferred"] == 3
    assert summary.context["opportunities_transferred"] == 2
    assert summary.context["leads_transferred"] == 4


def test_handoff_respects_include_accounts_false() -> None:
    """include_accounts=False → don't even query the accounts table."""
    from src.services.handoff_service import HandoffService

    org_id = uuid.uuid4()
    from_id, to_id = uuid.uuid4(), uuid.uuid4()

    opps = [_Row(owner_user_id=from_id)]
    session = _StubSession(queued=[
        _FakeResult(scalar=_make_user(from_id, "sales_rep")),
        _FakeResult(scalar=_make_user(to_id, "sales_rep")),
        _FakeResult(opps),   # opps query
        _FakeResult([]),     # leads query
    ])
    svc = HandoffService(session, _actor("sales_leader", org_id=org_id))  # type: ignore[arg-type]

    async def _go():
        return await svc.transfer_all_ownership(
            from_id, to_id, include_accounts=False,
        )

    out = _run(_go())
    assert out["accounts_transferred"] == 0
    assert out["opportunities_transferred"] == 1


def test_handoff_respects_all_includes_false() -> None:
    """All three flags off → zero queries beyond the user lookups."""
    from src.services.handoff_service import HandoffService

    from_id, to_id = uuid.uuid4(), uuid.uuid4()
    session = _StubSession(queued=[
        _FakeResult(scalar=_make_user(from_id, "sales_rep")),
        _FakeResult(scalar=_make_user(to_id, "sales_rep")),
    ])
    svc = HandoffService(session, _actor("sales_leader"))  # type: ignore[arg-type]

    async def _go():
        return await svc.transfer_all_ownership(
            from_id, to_id,
            include_accounts=False,
            include_open_opps=False,
            include_open_leads=False,
        )

    out = _run(_go())
    assert out == {
        "accounts_transferred": 0,
        "opportunities_transferred": 0,
        "leads_transferred": 0,
    }
    # No extra results were drawn from the queue.
    assert session.queued == []


# --------------------------------------------------------------------- 4. role constant introspection


def test_handoff_roles_constant_is_locked_down() -> None:
    """Iron Rule 4 — pin the exact role-set so future edits to the
    handoff service can't silently widen the gate."""
    from src.services.handoff_service import _HANDOFF_ROLES
    assert set(_HANDOFF_ROLES) == {
        "admin", "org_admin", "super_admin",
        "sales_leader", "sales_manager",
    }


def test_open_lead_statuses_excludes_closed_states() -> None:
    """Closed / disqualified / converted leads MUST NOT be moved —
    those rows preserve the historic owner for audit attribution."""
    from src.models.lead import LeadStatus
    from src.services.handoff_service import _OPEN_LEAD_STATUSES
    open_set = set(_OPEN_LEAD_STATUSES)
    assert LeadStatus.CONVERTED not in open_set
    assert LeadStatus.DISQUALIFIED not in open_set
    # And the open list isn't accidentally empty
    assert LeadStatus.NEW in open_set
    assert LeadStatus.QUALIFIED in open_set
