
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
    assert LEADERSHIP_ROLES.isdisjoint(REGION_SCOPED_ROLES)


def test_actor_context_is_frozen() -> None:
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
    class FakeActor:
        org_id = uuid.uuid4()
        user_id = uuid.uuid4()
        role = "sales_rep"

    with pytest.raises(TypeError):
        TenantScopedService(None, FakeActor())  # type: ignore[arg-type]
