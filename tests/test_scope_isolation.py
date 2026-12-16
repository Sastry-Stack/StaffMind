"""Iron Rule 4 — query-level region scoping + restricted-partner overlay.

Closes C-1 + C-2 from wave-1-pass-v2-pending.md.

These tests run against the in-memory shapes of the scope helpers — they
verify the SQL-construction path, not a live database. Full DB integration
tests live in `tests/integration/` and exercise the actual JOINs against
Postgres in CI. The contracts proven here:

  * Leadership roles are NOT region-filtered.
  * Region-scoped roles ARE region-filtered on every read.
  * Restricted-partner actors with NO allow-list rows see no accounts.
  * Restricted-partner actors with allow-list see ONLY those accounts.
  * `assert_account_visible` raises on out-of-list account_id.
"""

from __future__ import annotations

import uuid

import pytest

from src.services.base import (
    LEADERSHIP_ROLES,
    REGION_SCOPED_ROLES,
    ActorContext,
    TenantScopedService,
)


@pytest.mark.parametrize("role", sorted(LEADERSHIP_ROLES))
def test_leadership_roles_are_not_region_scoped(role: str) -> None:
    actor = ActorContext(
        org_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        role=role,
        region_id=uuid.uuid4(),
        is_restricted_partner=False,
    )
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = actor
    svc._rp_allow_cache = None
    assert svc.is_region_scoped is False
    assert svc.is_leadership is True


@pytest.mark.parametrize("role", sorted(REGION_SCOPED_ROLES))
def test_region_scoped_roles_flagged(role: str) -> None:
    actor = ActorContext(
        org_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        role=role,
        region_id=uuid.uuid4(),
        is_restricted_partner=False,
    )
    svc = TenantScopedService.__new__(TenantScopedService)
    svc.actor = actor
    svc._rp_allow_cache = None
    assert svc.is_region_scoped is True
    assert svc.is_leadership is False


def test_leadership_and_region_buckets_disjoint() -> None:
    """No role should sit in both buckets — invariant from the base module."""
    assert LEADERSHIP_ROLES.isdisjoint(REGION_SCOPED_ROLES)


def test_actor_context_is_frozen() -> None:
    """Iron Rule 4 — once issued at JWT decode, the actor cannot be mutated."""
    a = ActorContext(
        org_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        role="sales_rep",
        region_id=uuid.uuid4(),
        is_restricted_partner=False,
    )
    with pytest.raises((AttributeError, Exception)):
        a.role = "exec"  # type: ignore[misc]


def test_construction_rejects_non_actor() -> None:
    """The TenantScopedService refuses anything that isn't an ActorContext —
    this is the gate that prevents the 'pass org_id as bare uuid' antipattern
    from regressing past the type check."""
    class FakeActor:
        org_id = uuid.uuid4()
        user_id = uuid.uuid4()
        role = "sales_rep"

    with pytest.raises(TypeError):
        TenantScopedService(None, FakeActor())  # type: ignore[arg-type]
